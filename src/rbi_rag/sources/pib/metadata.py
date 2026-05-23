import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from rbi_rag.config import settings


_lock = threading.RLock()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _connect() -> sqlite3.Connection:
    directory = os.path.dirname(settings.metadata_db_path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    conn = sqlite3.connect(settings.metadata_db_path)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with _lock, _connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS pib_releases (
                prid TEXT PRIMARY KEY,
                headline TEXT NOT NULL,
                body_text TEXT NOT NULL DEFAULT '',
                publisher_id TEXT,
                source_id TEXT,
                url TEXT NOT NULL,
                attachments_json TEXT NOT NULL DEFAULT '[]',
                fetched_at TEXT NOT NULL,
                ingested_at TEXT,
                raw_json TEXT NOT NULL DEFAULT '{}'
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS pib_chunks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                prid TEXT NOT NULL,
                chunk_id TEXT NOT NULL UNIQUE,
                headline TEXT NOT NULL,
                url TEXT NOT NULL,
                source_type TEXT NOT NULL,
                attachment_url TEXT,
                chunk_index INTEGER NOT NULL,
                ingested_at TEXT NOT NULL,
                FOREIGN KEY(prid) REFERENCES pib_releases(prid)
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_pib_chunks_prid ON pib_chunks(prid)")


def release_exists(prid: str) -> bool:
    init_db()
    with _lock, _connect() as conn:
        row = conn.execute("SELECT 1 FROM pib_releases WHERE prid = ?", (str(prid),)).fetchone()
        return row is not None


def existing_prids(prids: List[str]) -> set[str]:
    init_db()
    normalized = [str(prid) for prid in prids if str(prid).strip()]
    if not normalized:
        return set()
    placeholders = ",".join("?" for _ in normalized)
    with _lock, _connect() as conn:
        rows = conn.execute(
            f"SELECT prid FROM pib_releases WHERE prid IN ({placeholders})",
            normalized,
        ).fetchall()
    return {str(row["prid"]) for row in rows}


def ingested_prids(prids: List[str]) -> set[str]:
    init_db()
    normalized = [str(prid) for prid in prids if str(prid).strip()]
    if not normalized:
        return set()
    placeholders = ",".join("?" for _ in normalized)
    with _lock, _connect() as conn:
        rows = conn.execute(
            f"""
            SELECT prid
            FROM pib_releases
            WHERE ingested_at IS NOT NULL
              AND prid IN ({placeholders})
            """,
            normalized,
        ).fetchall()
    return {str(row["prid"]) for row in rows}


def reset_data() -> Dict[str, int]:
    init_db()
    with _lock, _connect() as conn:
        releases = conn.execute("SELECT COUNT(*) AS c FROM pib_releases").fetchone()["c"]
        chunks = conn.execute("SELECT COUNT(*) AS c FROM pib_chunks").fetchone()["c"]
        conn.execute("DELETE FROM pib_chunks")
        conn.execute("DELETE FROM pib_releases")
        conn.execute("DELETE FROM sqlite_sequence WHERE name = 'pib_chunks'")
    return {"releases_deleted": releases, "chunks_deleted": chunks}


def upsert_release(release: Dict[str, Any]) -> None:
    init_db()
    attachments = release.get("attachments") or []
    fetched_at = release.get("fetched_at") or utc_now()
    with _lock, _connect() as conn:
        conn.execute(
            """
            INSERT INTO pib_releases (
                prid, headline, body_text, publisher_id, source_id, url,
                attachments_json, fetched_at, ingested_at, raw_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)
            ON CONFLICT(prid) DO UPDATE SET
                headline = excluded.headline,
                body_text = excluded.body_text,
                publisher_id = excluded.publisher_id,
                source_id = excluded.source_id,
                url = excluded.url,
                attachments_json = excluded.attachments_json,
                fetched_at = excluded.fetched_at,
                raw_json = excluded.raw_json
            """,
            (
                str(release["prid"]),
                release.get("headline") or "",
                release.get("body_text") or "",
                release.get("publisher_id"),
                release.get("source_id"),
                release.get("url") or "",
                json.dumps(attachments, ensure_ascii=False),
                fetched_at,
                json.dumps(release, ensure_ascii=False),
            ),
        )


def get_release(prid: str) -> Optional[Dict[str, Any]]:
    init_db()
    with _lock, _connect() as conn:
        row = conn.execute("SELECT * FROM pib_releases WHERE prid = ?", (str(prid),)).fetchone()
    if row is None:
        return None
    data = dict(row)
    data["attachments"] = json.loads(data.pop("attachments_json") or "[]")
    try:
        data["raw"] = json.loads(data.pop("raw_json") or "{}")
    except json.JSONDecodeError:
        data["raw"] = {}
    return data


def mark_ingested(prid: str) -> str:
    ingested_at = utc_now()
    init_db()
    with _lock, _connect() as conn:
        conn.execute(
            "UPDATE pib_releases SET ingested_at = ? WHERE prid = ?",
            (ingested_at, str(prid)),
        )
    return ingested_at


def save_chunk(
    *,
    prid: str,
    chunk_id: str,
    headline: str,
    url: str,
    source_type: str,
    attachment_url: Optional[str],
    chunk_index: int,
) -> None:
    init_db()
    with _lock, _connect() as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO pib_chunks (
                prid, chunk_id, headline, url, source_type,
                attachment_url, chunk_index, ingested_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(prid),
                chunk_id,
                headline,
                url,
                source_type,
                attachment_url,
                chunk_index,
                utc_now(),
            ),
        )


def recent_sources(limit: int = 20) -> List[Dict[str, str]]:
    init_db()
    with _lock, _connect() as conn:
        rows = conn.execute(
            """
            SELECT prid, headline, url, fetched_at, ingested_at, publisher_id, source_id, attachments_json
            FROM pib_releases
            ORDER BY fetched_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    releases = []
    for row in rows:
        item = dict(row)
        try:
            attachments = json.loads(item.pop("attachments_json") or "[]")
        except json.JSONDecodeError:
            attachments = []
        item["attachment_count"] = len(attachments)
        releases.append(item)
    return releases


def counts() -> Dict[str, int]:
    init_db()
    with _lock, _connect() as conn:
        releases = conn.execute("SELECT COUNT(*) AS c FROM pib_releases").fetchone()["c"]
        chunks = conn.execute("SELECT COUNT(*) AS c FROM pib_chunks").fetchone()["c"]
        ingested = conn.execute(
            "SELECT COUNT(*) AS c FROM pib_releases WHERE ingested_at IS NOT NULL"
        ).fetchone()["c"]
    return {"releases": releases, "ingested_releases": ingested, "chunks": chunks}
