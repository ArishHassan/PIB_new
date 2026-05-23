from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class AskRequest(BaseModel):
    question: str


class IngestRequest(BaseModel):
    prids: List[str]


class ScrapeJobRequest(BaseModel):
    sourceId: str = "pib"
    url: Optional[str] = None
    prid: Optional[str] = None
    action: Optional[str] = None
    method: str = "GET"
    autoParse: bool = True
    autoIngest: bool = False
    sessionId: Optional[str] = None
    headers: Dict[str, str] = Field(default_factory=dict)
    cookies: Dict[str, str] = Field(default_factory=dict)
    params: Dict[str, Any] = Field(default_factory=dict)
