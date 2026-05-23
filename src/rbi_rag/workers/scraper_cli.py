import argparse
import json
import logging
import sys
from typing import Any, Dict


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
    stream=sys.stderr,
)


def emit(payload: Dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False))


def cmd_init_db(args) -> None:
    from rbi_rag.sources.pib.metadata import init_db

    init_db()
    emit({"ok": True})


def cmd_discover(args) -> None:
    from rbi_rag.sources.pib.metadata import init_db, release_exists
    from rbi_rag.sources.registry import get_scraper

    init_db()
    scraper = get_scraper(args.source_id)
    discovered = scraper.discover()
    new_items = []
    skipped = 0
    seen = set()

    for item in discovered:
        external_id = str(item.get("prid") or item.get("id") or "").strip()
        if not external_id or external_id in seen:
            skipped += 1
            continue
        seen.add(external_id)
        if args.source_id == "pib" and release_exists(external_id):
            skipped += 1
            continue
        new_items.append(item)
        if args.limit and len(new_items) >= args.limit:
            break

    emit({
        "source_id": args.source_id,
        "items": new_items,
        "new_prids": [item["prid"] for item in new_items if item.get("prid")],
        "skipped": skipped,
        "count": len(new_items),
    })


def cmd_scrape(args) -> None:
    from rbi_rag.sources.pib.metadata import init_db
    from rbi_rag.sources.registry import get_scraper

    init_db()
    scraper = get_scraper(args.source_id)
    job_data = {"prid": args.prid, "url": args.url}
    emit(scraper.scrape(job_data))


def cmd_parse(args) -> None:
    from rbi_rag.sources.pib.metadata import init_db
    from rbi_rag.sources.registry import get_parser

    init_db()
    parser = get_parser(args.source_id)
    emit(parser.parse({"prid": args.prid, "url": args.url}))


def cmd_ingest(args) -> None:
    from rbi_rag.sources.pib.ingestion import ingest_attachment, ingest_stored_release
    from rbi_rag.sources.pib.metadata import init_db

    init_db()
    if args.source_id != "pib":
        raise NotImplementedError(f"{args.source_id} ingestion is not implemented yet")
    if args.attachment_index is None:
        emit(ingest_stored_release(args.prid))
        return
    emit(ingest_attachment(args.prid, args.attachment_index))


def cmd_reset_data(args) -> None:
    from rbi_rag.sources.pib.metadata import reset_data

    emit({"ok": True, **reset_data()})


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Source-agnostic scraper worker CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)

    init_parser = subparsers.add_parser("init-db")
    init_parser.set_defaults(func=cmd_init_db)

    discover_parser = subparsers.add_parser("discover")
    discover_parser.add_argument("--source-id", required=True)
    discover_parser.add_argument("--limit", type=int, default=0)
    discover_parser.set_defaults(func=cmd_discover)

    scrape_parser = subparsers.add_parser("scrape")
    scrape_parser.add_argument("--source-id", required=True)
    scrape_parser.add_argument("--prid")
    scrape_parser.add_argument("--url")
    scrape_parser.set_defaults(func=cmd_scrape)

    parse_parser = subparsers.add_parser("parse")
    parse_parser.add_argument("--source-id", required=True)
    parse_parser.add_argument("--prid")
    parse_parser.add_argument("--url")
    parse_parser.set_defaults(func=cmd_parse)

    ingest_parser = subparsers.add_parser("ingest")
    ingest_parser.add_argument("--source-id", required=True)
    ingest_parser.add_argument("--prid", required=True)
    ingest_parser.add_argument("--attachment-index", type=int)
    ingest_parser.set_defaults(func=cmd_ingest)

    reset_parser = subparsers.add_parser("reset-data")
    reset_parser.set_defaults(func=cmd_reset_data)

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    try:
        args.func(args)
    except Exception as exc:
        logging.exception("Scraper worker command failed")
        emit({"ok": False, "error": str(exc)})
        sys.exit(1)


if __name__ == "__main__":
    main()
