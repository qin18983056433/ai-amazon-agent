from __future__ import annotations

import hashlib
import logging
import mimetypes
import os
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from urllib.parse import quote

import requests
from fastapi import FastAPI, File, Form, Header, HTTPException, Query, UploadFile
from qcloud_cos import CosConfig, CosS3Client
from pydantic import BaseModel, Field


SECRET_ID = os.getenv("TENCENT_COS_SECRET_ID", "").strip()
SECRET_KEY = os.getenv("TENCENT_COS_SECRET_KEY", "").strip()
REGION = os.getenv("TENCENT_COS_REGION", "ap-guangzhou").strip()
BUCKET = os.getenv("TENCENT_COS_BUCKET", "").strip()
PUBLIC_BASE_URL = os.getenv("TENCENT_COS_PUBLIC_BASE_URL", "").strip().rstrip("/")
UPLOAD_PREFIX = os.getenv("UPLOAD_PREFIX", "input-images").strip().strip("/")
MAX_FILE_SIZE_MB = int(os.getenv("MAX_FILE_SIZE_MB", "20"))
COS_UPLOAD_RETRY_COUNT = max(1, int(os.getenv("COS_UPLOAD_RETRY_COUNT", "3")))
COS_UPLOAD_RETRY_BACKOFF_MS = max(100, int(os.getenv("COS_UPLOAD_RETRY_BACKOFF_MS", "500")))
COS_VERIFY_TIMEOUT_SECONDS = float(os.getenv("COS_VERIFY_TIMEOUT_SECONDS", "8"))
COS_HEAD_RETRY_COUNT = max(1, int(os.getenv("COS_HEAD_RETRY_COUNT", "3")))
VERIFY_PUBLIC_URL = os.getenv("VERIFY_PUBLIC_URL", "true").strip().lower() in {"1", "true", "yes", "on"}
INTERNAL_API_TOKEN = os.getenv("INTERNAL_API_TOKEN", "").strip()
MARKET_RESEARCH_COS_BUCKET = os.getenv("MARKET_RESEARCH_COS_BUCKET", "").strip()
MARKET_RESEARCH_COS_PREFIX = os.getenv("MARKET_RESEARCH_COS_PREFIX", "market-research").strip().strip("/")
MARKET_RESEARCH_SIGNED_URL_MAX_TTL_SECONDS = max(
    300, min(86400, int(os.getenv("MARKET_RESEARCH_SIGNED_URL_MAX_TTL_SECONDS", "7200")))
)
MARKET_RESEARCH_VERIFY_MAX_SIZE_MB = max(1, int(os.getenv("MARKET_RESEARCH_VERIFY_MAX_SIZE_MB", "50")))
REVIEW_COS_PREFIX = os.getenv("REVIEW_COS_PREFIX", "review-intelligence").strip().strip("/")
REVIEW_VERIFY_MAX_SIZE_MB = max(1, int(os.getenv("REVIEW_VERIFY_MAX_SIZE_MB", "200")))

if not SECRET_ID or not SECRET_KEY:
    raise RuntimeError("TENCENT_COS_SECRET_ID and TENCENT_COS_SECRET_KEY are required")
if not BUCKET or not PUBLIC_BASE_URL:
    raise RuntimeError("TENCENT_COS_BUCKET and TENCENT_COS_PUBLIC_BASE_URL are required")

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").upper())
logger = logging.getLogger("cos-upload-service")

COS_OUTBOUND_PROXY = os.getenv("COS_OUTBOUND_PROXY", "").strip()


def _build_cos_session() -> requests.Session:
    session = requests.Session()
    # Windows 的全局代理（WinINET/注册表）会被 requests 自动读取，
    # 部分本地代理转发 COS 时会截断 TLS，表现为 SSL: UNEXPECTED_EOF_WHILE_READING。
    session.trust_env = False
    if COS_OUTBOUND_PROXY:
        session.proxies = {"http": COS_OUTBOUND_PROXY, "https": COS_OUTBOUND_PROXY}
    adapter = requests.adapters.HTTPAdapter(pool_connections=10, pool_maxsize=10, max_retries=2)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


client = CosS3Client(
    CosConfig(Region=REGION, SecretId=SECRET_ID, SecretKey=SECRET_KEY, Scheme="https"),
    session=_build_cos_session(),
)
app = FastAPI(title="COS Upload Service", version="1.3.1")


class ArtifactPresignItem(BaseModel):
    id: str = Field(..., min_length=1, max_length=128)
    object_key: str = Field(..., min_length=1, max_length=1024)
    method: str
    content_type: str | None = Field(default=None, max_length=255)
    filename: str | None = Field(default=None, max_length=255)


class ArtifactPresignRequest(BaseModel):
    expires_seconds: int = Field(default=7200, ge=300, le=86400)
    items: list[ArtifactPresignItem] = Field(..., min_length=1, max_length=20)


class ArtifactVerifyItem(BaseModel):
    object_key: str = Field(..., min_length=1, max_length=1024)
    size_bytes: int = Field(..., gt=0)
    sha256: str = Field(..., pattern=r"^[0-9a-f]{64}$")


class ArtifactVerifyRequest(BaseModel):
    items: list[ArtifactVerifyItem] = Field(..., min_length=1, max_length=10)


class ReviewDeleteRequest(BaseModel):
    object_keys: list[str] = Field(..., min_length=1, max_length=50)


class ImagePresignRequest(BaseModel):
    filename: str = Field(..., min_length=1, max_length=255)
    content_type: str = Field(..., min_length=1, max_length=255)
    size_bytes: int = Field(..., gt=0)
    expires_seconds: int = Field(default=600, ge=60, le=1800)


class ImageVerifyRequest(BaseModel):
    object_key: str = Field(..., min_length=1, max_length=1024)
    size_bytes: int = Field(..., gt=0)
    content_type: str = Field(..., min_length=1, max_length=255)


def _require_internal_token(authorization: str | None) -> None:
    if not INTERNAL_API_TOKEN:
        raise HTTPException(status_code=503, detail="internal API is not configured")
    if authorization != f"Bearer {INTERNAL_API_TOKEN}":
        raise HTTPException(status_code=401, detail="invalid internal service credential")


def _require_internal_api(authorization: str | None) -> None:
    _require_internal_token(authorization)
    if not MARKET_RESEARCH_COS_BUCKET:
        raise HTTPException(status_code=503, detail="private market research COS bucket is not configured")
    # 允许与图片桶共用同一个私有桶，但必须使用独立前缀，避免报告落进图片目录。
    if MARKET_RESEARCH_COS_BUCKET == BUCKET and MARKET_RESEARCH_COS_PREFIX == UPLOAD_PREFIX:
        raise HTTPException(status_code=503, detail="market research prefix must differ from the image prefix")


def _validate_market_research_key(object_key: str) -> str:
    key = object_key.strip()
    if key.startswith("/") or "\\" in key or any(part in {".", ".."} for part in key.split("/")):
        raise HTTPException(status_code=400, detail="invalid market research object key")
    prefix = re.escape(MARKET_RESEARCH_COS_PREFIX)
    pattern = (
        rf"^{prefix}/mr-[0-9a-f]{{32}}/"
        r"(inputs/[A-Za-z0-9._-]+|"
        r"reports/(raw\.xlsx|cleaned\.xlsx|review\.xlsx|report\.xlsx|report\.md|report\.zip))$"
    )
    if not re.fullmatch(pattern, key):
        raise HTTPException(status_code=400, detail="invalid market research object key")
    return key


def _validate_image_key(object_key: str) -> str:
    key = object_key.strip()
    if key.startswith('/') or '\\' in key or any(part in {'', '.', '..'} for part in key.split('/')):
        raise HTTPException(status_code=400, detail='invalid image object key')
    prefix = re.escape(UPLOAD_PREFIX)
    if not re.fullmatch(rf'{prefix}/[0-9]{{4}}/[0-9]{{2}}/[0-9]{{2}}/[0-9a-f]{{32}}\.(png|jpg|jpeg|webp|gif|bmp|svg)', key):
        raise HTTPException(status_code=400, detail='invalid image object key')
    return key


def _validate_review_key(object_key: str) -> str:
    key = object_key.strip()
    if key.startswith("/") or "\\" in key or any(part in {"", ".", ".."} for part in key.split("/")):
        raise HTTPException(status_code=400, detail="invalid review intelligence object key")
    prefix = re.escape(REVIEW_COS_PREFIX)
    pattern = (
        rf"{prefix}/jobs/"
        r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/"
        r"(report\.xlsx|raw\.xlsx|qa\.xlsx|summary\.md|structured\.json|manifest\.json|report\.zip)"
    )
    if not re.fullmatch(pattern, key):
        raise HTTPException(status_code=400, detail="invalid review intelligence object key")
    return key


def _content_disposition(filename: str) -> str:
    safe_ascii = re.sub(r"[^A-Za-z0-9._-]+", "-", Path(filename).name).strip(".-") or "report"
    encoded = quote(Path(filename).name, safe="")
    return f"attachment; filename=\"{safe_ascii}\"; filename*=UTF-8''{encoded}"


def build_object_key(filename: str, prefix: Optional[str] = None) -> str:
    suffix = Path(filename or "image.png").suffix.lower() or ".png"
    date_path = datetime.now().strftime("%Y/%m/%d")
    root = (prefix or UPLOAD_PREFIX).strip().strip("/")
    return f"{root}/{date_path}/{uuid.uuid4().hex}{suffix}"


def guess_content_type(filename: str, provided: Optional[str]) -> str:
    suffix = Path(filename or "").suffix.lower()
    image_types = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".gif": "image/gif",
        ".bmp": "image/bmp",
        ".svg": "image/svg+xml",
    }
    if suffix in image_types:
        return image_types[suffix]
    if provided and provided.startswith("image/"):
        return provided
    guessed, _ = mimetypes.guess_type(filename or "")
    return guessed if guessed and guessed.startswith("image/") else "image/png"


def _sleep_backoff(attempt: int) -> None:
    time.sleep((COS_UPLOAD_RETRY_BACKOFF_MS * attempt) / 1000)


def _head_object_verified(object_key: str) -> dict:
    last_error: Exception | None = None
    for attempt in range(1, COS_HEAD_RETRY_COUNT + 1):
        try:
            response = client.head_object(Bucket=BUCKET, Key=object_key)
            if int(response.get("Content-Length") or 0) <= 0:
                raise RuntimeError("object exists but content-length is zero")
            return response
        except Exception as exc:
            last_error = exc
            if attempt < COS_HEAD_RETRY_COUNT:
                _sleep_backoff(attempt)
    raise RuntimeError(f"head object verification failed: {last_error}") from last_error


def _verify_http_image(url: str, request_id: str) -> tuple[bool, str | None]:
    try:
        response = requests.get(url, stream=True, timeout=COS_VERIFY_TIMEOUT_SECONDS)
        content_type = response.headers.get("Content-Type", "")
        response.close()
        if response.status_code != 200:
            return False, f"HTTP {response.status_code}"
        if content_type and not content_type.startswith("image/"):
            return False, f"unexpected content-type: {content_type}"
        return True, None
    except Exception as exc:
        logger.warning("url_verify_failed request_id=%s error=%s", request_id, exc)
        return False, str(exc)


def _upload_object_with_retry(
    content: bytes, object_key: str, content_type: str, request_id: str
) -> tuple[int, dict]:
    last_error: Exception | None = None
    for attempt in range(1, COS_UPLOAD_RETRY_COUNT + 1):
        try:
            client.put_object(
                Bucket=BUCKET,
                Body=content,
                Key=object_key,
                ContentType=content_type,
                ContentDisposition="inline",
            )
            return attempt, _head_object_verified(object_key)
        except Exception as exc:
            last_error = exc
            logger.warning(
                "cos_upload_attempt_failed request_id=%s key=%s attempt=%s error=%s",
                request_id,
                object_key,
                attempt,
                exc,
            )
            if attempt < COS_UPLOAD_RETRY_COUNT:
                _sleep_backoff(attempt)
    raise RuntimeError(f"upload to cos failed after {COS_UPLOAD_RETRY_COUNT} attempts: {last_error}") from last_error


@app.get("/health")
def health(deep: bool = Query(False, description="Whether to verify COS access")) -> dict:
    payload = {"ok": True, "bucket": BUCKET, "region": REGION, "public_base_url": PUBLIC_BASE_URL}
    if not deep:
        return payload
    try:
        client.list_objects(Bucket=BUCKET, Prefix=UPLOAD_PREFIX, MaxKeys=1)
        payload["cos_access"] = "ok"
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"cos health check failed: {exc}") from exc
    return payload


@app.post("/internal/artifacts/presign")
def presign_artifacts(
    payload: ArtifactPresignRequest,
    authorization: str | None = Header(default=None),
) -> dict:
    _require_internal_api(authorization)
    ttl = min(payload.expires_seconds, MARKET_RESEARCH_SIGNED_URL_MAX_TTL_SECONDS)
    expires_at = (datetime.now(timezone.utc) + timedelta(seconds=ttl)).isoformat()
    results = []
    for item in payload.items:
        method = item.method.strip().upper()
        if method not in {"GET", "PUT"}:
            raise HTTPException(status_code=400, detail="artifact signing only supports GET and PUT")
        key = _validate_market_research_key(item.object_key)
        headers: dict[str, str] = {}
        params: dict[str, str] = {}
        if method == "PUT":
            if not item.content_type:
                raise HTTPException(status_code=400, detail="PUT signing requires content_type")
            headers["Content-Type"] = item.content_type
        elif item.filename:
            params["response-content-disposition"] = _content_disposition(item.filename)
        url = client.get_presigned_url(
            Bucket=MARKET_RESEARCH_COS_BUCKET,
            Key=key,
            Method=method,
            Expired=ttl,
            Headers=headers,
            Params=params,
        )
        results.append(
            {
                "id": item.id,
                "object_key": key,
                "method": method,
                "url": url,
                "headers": headers,
                "expires_at": expires_at,
            }
        )
    return {"items": results}


@app.post("/internal/artifacts/verify")
def verify_artifacts(
    payload: ArtifactVerifyRequest,
    authorization: str | None = Header(default=None),
) -> dict:
    _require_internal_api(authorization)
    max_bytes = MARKET_RESEARCH_VERIFY_MAX_SIZE_MB * 1024 * 1024
    verified = []
    for item in payload.items:
        key = _validate_market_research_key(item.object_key)
        if item.size_bytes > max_bytes:
            raise HTTPException(status_code=413, detail="artifact is larger than verification limit")
        try:
            response = client.get_object(Bucket=MARKET_RESEARCH_COS_BUCKET, Key=key)
            body = response["Body"]
            stream = body.get_raw_stream() if hasattr(body, "get_raw_stream") else body
            digest = hashlib.sha256()
            total = 0
            while True:
                chunk = stream.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise HTTPException(status_code=413, detail="artifact is larger than verification limit")
                digest.update(chunk)
            if hasattr(body, "close"):
                body.close()
        except HTTPException:
            raise
        except Exception as exc:
            logger.warning("artifact_verify_read_failed key=%s error=%s", key, exc)
            raise HTTPException(status_code=502, detail="unable to read artifact from private COS") from exc
        actual_sha256 = digest.hexdigest()
        if total != item.size_bytes or actual_sha256 != item.sha256:
            raise HTTPException(status_code=409, detail="artifact size or sha256 mismatch")
        verified.append(
            {
                "object_key": key,
                "size_bytes": total,
                "sha256": actual_sha256,
                "etag": str(response.get("ETag") or "").strip('"') or None,
            }
        )
    return {"verified": verified}


@app.post("/internal/review-artifacts/presign")
def presign_review_artifacts(
    payload: ArtifactPresignRequest,
    authorization: str | None = Header(default=None),
) -> dict:
    _require_internal_token(authorization)
    ttl = min(payload.expires_seconds, MARKET_RESEARCH_SIGNED_URL_MAX_TTL_SECONDS)
    expires_at = (datetime.now(timezone.utc) + timedelta(seconds=ttl)).isoformat()
    results = []
    for item in payload.items:
        method = item.method.strip().upper()
        if method not in {"GET", "PUT"}:
            raise HTTPException(status_code=400, detail="artifact signing only supports GET and PUT")
        key = _validate_review_key(item.object_key)
        headers: dict[str, str] = {}
        params: dict[str, str] = {}
        if method == "PUT":
            if not item.content_type:
                raise HTTPException(status_code=400, detail="PUT signing requires content_type")
            headers["Content-Type"] = item.content_type
        elif item.filename:
            params["response-content-disposition"] = _content_disposition(item.filename)
        url = client.get_presigned_url(
            Bucket=BUCKET,
            Key=key,
            Method=method,
            Expired=ttl,
            Headers=headers,
            Params=params,
        )
        results.append(
            {
                "id": item.id,
                "object_key": key,
                "method": method,
                "url": url,
                "headers": headers,
                "expires_at": expires_at,
            }
        )
    return {"items": results}


@app.post("/internal/review-artifacts/verify")
def verify_review_artifacts(
    payload: ArtifactVerifyRequest,
    authorization: str | None = Header(default=None),
) -> dict:
    _require_internal_token(authorization)
    max_bytes = REVIEW_VERIFY_MAX_SIZE_MB * 1024 * 1024
    verified = []
    for item in payload.items:
        key = _validate_review_key(item.object_key)
        if item.size_bytes > max_bytes:
            raise HTTPException(status_code=413, detail="artifact is larger than verification limit")
        try:
            response = client.get_object(Bucket=BUCKET, Key=key)
            body = response["Body"]
            stream = body.get_raw_stream() if hasattr(body, "get_raw_stream") else body
            digest = hashlib.sha256()
            total = 0
            while True:
                chunk = stream.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise HTTPException(status_code=413, detail="artifact is larger than verification limit")
                digest.update(chunk)
            if hasattr(body, "close"):
                body.close()
        except HTTPException:
            raise
        except Exception as exc:
            logger.warning("review_artifact_read_failed key=%s error=%s", key, exc)
            raise HTTPException(status_code=404, detail="artifact not found in COS") from exc
        actual_sha256 = digest.hexdigest()
        if total != item.size_bytes or actual_sha256 != item.sha256:
            raise HTTPException(status_code=409, detail="artifact size or sha256 mismatch")
        verified.append(
            {
                "object_key": key,
                "size_bytes": total,
                "sha256": actual_sha256,
                "etag": str(response.get("ETag") or "").strip('"') or None,
            }
        )
    return {"verified": verified}


@app.post("/internal/review-artifacts/delete")
def delete_review_artifacts(
    payload: ReviewDeleteRequest,
    authorization: str | None = Header(default=None),
) -> dict:
    _require_internal_token(authorization)
    deleted = []
    for object_key in payload.object_keys:
        key = _validate_review_key(object_key)
        try:
            client.delete_object(Bucket=BUCKET, Key=key)
        except Exception as exc:
            logger.warning("review_artifact_delete_failed key=%s error=%s", key, exc)
            raise HTTPException(status_code=502, detail=f"unable to delete {key}") from exc
        deleted.append(key)
    return {"deleted": deleted}


@app.post('/internal/images/presign')
def presign_image_upload(
    payload: ImagePresignRequest,
    authorization: str | None = Header(default=None),
) -> dict:
    _require_internal_token(authorization)
    max_bytes = MAX_FILE_SIZE_MB * 1024 * 1024
    if payload.size_bytes > max_bytes:
        raise HTTPException(status_code=413, detail=f'file is larger than {MAX_FILE_SIZE_MB}MB')
    if not payload.content_type.startswith('image/'):
        raise HTTPException(status_code=400, detail='only image files are allowed')
    content_type = guess_content_type(payload.filename, payload.content_type)
    object_key = _validate_image_key(build_object_key(payload.filename))
    ttl = min(payload.expires_seconds, 1800)
    headers = {'Content-Type': content_type}
    url = client.get_presigned_url(
        Bucket=BUCKET,
        Key=object_key,
        Method='PUT',
        Expired=ttl,
        Headers=headers,
    )
    return {
        'object_key': object_key,
        'upload_url': url,
        'headers': headers,
        'expires_at': (datetime.now(timezone.utc) + timedelta(seconds=ttl)).isoformat(),
    }


@app.post('/internal/images/verify')
def verify_image_upload(
    payload: ImageVerifyRequest,
    authorization: str | None = Header(default=None),
) -> dict:
    _require_internal_token(authorization)
    if payload.size_bytes > MAX_FILE_SIZE_MB * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f'file is larger than {MAX_FILE_SIZE_MB}MB')
    key = _validate_image_key(payload.object_key)
    try:
        response = client.head_object(Bucket=BUCKET, Key=key)
    except Exception as exc:
        logger.warning('direct_image_verify_failed key=%s error=%s', key, exc)
        raise HTTPException(status_code=502, detail='unable to verify uploaded image in COS') from exc
    actual_size = int(response.get('Content-Length') or 0)
    actual_type = str(response.get('Content-Type') or '').split(';', 1)[0].strip().lower()
    expected_type = guess_content_type(Path(key).name, payload.content_type).lower()
    if actual_size != payload.size_bytes:
        raise HTTPException(status_code=409, detail='uploaded image size mismatch')
    if actual_type and actual_type != expected_type:
        raise HTTPException(status_code=409, detail='uploaded image content-type mismatch')
    return {
        'object_key': key,
        'size_bytes': actual_size,
        'content_type': actual_type or expected_type,
        'public_url': f'{PUBLIC_BASE_URL}/{key}',
        'etag': str(response.get('ETag') or '').strip('"') or None,
    }


@app.post("/upload")
async def upload_image(file: UploadFile = File(...), prefix: Optional[str] = Form(None)) -> dict:
    request_id = uuid.uuid4().hex[:12]
    started_at = time.time()
    max_bytes = MAX_FILE_SIZE_MB * 1024 * 1024
    content = await file.read(max_bytes + 1)

    if not content:
        raise HTTPException(status_code=400, detail="uploaded file is empty")
    if len(content) > max_bytes:
        raise HTTPException(status_code=413, detail=f"file is larger than {MAX_FILE_SIZE_MB}MB")
    if file.content_type and not file.content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="only image files are allowed")

    object_key = build_object_key(file.filename or "image.png", prefix)
    content_type = guess_content_type(file.filename or "image.png", file.content_type)
    try:
        upload_attempts, head_meta = _upload_object_with_retry(content, object_key, content_type, request_id)
    except Exception as exc:
        logger.exception(
            "cos_upload_failed request_id=%s filename=%s key=%s size=%s",
            request_id,
            file.filename,
            object_key,
            len(content),
        )
        raise HTTPException(status_code=500, detail=f"upload to cos failed: {exc}") from exc

    cos_url = f"{PUBLIC_BASE_URL}/{object_key}"
    public_ok, public_error = (True, None)
    if VERIFY_PUBLIC_URL:
        public_ok, public_error = _verify_http_image(cos_url, request_id)
    if not public_ok:
        raise HTTPException(status_code=500, detail=f"upload verification failed: {public_error or 'unknown'}")

    logger.info(
        "cos_upload_success request_id=%s key=%s size=%s attempts=%s elapsed_ms=%s",
        request_id,
        object_key,
        len(content),
        upload_attempts,
        int((time.time() - started_at) * 1000),
    )
    return {
        "success": True,
        "image_url": cos_url,
        "images": [cos_url],
        "images_json": f'["{cos_url}"]',
        "cos_url": cos_url,
        "bucket": BUCKET,
        "key": object_key,
        "content_type": content_type,
        "size": len(content),
        "request_id": request_id,
        "upload_attempts": upload_attempts,
        "verify_public_url_ok": public_ok,
        "verified_url_type": "cos_url",
        "cos_content_length": int(head_meta.get("Content-Length") or len(content)),
    }
