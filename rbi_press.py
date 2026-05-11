from html.parser import HTMLParser
from datetime import datetime
import io
import json
import os
import threading
import time
from typing import Dict, List, Optional
from urllib.parse import urljoin

from pypdf import PdfReader
import requests


RBI_PRESS_RELEASE_URL = "https://rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx"
RBI_DATE_FORMAT = "%B %d, %Y"
RBI_CACHE_PATH = os.getenv("RBI_RELEASE_CACHE_PATH", "pdfs/rbi_release_cache.json")
RBI_KEYWORD_ALERT_PATH = os.getenv("RBI_KEYWORD_ALERT_PATH", "pdfs/rbi_keyword_alerts.json")
RBI_WATCH_INTERVAL_SECONDS = int(os.getenv("RBI_WATCH_INTERVAL_SECONDS", "5"))
RBI_PDF_SCAN_TIMEOUT_SECONDS = int(os.getenv("RBI_PDF_SCAN_TIMEOUT_SECONDS", "30"))

_cache_lock = threading.RLock()
_cached_releases: List[Dict[str, str]] = []
_cached_at = 0.0
_last_error = ""
_latest_new_ids: List[str] = []
_release_page_hits = 0
_keyword_alerts: List[str] = []
_keyword_matches: List[Dict[str, str]] = []
_keyword_match_keys = set()
_keyword_scanned_release_ids = set()
_keyword_last_error = ""
_watcher_stop = threading.Event()
_watcher_thread: Optional[threading.Thread] = None


class RBIPressReleaseParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.current_date: Optional[str] = None
        self.releases: List[Dict[str, str]] = []
        self._in_tr = False
        self._in_header_cell = False
        self._active_anchor: Optional[Dict[str, str]] = None
        self._row: Dict[str, str] = {}
        self._header_text: List[str] = []
        self._last_pdf = False

    def handle_starttag(self, tag, attrs):
        attrs_dict = dict(attrs)
        tag = tag.lower()

        if tag == "tr":
            self._in_tr = True
            self._row = {}
            self._header_text = []
            self._last_pdf = False
            return

        if not self._in_tr:
            return

        if tag == "td" and "tableheader" in attrs_dict.get("class", ""):
            self._in_header_cell = True
            return

        if tag == "a":
            href = attrs_dict.get("href", "")
            self._active_anchor = {"href": href, "text": ""}
            if href.lower().endswith(".pdf"):
                self._last_pdf = True
                self._row["pdf_url"] = href
            return

        if tag == "img" and self._active_anchor is not None:
            alt = attrs_dict.get("alt", "")
            if alt.startswith("PDF - ") and not self._row.get("title"):
                self._row["title"] = alt.replace("PDF - ", "", 1).strip()

    def handle_data(self, data):
        if not self._in_tr:
            return

        if self._in_header_cell:
            self._header_text.append(data)
        elif self._active_anchor is not None:
            self._active_anchor["text"] += data
        elif self._last_pdf:
            size = " ".join(data.split())
            if size:
                self._row["size"] = size

    def handle_endtag(self, tag):
        tag = tag.lower()

        if tag == "a" and self._active_anchor is not None:
            href = self._active_anchor["href"]
            text = " ".join(self._active_anchor["text"].split())

            if "BS_PressReleaseDisplay.aspx?prid=" in href and text:
                self._row["title"] = text
                self._row["detail_url"] = urljoin(RBI_PRESS_RELEASE_URL, href)
                self._row["id"] = href.rsplit("prid=", 1)[-1]
            elif href.lower().endswith(".pdf"):
                self._row["pdf_url"] = urljoin(RBI_PRESS_RELEASE_URL, href)

            self._active_anchor = None
            return

        if tag == "td" and self._in_header_cell:
            self._in_header_cell = False
            return

        if tag == "tr" and self._in_tr:
            if self._header_text:
                date = " ".join("".join(self._header_text).split())
                if date:
                    self.current_date = date
            elif self._row.get("title") and self._row.get("pdf_url"):
                published_date = self.current_date or ""
                self._row["published_date"] = published_date
                self._row["published_date_iso"] = _date_to_iso(published_date)
                self._row["source_name"] = self._source_name(self._row)
                self.releases.append(self._row.copy())

            self._in_tr = False
            self._in_header_cell = False
            self._active_anchor = None
            self._last_pdf = False

    @staticmethod
    def _source_name(row: Dict[str, str]) -> str:
        release_id = row.get("id")
        title = row.get("title", "RBI Press Release")
        if release_id:
            return f"{title} [RBI PR {release_id}]"
        return title


def _date_to_iso(value: str) -> str:
    try:
        return datetime.strptime(value, RBI_DATE_FORMAT).date().isoformat()
    except ValueError:
        return ""


def _scrape_press_releases() -> List[Dict[str, str]]:
    global _release_page_hits

    response = requests.get(
        RBI_PRESS_RELEASE_URL,
        timeout=20,
        headers={"User-Agent": "Mozilla/5.0 RBI-RAG/1.0"},
    )
    response.raise_for_status()

    with _cache_lock:
        _release_page_hits += 1

    parser = RBIPressReleaseParser()
    parser.feed(response.text)
    return parser.releases


def _release_ids(releases: List[Dict[str, str]]) -> set:
    return {item.get("id", "") for item in releases if item.get("id")}


def _load_cache_file() -> List[Dict[str, str]]:
    if not os.path.exists(RBI_CACHE_PATH):
        return []

    try:
        with open(RBI_CACHE_PATH, "r", encoding="utf-8") as f:
            payload = json.load(f)
    except (OSError, json.JSONDecodeError):
        return []

    releases = payload.get("releases", [])
    if not isinstance(releases, list):
        return []
    return releases


def _write_cache_file(releases: List[Dict[str, str]]) -> None:
    directory = os.path.dirname(RBI_CACHE_PATH)
    if directory:
        os.makedirs(directory, exist_ok=True)

    payload = {
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "source_url": RBI_PRESS_RELEASE_URL,
        "releases": releases,
    }
    with open(RBI_CACHE_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def _normalize_keywords(keywords: List[str]) -> List[str]:
    normalized = []
    seen = set()
    for keyword in keywords:
        value = " ".join(str(keyword).split()).strip()
        key = value.lower()
        if value and key not in seen:
            normalized.append(value)
            seen.add(key)
    return normalized


def _load_keyword_alerts() -> List[str]:
    if not os.path.exists(RBI_KEYWORD_ALERT_PATH):
        return []

    try:
        with open(RBI_KEYWORD_ALERT_PATH, "r", encoding="utf-8") as f:
            payload = json.load(f)
    except (OSError, json.JSONDecodeError):
        return []

    keywords = payload.get("keywords", [])
    if not isinstance(keywords, list):
        return []
    return _normalize_keywords(keywords)


def _write_keyword_alerts(keywords: List[str]) -> None:
    directory = os.path.dirname(RBI_KEYWORD_ALERT_PATH)
    if directory:
        os.makedirs(directory, exist_ok=True)

    payload = {
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "keywords": keywords,
    }
    with open(RBI_KEYWORD_ALERT_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


def _match_key(release: Dict[str, str], keyword: str, location: str) -> str:
    release_id = release.get("id") or release.get("pdf_url") or release.get("source_name", "")
    return f"{release_id}:{keyword.lower()}:{location}"


def _snippet(text: str, keyword: str, radius: int = 90) -> str:
    index = text.lower().find(keyword.lower())
    if index < 0:
        return ""

    start = max(0, index - radius)
    end = min(len(text), index + len(keyword) + radius)
    return " ".join(text[start:end].split())


def _record_keyword_match(
    release: Dict[str, str],
    keyword: str,
    location: str,
    snippet: str = "",
) -> None:
    key = _match_key(release, keyword, location)
    if key in _keyword_match_keys:
        return

    _keyword_match_keys.add(key)
    _keyword_matches.insert(0, {
        "id": release.get("id", ""),
        "title": release.get("title", ""),
        "published_date": release.get("published_date", ""),
        "published_date_iso": release.get("published_date_iso", ""),
        "pdf_url": release.get("pdf_url", ""),
        "detail_url": release.get("detail_url", ""),
        "keyword": keyword,
        "location": location,
        "snippet": snippet,
        "matched_at": datetime.now().isoformat(timespec="seconds"),
    })
    del _keyword_matches[100:]


def _extract_pdf_text(pdf_url: str) -> str:
    response = requests.get(
        pdf_url,
        timeout=RBI_PDF_SCAN_TIMEOUT_SECONDS,
        headers={
            "User-Agent": "Mozilla/5.0 RBI-RAG/1.0",
            "Accept": "application/pdf,*/*",
            "Referer": RBI_PRESS_RELEASE_URL,
        },
    )
    response.raise_for_status()

    content = response.content
    if not content.lstrip().startswith(b"%PDF"):
        content_type = response.headers.get("content-type", "unknown")
        raise ValueError(f"Expected PDF response, got {content_type}")

    reader = PdfReader(io.BytesIO(content))
    parts = []
    for page in reader.pages:
        text = page.extract_text()
        if text:
            parts.append(text)
    return "\n".join(parts)


def _scan_release_for_keywords(release: Dict[str, str], keywords: List[str]) -> None:
    global _keyword_last_error

    if not keywords:
        return

    title = release.get("title", "")
    title_lower = title.lower()
    unmatched_keywords = []

    with _cache_lock:
        for keyword in keywords:
            if keyword.lower() in title_lower:
                _record_keyword_match(release, keyword, "heading", title)
            else:
                unmatched_keywords.append(keyword)

    if not unmatched_keywords:
        return

    pdf_url = release.get("pdf_url", "")
    if not pdf_url.lower().startswith("http"):
        return

    try:
        pdf_text = _extract_pdf_text(pdf_url)
    except Exception as exc:
        with _cache_lock:
            _keyword_last_error = f"{release.get('id', '')}: {exc}"
        return

    pdf_text_lower = pdf_text.lower()
    with _cache_lock:
        for keyword in unmatched_keywords:
            if keyword.lower() in pdf_text_lower:
                _record_keyword_match(release, keyword, "pdf", _snippet(pdf_text, keyword))
        _keyword_last_error = ""


def _scan_releases_for_keywords(releases: List[Dict[str, str]], force: bool = False) -> None:
    global _keyword_scanned_release_ids

    with _cache_lock:
        keywords = list(_keyword_alerts)

    if not keywords:
        return

    for release in releases:
        release_id = release.get("id") or release.get("pdf_url") or release.get("source_name", "")
        if not release_id:
            continue

        with _cache_lock:
            if not force and release_id in _keyword_scanned_release_ids:
                continue
            _keyword_scanned_release_ids.add(release_id)

        _scan_release_for_keywords(release, keywords)


def set_press_release_alert_keywords(keywords: List[str], scan_latest: bool = True) -> Dict[str, object]:
    global _keyword_alerts, _keyword_last_error, _keyword_match_keys, _keyword_matches, _keyword_scanned_release_ids

    normalized = _normalize_keywords(keywords)
    with _cache_lock:
        _keyword_alerts = normalized
        _keyword_matches = []
        _keyword_match_keys = set()
        _keyword_scanned_release_ids = set()
        _keyword_last_error = ""

    _write_keyword_alerts(normalized)

    if scan_latest and normalized:
        releases = get_cached_press_releases()
        latest_date = releases[0].get("published_date_iso", "") if releases else ""
        latest_releases = [
            item for item in releases
            if item.get("published_date_iso") == latest_date
        ]
        _scan_releases_for_keywords(latest_releases, force=True)

    return get_press_release_alert_status()


def get_press_release_alert_status() -> Dict[str, object]:
    with _cache_lock:
        return {
            "keywords": list(_keyword_alerts),
            "matches": [item.copy() for item in _keyword_matches],
            "scanned_release_count": len(_keyword_scanned_release_ids),
            "last_error": _keyword_last_error,
        }


def refresh_press_release_cache() -> List[Dict[str, str]]:
    global _cached_at, _cached_releases, _last_error, _latest_new_ids

    releases = _scrape_press_releases()
    new_releases = []

    with _cache_lock:
        previous_ids = _release_ids(_cached_releases)
        current_ids = _release_ids(releases)
        _latest_new_ids = sorted(current_ids - previous_ids, reverse=True) if previous_ids else []
        if _latest_new_ids:
            new_id_set = set(_latest_new_ids)
            new_releases = [item for item in releases if item.get("id") in new_id_set]
        _cached_releases = releases
        _cached_at = time.time()
        _last_error = ""

    _write_cache_file(releases)
    if new_releases:
        _scan_releases_for_keywords(new_releases)
    return releases


def get_cached_press_releases(refresh: bool = False) -> List[Dict[str, str]]:
    global _cached_at, _cached_releases

    if refresh:
        return refresh_press_release_cache()

    with _cache_lock:
        if _cached_releases:
            return [item.copy() for item in _cached_releases]

    cached_file_releases = _load_cache_file()
    if cached_file_releases:
        with _cache_lock:
            _cached_releases = cached_file_releases
            _cached_at = os.path.getmtime(RBI_CACHE_PATH)
        return [item.copy() for item in cached_file_releases]

    return refresh_press_release_cache()


def _watch_press_releases(interval_seconds: int) -> None:
    while not _watcher_stop.is_set():
        try:
            refresh_press_release_cache()
        except Exception as exc:
            global _last_error
            with _cache_lock:
                _last_error = str(exc)

        _watcher_stop.wait(interval_seconds)


def start_press_release_watcher(interval_seconds: int = RBI_WATCH_INTERVAL_SECONDS) -> None:
    global _keyword_alerts, _watcher_thread

    with _cache_lock:
        if not _keyword_alerts:
            _keyword_alerts = _load_keyword_alerts()

        if _watcher_thread and _watcher_thread.is_alive():
            return

        _watcher_stop.clear()
        _watcher_thread = threading.Thread(
            target=_watch_press_releases,
            args=(interval_seconds,),
            name="rbi-press-release-watcher",
            daemon=True,
        )
        _watcher_thread.start()


def stop_press_release_watcher() -> None:
    _watcher_stop.set()
    if _watcher_thread and _watcher_thread.is_alive():
        _watcher_thread.join(timeout=2)


def get_press_release_watcher_status() -> Dict[str, object]:
    with _cache_lock:
        return {
            "watching": bool(_watcher_thread and _watcher_thread.is_alive()),
            "interval_seconds": RBI_WATCH_INTERVAL_SECONDS,
            "cached_release_count": len(_cached_releases),
            "cached_at": datetime.fromtimestamp(_cached_at).isoformat(timespec="seconds") if _cached_at else "",
            "latest_new_ids": list(_latest_new_ids),
            "release_page_hits": _release_page_hits,
            "last_error": _last_error,
            "cache_path": RBI_CACHE_PATH,
        }


def fetch_latest_press_releases(
    search: str = "",
    limit: Optional[int] = 50,
    published_date: str = "",
    refresh: bool = False,
) -> List[Dict[str, str]]:
    releases = get_cached_press_releases(refresh=refresh)

    if published_date:
        if published_date == "latest":
            selected_date = releases[0].get("published_date_iso", "") if releases else ""
        else:
            selected_date = published_date

        releases = [
            item for item in releases
            if item.get("published_date_iso") == selected_date
            or item.get("published_date", "").lower() == selected_date.lower()
        ]

    if search:
        needle = search.lower()
        releases = [
            item for item in releases
            if needle in item.get("title", "").lower()
            or needle in item.get("published_date", "").lower()
        ]

    if limit is None:
        return releases

    return releases[:limit]
