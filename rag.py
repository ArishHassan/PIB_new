import argparse
import sys
import glob
import os
import json
from fastmemory_client import ingest as fastmemory_ingest
from ingest import build_documents
from query import retrieve, build_context, ask_groq, TOP_K

# ── CLI Commands ──

def metadata_from_item(item, source_name):
    return {
        "source_file": source_name,
        "operation_date": item.get("operation_date"),
        "circular_date": item.get("circular_date"),
        "publication_date": item.get("publication_date") or item.get("published_date"),
        "operation_type": item.get("operation_type"),
        "direction": item.get("direction"),
        "amount_crore": item.get("amount_crore"),
        "title": item.get("title"),
        "detail_url": item.get("detail_url"),
    }

def cmd_ingest(args):
    """Handle the ingest subcommand."""
    items_to_process = []
    
    if args.path.endswith('.json'):
        with open(args.path, 'r', encoding='utf-8') as f:
            data = json.load(f)
            if isinstance(data, dict):
                if len(data) == 1 and isinstance(list(data.values())[0], list):
                    data = list(data.values())[0]
                else:
                    data = [data]
            
            last_name = None
            for item in data:
                current_name = item.get("name")
                if current_name and current_name.strip():
                    last_name = current_name.strip()
                    
                path = item.get("url") or item.get("link")
                if not path:
                    continue
                    
                # Skip known HTML pages to avoid unnecessary downloads and errors
                if path.lower().split('?')[0].endswith(('.aspx', '.html', '.htm', '.php')):
                    continue
                    
                name_to_use = current_name if current_name and current_name.strip() else last_name
                items_to_process.append({
                    "path": path,
                    "name": name_to_use,
                    "metadata": metadata_from_item(item, name_to_use or path),
                })
    elif os.path.isdir(args.path):
        files = glob.glob(os.path.join(args.path, "*.pdf"))
        items_to_process = [
            {"path": f, "name": None, "metadata": {"source_file": os.path.basename(f)}}
            for f in files
        ]
    else:
        items_to_process = [{
            "path": args.path,
            "name": args.name,
            "metadata": {"source_file": args.name or args.path},
        }]
        
    if not items_to_process:
        print(f"No PDF files or valid URLs found at {args.path}")
        return
        
    total_chunks = 0
    for item in items_to_process:
        path = item["path"]
        name = item["name"]
        print(f"Ingesting {name or path}...")
        try:
            texts, metadatas = build_documents(
                path,
                name=name,
                base_metadata=item.get("metadata"),
            )
            for text, metadata in zip(texts, metadatas):
                fastmemory_ingest(text, metadata)
            total_chunks += len(texts)
        except Exception as e:
            print(f"Error processing {path}: {e}")
            
    print(f"Ingestion complete! Ingested {total_chunks} total chunks into FastMemory.")

def cmd_query(args):
    """Handle the query subcommand."""
    if args.interactive:
        print("Entering interactive mode. Type 'exit' or 'quit' to stop.")
        history = []
        while True:
            try:
                user_query = input("\nQuery: ")
                if user_query.strip().lower() in ['exit', 'quit']:
                    break
                if not user_query.strip():
                    continue
                    
                chunks = retrieve(user_query, top_k=args.top_k)
                if args.verbose:
                    print(f"\n[Verbose] Retrieved {len(chunks)} chunks:")
                    for i, chunk in enumerate(chunks):
                        print(f"  {i+1}. {chunk[:120]}")
                        
                context = build_context(chunks)
                answer = ask_groq(user_query, context, history=history)
                print(f"\nAnswer: {answer}")
                
                history.append({"role": "user", "content": user_query})
                history.append({"role": "assistant", "content": answer})
            except KeyboardInterrupt:
                break
    else:
        if not args.query:
            print("Error: query string is required in non-interactive mode.")
            sys.exit(1)
            
        chunks = retrieve(args.query, top_k=args.top_k)
        if args.verbose:
            print(f"\n[Verbose] Retrieved {len(chunks)} chunks:")
            for i, chunk in enumerate(chunks):
                print(f"  {i+1}. {chunk[:120]}")
                
        context = build_context(chunks)
        answer = ask_groq(args.query, context)
        print(f"\nAnswer:\n{answer}")

def cmd_status(args):
    """Handle the status subcommand."""
    print("FastMemory status/count is managed by the FastMemory server.")

# ── Main ──

def main():
    parser = argparse.ArgumentParser(description="PDF RAG Pipeline CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)
    
    # Ingest parser
    parser_ingest = subparsers.add_parser("ingest", help="Ingest PDF files")
    parser_ingest.add_argument("path", help="Path to a PDF file, directory, JSON file, or URL")
    parser_ingest.add_argument("--name", help="Optional name to use when ingesting a single URL")
    parser_ingest.add_argument("--reset", action="store_true", help="Accepted for compatibility; FastMemory reset is not handled here")
    
    # Query parser
    parser_query = subparsers.add_parser("query", help="Query the ingested documents")
    parser_query.add_argument("query", nargs="?", help="The query string")
    parser_query.add_argument("--top-k", type=int, default=TOP_K, help=f"Number of chunks to retrieve (default: {TOP_K})")
    parser_query.add_argument("--verbose", action="store_true", help="Print retrieved chunk metadata")
    parser_query.add_argument("--interactive", action="store_true", help="Start an interactive chat session")
    
    # Status parser
    parser_status = subparsers.add_parser("status", help="Show collection status")
    
    args = parser.parse_args()
    
    if args.command == "ingest":
        cmd_ingest(args)
    elif args.command == "query":
        cmd_query(args)
    elif args.command == "status":
        cmd_status(args)

if __name__ == "__main__":
    main()
