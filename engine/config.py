import os
from dataclasses import dataclass


def load_dotenv(path: str = ".env") -> None:
    """Baca KEY=VALUE dari .env; variabel yang sudah ada di environment tidak ditimpa."""
    try:
        lines = open(path, encoding="utf-8").read().splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    return default if raw is None else raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    database_url: str = "sqlite:///./persona.db"
    redis_url: str = ""
    admin_api_key: str = ""
    encryption_key: str = ""
    public_base_url: str = ""
    cors_origins: tuple[str, ...] = ()

    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.8-flash"
    gemini_reasoning_effort: str = "low"
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-120b"
    nvidia_api_key: str = ""
    nvidia_model: str = "nvidia/nemotron-3.5-super-vl-120b-a12b"
    llm_max_tokens: int = 4096
    llm_timeout: float = 45.0

    embedding_model: str = "gemini-embedding-001"
    embedding_dimensions: int = 768
    rag_top_k: int = 4
    rag_min_score: float = 0.55

    media_enabled: bool = True
    max_attachment_mb: int = 10

    typing_enabled: bool = True
    typing_cps: float = 28.0
    typing_max_seconds: float = 6.0
    max_bubbles: int = 3

    web_search_enabled: bool = True
    tavily_api_key: str = ""
    max_tool_rounds: int = 3

    window_size: int = 20
    idle_minutes: int = 30
    idle_sweeper: bool = True
    keep_alive: bool = False
    rate_limit_per_minute: int = 20

    meta_verify_token: str = ""
    meta_app_secret: str = ""
    meta_graph_version: str = "v21.0"
    handover_webhook_url: str = ""
    team_chat_id: str = ""
    send_retry_delay: float = 1.0

    baileys_bridge_url: str = "http://127.0.0.1:3001"
    baileys_bridge_token: str = ""

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv()
        e = os.getenv
        return cls(
            database_url=e("DATABASE_URL", cls.database_url),
            redis_url=e("REDIS_URL", ""),
            admin_api_key=e("ADMIN_API_KEY", ""),
            encryption_key=e("ENCRYPTION_KEY", ""),
            public_base_url=e("PUBLIC_BASE_URL", "").rstrip("/"),
            cors_origins=tuple(o.strip() for o in e("CORS_ORIGINS", "").split(",") if o.strip()),
            gemini_api_key=e("GEMINI_API_KEY", ""),
            gemini_model=e("GEMINI_MODEL", cls.gemini_model),
            gemini_reasoning_effort=e("GEMINI_REASONING_EFFORT", cls.gemini_reasoning_effort),
            groq_api_key=e("GROQ_API_KEY", ""),
            groq_model=e("GROQ_MODEL", cls.groq_model),
            nvidia_api_key=e("NVIDIA_API_KEY", ""),
            nvidia_model=e("NVIDIA_MODEL", cls.nvidia_model),
            llm_max_tokens=int(e("LLM_MAX_TOKENS", cls.llm_max_tokens)),
            llm_timeout=float(e("LLM_TIMEOUT", cls.llm_timeout)),
            embedding_model=e("EMBEDDING_MODEL", cls.embedding_model),
            embedding_dimensions=int(e("EMBEDDING_DIMENSIONS", cls.embedding_dimensions)),
            rag_top_k=int(e("RAG_TOP_K", cls.rag_top_k)),
            rag_min_score=float(e("RAG_MIN_SCORE", cls.rag_min_score)),
            media_enabled=_bool("MEDIA_ENABLED", True),
            max_attachment_mb=int(e("MAX_ATTACHMENT_MB", cls.max_attachment_mb)),
            typing_enabled=_bool("TYPING_ENABLED", True),
            typing_cps=float(e("TYPING_CPS", cls.typing_cps)),
            typing_max_seconds=float(e("TYPING_MAX_SECONDS", cls.typing_max_seconds)),
            max_bubbles=int(e("MAX_BUBBLES", cls.max_bubbles)),
            web_search_enabled=_bool("WEB_SEARCH_ENABLED", True),
            tavily_api_key=e("TAVILY_API_KEY", ""),
            max_tool_rounds=int(e("MAX_TOOL_ROUNDS", cls.max_tool_rounds)),
            window_size=int(e("WINDOW_SIZE", cls.window_size)),
            idle_minutes=int(e("IDLE_MINUTES", cls.idle_minutes)),
            idle_sweeper=_bool("IDLE_SWEEPER", True),
            keep_alive=_bool("KEEP_ALIVE", False),
            rate_limit_per_minute=int(e("RATE_LIMIT_PER_MINUTE", cls.rate_limit_per_minute)),
            meta_verify_token=e("META_VERIFY_TOKEN", ""),
            meta_app_secret=e("META_APP_SECRET", ""),
            meta_graph_version=e("META_GRAPH_VERSION", cls.meta_graph_version),
            handover_webhook_url=e("HANDOVER_WEBHOOK_URL", ""),
            team_chat_id=e("TEAM_CHAT_ID", "").strip(),
            baileys_bridge_url=e("BAILEYS_BRIDGE_URL", cls.baileys_bridge_url).rstrip("/"),
            baileys_bridge_token=e("BAILEYS_BRIDGE_TOKEN", ""),
        )
