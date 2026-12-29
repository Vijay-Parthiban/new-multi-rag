from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# Resolved against the backend directory, not the working directory. `env_file=".env"` is
# relative, so it only applied when the process started in `backend/`. A container is
# unaffected because compose injects the same values as real environment variables.
_BACKEND_DIR = Path(__file__).resolve().parents[3]
_ENV_FILES = (str(_BACKEND_DIR / ".env"), str(_BACKEND_DIR / ".env.local"))


class Settings(BaseSettings):
    # `.env` holds the deployed values and is read by the containers. `.env.local` is an
    # optional host-run override and is gitignored. pydantic-settings gives the later file
    # precedence, so a key in `.env.local` wins over the same key in `.env`.
    model_config = SettingsConfigDict(env_file=_ENV_FILES, extra="ignore")

    database_url: str = "postgresql://ingestion:ingestion@localhost:5432/ingestion"
    redis_url: str = "redis://localhost:6379/0"
    # Retrieval service that stores prompt/guard libraries and dataset profiles. Deleting a
    # Knowledge Product archives its linked records there first.
    retrieval_service_url: str = "http://127.0.0.1:8001"
    retrieval_api_key: str = ""
    storage_path: str = "./storage"
    file_manager_queue: str = "file_manager:jobs"
    pipeline_queue: str = "ingestion:pipeline:jobs"
    sync_queue: str = "ingestion:sync:jobs"
    chunk_size_bytes: int = 5 * 1024 * 1024  # 5 MB reference for clients

    # Vector / embedding (shared with web-scrapper RAG stack)
    qdrant_url: str = "http://localhost:6333"
    qdrant_api_key: str = "qdrant"
    qdrant_collection: str = "scrape_embeddings"
    # The knowledge-product fanout writes its `kp_*` collections to a **different**
    # Qdrant from the scraper's `scrape_embeddings`. `qdrant_url` above is the
    # scraper's instance; this one holds every collection the assistants read.
    # Leaving it empty falls back to `qdrant_url`, which is what a single-instance
    # setup wants.
    qdrant_kp_url: str = ""
    litellm_base_url: str = "http://host.docker.internal:4000"
    openai_api_key: str = "sk-bot"
    # Served by the LiteLLM proxy. "nvidia-embed-passage" is not, which made every
    # embed call fall back to FastEmbed, whose 384 dimensions clash with any
    # configured vector_size.
    embedding_model: str = "nvidia-embed-nemo3.5-1B-multimodal"
    # Embeds a rendered page image on the text_images path, where one page is one
    # record and no text chunking runs. The fanout derives the vector dimension
    # from its output.
    multimodal_embedding_model: str = "nvidia-embed-nemo3.5-1B-multimodal"
    sparse_embedding_model: str = "Qdrant/bm25"
    embed_workers: int = 4

    # Cron schedule for pipeline file sync (APScheduler CronTrigger fields)
    # Every 4 hours at minute 0 (e.g. 00:00, 04:00, 08:00, …).
    # hour="*/4" with minute="*" would fire every minute during those hours.
    sync_cron_year: str = "*"
    sync_cron_month: str = "*"
    sync_cron_day: str = "*"
    sync_cron_week: str = "*"
    sync_cron_dow: str = "*"       # day_of_week: mon-sun or 0-6
    sync_cron_hour: str = "*/4"
    sync_cron_minute: str = "0"
    sync_cron_second: str = "0"
    # MinIO Object Storage
    minio_endpoint: str = "minio:9000"
    minio_access_key: str = "minioadmin"
    minio_secret_key: str = "minioadmin"
    minio_use_ssl: str = "false"
    minio_bucket_prefix: str = "source"
    minio_region: str = "us-east-1"

    # Web scrapper API (crawl-scrape pipeline)
    scraper_api_url: str = "http://localhost:8000"
    scraper_api_key: str = ""
    # Shared service key for workers and inter-service calls; browsers use Keycloak.
    api_key: str = ""
    keycloak_enabled: bool = True
    keycloak_url: str = "http://localhost:8081"
    keycloak_realm: str = "multi-rag"
    keycloak_audience: str = "rag-api"
    keycloak_jwks_url: str = ""
    cors_allow_origins: str = (
        "http://localhost:5173,http://localhost:5174,"
        "http://127.0.0.1:5173,http://127.0.0.1:5174"
    )

    @property
    def keycloak_issuer(self) -> str:
        return f"{self.keycloak_url.rstrip('/')}/realms/{self.keycloak_realm}"

    @property
    def cors_allow_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_allow_origins.split(",") if origin.strip()]
    # Per-source webscraping: a `*_scrp.txt` manifest in a source bucket is crawled and
    # one `.md` per page is written back. One scrape job per seed URL, so the job
    # timeout bounds a single seed, not a whole manifest.
    webscrape_poll_seconds: int = 5
    webscrape_job_timeout_seconds: int = 1800
    webscrape_max_seeds: int = 50
    webscrape_reconcile_minutes: int = 10
    webscrape_queue: str = "ingestion:webscrape:jobs"

    opensearch_url: str = "http://opensearch:9200"
    # OpenSearch basic auth. Empty username means no auth header is sent.
    opensearch_username: str = ""
    opensearch_password: str = ""
    neo4j_bolt_uri: str = "bolt://neo4j:7687"
    neo4j_http_url: str = "http://neo4j:7474"
    neo4j_user: str = "neo4j"
    neo4j_password: str = "password"
    neo4j_auth_disabled: bool = True

    # Vision model the model picker offers for a figure caption or a vision chat.
    # The ingestion path no longer captions anything: text_images embeds page
    # images instead.
    caption_model: str = "og-muse-ember-1.1-vision"
    # Chat model used for RedisVL RAPTOR summaries. Must be a model the proxy
    # serves and should be the cheap fast variant, because it runs per file.
    summary_model: str = "og-muse-ember-1.1"

    @property
    def embedding_model_options(self) -> list[str]:
        return [
            self.embedding_model,
            self.multimodal_embedding_model,
            "text-embedding-3-small",
            "text-embedding-3-large",
        ]

    @property
    def unique_embedding_models(self) -> list[str]:
        seen: set[str] = set()
        out: list[str] = []
        for m in self.embedding_model_options:
            if m not in seen:
                seen.add(m)
                out.append(m)
        return out

    @property
    def async_database_url(self) -> str:
        url = self.database_url
        if "+asyncpg" in url:
            return url
        if url.startswith("postgresql://"):
            return url.replace("postgresql://", "postgresql+asyncpg://", 1)
        if url.startswith("postgres://"):
            return url.replace("postgres://", "postgresql+asyncpg://", 1)
        return url


@lru_cache
def get_settings() -> Settings:
    return Settings()
