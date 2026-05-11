# RBI Document RAG Pipeline

A lightweight, local Retrieval-Augmented Generation (RAG) pipeline built to index and query Reserve Bank of India (RBI) documents. This project uses FastMemory for topology-graph retrieval and Groq for chat generation.

## Architecture

- **Memory/Retrieval:** FastMemory topology graph server (`http://localhost:8765` by default).
- **LLM:** Groq (`llama-3.1-8b-instant`) for chat generation.
- **Ingestion Engine:** Python's `pypdf` reading URLs directly into memory.

## Setup Instructions

1. **Clone the repository:**
   ```bash
   git clone https://github.com/ArishHassan/rbi-rag.git
   cd rbi-rag
   ```

2. **Install dependencies:**
   ```bash
   pip3 install -r requirements.txt
   ```

3. **Set up your API Keys:**
   Create a `.env` file in the root directory of the project and add your API keys:
   ```env
   GROQ_API_KEY="your-groq-key-here"
   FASTMEMORY_HOST=http://localhost:8765
   ```

## FastMemory Setup

1. **Prerequisites:** Install the Rust toolchain from [rustup.rs](https://rustup.rs).

2. **Clone and build FastMemory:**
   ```bash
   git clone https://github.com/FastBuilderAI/memory
   cd memory
   cargo build --release
   ```

3. **Server binary location:**
   ```bash
   ./memory/target/release/fastmemory
   ```

4. **Automatic startup:**
   `run.sh` starts the FastMemory server automatically, so no manual start is needed during normal use.

## Usage

### 1. Ingestion

The pipeline is designed to read remote PDF URLs directly from a JSON file. The JSON structure should follow `{"selection1": [{"name": "Doc Title", "url": "https://..."}]}`.

To ingest documents into FastMemory:
```bash
python3 rag.py ingest path/to/your/run_results.json
```

### 2. Querying

You can ask a single question from the terminal:
```bash
python3 rag.py query "What are the new rules for UCBs?"
```

Or you can enter an interactive chat session:
```bash
python3 rag.py query --interactive
```
