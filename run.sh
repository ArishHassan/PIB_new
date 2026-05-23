#!/bin/bash
mkdir -p pdfs/pending pdfs/done

FASTMEMORY_BIN="$HOME/memory/target/release/fastmemory"
FASTMEMORY_DATA="$PWD/.fastmemory_seed.md"
FASTMEMORY_PID=""
QUEUE_PID=""

cleanup() {
    if [ -n "$QUEUE_PID" ]; then
        echo "Stopping BullMQ worker..."
        kill "$QUEUE_PID" 2>/dev/null
        wait "$QUEUE_PID" 2>/dev/null
    fi

    if [ -n "$FASTMEMORY_PID" ]; then
        echo "Stopping FastMemory server..."
        kill "$FASTMEMORY_PID" 2>/dev/null
        wait "$FASTMEMORY_PID" 2>/dev/null
    fi
}

trap cleanup EXIT SIGINT SIGTERM

echo "Starting FastMemory server..."
if [ ! -x "$FASTMEMORY_BIN" ]; then
    echo "FastMemory binary not found at $FASTMEMORY_BIN"
    echo "Build it with: git clone https://github.com/FastBuilderAI/memory ~/memory && cd ~/memory && cargo build --release"
    exit 1
fi

if [ ! -f "$FASTMEMORY_DATA" ]; then
    printf "(Component PIB_RAG)\n\n(Function Server_Ready) (Data Local_Memory) (Access local) (Event startup)\n" > "$FASTMEMORY_DATA"
fi

"$FASTMEMORY_BIN" serve --port 8765 "$FASTMEMORY_DATA" &
FASTMEMORY_PID=$!

sleep 2

if command -v node >/dev/null 2>&1 && [ -d "node_modules" ]; then
    echo "Starting BullMQ queue worker..."
    PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}" npm run worker &
    QUEUE_PID=$!
else
    echo "Skipping BullMQ worker. Install Node dependencies with: npm install"
fi

echo "Starting FastAPI web server..."
PYTHONPATH="$PWD/src${PYTHONPATH:+:$PYTHONPATH}" PYTHONDONTWRITEBYTECODE=1 python3 -m uvicorn rbi_rag.api.app:app --host 0.0.0.0 --port 8000
