import os
from dotenv import load_dotenv
load_dotenv()
from typing import Any, Dict, List, Optional, Tuple
from pypdf import PdfReader
from fastmemory_client import REQUIRED_METADATA_KEYS, ingest as fastmemory_ingest

# ── Constants ──
CHUNK_SIZE = 800
CHUNK_OVERLAP = 150

# ── Extraction & Chunking ──

def extract_pages(pdf_path: str) -> List[Dict[str, str]]:
    """Extract text page by page from a PDF file or URL."""
    if pdf_path.startswith("http://") or pdf_path.startswith("https://"):
        import requests, io
        response = requests.get(pdf_path)
        response.raise_for_status()
        file_obj = io.BytesIO(response.content)
    else:
        file_obj = pdf_path
        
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
    pdf_path: str,
    name: str = None,
    base_metadata: Optional[Dict[str, Any]] = None,
) -> Tuple[List[str], List[Dict[str, Any]]]:
    """Build text chunks and FastMemory metadata from a PDF file or URL."""
    pages = extract_pages(pdf_path)
    texts = []
    metadatas = []

    source_name = name if name else os.path.basename(pdf_path.split("?", 1)[0])
    if not source_name:
        source_name = pdf_path
    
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


def ingest_documents(pdf_path: str, name: str = None, base_metadata: Optional[Dict[str, Any]] = None) -> int:
    """Ingest a PDF file or URL into FastMemory and return the chunk count."""
    texts, metadatas = build_documents(pdf_path, name=name, base_metadata=base_metadata)
    for text, metadata in zip(texts, metadatas):
        fastmemory_ingest(text, metadata)
    return len(texts)

if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print("Usage: python ingest.py <path_to_pdf>")
        sys.exit(1)
        
    pdf_path = sys.argv[1]
    chunk_count = ingest_documents(pdf_path)
    if chunk_count:
        print(f"Ingested {chunk_count} chunks from {pdf_path} into FastMemory.")
    else:
        print("No text found to ingest.")
