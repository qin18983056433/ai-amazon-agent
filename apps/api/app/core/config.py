from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "postgresql://agent:agent_dev_change_me@127.0.0.1:5432/amazon_agent"
    secret_key: str = "dev-only-change-in-production"
    access_token_expire_minutes: int = 60 * 24 * 7
    cors_origins: str = "http://127.0.0.1:5173,http://localhost:5173,http://0.0.0.0:5173"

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

    reports_service_base_url: str = "http://192.168.10.19:8001"
    reports_service_timeout_seconds: int = 60

    teable_base_url: str = "http://192.168.10.19:3000"
    teable_api_key: str = ""

    hermes_agent_base_url: str = "http://192.168.10.19:8642/v1"
    hermes_agent_api_key: str = ""
    hermes_agent_model: str = "hermes-agent"
    hermes_agent_timeout_seconds: int = 300
    market_research_timeout_seconds: int = 1800
    # Selection jobs use the existing Hermes /runs API, not a long-lived POST.
    market_research_async_runs_enabled: bool = True
    market_research_artifact_dir: str = './data/market-research'
    market_research_upload_dir: str = './data/market-research/uploads'
    market_research_hermes_upload_dir: str = ''
    market_research_hermes_artifact_dir: str = '/home/leping/.hermes/artifacts'
    market_research_artifact_mirror_dir: str = ''
    market_research_cos_enabled: bool = False
    market_research_cos_service_base_url: str = 'http://192.168.10.12:8899'
    market_research_cos_internal_token: str = ''
    market_research_cos_url_ttl_seconds: int = 7200
    market_research_cos_request_timeout_seconds: int = 180
    market_research_cos_trust_env_proxy: bool = False
    skill_catalog_root: str = ''
    skill_management_root: str = './data/skill-management'
    skill_manager_base_url: str = 'http://hermes-skill-manager:8787'
    skill_manager_internal_token: str = ''
    skill_manager_timeout_seconds: int = 120
    skill_git_sync_enabled: bool = False
    skill_git_github_token: str = ''
    skill_git_repository: str = 'amazonAgent/leping'
    skill_git_base_branch: str = 'main'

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

    image_upload_base_url: str = "http://127.0.0.1:8899"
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
