import io
import logging
import re
from typing import Any, Dict, List, Optional

import requests
from pypdf import PdfReader

from rbi_rag.config import settings
from rbi_rag.fastmemory.client import ingest as fastmemory_ingest
from rbi_rag.ingest.documents import chunk_text
from rbi_rag.sources.pib.metadata import get_release, mark_ingested, save_chunk, upsert_release


logger = logging.getLogger("pib.ingestion")


def _metadata_header(
    *,
    prid: str,
    headline: str,
    url: str,
    source_type: str,
    attachment_url: Optional[str] = None,
) -> str:
    lines = [
        "[PIB SOURCE]",
        f"PRID: {prid}",
        f"Headline: {headline}",
        f"URL: {url}",
        f"Source Type: {source_type}",
    ]
    if attachment_url:
        lines.append(f"Attachment URL: {attachment_url}")
    lines.append("[/PIB SOURCE]")
    return "\n".join(lines)


def _fastmemory_metadata(
    *,
    release: Dict[str, Any],
    source_type: str,
    chunk_index: int,
    attachment_url: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        "source_file": release["headline"],
        "source": release["url"],
        "publication_date": release.get("fetched_at"),
        "title": release["headline"],
        "detail_url": release["url"],
        "article_url": release["url"],
        "prid": release["prid"],
        "publisher_id": release.get("publisher_id"),
        "source_id": release.get("source_id"),
        "source_type": source_type,
        "attachment_url": attachment_url,
        "chunk_index": chunk_index,
    }


def ingest_text(
    *,
    release: Dict[str, Any],
    text: str,
    source_type: str,
    attachment_url: Optional[str] = None,
) -> int:
    clean_text = " ".join((text or "").split())
    if not clean_text:
        return 0

    header = _metadata_header(
        prid=release["prid"],
        headline=release["headline"],
        url=release["url"],
        source_type=source_type,
        attachment_url=attachment_url,
    )
    chunks = chunk_text(clean_text)
    for index, chunk in enumerate(chunks):
        chunk_id = f"{release['prid']}:{source_type}:{index}"
        if attachment_url:
            slug = re.sub(r"[^a-zA-Z0-9]+", "-", attachment_url)[-80:]
            chunk_id = f"{release['prid']}:{source_type}:{slug}:{index}"

        enriched = f"{header}\n\n[CHUNK CONTENT]\n{chunk}"
        fastmemory_ingest(
            enriched,
            _fastmemory_metadata(
                release=release,
                source_type=source_type,
                chunk_index=index,
                attachment_url=attachment_url,
            ),
        )
        save_chunk(
            prid=release["prid"],
            chunk_id=chunk_id,
            headline=release["headline"],
            url=release["url"],
            source_type=source_type,
            attachment_url=attachment_url,
            chunk_index=index,
        )
    return len(chunks)


def ingest_release(release: Dict[str, Any]) -> Dict[str, Any]:
    upsert_release(release)
    chunk_count = ingest_text(
        release=release,
        text=release.get("body_text", ""),
        source_type="release",
    )
    ingested_at = mark_ingested(release["prid"])
    return {
        "prid": release["prid"],
        "chunks": chunk_count,
        "ingested_at": ingested_at,
    }


def ingest_stored_release(prid: str) -> Dict[str, Any]:
    release = get_release(prid)
    if release is None:
        raise RuntimeError(f"PIB release {prid} has not been fetched")

    normalized = {
        "prid": release["prid"],
        "headline": release["headline"],
        "body_text": release["body_text"],
        "publisher_id": release.get("publisher_id"),
        "source_id": release.get("source_id"),
        "url": release["url"],
        "attachments": release["attachments"],
        "fetched_at": release["fetched_at"],
    }
    return ingest_release(normalized)


def _pdf_text_from_url(url: str) -> str:
    response = requests.get(
        url,
        timeout=settings.request_timeout_seconds,
        headers={"User-Agent": settings.user_agent, "Accept": "application/pdf,*/*"},
    )
    response.raise_for_status()
    content = response.content
    if not content.lstrip().startswith(b"%PDF"):
        raise RuntimeError(f"Attachment is not a PDF: {url}")

    reader = PdfReader(io.BytesIO(content))
    parts: List[str] = []
    for page in reader.pages:
        text = page.extract_text()
        if text:
            parts.append(text)
    return "\n".join(parts)


def ingest_attachment(prid: str, index: int) -> Dict[str, Any]:
    release = get_release(prid)
    if release is None:
        raise RuntimeError(f"PIB release {prid} has not been fetched")

    attachments = release["attachments"]
    if index < 0 or index >= len(attachments):
        raise IndexError(f"Attachment index {index} does not exist for PRID {prid}")

    release_payload = {
        "prid": release["prid"],
        "headline": release["headline"],
        "publisher_id": release.get("publisher_id"),
        "source_id": release.get("source_id"),
        "url": release["url"],
        "attachments": attachments,
        "fetched_at": release["fetched_at"],
    }
    attachment_url = attachments[index]
    text = _pdf_text_from_url(attachment_url)
    chunk_count = ingest_text(
        release=release_payload,
        text=text,
        source_type=f"attachment-{index}",
        attachment_url=attachment_url,
    )
    return {
        "prid": prid,
        "attachment_index": index,
        "attachment_url": attachment_url,
        "chunks": chunk_count,
    }
