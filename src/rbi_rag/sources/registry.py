from rbi_rag.sources.base import (
    BaseParser,
    BaseScraper,
    NotImplementedSourceParser,
    NotImplementedSourceScraper,
)
from rbi_rag.sources.pib.parser import PibParser
from rbi_rag.sources.pib.scraper import PibScraper


def get_scraper(source_id: str) -> BaseScraper:
    normalized = str(source_id or "").strip().lower()
    if normalized == "pib":
        return PibScraper()
    if normalized == "nse":
        return NotImplementedSourceScraper("nse", "nse-scraper")
    if normalized == "rbi":
        return NotImplementedSourceScraper("rbi", "rbi-scraper")
    raise ValueError(f"Unknown scrape source: {source_id}")


def get_parser(source_id: str) -> BaseParser:
    normalized = str(source_id or "").strip().lower()
    if normalized == "pib":
        return PibParser()
    if normalized == "nse":
        return NotImplementedSourceParser("nse", "nse-parser")
    if normalized == "rbi":
        return NotImplementedSourceParser("rbi", "rbi-parser")
    raise ValueError(f"Unknown parse source: {source_id}")
