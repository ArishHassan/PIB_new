import os
import re
import json
import subprocess
import time
from typing import Any, Dict, List, Optional

import redis
from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from rbi_rag.api.models import AskRequest, IngestRequest, ScrapeJobRequest
from rbi_rag.config import settings
from rbi_rag.fastmemory.client import FASTMEMORY_DOWN_MESSAGE
from rbi_rag.query.service import ask_groq, build_context, retrieve
from rbi_rag.sources.pib.metadata import counts, ingested_prids, init_db, recent_sources


app = FastAPI(title="PIB RAG — Press Information Bureau QA System")

os.makedirs("static", exist_ok=True)
app.mount("/static", StaticFiles(directory="static"), name="static")


def _parse_sources(chunks: List[str]) -> List[Dict[str, str]]:
    sources: Dict[str, Dict[str, str]] = {}
    for chunk in chunks:
        prid = _match_field(chunk, "PRID")
        if not prid:
            continue
        sources[prid] = {
            "prid": prid,
            "headline": _match_field(chunk, "Headline"),
            "url": _match_field(chunk, "URL"),
        }
    return list(sources.values())


def _match_field(text: str, field: str) -> str:
    match = re.search(rf"^{re.escape(field)}:\s*(.+)$", text, flags=re.MULTILINE)
    return match.group(1).strip() if match else ""


def _current_metadata_chunks(chunks: List[str], limit: int) -> List[str]:
    chunk_prids = [_match_field(chunk, "PRID") for chunk in chunks]
    allowed = ingested_prids(chunk_prids)
    current = [chunk for chunk in chunks if _match_field(chunk, "PRID") in allowed]
    return current[:limit]


def _queue_counts(queue_name: str) -> Dict[str, int]:
    client = redis.Redis.from_url(settings.redis_url, socket_connect_timeout=1, socket_timeout=1)
    prefix = f"bull:{queue_name}"
    return {
        "wait": int(client.llen(f"{prefix}:wait")),
        "active": int(client.llen(f"{prefix}:active")),
        "delayed": int(client.zcard(f"{prefix}:delayed")),
        "failed": int(client.zcard(f"{prefix}:failed")),
        "completed": int(client.zcard(f"{prefix}:completed")),
    }


def _configured_source_ids() -> List[str]:
    return [source_id.strip().lower() for source_id in settings.source_ids.split(",") if source_id.strip()]


def _source_queue_names() -> List[str]:
    return [
        f"{prefix}-{source_id}"
        for source_id in _configured_source_ids()
        for prefix in (settings.scrape_queue_prefix, settings.parse_queue_prefix, settings.ingest_queue_prefix)
    ]


def _run_node_json(script_name: str, payload: Optional[Dict[str, Any]] = None, args: Optional[List[str]] = None) -> Dict[str, Any]:
    try:
        completed = subprocess.run(
            ["node", script_name, *(args or [])],
            cwd=os.getcwd(),
            env={**os.environ, "REDIS_URL": settings.redis_url},
            input=json.dumps(payload) if payload is not None else None,
            text=True,
            capture_output=True,
            check=True,
            timeout=30,
        )
    except subprocess.CalledProcessError as exc:
        message = exc.stderr.strip() or exc.stdout.strip() or str(exc)
        raise RuntimeError(f"Node queue command failed: {message}") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Timed out while enqueueing BullMQ job") from exc

    lines = [line for line in completed.stdout.splitlines() if line.strip()]
    parsed = json.loads(lines[-1]) if lines else {"ok": False}
    if not parsed.get("ok"):
        raise RuntimeError(parsed.get("error") or "Failed to enqueue BullMQ job")
    return parsed


def _enqueue_ingest_jobs(prids: List[str]) -> Dict[str, object]:
    from rbi_rag.sources.pib.metadata import get_release

    args = []
    selected = []
    seen = set()
    for prid in prids:
        normalized = str(prid).strip()
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        release = get_release(normalized)
        if release is None:
            raise ValueError(f"PIB release {normalized} has not been fetched")
        attachment_count = len(release.get("attachments") or [])
        args.append(f"{normalized}:{attachment_count}")
        selected.append(normalized)

    if not args:
        raise ValueError("Select at least one fetched release to ingest")

    payload = _run_node_json("queue/enqueue_ingest.js", args=args)
    payload["selected"] = selected
    return payload


def _job_event_stream(trace_id: Optional[str] = None, job_id: Optional[str] = None):
    client = redis.Redis.from_url(settings.redis_url, socket_connect_timeout=1)
    pubsub = client.pubsub()
    channel = settings.job_events_channel
    pubsub.subscribe(channel)
    try:
        yield ": connected\n\n"
        while True:
            message = pubsub.get_message(timeout=15)
            if message is None:
                yield ": ping\n\n"
                continue
            if message.get("type") != "message":
                continue
            raw = message.get("data")
            if isinstance(raw, bytes):
                raw = raw.decode("utf-8", errors="replace")
            try:
                event = json.loads(raw)
            except (TypeError, json.JSONDecodeError):
                continue
            if trace_id and event.get("traceId") != trace_id:
                continue
            if job_id and event.get("jobId") != job_id:
                continue
            yield f"event: job\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
    finally:
        pubsub.close()
        client.close()


@app.on_event("startup")
def startup_event() -> None:
    init_db()


@app.get("/")
def root():
    return FileResponse("static/index.html")


@app.post("/ask")
def ask(req: AskRequest):
    question = req.question.strip()
    if not question:
        return JSONResponse(status_code=400, content={"error": "question is required"})

    started = time.perf_counter()
    try:
        retrieved_chunks = retrieve(question, top_k=max(settings.top_k * 4, settings.top_k))
        chunks = _current_metadata_chunks(retrieved_chunks, settings.top_k)
        if not chunks:
            latency_ms = int((time.perf_counter() - started) * 1000)
            return {
                "answer": "This information is not available in the provided documents.",
                "sources": [],
                "latencyMs": latency_ms,
            }
        context = build_context(chunks)
        answer = ask_groq(question, context)
    except RuntimeError as exc:
        status = 503 if str(exc) == FASTMEMORY_DOWN_MESSAGE else 502
        return JSONResponse(status_code=status, content={"error": str(exc)})
    except Exception as exc:
        return JSONResponse(status_code=500, content={"error": str(exc)})

    latency_ms = int((time.perf_counter() - started) * 1000)
    return {
        "answer": answer,
        "sources": _parse_sources(chunks),
        "latencyMs": latency_ms,
    }


@app.post("/api/chat")
async def chat_compat(request: Request):
    data = await request.json()
    question = str(data.get("query", "")).strip()
    response = ask(AskRequest(question=question))
    if isinstance(response, JSONResponse):
        return response
    return {"answer": response["answer"], "sources": response["sources"]}


@app.get("/health")
def health():
    queue_status: Dict[str, object]
    try:
        queue_status = {queue_name: _queue_counts(queue_name) for queue_name in _source_queue_names()}
        redis_ok = True
    except Exception as exc:
        redis_ok = False
        queue_status = {"error": str(exc)}

    return {
        "ok": True,
        "app": settings.app_name,
        "fastmemoryHost": settings.fastmemory_host,
        "redis": {"ok": redis_ok, "url": settings.redis_url},
        "queues": queue_status,
        "jobEvents": {"channel": settings.job_events_channel},
        "metadata": counts(),
        "recentSources": recent_sources(limit=5),
    }


@app.get("/releases/latest")
def latest_releases(limit: int = Query(50, ge=1, le=200)):
    return {"releases": recent_sources(limit=limit)}


@app.post("/releases/ingest")
def ingest_releases(req: IngestRequest):
    try:
        return _enqueue_ingest_jobs(req.prids)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})
    except RuntimeError as exc:
        return JSONResponse(status_code=503, content={"error": str(exc)})


@app.post("/jobs/scrape")
def enqueue_scrape_job(req: ScrapeJobRequest):
    try:
        return _run_node_json("queue/enqueue_scrape.js", payload=req.dict())
    except RuntimeError as exc:
        return JSONResponse(status_code=503, content={"error": str(exc)})


@app.get("/events/jobs")
def job_events(traceId: Optional[str] = None, jobId: Optional[str] = None):
    return StreamingResponse(
        _job_event_stream(trace_id=traceId, job_id=jobId),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
