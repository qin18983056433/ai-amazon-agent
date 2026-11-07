from collections.abc import Generator

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.db.base import Base

settings = get_settings()
connect_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}
engine = create_engine(settings.database_url, pool_pre_ping=True, connect_args=connect_args)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def init_db() -> None:
    from app.models import model_version  # noqa: F401
    from app.models import email_verification  # noqa: F401
    from app.models import image_history  # noqa: F401
    from app.models import image_template  # noqa: F401
    from app.models import listing_workflow  # noqa: F401
    from app.models import market_research  # noqa: F401
    from app.models import user  # noqa: F401
    from app.models import user_group  # noqa: F401
    from app.models import video_generation  # noqa: F401
    from app.models import image_workspace  # noqa: F401
    from app.models import image_quota  # noqa: F401
    from app.models import product_analytics  # noqa: F401
    from app.models import skill_release  # noqa: F401

    Base.metadata.create_all(bind=engine)
    ensure_user_columns()
    ensure_owner_columns()
    ensure_listing_workflow_columns()
    ensure_image_workspace_columns()
    ensure_image_quota_columns()
    ensure_market_research_skill_columns()


def ensure_user_columns() -> None:
    inspector = inspect(engine)
    if not inspector.has_table("users"):
        return

    columns = {column["name"] for column in inspector.get_columns("users")}

    with engine.begin() as conn:
        if "is_superuser" not in columns:
            if settings.database_url.startswith("sqlite"):
                conn.execute(text("ALTER TABLE users ADD COLUMN is_superuser BOOLEAN NOT NULL DEFAULT 0"))
            else:
                conn.execute(text("ALTER TABLE users ADD COLUMN is_superuser BOOLEAN NOT NULL DEFAULT false"))
        if "permissions_managed" not in columns:
            if settings.database_url.startswith("sqlite"):
                conn.execute(text("ALTER TABLE users ADD COLUMN permissions_managed BOOLEAN NOT NULL DEFAULT 0"))
            else:
                conn.execute(text("ALTER TABLE users ADD COLUMN permissions_managed BOOLEAN NOT NULL DEFAULT false"))
        if "current_session_token" not in columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN current_session_token VARCHAR(512)"))
        if "session_updated_at" not in columns:
            if settings.database_url.startswith("sqlite"):
                conn.execute(text("ALTER TABLE users ADD COLUMN session_updated_at DATETIME"))
            else:
                conn.execute(text("ALTER TABLE users ADD COLUMN session_updated_at TIMESTAMPTZ"))
        if "email" not in columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN email VARCHAR(254)"))
        if "module_permissions_json" not in columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN module_permissions_json TEXT"))
        if "gpt_image_2_monthly_limit" not in columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN gpt_image_2_monthly_limit INTEGER"))
        if "report_person_name" not in columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN report_person_name VARCHAR(128)"))
        if "wecom_user_id" not in columns:
            conn.execute(text("ALTER TABLE users ADD COLUMN wecom_user_id VARCHAR(128)"))
        conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_email_unique ON users (email) WHERE email IS NOT NULL"))
        report_people = {
            'wyx': '王玉轩',
            'yangan': '杨安--钉子',
            'zhangwd': '张维丹',
            'miaozyi': '缪子怡-轮子',
            'xhhh': '谢涵--轮子',
            'pengyou': '彭友--钉子',
            'hyl': '韩亚莉',
        }
        for username, person_name in report_people.items():
            conn.execute(
                text(
                    "UPDATE users SET report_person_name = :person_name "
                    "WHERE lower(username) = :username AND report_person_name IS NULL"
                ),
                {'person_name': person_name, 'username': username},
            )


def ensure_owner_columns() -> None:
    inspector = inspect(engine)
    if inspector.has_table("video_generation_jobs"):
        columns = {column["name"] for column in inspector.get_columns("video_generation_jobs")}
        if "created_by" not in columns:
            with engine.begin() as conn:
                if settings.database_url.startswith("sqlite"):
                    conn.execute(text("ALTER TABLE video_generation_jobs ADD COLUMN created_by INTEGER"))
                else:
                    conn.execute(text("ALTER TABLE video_generation_jobs ADD COLUMN created_by INTEGER"))
    if inspector.has_table("image_templates"):
        columns = {column["name"] for column in inspector.get_columns("image_templates")}
        if "created_by" not in columns:
            with engine.begin() as conn:
                if settings.database_url.startswith("sqlite"):
                    conn.execute(text("ALTER TABLE image_templates ADD COLUMN created_by INTEGER"))
                else:
                    conn.execute(text("ALTER TABLE image_templates ADD COLUMN created_by INTEGER"))
    if inspector.has_table("prompt_templates"):
        columns = {column["name"] for column in inspector.get_columns("prompt_templates")}
        if "created_by" not in columns:
            with engine.begin() as conn:
                if settings.database_url.startswith("sqlite"):
                    conn.execute(text("ALTER TABLE prompt_templates ADD COLUMN created_by INTEGER"))
                else:
                    conn.execute(text("ALTER TABLE prompt_templates ADD COLUMN created_by INTEGER"))
    if inspector.has_table("image_history"):
        columns = {column["name"] for column in inspector.get_columns("image_history")}
        if "created_by" not in columns:
            with engine.begin() as conn:
                if settings.database_url.startswith("sqlite"):
                    conn.execute(text("ALTER TABLE image_history ADD COLUMN created_by INTEGER NOT NULL DEFAULT 1"))
                else:
                    conn.execute(text("ALTER TABLE image_history ADD COLUMN created_by INTEGER NOT NULL DEFAULT 1"))


def ensure_listing_workflow_columns() -> None:
    inspector = inspect(engine)
    if inspector.has_table("listing_workflows"):
        columns = {column["name"] for column in inspector.get_columns("listing_workflows")}
        with engine.begin() as conn:
            if "status" not in columns:
                conn.execute(text("ALTER TABLE listing_workflows ADD COLUMN status VARCHAR(32) NOT NULL DEFAULT 'draft'"))
            if "current_step" not in columns:
                conn.execute(text("ALTER TABLE listing_workflows ADD COLUMN current_step VARCHAR(32) NOT NULL DEFAULT 'basic'"))
            if "market" not in columns:
                conn.execute(text("ALTER TABLE listing_workflows ADD COLUMN market VARCHAR(32) NOT NULL DEFAULT 'US'"))
            if "created_by" not in columns:
                conn.execute(text("ALTER TABLE listing_workflows ADD COLUMN created_by INTEGER NOT NULL DEFAULT 1"))
    if inspector.has_table("listing_workflow_steps"):
        columns = {column["name"] for column in inspector.get_columns("listing_workflow_steps")}
        with engine.begin() as conn:
            if "status" not in columns:
                conn.execute(text("ALTER TABLE listing_workflow_steps ADD COLUMN status VARCHAR(32) NOT NULL DEFAULT 'pending'"))


def ensure_image_workspace_columns() -> None:
    inspector = inspect(engine)
    if inspector.has_table("image_jobs"):
        columns = {column["name"] for column in inspector.get_columns("image_jobs")}
        with engine.begin() as conn:
            if "task_id_primary" not in columns:
                conn.execute(text("ALTER TABLE image_jobs ADD COLUMN task_id_primary VARCHAR(128)"))
            if "task_id_fallback" not in columns:
                conn.execute(text("ALTER TABLE image_jobs ADD COLUMN task_id_fallback VARCHAR(128)"))
            if "error_message" not in columns:
                conn.execute(text("ALTER TABLE image_jobs ADD COLUMN error_message TEXT"))
            if "operation" not in columns:
                conn.execute(text("ALTER TABLE image_jobs ADD COLUMN operation VARCHAR(32) NOT NULL DEFAULT 'generate'"))
            if "mask_image_url" not in columns:
                conn.execute(text("ALTER TABLE image_jobs ADD COLUMN mask_image_url VARCHAR(2048)"))
            if "nas_archived" not in columns:
                if settings.database_url.startswith("sqlite"):
                    conn.execute(text("ALTER TABLE image_jobs ADD COLUMN nas_archived BOOLEAN NOT NULL DEFAULT 0"))
                else:
                    conn.execute(text("ALTER TABLE image_jobs ADD COLUMN nas_archived BOOLEAN NOT NULL DEFAULT false"))
            if "nas_archive_status" not in columns:
                conn.execute(text("ALTER TABLE image_jobs ADD COLUMN nas_archive_status VARCHAR(32) NOT NULL DEFAULT 'pending'"))
            if "nas_archive_path" not in columns:
                conn.execute(text("ALTER TABLE image_jobs ADD COLUMN nas_archive_path VARCHAR(512)"))
            if "nas_archive_error" not in columns:
                conn.execute(text("ALTER TABLE image_jobs ADD COLUMN nas_archive_error TEXT"))
            if "nas_archive_retry_count" not in columns:
                conn.execute(text("ALTER TABLE image_jobs ADD COLUMN nas_archive_retry_count INTEGER NOT NULL DEFAULT 0"))


def ensure_image_quota_columns() -> None:
    inspector = inspect(engine)
    if not inspector.has_table('image_quota_usage'):
        return
    columns = {column['name'] for column in inspector.get_columns('image_quota_usage')}
    if 'counting_mode' not in columns:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE image_quota_usage ADD COLUMN counting_mode VARCHAR(16) NOT NULL DEFAULT 'requests'"))


def ensure_market_research_skill_columns() -> None:
    inspector = inspect(engine)
    if not inspector.has_table('market_research_jobs'):
        return
    columns = {column['name'] for column in inspector.get_columns('market_research_jobs')}
    additions = {
        'skill_name': 'VARCHAR(128)',
        'skill_version': 'VARCHAR(128)',
        'skill_sha256': 'VARCHAR(64)',
    }
    with engine.begin() as conn:
        for name, sql_type in additions.items():
            if name not in columns:
                conn.execute(text(f'ALTER TABLE market_research_jobs ADD COLUMN {name} {sql_type}'))


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
