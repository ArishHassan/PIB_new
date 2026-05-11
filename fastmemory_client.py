import os
from typing import Any, Dict, List

import requests
from dotenv import load_dotenv

load_dotenv()

DEFAULT_FASTMEMORY_HOST = "http://localhost:8765"
FASTMEMORY_DOWN_MESSAGE = (
    "FastMemory server is not running. Start it with: "
    "./memory/target/release/fastmemory serve"
)
REQUIRED_METADATA_KEYS = (
    "source_file",
    "operation_date",
    "circular_date",
    "publication_date",
    "operation_type",
    "direction",
    "amount_crore",
)


def _host() -> str:
    return os.environ.get("FASTMEMORY_HOST", DEFAULT_FASTMEMORY_HOST).rstrip("/")


def _normalize_metadata(metadata: Dict[str, Any]) -> Dict[str, Any]:
    normalized = dict(metadata or {})
    for key in REQUIRED_METADATA_KEYS:
        if normalized.get(key) == "":
            normalized[key] = None
        else:
            normalized.setdefault(key, None)
    return normalized


def _post(path: str, payload: Dict[str, Any]) -> Any:
    try:
        response = requests.post(f"{_host()}{path}", json=payload, timeout=30)
        response.raise_for_status()
    except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as exc:
        raise RuntimeError(FASTMEMORY_DOWN_MESSAGE) from exc
    except requests.exceptions.RequestException as exc:
        raise RuntimeError(f"FastMemory request failed: {exc}") from exc

    try:
        return response.json()
    except ValueError:
        return response.text


def ingest(text: str, metadata: dict) -> dict:
    payload = {
        "text": text,
        "metadata": _normalize_metadata(metadata),
    }
    result = _post("/ingest", payload)
    return result if isinstance(result, dict) else {"result": result}


def _flatten_texts(value: Any) -> List[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        texts: List[str] = []
        for item in value:
            texts.extend(_flatten_texts(item))
        return texts
    if isinstance(value, dict):
        for key in ("text", "content"):
            if isinstance(value.get(key), str):
                return [value[key]]
        for key in ("results", "texts", "chunks", "memories", "data"):
            if key in value:
                return _flatten_texts(value[key])
    return []


def query(question: str, top_k: int = 5) -> list[str]:
    payload = {
        "query": question,
        "top_k": top_k,
    }
    return _flatten_texts(_post("/query", payload))
