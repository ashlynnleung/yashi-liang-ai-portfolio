# config.py
"""
项目配置中心。

所有环境变量集中在此读取，其他模块通过 `from config import settings` 使用。

优先级：环境变量 > .env 文件 > 类字段默认值

用法：
    from config import settings
    print(settings.database_url)
    print(settings.llm_model)
"""
from functools import lru_cache
from typing import Optional

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """项目全局配置。

    字段命名约定：
    - Python 侧用小写 + 下划线（如 database_url）
    - 环境变量用大写 + 下划线（如 DATABASE_URL）
    - pydantic-settings 自动做大小写不敏感映射
    """
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ============================================
    # 1. Database
    # ============================================
    database_url: str = Field(
        ...,
        description="PostgreSQL 连接字符串，含 pgvector 扩展",
    )
    db_pool_min_size: int = Field(2, ge=1, le=50)
    db_pool_max_size: int = Field(10, ge=1, le=100)

    # ============================================
    # 2. LLM (通用，支持 Ollama / OpenAI / DeepSeek / ...)
    # ============================================
    llm_base_url: str = Field(
        "http://localhost:11434/v1/",
        description="LLM 服务地址。Ollama 本地 / OpenAI / DeepSeek / 智谱 / 通义 等",
    )
    llm_api_key: str = Field(
        "ollama",
        description="LLM API key。Ollama 本地可填任意值",
    )
    llm_model: str = Field(
        "gemma3:1b",
        description="模型名。如 gemma3:4b / gpt-4o-mini / deepseek-chat / glm-4-flash）",
    )
    llm_model_heavy: str = Field("qwen3:4b")
    llm_temperature: float = Field(0.0, ge=0.0, le=2.0)
    llm_max_tokens: int = Field(2000, ge=1, le=32000)
    llm_timeout_seconds: int = Field(120, ge=1)

    # ============================================
    # 3. Embedding
    # ============================================
    embedding_model: str = Field(
        "nomic-embed-text",
        description="嵌入模型名",
    )
    embedding_dim: int = Field(768, description="向量维度，须与数据库一致")
    embedding_base_url: Optional[str] = Field(
        None,
        description="嵌入服务地址；None 时用 Ollama 的 base_url",
    )
    embedding_api_key: Optional[str] = None

    # ============================================
    # 4. OCR
    # ============================================
    ocr_llm_fallback: bool = Field(
        False,
        description="OCR 规则提取失败时是否启用 LLM 兜底",
    )
    pdf_ocr_dpi: int = Field(200, ge=72, le=600)
    pdf_text_min_chars: int = Field(
        50,
        ge=0,
        description="PDF 文本层少于该字符数时，触发 OCR",
    )

    # ============================================
    # 5. Knowledge Base
    # ============================================
    knowledge_sources_dir: str = Field("knowledge/sources")
    chunk_size: int = Field(500, ge=50, le=5000)
    chunk_overlap: int = Field(50, ge=0, le=500)
    retrieval_top_k: int = Field(5, ge=1, le=50)
    retrieval_min_similarity: float = Field(0.5, ge=0.0, le=1.0)


    # ============================================
    # 5.5 Agent 3（Consultant）阈值
    # ============================================
    agent3_evidence_sufficient: float = Field(
        0.65,
        ge=0.0,
        le=1.0,
        description="证据充分阈值：best_sim >= 此值直接作答",
    )
    agent3_evidence_moderate: float = Field(
        0.55,
        ge=0.0,
        le=1.0,
        description="证据中等阈值：作答 + 提示'基于通用指南'",
    )
    agent3_evidence_low: float = Field(
        0.50,
        ge=0.0,
        le=1.0,
        description="证据偏低阈值：只给高危 warning",
    )
    agent3_max_clarification_rounds: int = Field(
        2,
        ge=1,
        le=5,
        description="最大追问轮数（PRD 待确认事项 3）",
    )
    agent3_max_retrieved_chunks: int = Field(
        10,
        ge=1,
        le=20,
        description="每次检索返回的最大 chunk 数",
    )
    agent3_max_context_chars: int = Field(
        6000,
        ge=1000,
        le=30000,
        description="喂给 LLM 的 evidence 总字符上限",
    )
    agent3_required_info_mode: str = Field("hybrid")
    agent3_use_llm_clarification: bool = Field(True)

    # ============================================
    # 6. Pending Updates
    # ============================================
    pending_update_ttl_minutes: int = Field(30, ge=1, le=1440)
    pending_reminder_interval_minutes: int = Field(10, ge=1, le=1440)

    # ============================================
    # 6.5 Role access for the clinician / auditor APIs (demo-grade, not real authentication)
    # ============================================
    clinician_token: Optional[str] = Field(
        None, description="Bearer token for /clinician/*. Unset => those endpoints refuse (fail closed)."
    )
    auditor_token: Optional[str] = Field(
        None, description="Bearer token for /audit/*. Unset => those endpoints refuse (fail closed)."
    )
    demo_autologin: bool = Field(
        False,
        description="DEMO ONLY. When true, requests from this computer (loopback) may fetch the clinician/auditor "
                    "tokens and create demo patients through /demo/*. Turn off after the demo.",
    )
    patient_auth: bool = Field(
        True,
        description="Patients must be logged in (a session cookie) and only reach their own data. Off only for the automated tests.",
    )
    session_secret: str = Field(
        "",
        description="Secret that signs the patient session cookie. Empty = a random one per server start (everyone is logged out on restart).",
    )
    role_split: bool = Field(
        True,
        description="Serve the patient, clinician and auditor sites on separate host names and keep each one's endpoints out of the others. "
                    "Off only for the automated tests.",
    )
    debug_routes: bool = Field(False, description="Developer pages and endpoints (/docs, /agent/run ...). Off in normal use.")
    pseudonym_salt: str = Field(
        "reprojourney-dev-salt",
        description="Salt for the pseudonymous patient id sent to clinicians. Change outside development.",
    )

    # ============================================
    # 7. App
    # ============================================
    log_level: str = Field("INFO")
    env: str = Field("dev", description="dev / staging / prod")
    app_version: str = Field("v1.0")

    # ============================================
    # Validators
    # ============================================
    @field_validator("log_level")
    @classmethod
    def _validate_log_level(cls, v: str) -> str:
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        v_upper = v.upper()
        if v_upper not in allowed:
            raise ValueError(f"log_level must be one of {allowed}, got {v}")
        return v_upper

    @field_validator("env")
    @classmethod
    def _validate_env(cls, v: str) -> str:
        allowed = {"dev", "staging", "prod", "test"}
        if v not in allowed:
            raise ValueError(f"env must be one of {allowed}, got {v}")
        return v

    # ============================================
    # 派生属性
    # ============================================
    @property
    def is_dev(self) -> bool:
        return self.env in {"dev", "test"}

    @property
    def is_prod(self) -> bool:
        return self.env == "prod"

    @property
    def effective_embedding_base_url(self) -> str:
        """嵌入服务地址：显式配置优先，否则复用 Ollama。"""
        return self.embedding_base_url or self.llm_base_url

    @property
    def effective_embedding_api_key(self) -> str:
        return self.embedding_api_key or self.llm_api_key


# ============================================
# 单例：全局唯一 settings 实例
# ============================================
@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """获取全局 Settings 单例（缓存，只初始化一次）。"""
    return Settings()


# 模块级单例，便于 `from config import settings`
settings = get_settings()