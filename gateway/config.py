import os
from dataclasses import dataclass

@dataclass(frozen=True)
class Settings:
    upstream_url: str = os.getenv("UPSTREAM_LLM_URL", "http://127.0.0.1:8000")
    upstream_model: str = os.getenv("UPSTREAM_MODEL_NAME", "qwen2.5-7b")
    l2_timeout_ms: int = int(os.getenv("GUARDRAIL_L2_TIMEOUT_MS", "1500"))
    http_max_connections: int = int(os.getenv("HTTP_MAX_CONNECTIONS", "128"))
    http_max_keepalive: int = int(os.getenv("HTTP_MAX_KEEPALIVE", "64"))
    audit_log_path: str = os.path.expanduser(os.getenv("AUDIT_LOG_PATH", "~/agent_guardrail/logs/audit.jsonl"))
    audit_queue_size: int = int(os.getenv("AUDIT_QUEUE_SIZE", "10000"))

settings = Settings()
