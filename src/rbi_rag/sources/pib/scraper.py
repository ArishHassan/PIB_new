import logging
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from urllib.parse import urljoin, urlparse, parse_qs

import feedparser
import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from rbi_rag.config import settings
from rbi_rag.sources.base import BaseScraper
from rbi_rag.sources.pib.metadata import upsert_release


logger = logging.getLogger("pib.scraper")
DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def build_session() -> requests.Session:
    session = requests.Session()
    retry = Retry(
        total=settings.request_retries,
        connect=settings.request_retries,
        read=settings.request_retries,
        backoff_factor=0.7,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=("GET", "HEAD"),
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers.update({"User-Agent": settings.user_agent})
    return session


def extract_prid(url: str) -> Optional[str]:
    parsed = urlparse(url)
    params = parse_qs(parsed.query)
    for key, values in params.items():
        if key.lower() == "prid" and values:
            prid = values[0].strip()
            return prid if prid.isdigit() else None
    match = re.search(r"PRID=(\d+)", url, flags=re.IGNORECASE)
    return match.group(1) if match else None


def release_url(prid: str) -> str:
    return settings.pib_release_url_template.format(prid=str(prid))


def is_english_text(text: str) -> bool:
    return not DEVANAGARI_RE.search(text or "")


def _release_item(prid: str, title: str, published: str = "") -> Dict[str, str]:
    return {
        "prid": prid,
        "title": " ".join((title or "").split()),
        "link": release_url(prid),
        "published": published,
    }


def _dedupe_items(items: List[Dict[str, str]]) -> List[Dict[str, str]]:
    seen = set()
    deduped = []
    for item in items:
        prid = item["prid"]
        if prid in seen:
            continue
        seen.add(prid)
        deduped.append(item)
    return deduped


def fetch_all_release_items() -> List[Dict[str, str]]:
    session = build_session()
    try:
        response = session.get(
            settings.pib_all_releases_url,
            timeout=settings.request_timeout_seconds,
        )
        response.raise_for_status()
    except requests.RequestException as exc:
        logger.exception("Failed to fetch PIB All Releases page")
        raise RuntimeError(f"Failed to fetch PIB All Releases page: {exc}") from exc

    soup = BeautifulSoup(response.text, "lxml")
    items: List[Dict[str, str]] = []
    for anchor in soup.find_all("a", href=True):
        prid = extract_prid(str(anchor["href"]))
        title = " ".join(anchor.get_text(" ", strip=True).split())
        if not prid or not title or not is_english_text(title):
            continue
        items.append(_release_item(prid, title))
    return _dedupe_items(items)


def fetch_rss_items() -> List[Dict[str, str]]:
    session = build_session()
    try:
        response = session.get(settings.pib_rss_url, timeout=settings.request_timeout_seconds)
        response.raise_for_status()
    except requests.RequestException as exc:
        logger.exception("Failed to fetch PIB RSS feed")
        raise RuntimeError(f"Failed to fetch PIB RSS feed: {exc}") from exc

    feed = feedparser.parse(response.content)
    items: List[Dict[str, str]] = []
    for entry in feed.entries:
        link = str(getattr(entry, "link", "")).strip()
        prid = extract_prid(link)
        title = str(getattr(entry, "title", "")).strip()
        if not prid or not is_english_text(title):
            continue
        items.append(_release_item(prid, title, str(getattr(entry, "published", "")).strip()))
    return _dedupe_items(items)


def discover_release_items() -> List[Dict[str, str]]:
    try:
        all_release_items = fetch_all_release_items()
        if all_release_items:
            return all_release_items
    except RuntimeError:
        logger.exception("PIB All Releases discovery failed; falling back to RSS")
    return fetch_rss_items()


def _meta_content(soup: BeautifulSoup, key: str) -> str:
    tag = soup.find("meta", attrs={"property": key}) or soup.find("meta", attrs={"name": key})
    if tag and tag.get("content"):
        return " ".join(str(tag["content"]).split())
    return ""


def _text_by_id(soup: BeautifulSoup, element_id: str) -> str:
    tag = soup.find(id=element_id)
    if not tag:
        return ""
    return " ".join(tag.get_text(" ", strip=True).split())


def _hidden_value(soup: BeautifulSoup, *names: str) -> Optional[str]:
    lowered = {name.lower() for name in names}
    for tag in soup.find_all("input"):
        tag_id = str(tag.get("id", "")).lower()
        tag_name = str(tag.get("name", "")).lower()
        if tag_id in lowered or tag_name in lowered:
            value = tag.get("value")
            return str(value).strip() if value else None
    return None


def _regex_value(html: str, *patterns: str) -> Optional[str]:
    for pattern in patterns:
        match = re.search(pattern, html, flags=re.IGNORECASE)
        if match:
            return match.group(1).strip()
    return None


def _extract_body_text(soup: BeautifulSoup) -> str:
    root = soup.find("div", class_="innner-page-main-about-us-content-right-part")
    if root is None:
        root = soup.body or soup

    for tag in root.find_all(["script", "style", "nav", "header", "footer", "iframe"]):
        tag.decompose()

    lines = [line.strip() for line in root.get_text("\n", strip=True).splitlines()]
    clean_lines = []
    skip_prefixes = (
        "visitor counter",
        "release id",
        "(release id",
    )
    for line in lines:
        collapsed = " ".join(line.split())
        if not collapsed:
            continue
        if collapsed.lower().startswith(skip_prefixes):
            continue
        clean_lines.append(collapsed)
    return "\n".join(clean_lines)


def _extract_attachments(soup: BeautifulSoup, base_url: str) -> List[str]:
    attachments = []
    seen = set()
    for anchor in soup.find_all("a", href=True):
        href = str(anchor["href"]).strip()
        if not href:
            continue
        absolute = urljoin(base_url, href)
        if ".pdf" not in absolute.lower():
            continue
        if absolute in seen:
            continue
        seen.add(absolute)
        attachments.append(absolute)
    return attachments


def fetch_release(prid: str) -> Dict[str, Any]:
    prid = str(prid).strip()
    if not prid.isdigit():
        raise ValueError(f"Invalid PIB PRID: {prid}")

    url = release_url(prid)
    session = build_session()
    try:
        response = session.get(url, timeout=settings.request_timeout_seconds)
        response.raise_for_status()
    except requests.RequestException as exc:
        logger.exception("Failed to fetch PIB release %s", prid)
        raise RuntimeError(f"Failed to fetch PIB release {prid}: {exc}") from exc

    soup = BeautifulSoup(response.text, "lxml")
    headline = (
        _meta_content(soup, "og:title")
        or _text_by_id(soup, "Titleh2")
        or _text_by_id(soup, "lblTitle")
        or f"PIB Press Release {prid}"
    )
    if not is_english_text(headline):
        raise RuntimeError(f"PIB release {prid} is not English")
    body_text = _extract_body_text(soup)
    publisher_id = (
        _hidden_value(soup, "publisherId", "publisher_id", "hydpublisherid")
        or _regex_value(response.text, r"publisherId['\"]?\s*[:=]\s*['\"]([^'\"]+)")
    )
    source_id = (
        _hidden_value(soup, "sourceId", "source_id", "hydsourceid")
        or _regex_value(response.text, r"sourceId['\"]?\s*[:=]\s*['\"]([^'\"]+)")
    )

    fetched_at = utc_now()
    return {
        "prid": prid,
        "headline": headline,
        "body_text": body_text,
        "publisher_id": publisher_id,
        "source_id": source_id,
        "url": url,
        "attachments": _extract_attachments(soup, url),
        "fetched_at": fetched_at,
        "posted_by": _text_by_id(soup, "PrDateTime"),
        "ministry": _text_by_id(soup, "MinistryName"),
    }


class PibScraper(BaseScraper):
    source_id = "pib"
    scraper_id = "pib-release-scraper"

    def discover(self) -> List[Dict[str, Any]]:
        return discover_release_items()

    def scrape(self, job_data: Dict[str, Any]) -> Dict[str, Any]:
        prid = str(job_data.get("prid") or "").strip()
        if not prid:
            raise ValueError("PIB scrape job requires prid")

        release = fetch_release(prid)
        upsert_release(release)
        return {
            "prid": release["prid"],
            "headline": release["headline"],
            "url": release["url"],
            "attachments": release["attachments"],
            "attachment_count": len(release["attachments"]),
            "fetched_at": release["fetched_at"],
        }
