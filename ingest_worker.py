import os
import time
import shutil
from ingest import build_documents
from fastmemory_client import FASTMEMORY_DOWN_MESSAGE, ingest as fastmemory_ingest

PENDING_DIR = "pdfs/pending"
DONE_DIR = "pdfs/done"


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


def ingest_chunks(texts, metadatas):
    for text, metadata in zip(texts, metadatas):
        while True:
            try:
                fastmemory_ingest(text, metadata)
                break
            except RuntimeError as e:
                if str(e) != FASTMEMORY_DOWN_MESSAGE:
                    raise
                print(f"[Worker] {e}")
                print("[Worker] Sleeping for 30 seconds before retrying...")
                time.sleep(30)

def process_pending_pdfs():
    print(f"[*] Starting ingest worker. Watching '{PENDING_DIR}/' for new PDFs...")
    
    while True:
        try:
            # Get list of files
            file_list = [f for f in os.listdir(PENDING_DIR) if f.lower().endswith('.pdf') or f.lower().endswith('.json')]
            
            for file_name in file_list:
                file_path = os.path.join(PENDING_DIR, file_name)
                print(f"\n[Worker] Picked up: {file_name}")
                
                try:
                    if file_name.lower().endswith('.json'):
                        import json
                        with open(file_path, 'r', encoding='utf-8') as f:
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
                                if path.lower().split('?')[0].endswith(('.aspx', '.html', '.htm', '.php')):
                                    continue
                                    
                                name_to_use = current_name if current_name and current_name.strip() else last_name
                                print(f"[Worker] Fetching JSON item: {name_to_use or path}")
                                
                                base_metadata = metadata_from_item(item, name_to_use or path)
                                texts, metadatas = build_documents(path, name=name_to_use, base_metadata=base_metadata)
                                if texts:
                                    ingest_chunks(texts, metadatas)
                                    print(f"[Worker] Successfully ingested {name_to_use or path}")
                                else:
                                    print(f"[Worker] No text found for {name_to_use or path}")
                    else:
                        texts, metadatas = build_documents(
                            file_path,
                            base_metadata={"source_file": file_name},
                        )
                        if texts:
                            print(f"[Worker] Ingesting {len(texts)} chunks into FastMemory...")
                            ingest_chunks(texts, metadatas)
                            print(f"[Worker] Successfully ingested {file_name}")
                        else:
                            print(f"[Worker] No text found in {file_name}")
                    
                    # Move to done
                    done_path = os.path.join(DONE_DIR, file_name)
                    shutil.move(file_path, done_path)
                    print(f"[Worker] Moved {file_name} to {DONE_DIR}/")
                    
                except RuntimeError as e:
                    print(f"[Worker] Error processing {file_name}: {e}")
                    if str(e) == FASTMEMORY_DOWN_MESSAGE:
                        print("[Worker] Sleeping for 30 seconds before retrying...")
                        time.sleep(30)
                    else:
                        print("[Worker] Non-connection error; leaving file in pending for inspection.")
                except Exception as e:
                    print(f"[Worker] Error processing {file_name}: {e}")
                    print("[Worker] Non-connection error; leaving file in pending for inspection.")
                    
            time.sleep(5)
            
        except KeyboardInterrupt:
            print("\n[*] Stopping ingest worker.")
            break
        except Exception as e:
            print(f"[Worker] Critical error: {e}")
            time.sleep(10)

if __name__ == "__main__":
    os.makedirs(PENDING_DIR, exist_ok=True)
    os.makedirs(DONE_DIR, exist_ok=True)
    process_pending_pdfs()
