from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

from rag_shared.types import SearchMode

# The env files are resolved against the backend directory, not the working directory.
# `env_file=".env"` is a relative path, so it only worked when the process happened to
# start in `backend/`. `rag-db-migrate` runs alembic with cwd=libs/database, where no
# `.env` exists, so it fell back to the container hostname and failed to resolve
# `postgres` on a host run. A container never showed this because compose injects the
# values as real environment variables.
_BACKEND_DIR = Path(__file__).resolve().parents[4]
_ENV_FILES = (str(_BACKEND_DIR / ".env"), str(_BACKEND_DIR / ".env.local"))


class Settings(BaseSettings):
    # `.env` holds the container hostnames and is what the retrieval compose reads.
    # `.env.local` is an optional host-run override and is gitignored. pydantic-settings
    # gives the later file precedence, so a key in `.env.local` wins over the same key in
    # `.env`. A real environment variable still beats both.
    model_config = SettingsConfigDict(
        env_file=_ENV_FILES,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    docker_network: str = "rag-shared"

    database_url: str = "postgresql+psycopg://crawler:crawler@postgres:5432/rag"
    redis_url: str = "redis://redis:6379/0"
    rq_default_timeout: int = 3600
    rq_eval_queue: str = "eval"

    qdrant_url: str = "http://qdrant:6333"
    qdrant_api_key: str = "qdrant"
    qdrant_collection: str = "scrape_embeddings"
    # The ingestion fanout writes knowledge-product collections to its own Qdrant.
    qdrant_kp_url: str = ""

    opensearch_url: str = "http://localhost:9200"
    opensearch_username: str = ""
    opensearch_password: str = ""

    ingestion_service_url: str = "http://127.0.0.1:8007"
    ingestion_database_url: str = "postgresql://ingestion:ingestion@localhost:5432/ingestion"
    # Short-lived cache for pipeline/KP metadata fetched from ingestion; 0 disables it.
    ingestion_cache_ttl_s: float = 5.0
    ingestion_http_timeout_s: float = 15.0

    guardrails_url: str = "http://localhost:18000"
    # The eval worker calls this API for a pipeline-mode guardrail row, so the row runs the
    # same route a user does. Set it to the service's own host and port.
    pipeline_base_url: str = "http://127.0.0.1:8001"
    # Sent as a bearer token on that call when set. The local deployment needs no key.
    rag_api_key: str = ""
    # One judge call can take up to GUARDRAIL_LLM_TIMEOUT_S (30 s in the service), and a phase
    # may run several rails sequentially. 90 s gives the service room to return a verdict; a
    # timeout still fails closed.
    guardrails_timeout_s: float = 90.0
    # Bundled guardrails golden dataset, resolved against the process working directory.
    # The service also looks in ../golden and ../../golden before it gives up.
    guardrails_golden_dataset_path: str = "../../golden/guardrails-dataset.json"

    litellm_base_url: str = "http://host.docker.internal:4000"
    openai_api_key: str = "sk-bot"
    # LiteLLM embedding models — must match web-scrapper-workspace ingest settings
    embedding_model: str = "nvidia-embed-nemo3.5-1B-multimodal"
    sparse_embedding_model: str = "Qdrant/bm25"
    default_retrieval_mode: SearchMode = SearchMode.HYBRID
    retrieve_limit: int = 20

    reranker_enabled: bool = True
    reranker_model: str = "nvidia-nemotron-3.5-rerank-8b"
    rerank_top_k: int = 5

    # The score a passage must reach to survive the relevance grader that the
    # self-reflective and corrective strategies run. Below it a passage is dropped;
    # when none reach it the corrective pattern abstains rather than answering from
    # nothing. 0.5 sits at the midpoint of the grader's 0 to 1 scale.
    relevance_threshold: float = 0.5

    chat_model: str = "og-muse-ember-1.1"
    vision_model: str = "og-muse-ember-1.1-vision"
    fusion_model: str = "og-muse-ember-1.1"
    chat_max_tokens: int = 8192
    chat_temperature: float = 0.2

    ragas_judge_model: str = "og-muse-ember-1.1"
    # RAGAS answer_relevancy/semantic_similarity/answer_correctness need an embedding
    # model. It must be a model the LiteLLM proxy serves; the old NVIDIA embedding
    # function is degraded, so evaluation uses the collab embedding model.
    ragas_embedding_model: str = "collab-embeddinggemma-2"
    # Rows an evaluation job scores at the same time. The judge client is per event loop,
    # so worker threads no longer share one httpx pool across loops. Four rows keeps a
    # paired run moving without flooding the proxy; lower it for a rate-limited judge.
    eval_row_concurrency: int = 4
    ragas_enabled: bool = True
    # ContextEntityRecall is the slowest judge metric: one call per row, with a long
    # entity list, and a reasoning judge can spend the whole 16k budget and still
    # truncate. It cost ~200 s per row here and failed. Off by default; the deterministic
    # non-LLM recall (when the dataset carries reference contexts) and the LLM context
    # precision/recall still cover the same ground.
    ragas_context_entity_recall_enabled: bool = False
    # Optional claim-heavy diagnostics (context utilization and noise sensitivity). Off by
    # default so routine runs stay fast; pin the choice on each run through the run config.
    ragas_deep_judge_enabled: bool = False
    chat_metrics_async: bool = True

    eval_worker_concurrency: int = 2
    eval_default_k: int = 5

    # Dataset Fabric files. Every dataset is written to `dataset_fabric_bucket` and never to
    # a Knowledge Product bucket: the ingestion service indexes every object in a product
    # bucket, so a dataset there would be chunked into that product's destinations. No source
    # points at this bucket. The values match the ingestion service, because both processes
    # read the same MinIO.
    minio_endpoint: str = "localhost:9000"
    minio_access_key: str = "minioadmin"
    minio_secret_key: str = "minioadmin"
    minio_use_ssl: bool = False
    dataset_fabric_bucket: str = "dataset-fabric"

    api_host: str = "0.0.0.0"
    api_port: int = 8001
    # Shared service key for workers and inter-service calls; browsers use Keycloak.
    api_key: str = ""
    keycloak_enabled: bool = True
    keycloak_url: str = "http://localhost:8081"
    keycloak_realm: str = "multi-rag"
    keycloak_audience: str = "rag-api"
    # Optional override for fetching JWKS from another container network address.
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

    # Prompt libraries are bare Git repositories, one per Knowledge Product. The root is
    # persistent local storage; the API is the only service that reads or writes it.
    prompt_git_root: str = "data/prompt-repos"
    prompt_git_author_name: str = "RAG Platform"
    prompt_git_author_email: str = "rag-platform@local"
    prompt_template_max_bytes: int = 65536

    # OpenTelemetry. These live here rather than only in the process environment because
    # pydantic-settings loads `.env` into this object and does **not** populate
    # `os.environ`. `init_tracing` read them from `os.getenv`, so a value in `.env` or
    # `.env.local` never reached it and the host run kept exporting to the container
    # hostname `otel` on every request.
    otel_tracing_enabled: bool = True
    otel_service_name: str = "rag-platform"
    otel_exporter_otlp_endpoint: str = "http://otel:4318"
    otel_console_export: bool = False
    otel_metrics_enabled: bool = True
    otel_logs_enabled: bool = True

    def prompt_git_root_path(self) -> Path:
        """The persistent directory holding the per-Knowledge-Product bare repositories."""
        root = Path(self.prompt_git_root)
        return root if root.is_absolute() else _BACKEND_DIR / root


@lru_cache
def get_settings() -> Settings:
    return Settings()
