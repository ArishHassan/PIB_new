# PIB RAG

Press Information Bureau ingestion and QA system. The RAG path uses the existing FastMemory retrieval server and Groq chat model (`llama-3.1-8b-instant`) already configured for this codebase.

## Architecture

- API: FastAPI
- Queue: BullMQ with Redis
- Scraping: Python `requests` + BeautifulSoup/lxml
- RSS parsing: `feedparser`
- Chunking: fixed-size splitter used by this codebase (`CHUNK_SIZE=800`, `CHUNK_OVERLAP=150`)
- Memory/retrieval: FastMemory at `FASTMEMORY_HOST`
- LLM: Groq, model `llama-3.1-8b-instant`
- Metadata DB: SQLite at `data/pib_metadata.sqlite3`

## Project Layout

```text
src/rbi_rag/          Python API, scraper, parser, ingestion, and query code
queue/                BullMQ contract, worker, and enqueue scripts
static/               Browser UI
data/                 Runtime SQLite metadata, ignored by git
pdfs/                 Runtime/download scratch space, ignored by git
```

## PIB Sources

- Primary English discovery: `https://www.pib.gov.in/allRel.aspx?reg=3&lang=1`
- RSS fallback: `https://pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=3`
- Release page: `https://pib.gov.in/PressReleasePage.aspx?PRID={prid}`

## Setup

```bash
pip3 install -r requirements.txt
npm install
docker compose up -d redis
```

Create `.env`:

```env
GROQ_API_KEY=your-groq-key
FASTMEMORY_HOST=http://localhost:8765
REDIS_URL=redis://localhost:6379
```

Build and start FastMemory:

```bash
git clone https://github.com/FastBuilderAI/memory ~/memory
cd ~/memory
cargo build --release
```

## Run

Start everything except Redis:

```bash
./run.sh
```

Or run services manually:

```bash
~/memory/target/release/fastmemory serve --port 8765 .fastmemory_seed.md
npm run worker
PYTHONPATH=src python3 -m uvicorn rbi_rag.api.app:app --host 0.0.0.0 --port 8000
```

## Scheduler

The PIB scraper schedule is controlled by `scheduler.config.json`:

```json
{
  "enabled": true,
  "pollIntervalSeconds": 300,
  "runImmediatelyOnStart": true
}
```

Change `pollIntervalSeconds` to adjust how often the worker checks PIB. Set `enabled` to `false` to stop registering the repeating scraper job.

## Queue Flow

BullMQ now uses a source-agnostic job envelope from `queue/job_contract.js`.
Logical queues use `jobType:sourceId` names such as `scrape:pib`, `parse:pib`, and `ingest:pib`; BullMQ stores them as `scrape-pib`, `parse-pib`, and `ingest-pib` because BullMQ queue names cannot contain `:`.

PIB flow:

- `scrape:pib`: discovers English PIB releases and scrapes individual `PressReleasePage.aspx?PRID={prid}` pages.
- `parse:pib`: validates parsed PIB release metadata and attachment information.
- `ingest:pib`: chunks and ingests PIB body text or PDF attachments into FastMemory.

Stable logical job IDs look like `scrape:pib:2259945`, `parse:pib:2259945`, and `ingest:pib:2259945`. BullMQ-safe IDs replace `:` with `-` internally.

NSE and RBI are registered sources, but their scraper/parser implementations are placeholders until source-specific extraction rules are added.

Ingestion is still manual by default. Start the worker to discover, scrape, and parse releases, then select one or more releases in the Latest Releases panel and click **Ingest**. To run the full scrape-to-ingest pipeline, enqueue a scrape job with `autoIngest: true`.

## API

Ask:

```bash
curl -X POST http://localhost:8000/ask \
  -H "Content-Type: application/json" \
  -d '{"question":"What did PIB say about fertilizer stocks?"}'
```

Response:

```json
{
  "answer": "...",
  "sources": [
    {
      "prid": "2259945",
      "headline": "India Bolsters Fertilizer Stocks...",
      "url": "https://pib.gov.in/PressReleasePage.aspx?PRID=2259945"
    }
  ],
  "latencyMs": 1234
}
```

Health:

```bash
curl http://localhost:8000/health
```

Queue selected releases for ingestion:

```bash
curl -X POST http://localhost:8000/releases/ingest \
  -H "Content-Type: application/json" \
  -d '{"prids":["2260178"]}'
```

Queue a generic scrape job:

```bash
curl -X POST http://localhost:8000/jobs/scrape \
  -H "Content-Type: application/json" \
  -d '{"sourceId":"pib","prid":"2260178","url":"https://pib.gov.in/PressReleasePage.aspx?PRID=2260178","autoParse":true,"autoIngest":false}'
```

Stream job events with Server-Sent Events:

```bash
curl -N http://localhost:8000/events/jobs
```

## Worker CLI

These commands are used by BullMQ and can also be run manually:

```bash
PYTHONPATH=src python3 -m rbi_rag.workers.scraper_cli init-db
PYTHONPATH=src python3 -m rbi_rag.workers.scraper_cli discover --source-id pib
PYTHONPATH=src python3 -m rbi_rag.workers.scraper_cli scrape --source-id pib --prid 2259945
PYTHONPATH=src python3 -m rbi_rag.workers.scraper_cli parse --source-id pib --prid 2259945
PYTHONPATH=src python3 -m rbi_rag.workers.scraper_cli ingest --source-id pib --prid 2259945
PYTHONPATH=src python3 -m rbi_rag.workers.scraper_cli ingest --source-id pib --prid 2259945 --attachment-index 0
PYTHONPATH=src python3 -m rbi_rag.workers.scraper_cli reset-data
```

To clear stale local metadata before a fresh English-only ingest, stop the worker, then run:

```bash
PYTHONPATH=src python3 -m rbi_rag.workers.scraper_cli reset-data
redis-cli FLUSHDB
npm run worker
```

## Environment

| Variable | Default |
| --- | --- |
| `GROQ_API_KEY` | required |
| `FASTMEMORY_HOST` | `http://localhost:8765` |
| `REDIS_URL` | `redis://localhost:6379` |
| `SOURCE_IDS` | `pib` |
| `SCRAPE_QUEUE_PREFIX` | `scrape` |
| `PARSE_QUEUE_PREFIX` | `parse` |
| `INGEST_QUEUE_PREFIX` | `ingest` |
| `JOB_EVENTS_CHANNEL` | `scraper:job-events` |
| `RSS_POLL_INTERVAL_MS` | Deprecated fallback for missing scheduler config |
| `PIB_ALL_RELEASES_URL` | `https://www.pib.gov.in/allRel.aspx?reg=3&lang=1` |
| `PIB_RSS_URL` | `https://pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=3` |
| `METADATA_DB_PATH` | `data/pib_metadata.sqlite3` |
| `TOP_K` | `5` |
| `CHUNK_SIZE` | `800` |
| `CHUNK_OVERLAP` | `150` |
