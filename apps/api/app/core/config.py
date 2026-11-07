from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Read-only model-host telemetry; never used to load/unload models.
    compute_metrics_url: str = ""
    compute_metrics_token: str = ""
    compute_metrics_token_file: str = ""
    compute_monitor_timeout_seconds: float = 3.0
    compute_monitor_cache_seconds: float = 10.0
    # Public official metadata only. Never download weights or change routing.
    model_version_checks_enabled: bool = True
    model_version_http_timeout_seconds: float = 8.0

    database_url: str = "postgresql://agent:agent_dev_change_me@127.0.0.1:5432/amazon_agent"
    secret_key: str = "dev-only-change-in-production"
    access_token_expire_minutes: int = 60 * 24 * 7
    cors_origins: str = "http://127.0.0.1:5173,http://localhost:5173,http://0.0.0.0:5173,http://192.168.10.80:5173"

    teable_base_url: str = "http://192.168.10.19:3000"
    teable_api_key: str = ""

    # 邮箱验证码登录（SMTP）
    smtp_host: str = ""
    smtp_port: int = 465
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from_email: str = ""
    smtp_use_ssl: bool = True
    smtp_use_starttls: bool = False
    email_code_expire_minutes: int = 10
    email_code_cooldown_seconds: int = 60
    email_code_daily_limit: int = 10

    # 评论分析任务邮件推送（复用上面的 SMTP；收件人取任务发起人的 user.email）
    email_notify_enabled: bool = True
    email_notify_statuses: str = "completed,completed_partial,failed"

    reports_service_base_url: str = "http://192.168.10.19:8001"
    reports_service_timeout_seconds: int = 60

    # ---- 市场调研 ----
    market_research_timeout_seconds: int = 1800
    # Selection jobs use the existing Hermes /runs API, not a long-lived POST.
    market_research_async_runs_enabled: bool = True
    market_research_artifact_dir: str = "./data/market-research"
    market_research_upload_dir: str = "./data/market-research/uploads"
    market_research_hermes_upload_dir: str = ""
    market_research_hermes_artifact_dir: str = "/home/leping/.hermes/artifacts"
    market_research_artifact_mirror_dir: str = ""
    market_research_cos_enabled: bool = False
    market_research_cos_service_base_url: str = "http://192.168.10.12:8899"
    market_research_cos_internal_token: str = ""
    market_research_cos_url_ttl_seconds: int = 7200
    market_research_cos_request_timeout_seconds: int = 180
    market_research_cos_trust_env_proxy: bool = False

    # ---- 评论分析 COS 归档 ----
    review_cos_enabled: bool = True
    review_cos_prefix: str = "review-intelligence"
    review_cos_include_structured_json: bool = False
    review_cos_retention_days: int = 365
    review_cos_cleanup_interval_seconds: int = 86400

    hermes_agent_base_url: str = "http://192.168.10.19:8642/v1"
    hermes_agent_api_key: str = ""
    hermes_agent_model: str = "hermes-agent"
    hermes_agent_timeout_seconds: int = 300
    # 本机 Hermes 会话库（run 状态只在网关内存里，网关重启后靠它找回已产出的回答）
    hermes_state_db_path: str = ""
    # 单题采集多久没有任何进展才算卡死（真实问答常跑 5~45 分钟，不能按总时长掐）
    review_intelligence_alex_idle_timeout_seconds: int = 240

    image_agent_base_url: str = "https://api.ephone.ai/v1"
    image_agent_api_key: str = ""
    image_agent_model: str = "image-agent"
    image_agent_timeout_seconds: int = 600
    flux2_timeout_seconds: int = 1800
    image_agent_poll_timeout_seconds: int = 300
    image_agent_poll_interval_seconds: int = 5
    image_agent_poll_max_attempts: int = 180
    image_agent_total_wait_timeout_seconds: int = 900
    minimax_h3_timeout_seconds: int = 60

    review_intelligence_workspace: str = "data/review-intelligence"
    review_intelligence_skill_root: str = ""
    review_intelligence_python: str = ""
    review_intelligence_node: str = "node"
    review_intelligence_node_modules: str = ""
    review_intelligence_model_endpoint: str = "http://192.168.10.14:11434/api/chat"
    review_intelligence_model_id: str = "qwen3.8:27b"
    review_intelligence_model_version: str = "local"
    review_intelligence_prompt_version: str = "extract-v24"
    # 画像的「使用地点/使用时刻」组名合并阈值（向量相似度；越大越保守）
    review_intelligence_profile_merge_threshold: float = 0.75
    review_intelligence_persona_merge_threshold: float = 0.82
    # 使用地点单独用更高阈值（0.75 会把「花园」并进「户外」）
    review_intelligence_location_merge_threshold: float = 0.82
    # 购买动机单独用更低阈值（正反说法更远，实测 0.73）
    review_intelligence_motive_merge_threshold: float = 0.73
    review_intelligence_enable_model: bool = True
    review_intelligence_executor: str = "local_skill_worker"
    review_intelligence_codex_command: str = "codex.cmd"
    review_intelligence_local_job_limit: int = 1
    # One active task per remote provider account prevents separate jobs from
    # multiplying the in-job model concurrency and triggering shared 429 limits.
    review_intelligence_deepseek_job_limit: int = 1
    review_intelligence_cloud_job_limit: int = 1
    review_intelligence_total_job_limit: int = 2
    review_intelligence_queue_poll_seconds: float = 1.0
    review_intelligence_average_job_minutes: int = 20
    # ---- 评论分析 RAG 知识库（pgvector 向量检索）----
    # 独立库 URL：留空则回退主库 database_url。生产可指向带 pgvector 的库。
    review_rag_database_url: str = ""
    review_rag_embedding_enabled: bool = True
    # 向量库优先当评论缓存：库里已有该 ASIN 的评论时，直接用它并跳过 MCP 抓取。
    # 关闭方式：REVIEW_RAG_PREFER_VECTOR_STORE=false
    review_rag_prefer_vector_store: bool = True
    # 向量库缓存下限：没有历史抓取记录时，库里条数低于该值就不当作缓存命中（避免只存了几条就跳过 MCP 导致覆盖偏少）
    review_rag_cache_min_rows: int = 20
    review_rag_embedding_endpoint: str = "http://192.168.10.14:11434"
    review_rag_embedding_model: str = "qwen3-embedding:latest"
    # qwen3-embedding:latest 实际输出 4096 维；建表脚本据此动态替换 vector(n)
    review_rag_embedding_dim: int = 4096
    # 存库/索引维度：4096 超出 pgvector halfvec HNSW 的 4000 上限
    review_rag_storage_dim: int = 4000
    review_rag_embedding_timeout_seconds: int = 60

    review_intelligence_hermes_rescue_enabled: bool = True
    # Normal Skill stages use deterministic checks without spending Hermes tokens.
    # Enable only for diagnostics; production defaults to exception-triggered rescue.
    review_intelligence_hermes_stage_supervision_enabled: bool = False
    review_intelligence_hermes_rescue_max_attempts: int = 2
    review_intelligence_hermes_partial_threshold: float = 0.3
    review_intelligence_dispatch_stale_seconds: int = 600
    review_intelligence_worker_stale_seconds: int = 3600
    # 企业微信自建应用通知（评论分析状态与结果摘要）
    wecom_notify_enabled: bool = False
    wecom_corp_id: str = ""
    wecom_agent_id: str = ""
    wecom_corp_secret: str = ""
    wecom_notify_statuses: str = "completed,failed"
    wecom_web_base_url: str = ""
    wecom_timeout_seconds: int = 8
    review_intelligence_alex_auto_enabled: bool = True
    review_intelligence_alex_resume_on_startup: bool = False
    review_intelligence_alex_skill_root: str = "skills/amazon-alexa-qa"
    # Skill 管理相关
    skill_catalog_root: str = ""
    skill_management_root: str = "./data/skill-management"
    skill_manager_base_url: str = "http://hermes-skill-manager:8787"
    skill_manager_internal_token: str = ""
    skill_manager_timeout_seconds: int = 120
    skill_git_sync_enabled: bool = False
    skill_git_github_token: str = ""
    skill_git_repository: str = "amazonAgent/leping"
    skill_git_base_branch: str = "main"
    sellersprite_mcp_url: str = ""
    xydc_mcp_url: str = ""
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com/v1/chat/completions"
    deepseek_model_id: str = "deepseek-v4-pro"
    deepseek_flash_model_id: str = "deepseek-flash"
    ephone_api_key: str = ""
    ephone_base_url: str = "https://api.ephone.ai/v1/chat/completions"
    ephone_model_id: str = "gpt-6.1-sol"
    # Preserve the production extraction setting when rebuilding from Git.
    ephone_extraction_reasoning_effort: str = "low"
    ephone_reasoning_effort: str = "medium"
    deepseek_pro_reasoning_effort: str = ""

    image_upload_base_url: str = "http://192.168.10.12:8899"
    image_upload_timeout_seconds: int = 120
    image_direct_upload_enabled: bool = True
    image_direct_upload_ttl_seconds: int = 600
    image_direct_upload_max_size_mb: int = 20

    nas_archive_enabled: bool = True
    nas_archive_root_path: str = r"\\192.168.10.98\AI视觉"
    nas_archive_timeout_seconds: int = 60

    comfyui_base_url: str = "http://192.168.10.14:8000"
    comfyui_timeout_seconds: int = 120

    @property
    def teable_base_url_stripped(self) -> str:
        return self.teable_base_url.rstrip("/")

    @property
    def hermes_agent_base_url_stripped(self) -> str:
        return self.hermes_agent_base_url.rstrip("/")

    @property
    def comfyui_base_url_stripped(self) -> str:
        return self.comfyui_base_url.rstrip("/")

    @property
    def reports_service_base_url_stripped(self) -> str:
        return self.reports_service_base_url.rstrip("/")

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
