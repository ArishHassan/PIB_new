from abc import ABC, abstractmethod
from typing import Any, Dict, List


class BaseScraper(ABC):
    source_id: str
    scraper_id: str

    @abstractmethod
    def discover(self) -> List[Dict[str, Any]]:
        """Return source items that can be converted into scrape jobs."""

    @abstractmethod
    def scrape(self, job_data: Dict[str, Any]) -> Dict[str, Any]:
        """Scrape one source item and return structured raw/metadata output."""


class NotImplementedSourceScraper(BaseScraper):
    def __init__(self, source_id: str, scraper_id: str):
        self.source_id = source_id
        self.scraper_id = scraper_id

    def discover(self) -> List[Dict[str, Any]]:
        raise NotImplementedError(f"{self.source_id} discovery is not implemented yet")

    def scrape(self, job_data: Dict[str, Any]) -> Dict[str, Any]:
        raise NotImplementedError(f"{self.source_id} scraping is not implemented yet")


class BaseParser(ABC):
    source_id: str
    parser_id: str

    @abstractmethod
    def parse(self, job_data: Dict[str, Any]) -> Dict[str, Any]:
        """Parse a scraped source item into structured document metadata."""


class NotImplementedSourceParser(BaseParser):
    def __init__(self, source_id: str, parser_id: str):
        self.source_id = source_id
        self.parser_id = parser_id

    def parse(self, job_data: Dict[str, Any]) -> Dict[str, Any]:
        raise NotImplementedError(f"{self.source_id} parsing is not implemented yet")
