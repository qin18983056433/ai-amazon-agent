from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.rag_session import get_rag_db
from app.models.review_rag import ReviewChunk, ReviewDocument
from app.models.user import User
from app.services.review_rag import embedder
from app.services.review_rag.bridge import ingest_from_review_file
from app.services.review_rag.ingest import IngestResult, ingest_reviews, reembed_pending
from app.services.review_rag.search import SearchHit, SearchRequest, search_reviews

router = APIRouter(prefix="/review-rag", tags=["review-rag"])


class IngestItem(BaseModel):
    source_review_id: str | None = None
    parent_asin: str | None = None
    asin: str
    review_title: str | None = None
    review_body: str
    review_rating: float | None = None
    review_date: str | None = None
    verified_purchase: bool | None = None
    raw_payload: dict | None = None
    market: str | None = None


class IngestRequest(BaseModel):
    source_name: str = Field(min_length=1)
    source_version: str | None = None
    batch_id: str | None = None
    job_id: str | None = None
    asin_scope: str | None = None
    workspace_id: str | None = None
    embed: bool = True
    reviews: list[IngestItem] = Field(min_length=1)


class IngestResponse(BaseModel):
    raw_count: int
    inserted_count: int
    duplicate_count: int
    updated_count: int
    error_count: int
    embedded_count: int
    embed_failed_count: int
    errors: list[str]


class SearchRequestModel(BaseModel):
    query: str = Field(min_length=1)
    asin: str | None = None
    parent_asin: str | None = None
    market: str | None = None
    date_from: str | None = None
    date_to: str | None = None
    workspace_id: str | None = None
    keyword_top: int = 50
    vector_top: int = 50
    final_top: int = 100
    min_rating: float | None = None


class SearchHitModel(BaseModel):
    review_id: int
    asin: str
    parent_asin: str | None
    review_title: str | None
    review_body: str
    review_rating: float | None
    review_date: str | None
    score: float


class SearchResponse(BaseModel):
    total: int
    hits: list[SearchHitModel]


class StatusResponse(BaseModel):
    embedding_enabled: bool
    embedding_endpoint: str
    embedding_model: str
    embedding_dim: int
    embedding_storage_dim: int
    pgvector_available: bool
    review_count: int
    # 去重后的真实评论数（视图 review_documents_dedup）：同一评论挂多个 ASIN 时只算一次
    unique_review_count: int = 0
    chunk_count: int
    chunk_ready: int
    chunk_failed: int


def _pgvector_available(db: Session) -> bool:
    try:
        row = db.execute(
            text("SELECT count(*) FROM pg_extension WHERE extname='vector'")
        ).scalar_one()
        return int(row) > 0
    except Exception:  # noqa: BLE001
        return False


@router.post("/ingest", response_model=IngestResponse)
def ingest(
    body: IngestRequest,
    db: Annotated[Session, Depends(get_rag_db)],
    current: Annotated[User, Depends(get_current_user)],
) -> IngestResponse:
    result: IngestResult = ingest_reviews(
        db,
        [r.model_dump() for r in body.reviews],
        source_name=body.source_name,
        source_version=body.source_version,
        batch_id=body.batch_id,
        job_id=body.job_id,
        asin_scope=body.asin_scope,
        workspace_id=body.workspace_id or str(current.id),
        embed=body.embed,
    )
    db.commit()
    return IngestResponse(
        raw_count=result.raw_count,
        inserted_count=result.inserted_count,
        duplicate_count=result.duplicate_count,
        updated_count=result.updated_count,
        error_count=result.error_count,
        embedded_count=result.embedded_count,
        embed_failed_count=result.embed_failed_count,
        errors=result.errors,
    )


@router.post("/search", response_model=SearchResponse)
def search(
    body: SearchRequestModel,
    db: Annotated[Session, Depends(get_rag_db)],
    current: Annotated[User, Depends(get_current_user)],
) -> SearchResponse:
    req = SearchRequest(
        query=body.query,
        asin=body.asin,
        parent_asin=body.parent_asin,
        market=body.market,
        date_from=body.date_from,
        date_to=body.date_to,
        workspace_id=body.workspace_id or str(current.id),
        keyword_top=body.keyword_top,
        vector_top=body.vector_top,
        final_top=body.final_top,
        min_rating=body.min_rating,
    )
    hits: list[SearchHit] = search_reviews(db, req)
    return SearchResponse(
        total=len(hits),
        hits=[
            SearchHitModel(
                review_id=h.review_id,
                asin=h.asin,
                parent_asin=h.parent_asin,
                review_title=h.review_title,
                review_body=h.review_body,
                review_rating=float(h.review_rating) if h.review_rating is not None else None,
                review_date=str(h.review_date) if h.review_date else None,
                score=round(h.score, 4),
            )
            for h in hits
        ],
    )


class ReembedResponse(BaseModel):
    scanned: int = 0
    ready: int = 0
    failed: int = 0
    skipped: bool = False
    reason: str | None = None


@router.post("/reembed", response_model=ReembedResponse)
def reembed_pending_chunks(
    db: Annotated[Session, Depends(get_rag_db)],
    current: Annotated[User, Depends(get_current_user)],
    asin: str | None = None,
    limit: int = 200,
) -> ReembedResponse:
    """给 embedding 未就绪的 chunk 补向量（embedding 服务恢复后调用，可只补某个 ASIN）。"""
    del current  # 认证即授权；数据范围由 asin 参数限定
    result = reembed_pending(db, asin=asin, limit=limit)
    return ReembedResponse(**result)


@router.get("/status", response_model=StatusResponse)
def status(
    db: Annotated[Session, Depends(get_rag_db)],
    current: Annotated[User, Depends(get_current_user)],
) -> StatusResponse:
    def safe_count(q) -> int:
        try:
            return int(db.execute(q).scalar_one())
        except Exception:  # noqa: BLE001  表未建时返回 0，不报 500
            return 0

    review_count = safe_count(select(func.count()).select_from(ReviewDocument))
    # 去重口径：review_count 是"按 ASIN 的行数"（同一评论挂多 ASIN 会重复），
    # unique_review_count 才是"实际不同评论数"，跨 ASIN 统计请看这个
    from sqlalchemy import text as _text  # 局部导入，避免动模块级 import
    unique_review_count = safe_count(_text("select count(*) from review_documents_dedup"))
    chunk_count = safe_count(select(func.count()).select_from(ReviewChunk))
    chunk_ready = safe_count(
        select(func.count()).select_from(ReviewChunk).where(ReviewChunk.embedding_status == "ready")
    )
    chunk_failed = safe_count(
        select(func.count()).select_from(ReviewChunk).where(ReviewChunk.embedding_status == "failed")
    )
    settings = embedder._settings()
    return StatusResponse(
        embedding_enabled=settings.review_rag_embedding_enabled,
        embedding_endpoint=settings.review_rag_embedding_endpoint,
        embedding_model=settings.review_rag_embedding_model,
        embedding_dim=settings.review_rag_embedding_dim,
        embedding_storage_dim=settings.review_rag_storage_dim,
        pgvector_available=_pgvector_available(db),
        review_count=int(review_count),
        unique_review_count=int(unique_review_count),
        chunk_count=int(chunk_count),
        chunk_ready=int(chunk_ready),
        chunk_failed=int(chunk_failed),
    )


class IngestFileResponse(BaseModel):
    filename: str
    parsed_rows: int
    parsable_rows: int
    inserted_count: int
    duplicate_count: int
    embedded_count: int
    error_count: int


@router.post("/ingest-file", response_model=IngestFileResponse)
def ingest_file(
    db: Annotated[Session, Depends(get_rag_db)],
    current: Annotated[User, Depends(get_current_user)],
    file: Annotated[UploadFile, File(description="评论文件，支持 .xlsx / .csv")],
    source_name: Annotated[str, Form(min_length=1)],
    source_version: Annotated[str | None, Form()] = None,
    asin_fallback: Annotated[str, Form()] = "",
    embed: Annotated[bool, Form()] = True,
) -> IngestFileResponse:
    """手动上传评论文件入库（xlsx/csv 解析后写入 RAG 知识库）。"""
    data = file.file.read()
    try:
        result = ingest_from_review_file(
            db,
            filename=file.filename or "upload",
            data=data,
            source_name=source_name,
            source_version=source_version,
            asin_fallback=asin_fallback,
            embed=embed,
            workspace_id=str(current.id),
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return IngestFileResponse(
        filename=file.filename or "upload",
        parsed_rows=result["parsed_rows"],
        parsable_rows=result["parsable_rows"],
        inserted_count=result["inserted_count"],
        duplicate_count=result["duplicate_count"],
        embedded_count=result["embedded_count"],
        error_count=result["error_count"],
    )
