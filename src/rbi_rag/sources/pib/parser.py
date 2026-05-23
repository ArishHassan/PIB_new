from typing import Any, Dict

from rbi_rag.sources.base import BaseParser
from rbi_rag.sources.pib.metadata import get_release


class PibParser(BaseParser):
    source_id = "pib"
    parser_id = "pib-release-parser"

    def parse(self, job_data: Dict[str, Any]) -> Dict[str, Any]:
        prid = str(job_data.get("prid") or "").strip()
        if not prid:
            raise ValueError("PIB parse job requires prid")

        release = get_release(prid)
        if release is None:
            raise RuntimeError(f"PIB release {prid} has not been scraped")

        attachments = release.get("attachments") or []
        return {
            "prid": release["prid"],
            "headline": release["headline"],
            "url": release["url"],
            "body_text_length": len(release.get("body_text") or ""),
            "attachments": attachments,
            "attachment_count": len(attachments),
            "fetched_at": release.get("fetched_at"),
            "ingested_at": release.get("ingested_at"),
        }
