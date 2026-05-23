import os
from dataclasses import dataclass

from dotenv import load_dotenv


load_dotenv()


@dataclass(frozen=True)
class Settings:
    app_name: str = os.getenv("APP_NAME", "PIB RAG")
    fastmemory_host: str = os.getenv("FASTMEMORY_HOST", "http://localhost:8765")
    groq_api_key: str = os.getenv("GROQ_API_KEY", "")
    groq_chat_model: str = os.getenv("GROQ_CHAT_MODEL", "llama-3.1-8b-instant")
    top_k: int = int(os.getenv("TOP_K", "5"))

    redis_url: str = os.getenv("REDIS_URL", "redis://localhost:6379")
    source_ids: str = os.getenv("SOURCE_IDS", "pib")
    scrape_queue_prefix: str = os.getenv("SCRAPE_QUEUE_PREFIX", "scrape")
    parse_queue_prefix: str = os.getenv("PARSE_QUEUE_PREFIX", "parse")
    ingest_queue_prefix: str = os.getenv("INGEST_QUEUE_PREFIX", "ingest")
    job_events_channel: str = os.getenv("JOB_EVENTS_CHANNEL", "scraper:job-events")
    rss_poll_interval_ms: int = int(os.getenv("RSS_POLL_INTERVAL_MS", "300000"))

    pib_rss_url: str = os.getenv(
        "PIB_RSS_URL",
        "https://pib.gov.in/RssMain.aspx?ModId=6&Lang=1&Regid=3",
    )
    pib_all_releases_url: str = os.getenv(
        "PIB_ALL_RELEASES_URL",
        "https://www.pib.gov.in/allRel.aspx?reg=3&lang=1",
    )
    pib_release_url_template: str = os.getenv(
        "PIB_RELEASE_URL_TEMPLATE",
        "https://pib.gov.in/PressReleasePage.aspx?PRID={prid}",
    )
    request_timeout_seconds: int = int(os.getenv("REQUEST_TIMEOUT_SECONDS", "30"))
    request_retries: int = int(os.getenv("REQUEST_RETRIES", "3"))
    user_agent: str = os.getenv("USER_AGENT", "Mozilla/5.0 PIB-RAG/1.0")

    metadata_db_path: str = os.getenv("METADATA_DB_PATH", "data/pib_metadata.sqlite3")
    chunk_size: int = int(os.getenv("CHUNK_SIZE", "800"))
    chunk_overlap: int = int(os.getenv("CHUNK_OVERLAP", "150"))


settings = Settings()
