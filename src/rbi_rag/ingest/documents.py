import os
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional, Tuple

from pypdf import PdfReader

from rbi_rag.config import settings
from rbi_rag.fastmemory.client import REQUIRED_METADATA_KEYS, ingest as fastmemory_ingest

# ── Constants ──
CHUNK_SIZE = settings.chunk_size
CHUNK_OVERLAP = settings.chunk_overlap

# ── Extraction & Chunking ──

class HTMLTextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self._skip_depth = 0
        self._parts: List[str] = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() in {"script", "style", "noscript"}:
            self._skip_depth += 1

    def handle_endtag(self, tag):
        if tag.lower() in {"script", "style", "noscript"} and self._skip_depth:
            self._skip_depth -= 1

    def handle_data(self, data):
        if self._skip_depth:
            return
        text = " ".join(data.split())
        if text:
            self._parts.append(text)

    def pages(self) -> List[Dict[str, str]]:
        text = "\n".join(self._parts)
        return [{"page": 1, "text": text}] if text else []


def _extract_pdf_pages(file_obj) -> List[Dict[str, str]]:
    reader = PdfReader(file_obj)
    pages = []
    for i, page in enumerate(reader.pages):
        text = page.extract_text()
        if text:
            pages.append({
                "page": i + 1,
                "text": text
            })
    return pages


def _extract_html_pages(html: str) -> List[Dict[str, str]]:
    parser = HTMLTextExtractor()
    parser.feed(html)
    return parser.pages()


def extract_pages(source_path: str) -> List[Dict[str, str]]:
    """Extract text from a PDF/HTML file or URL."""
    if source_path.startswith("http://") or source_path.startswith("https://"):
        import requests, io
        response = requests.get(
            source_path,
            timeout=30,
            headers={"User-Agent": "Mozilla/5.0 PIB-RAG/1.0"},
        )
        response.raise_for_status()
        content_type = response.headers.get("content-type", "").lower()
        if "application/pdf" in content_type or response.content.lstrip().startswith(b"%PDF"):
            return _extract_pdf_pages(io.BytesIO(response.content))
        return _extract_html_pages(response.text)

    if source_path.lower().endswith((".html", ".htm", ".aspx")):
        with open(source_path, "r", encoding="utf-8", errors="ignore") as f:
            return _extract_html_pages(f.read())

    return _extract_pdf_pages(source_path)

def chunk_text(text: str) -> List[str]:
    """Split text into overlapping chunks of CHUNK_SIZE."""
    chunks = []
    start = 0
    while start < len(text):
        end = start + CHUNK_SIZE
        chunks.append(text[start:end])
        start += CHUNK_SIZE - CHUNK_OVERLAP
    return chunks

# ── Document Prep ──

def normalize_metadata(
    source_file: str,
    page: Optional[int] = None,
    chunk_index: Optional[int] = None,
    base_metadata: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build metadata expected by FastMemory, preserving unknown fields as None."""
    metadata = dict(base_metadata or {})
    metadata["source_file"] = metadata.get("source_file") or source_file
    metadata["source"] = metadata.get("source") or source_file

    if page is not None:
        metadata["page"] = page
    if chunk_index is not None:
        metadata["chunk_index"] = chunk_index

    for key in REQUIRED_METADATA_KEYS:
        if metadata.get(key) == "":
            metadata[key] = None
        else:
            metadata.setdefault(key, None)

    return metadata


def build_documents(
    source_path: str,
    name: str = None,
    base_metadata: Optional[Dict[str, Any]] = None,
) -> Tuple[List[str], List[Dict[str, Any]]]:
    """Build text chunks and FastMemory metadata from a PDF/HTML file or URL."""
    pages = extract_pages(source_path)
    texts = []
    metadatas = []

    source_name = name if name else os.path.basename(source_path.split("?", 1)[0])
    if not source_name:
        source_name = source_path
    
    doc_header = ""
    if pages and len(pages) > 0:
        doc_header = pages[0]["text"][:1000] # First 1000 characters as global context
        
    for p in pages:
        page_chunks = chunk_text(p["text"])
        for i, chunk in enumerate(page_chunks):
            enriched_chunk = f"[GLOBAL DOCUMENT CONTEXT (from page 1)]\n{doc_header}\n[END GLOBAL CONTEXT]\n\n[CHUNK CONTENT]\n{chunk}"
            texts.append(enriched_chunk)
            metadatas.append(
                normalize_metadata(
                    source_name,
                    page=p["page"],
                    chunk_index=i,
                    base_metadata=base_metadata,
                )
            )

    return texts, metadatas


def ingest_documents(source_path: str, name: str = None, base_metadata: Optional[Dict[str, Any]] = None) -> int:
    """Ingest a PDF/HTML file or URL into FastMemory and return the chunk count."""
    texts, metadatas = build_documents(source_path, name=name, base_metadata=base_metadata)
    for text, metadata in zip(texts, metadatas):
        fastmemory_ingest(text, metadata)
    return len(texts)
