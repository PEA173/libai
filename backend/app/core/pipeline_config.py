"""
配置管理 - 全量梗库系统并行处理流水线
"""
from pydantic_settings import BaseSettings, SettingsConfigDict
from functools import lru_cache
from pathlib import Path
from typing import Optional
import os

_BACKEND_ENV_FILE = str(Path(__file__).resolve().parents[2] / ".env")


class Settings(BaseSettings):
    """应用配置"""

    model_config = SettingsConfigDict(env_file=_BACKEND_ENV_FILE, case_sensitive=True, extra="ignore")

    # 应用基础
    APP_NAME: str = "全量梗库系统 - 并行处理流水线"
    APP_VERSION: str = "1.0.0"
    DEBUG: bool = True

    # 服务器（安全修复：默认仅绑定 localhost，防止局域网暴露）
    HOST: str = "127.0.0.1"
    # T-397：默认值必须等于**真实监听端口** 8000（start-all.ps1 与各处 uvicorn 命令都是
    # --port 8000；main.py 末尾 port=settings.PORT 就直接绑这个值）。
    # 这里曾经写 8001，只是靠 backend/.env 的 PORT=8000 盖住 —— 谁删了那行就绑回 8001，
    # 而门禁自检（dsh_bridge 在非 uvicorn 进程里按配置推端口）会算出没人监听的地址，
    # spawn 前自检必失败 ⇒ 内核从不启动，用户侧表现成「AI 不会用工具」。
    # 防复发：backend/tests/test_t397_port_ratchet.py 钉住这个字面量。
    PORT: int = 8000

    # 数据库
    DATABASE_URL: str = "sqlite:///./data/trope_pipeline.db"

    # Redis (Celery Broker) — V13.0 安全加固：密码从 .env 读取，仅本地绑定
    REDIS_HOST: str = "127.0.0.1"
    REDIS_PORT: int = 6379
    REDIS_PASSWORD: str = "liz_2024_secure_redis"  # 默认值，可通过 .env 中 REDIS_PASSWORD 覆盖
    REDIS_URL: str = ""
    CELERY_BROKER_URL: str = ""
    CELERY_RESULT_BACKEND: str = ""

    def model_post_init(self, __context) -> None:
        """动态构建 Redis URL（兼容无密码本地 Redis 实例与环境变量密码）"""
        use_pass = bool(self.REDIS_PASSWORD)
        if use_pass and not os.environ.get("REDIS_PASSWORD"):
            # 若未显式设置 REDIS_PASSWORD 环境变量，快速探测本机 Redis 是否处于无密码模式（如 redis.windows.conf 默认态）
            try:
                import socket
                with socket.create_connection((self.REDIS_HOST, self.REDIS_PORT), timeout=0.15) as sock:
                    sock.sendall(b"PING\r\n")
                    reply = sock.recv(64)
                    if reply.startswith(b"+PONG"):
                        use_pass = False
            except Exception as _redis_probe_err:
                import logging
                logging.getLogger(__name__).debug("[PipelineConfig] Redis 免密探测跳过: %s", _redis_probe_err)
        auth_part = f":{self.REDIS_PASSWORD}@" if use_pass else ""
        base = f"redis://{auth_part}{self.REDIS_HOST}:{self.REDIS_PORT}"
        if not self.REDIS_URL:
            self.REDIS_URL = f"{base}/0"
        if not self.CELERY_BROKER_URL:
            self.CELERY_BROKER_URL = f"{base}/0"
        if not self.CELERY_RESULT_BACKEND:
            self.CELERY_RESULT_BACKEND = f"{base}/1"

        # 安全边界：只要实际有效绑定地址是 0.0.0.0 / ::（含 HOST / LIZUI_HOST），默认强制开启鉴权，
        # 并持久化 AUTH_SECRET_KEY 供本机前端回环引导，防止重启失效或局域网裸奔。
        effective_host = (os.getenv("LIZUI_HOST") or os.getenv("LZH_BACKEND_HOST") or self.HOST or "127.0.0.1").strip()
        if os.getenv("LIZUI_LAN_SHARE", "").strip() == "1":
            effective_host = "0.0.0.0"
        auth_env = os.getenv("AUTH_ENABLED")
        if effective_host in ("0.0.0.0", "::"):
            if auth_env is None or auth_env.strip().lower() not in ("0", "false", "no"):
                self.AUTH_ENABLED = True
            else:
                import logging
                logging.getLogger(__name__).warning("[Security] 已显式禁用 AUTH_ENABLED 且绑定 %s，局域网设备可直接访问！", effective_host)

        # 破坏性 REST 删除始终校验设备密钥；默认关闭全局鉴权时也要有稳定密钥，
        # 否则重启后旧 token 全部失效。密钥文件与全局鉴权共用。
        if not self.AUTH_SECRET_KEY:
            import secrets
            key_file = Path(__file__).resolve().parents[2] / "data" / ".auth_secret_key"
            try:
                if key_file.is_file():
                    loaded = key_file.read_text(encoding="utf-8").strip()
                    if len(loaded) >= 20:
                        self.AUTH_SECRET_KEY = loaded
            except Exception as exc:
                import logging
                logging.getLogger(__name__).debug("[PipelineConfig] 读取持久化鉴权密钥跳过: %s", exc)
            if not self.AUTH_SECRET_KEY:
                self.AUTH_SECRET_KEY = secrets.token_urlsafe(32)
                try:
                    key_file.parent.mkdir(parents=True, exist_ok=True)
                    key_file.write_text(self.AUTH_SECRET_KEY, encoding="utf-8")
                    os.chmod(key_file, 0o600)
                except Exception as exc:
                    import logging
                    logging.getLogger(__name__).debug("[PipelineConfig] 持久化鉴权密钥跳过: %s", exc)

    # 文件存储
    UPLOAD_DIR: str = "./data/uploads"
    MAX_FILE_SIZE: int = 100 * 1024 * 1024  # 100MB
    ALLOWED_EXTENSIONS: set = {".txt", ".md", ".docx"}

    # LLM 配置
    # PHASE 5-F：endpoint 来自统一 Runtime 配置（model_config.json runtimeConfig → 内置默认值）
    # 此处保留默认值仅作为 Provider 默认端口兜底，业务层应通过 get_runtime_base_url() 读取。
    OLLAMA_BASE_URL: str = "http://127.0.0.1:11434"
    OLLAMA_MODEL: str = "qwen2.5:7b"

    # OpenAI (可选，用于强推理)
    OPENAI_API_KEY: Optional[str] = None
    OPENAI_MODEL: str = "gpt-4o"

    # DeepSeek
    DEEPSEEK_API_KEY: Optional[str] = None

    # OpenRouter
    OPENROUTER_API_KEY: Optional[str] = None

    # MiMo (自定义 Provider)
    MIMO_API_KEY: Optional[str] = None

    # 向量数据库
    CHROMA_DB_PATH: str = "./data/chromadb"

    # 文本处理
    CHUNK_SIZE: int = 500  # 语义块大小
    CHUNK_OVERLAP: int = 50  # 块重叠大小
    SEMANTIC_THRESHOLD: float = 0.7  # 语义相似度阈值

    # 并发配置（针对 200+ 本小说批量分析优化）
    MAX_WORKERS: int = 8   # 最大并行 worker 数（原 4，CPU 密集型任务可提高）
    BATCH_SIZE: int = 20   # 批处理大小（原 10）

    # 梗识别配置
    TROPE_CONFIDENCE_THRESHOLD: float = 0.7  # 梗识别置信度阈值

    # 安全配置
    AUTH_ENABLED: bool = False
    TUNNEL_AUTH_REQUIRED: bool = False
    AUTH_SECRET_KEY: str = ""
    AUTH_SKIP_PATHS: list = ["/health", "/api/health", "/api/health/vram-status", "/api/auth/local-bootstrap", "/docs", "/redoc", "/openapi.json", "/ws/notifications"]

    # 加密密钥（用于 API Key 加密存储）
    SECRET_KEY: str = ""

    # 兼容 .env 中的额外字段（不报错）
    NVIDIA_API_KEY: Optional[str] = None



@lru_cache()
def get_settings() -> Settings:
    """获取配置单例"""
    return Settings()


settings = get_settings()
