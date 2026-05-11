# RBI RAG Project Working Guide

This file explains the current working of the `rbi_rag` project after the FastMemory migration, the local FastMemory server patch, and the latest RBI press-release watcher/alert updates.

## Big Picture

This project is a local Retrieval-Augmented Generation pipeline for RBI documents.

It now uses:

- **FastMemory** as the local memory/retrieval server.
- **Groq `llama-3.1-8b-instant`** for final answer generation.
- **`pypdf`** for PDF text extraction.
- **FastAPI** for the browser backend.
- **HTML/CSS/JavaScript** for the frontend.
- **`pdfs/pending` and `pdfs/done`** as a simple ingestion queue.
- **RBI press-release scraping and caching** for latest release discovery.
- **Background release watching and keyword alerts** for new RBI releases.

Gemini embeddings and ChromaDB are no longer used in the active pipeline.

## Recent Changes Snapshot

The most recent project updates added:

- A right-side **RBI Releases By Date** panel that loads all releases from one RBI publication date.
- A background press-release watcher that starts with FastAPI and refreshes RBI release data automatically.
- New-release alert polling with an in-browser beep when unseen release IDs appear.
- Keyword alerts that can match against release headings and, when needed, downloaded PDF text.
- Persistent local cache files for RBI release data and saved keyword alert terms.
- API routes for watcher status and keyword alert management.
- Better metadata propagation from queued RBI release jobs into FastMemory ingestion.
- A clearer chat scope UI for selected RBI releases, while server-side source filtering is still pending.

## Important FastMemory Note

The FastMemory repo is cloned and built separately at:

```text
/Users/aarish/memory
```

The binary used by this project is:

```text
/Users/aarish/memory/target/release/fastmemory
```

The upstream FastMemory server originally expected a static markdown data file and exposed `GET /query?q=...`. For this RBI RAG app, the local FastMemory clone was patched in:

```text
/Users/aarish/memory/src/server.rs
```

The patch adds:

- `POST /ingest`
- `POST /query`
- in-memory storage of ingested chunks
- graph rebuild after each ingest

So the Python project talks to FastMemory through the patched local server, not the unmodified upstream API.

## System Visualization

```mermaid
flowchart TD
    User[User Browser] --> UI[static/index.html + static/app.js]
    UI --> API[app.py FastAPI]

    API --> ChatRoute[/api/chat]
    API --> UploadRoute[/api/upload + /api/upload-url]
    API --> RBIRoutes[/api/rbi-press-releases]
    API --> AlertRoutes[/status + keyword alert routes]

    UploadRoute --> Pending[pdfs/pending]
    RBIRoutes --> Pending
    RBIRoutes --> Cache[pdfs/rbi_release_cache.json]
    AlertRoutes --> KeywordCache[pdfs/rbi_keyword_alerts.json]
    AlertRoutes --> Watcher[background RBI watcher]
    Watcher --> Cache

    Pending --> Worker[ingest_worker.py]
    Worker --> Ingest[ingest.py]
    Ingest --> PDF[pypdf extracts PDF pages]
    PDF --> Chunks[800-char overlapping chunks]
    Chunks --> FMClient[fastmemory_client.py]
    FMClient --> FMServer[FastMemory server on :8765]

    ChatRoute --> QueryEngine[query.py]
    QueryEngine --> FMClient
    FMServer --> Retrieved[Retrieved text chunks]
    Retrieved --> Groq[Groq LLM]
    Groq --> API
    API --> UI
```

## Normal Runtime

Start everything with:

```bash
./run.sh
```

Then open:

```text
http://localhost:8000
```

`run.sh` now starts the website stack, not the terminal chat.

```mermaid
sequenceDiagram
    participant Shell
    participant FM as FastMemory :8765
    participant Worker as ingest_worker.py
    participant API as FastAPI :8000

    Shell->>Shell: mkdir -p pdfs/pending pdfs/done
    Shell->>Shell: Ensure .fastmemory_seed.md exists
    Shell->>FM: ~/memory/target/release/fastmemory serve --port 8765 .fastmemory_seed.md
    Shell->>Shell: Wait 2 seconds
    Shell->>Worker: Start background ingest worker
    Shell->>API: Start uvicorn app:app on port 8000
    API-->>Shell: Runs in foreground
    Shell->>Worker: Stop worker on exit
    Shell->>FM: Stop FastMemory on exit
```

## Runtime Files

### `.fastmemory_seed.md`

Created automatically by `run.sh` if missing.

FastMemory requires a file when starting `serve`, so this small seed file lets the server boot before real PDFs are ingested.

It is local runtime state and is ignored by git.

### `pdfs/pending/`

Queue folder for files waiting to be ingested.

The app writes uploaded PDFs, uploaded JSON files, direct URL jobs, and selected RBI release jobs here.

### `pdfs/done/`

Archive folder for successfully processed pending files.

### `pdfs/rbi_release_cache.json`

Local cache of scraped RBI press releases.

It stores:

- `checked_at`
- `source_url`
- `releases`

The cache lets the app show releases without scraping RBI on every UI refresh.

### `pdfs/rbi_keyword_alerts.json`

Local store for keyword alert terms entered in the UI.

It stores:

- `updated_at`
- `keywords`

The FastAPI startup watcher loads these terms automatically.

## File-by-File Working

### `run.sh`

Main app runner.

It:

1. Creates queue folders.
2. Checks that `~/memory/target/release/fastmemory` exists.
3. Creates `.fastmemory_seed.md` if needed.
4. Starts FastMemory on port `8765`.
5. Starts `ingest_worker.py` in the background.
6. Starts FastAPI on port `8000`.
7. Kills the worker and FastMemory server when FastAPI exits.

If FastMemory is not built, it prints:

```text
Build it with: git clone https://github.com/FastBuilderAI/memory ~/memory && cd ~/memory && cargo build --release
```

### `fastmemory_client.py`

Thin Python HTTP wrapper around the FastMemory server.

Functions:

```python
ingest(text: str, metadata: dict) -> dict
query(question: str, top_k: int = 5) -> list[str]
```

It reads the server URL from:

```env
FASTMEMORY_HOST=http://localhost:8765
```

Default fallback is also `http://localhost:8765`.

`ingest()` sends:

```json
{
  "text": "...",
  "metadata": {
    "source_file": "...",
    "operation_date": null,
    "circular_date": null,
    "publication_date": null,
    "operation_type": null,
    "direction": null,
    "amount_crore": null
  }
}
```

Required metadata keys are always present:

- `source_file`
- `operation_date`
- `circular_date`
- `publication_date`
- `operation_type`
- `direction`
- `amount_crore`

If FastMemory is unreachable, it raises:

```text
FastMemory server is not running. Start it with: ./memory/target/release/fastmemory serve
```

### Patched `/Users/aarish/memory/src/server.rs`

This is outside the RBI repo but is critical to the current working setup.

The local patch adds a dynamic REST API:

| Route | Method | Purpose |
|---|---|---|
| `/ingest` | `POST` | Accept one text chunk + metadata |
| `/query` | `POST` | Return matching text chunks |
| `/query?q=...` | `GET` | Keep upstream query compatibility |
| `/components` | `GET` | Return graph JSON |

On ingest:

1. Server receives text and metadata.
2. It creates an ATF-like record.
3. Metadata fields become data connections.
4. It rebuilds the topology graph.
5. It stores the original chunk text in memory.
6. It returns `{ "status": "ok", "count": ... }`.

On query:

1. Server tokenizes the question.
2. It scores ingested chunks by term overlap.
3. It returns up to `top_k` original text chunks.
4. If nothing matches, it returns the most recent chunks as fallback.

Important limitation: this dynamic memory is currently in-memory. Restarting FastMemory loses chunks ingested after startup unless they are reprocessed from `pdfs/pending` or otherwise persisted later.

### `ingest.py`

Core PDF extraction and chunk preparation.

Important constants:

```python
CHUNK_SIZE = 800
CHUNK_OVERLAP = 150
```

Important functions:

- `extract_pages(pdf_path)`
- `chunk_text(text)`
- `normalize_metadata(...)`
- `build_documents(pdf_path, name=None, base_metadata=None)`
- `ingest_documents(pdf_path, name=None, base_metadata=None)`

Flow:

1. Accept local PDF path or remote PDF URL.
2. Use `pypdf.PdfReader` to extract text page by page.
3. Split each page into overlapping chunks.
4. Add global document context from the first 1000 characters of page 1.
5. Attach page, chunk, source, and RBI metadata.
6. Send chunks to FastMemory through `fastmemory_client.ingest`.

### `ingest_worker.py`

Background queue processor.

It watches:

```text
pdfs/pending/
```

It processes:

- `.pdf` files
- `.json` files containing URLs or RBI release jobs

For each PDF or URL:

1. Calls `build_documents(...)`.
2. Sends each chunk to FastMemory.
3. Moves the original pending file to `pdfs/done`.

It retries when FastMemory is unreachable. Non-connection errors are logged and the file is left in `pending` for inspection.

```mermaid
flowchart TD
    Scan[Scan pdfs/pending] --> Kind{PDF or JSON}
    Kind -->|PDF| Build[build_documents local file]
    Kind -->|JSON| Read[Read URL entries]
    Read --> BuildURL[build_documents remote URL]
    Build --> IngestFM[POST /ingest per chunk]
    BuildURL --> IngestFM
    IngestFM --> Done[Move job to pdfs/done]
```

### `query.py`

Retrieval and LLM answering.

Retrieval:

```python
chunks = retrieve(question, top_k=TOP_K)
context = build_context(chunks)
```

Context format:

```python
"\n\n".join(retrieved_chunks)
```

Groq call:

- model stays `llama-3.1-8b-instant`
- temperature stays `0.0`
- RBI-specific system prompt stays in `query.py`

`query.py --interactive` still works for terminal chat, but `run.sh` now starts the web app instead.

### `app.py`

FastAPI backend for the browser website.

Important routes:

| Route | Purpose |
|---|---|
| `/` | Serve `static/index.html` |
| `/api/chat` | Query FastMemory and ask Groq |
| `/api/upload` | Queue uploaded PDF/JSON |
| `/api/upload-url` | Queue a direct URL |
| `/api/rbi-press-releases` | Scrape latest RBI releases |
| `/api/rbi-press-releases/status` | Return watcher/cache status and latest new release IDs |
| `/api/rbi-press-releases/alerts` | Get or update keyword alert terms and matches |
| `/api/rbi-press-releases/queue` | Queue selected RBI release PDFs |

Chat route:

```python
chunks = retrieve(query, sources=sources)
context = build_context(chunks)
answer = ask_groq(query, context, history=history)
```

`sources` remains for frontend compatibility, but current FastMemory querying does not filter by source yet.

Startup and shutdown:

- `startup_event()` starts the RBI press-release watcher.
- `shutdown_event()` stops the watcher thread.

### `rbi_press.py`

Scrapes the RBI press-release page:

```text
https://rbi.org.in/Scripts/BS_PressReleaseDisplay.aspx
```

It extracts:

- title
- RBI press-release ID
- detail URL
- PDF URL
- published date
- PDF size
- source name

Selected releases are written as JSON jobs into `pdfs/pending`.

It now also owns the RBI release cache, background watcher, and keyword alert logic.

Important config values:

```python
RBI_CACHE_PATH = "pdfs/rbi_release_cache.json"
RBI_KEYWORD_ALERT_PATH = "pdfs/rbi_keyword_alerts.json"
RBI_WATCH_INTERVAL_SECONDS = 5
RBI_PDF_SCAN_TIMEOUT_SECONDS = 30
```

Each value can be overridden through environment variables with the same names.

Important functions:

- `fetch_latest_press_releases(...)`
- `refresh_press_release_cache()`
- `get_cached_press_releases(...)`
- `start_press_release_watcher(...)`
- `stop_press_release_watcher()`
- `get_press_release_watcher_status()`
- `set_press_release_alert_keywords(...)`
- `get_press_release_alert_status()`

Release fetching behavior:

1. Scrape the RBI press-release listing page.
2. Parse release rows, dates, detail links, PDF links, IDs, and sizes.
3. Normalize RBI dates into `published_date_iso`.
4. Write the release list into `pdfs/rbi_release_cache.json`.
5. Serve cached data for normal UI refreshes.
6. Refresh from RBI when the UI requests `refresh=true` or when the watcher polls.

Keyword alert behavior:

1. User saves comma/newline-separated keywords from the UI.
2. Keywords are normalized and written to `pdfs/rbi_keyword_alerts.json`.
3. The latest date's releases are scanned immediately.
4. Heading text is checked first.
5. If a keyword is not found in the heading, the PDF is downloaded and scanned with `pypdf`.
6. Matches are stored in memory with keyword, location, snippet, release metadata, and match time.
7. The browser polls `/api/rbi-press-releases/alerts` and plays a beep for new matches.

Watcher behavior:

1. FastAPI starts a daemon thread on app startup.
2. The watcher refreshes RBI releases every `RBI_WATCH_INTERVAL_SECONDS`.
3. It compares current release IDs with the previous cached release IDs.
4. New IDs are exposed through `/api/rbi-press-releases/status`.
5. If keyword alerts exist, newly discovered releases are scanned for matching terms.

### `rag.py`

Terminal CLI.

Commands:

```bash
python3 rag.py ingest path/to/file.pdf
python3 rag.py ingest path/to/list.json
python3 rag.py query "What are the new rules for UCBs?"
python3 rag.py query --interactive
python3 rag.py status
```

`rag.py ingest` sends chunks to FastMemory.

`rag.py query` retrieves chunks from FastMemory, then asks Groq.

`rag.py status` only prints that FastMemory owns the memory state; it no longer counts Chroma chunks.

### `static/index.html`

Browser UI structure.

It has:

- left source tools panel
- center chat panel
- right latest RBI releases panel
- daily release date picker
- keyword alert input
- active query scope panel

### `static/app.js`

Frontend behavior.

It:

- uploads files
- queues direct URLs
- loads RBI releases
- loads all releases for a selected RBI date
- refreshes the daily release panel
- queues selected RBI releases
- saves keyword alert terms
- polls release watcher status
- polls keyword alert matches
- plays an alert beep for new releases or keyword matches after browser audio is unlocked
- sends chat questions to `/api/chat`
- displays active source labels
- clears the current chat scope
- maintains chat history

Polling intervals:

```javascript
loadDailyReleases(...): every 5000 ms
checkReleaseWatcherAlerts: every 2000 ms
loadKeywordAlertStatus: every 2000 ms
```

### `static/style.css`

Styles the frontend layout, panels, chat bubbles, release lists, status lines, and responsive behavior.

### `requirements.txt`

Active Python dependencies:

- `groq`
- `pypdf`
- `tqdm`
- `requests`
- `python-dotenv`
- `fastapi`
- `uvicorn`
- `python-multipart`

Removed dependencies are commented:

```text
# removed - replaced by FastMemory topology server
# google-genai
# chromadb
```

### `.env`

Expected values:

```env
GROQ_API_KEY="your-groq-key-here"
FASTMEMORY_HOST=http://localhost:8765
```

`GEMINI_API_KEY` is no longer needed.

Optional values:

```env
RBI_RELEASE_CACHE_PATH=pdfs/rbi_release_cache.json
RBI_KEYWORD_ALERT_PATH=pdfs/rbi_keyword_alerts.json
RBI_WATCH_INTERVAL_SECONDS=5
RBI_PDF_SCAN_TIMEOUT_SECONDS=30
```

### `.gitignore`

Ignores local/generated state such as:

- `.env`
- `.venv`
- `chroma_db/`
- `.fastmemory_seed.md`
- Python cache files
- `.DS_Store`

### `README.md`

Main setup guide. It includes FastMemory build instructions and the updated FastMemory architecture description.

### `test_gemini.py`

Now only imports the FastMemory client and prints a compatibility message.

The filename is old, but the Gemini code inside it was removed.

## Ingestion Lifecycle

```mermaid
sequenceDiagram
    participant User
    participant UI
    participant API as app.py
    participant Queue as pdfs/pending
    participant Worker as ingest_worker.py
    participant Ingest as ingest.py
    participant FM as FastMemory :8765

    User->>UI: Upload PDF / queue URL / select RBI release
    UI->>API: Upload or queue request
    API->>Queue: Save PDF or JSON job
    Worker->>Queue: Poll pending folder
    Worker->>Ingest: Extract and chunk PDF
    Ingest-->>Worker: Chunks + metadata
    Worker->>FM: POST /ingest per chunk
    FM-->>Worker: {status: ok, count: n}
    Worker->>Queue: Move processed file to pdfs/done
```

## RBI Release Watcher Lifecycle

```mermaid
sequenceDiagram
    participant API as FastAPI startup
    participant Watcher as rbi_press watcher
    participant RBI as RBI website
    participant Cache as release cache JSON
    participant UI as Browser UI

    API->>Watcher: start_press_release_watcher()
    Watcher->>RBI: Scrape press-release listing
    RBI-->>Watcher: HTML listing
    Watcher->>Cache: Write latest release list
    Watcher->>Watcher: Compare release IDs
    UI->>API: GET /api/rbi-press-releases/status
    API-->>UI: latest_new_ids + cache status
    UI->>UI: Beep when unseen IDs appear
```

## Keyword Alert Lifecycle

```mermaid
sequenceDiagram
    participant User
    participant UI
    participant API as app.py
    participant Press as rbi_press.py
    participant PDF as RBI PDF

    User->>UI: Enter alert keywords
    UI->>API: POST /api/rbi-press-releases/alerts
    API->>Press: set_press_release_alert_keywords()
    Press->>Press: Scan release headings
    Press->>PDF: Download PDF only for unmatched keywords
    PDF-->>Press: PDF bytes
    Press->>Press: Extract text with pypdf and record matches
    UI->>API: Poll GET /api/rbi-press-releases/alerts
    API-->>UI: keywords + matches
    UI->>UI: Render matches and beep for new ones
```

## Query Lifecycle

```mermaid
sequenceDiagram
    participant User
    participant UI
    participant API as app.py
    participant Query as query.py
    participant FM as FastMemory :8765
    participant Groq

    User->>UI: Ask question
    UI->>API: POST /api/chat
    API->>Query: retrieve(question)
    Query->>FM: POST /query
    FM-->>Query: List of text chunks
    Query-->>API: Context string
    API->>Groq: System prompt + context + question
    Groq-->>API: Final answer
    API-->>UI: Answer JSON
    UI-->>User: Display answer
```

## Current Limits

FastMemory does not have a Gemini-style external quota, but the current local setup has practical limits:

- Memory is in-process and currently not persisted after server restart.
- Every ingest rebuilds the topology graph, so very large ingestions may slow down.
- Search is currently term-overlap based in the local patch.
- `sources` from the frontend are not yet applied as FastMemory metadata filters.
- Groq still has context/token limits after retrieval.
- Updating or recloning `/Users/aarish/memory` can overwrite the local `/ingest` and `/query` server patch.
- RBI release and keyword alert caches are local JSON files under `pdfs/`.
- Keyword PDF scanning downloads PDFs on demand and can be slowed or blocked by network/RBI response issues.
- Browser audio alerts require a user interaction first because browsers block autoplay audio.

## One-Line Mental Model

The website watches RBI releases, queues selected PDFs, the worker extracts and chunks them, FastMemory stores those chunks locally, questions retrieve matching chunks from FastMemory, and Groq writes the final RBI-grounded answer.
