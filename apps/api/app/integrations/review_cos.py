from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

from app.core.config import get_settings


XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

# 本地下载 kind -> COS 对象名（对象名固定，便于跨机器/跨语言复用）
ARTIFACT_OBJECTS = {
    "report_xlsx": "report.xlsx",
    "raw_xlsx": "raw.xlsx",
    "markdown": "summary.md",
    "json": "structured.json",
    "qa_xlsx": "qa.xlsx",
}
MANIFEST_OBJECT = "manifest.json"
CONTENT_TYPES = {
    "report.xlsx": XLSX_CONTENT_TYPE,
    "raw.xlsx": XLSX_CONTENT_TYPE,
    "qa.xlsx": XLSX_CONTENT_TYPE,
    "summary.md": "text/markdown; charset=utf-8",
    "structured.json": "application/json",
    "manifest.json": "application/json",
}


class ReviewCosError(RuntimeError):
    pass


def is_enabled() -> bool:
    settings = get_settings()
    return bool(settings.review_cos_enabled and settings.market_research_cos_internal_token)


def object_key(job_id: str, name: str) -> str:
    prefix = get_settings().review_cos_prefix.strip("/")
    return f"{prefix}/jobs/{job_id}/{name}"


def _session() -> requests.Session:
    session = requests.Session()
    session.trust_env = get_settings().market_research_cos_trust_env_proxy
    return session


def _post(path: str, payload: dict[str, Any]) -> dict[str, Any]:
    settings = get_settings()
    url = f"{settings.market_research_cos_service_base_url.rstrip('/')}{path}"
    try:
        with _session() as session:
            response = session.post(
                url,
                headers={"Authorization": f"Bearer {settings.market_research_cos_internal_token}"},
                json=payload,
                timeout=settings.market_research_cos_request_timeout_seconds,
            )
            response.raise_for_status()
            data = response.json()
    except requests.HTTPError as exc:
        status_code = exc.response.status_code if exc.response is not None else "unknown"
        detail = exc.response.text[:300] if exc.response is not None else str(exc)
        raise ReviewCosError(f"COS service HTTP {status_code}: {detail}") from exc
    except (requests.RequestException, ValueError) as exc:
        raise ReviewCosError(f"COS service connection failed: {exc}") from exc
    if not isinstance(data, dict):
        raise ReviewCosError("COS service returned invalid JSON")
    return data


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _upload_manifest(job_id: str, manifest: dict[str, Any]) -> None:
    settings = get_settings()
    body = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
    key = object_key(job_id, MANIFEST_OBJECT)
    signed = _post(
        "/internal/review-artifacts/presign",
        {
            "expires_seconds": settings.market_research_cos_url_ttl_seconds,
            "items": [
                {
                    "id": "manifest",
                    "object_key": key,
                    "method": "PUT",
                    "content_type": CONTENT_TYPES[MANIFEST_OBJECT],
                }
            ],
        },
    )
    item = (signed.get("items") or [{}])[0]
    with _session() as session:
        response = session.put(
            item["url"],
            data=body,
            headers=item.get("headers") or {},
            timeout=max(60, settings.market_research_cos_request_timeout_seconds),
        )
    if response.status_code not in (200, 201):
        raise ReviewCosError(f"upload manifest failed: HTTP {response.status_code}")
    _post(
        "/internal/review-artifacts/verify",
        {
            "items": [
                {
                    "object_key": key,
                    "size_bytes": len(body),
                    "sha256": hashlib.sha256(body).hexdigest(),
                }
            ]
        },
    )


def upload_artifacts(
    job_id: str,
    files: dict[str, Path],
    previous: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """把任务产物同步到 COS，只上传内容变化的文件，返回最新 manifest。"""
    if not is_enabled():
        raise ReviewCosError("review COS archiving is disabled")

    settings = get_settings()
    previous_by_type: dict[str, dict[str, Any]] = {}
    if isinstance(previous, dict):
        for item in previous.get("artifacts") or []:
            if isinstance(item, dict) and item.get("type"):
                previous_by_type[str(item["type"])] = item

    records: list[dict[str, Any]] = []
    pending: list[tuple[str, str, Path, str, int]] = []
    for kind, path in files.items():
        name = ARTIFACT_OBJECTS.get(kind)
        if not name or not path.is_file():
            continue
        key = object_key(job_id, name)
        sha = _sha256(path)
        size = path.stat().st_size
        prior = previous_by_type.get(kind)
        if (
            prior
            and prior.get("object_key") == key
            and prior.get("sha256") == sha
            and int(prior.get("size_bytes") or 0) == size
        ):
            records.append(prior)
            continue
        records.append({"type": kind, "object_key": key, "storage": "cos", "size_bytes": size, "sha256": sha})
        pending.append((kind, key, path, sha, size))

    if not records:
        raise ReviewCosError("no artifacts to upload")

    if pending:
        signed = _post(
            "/internal/review-artifacts/presign",
            {
                "expires_seconds": settings.market_research_cos_url_ttl_seconds,
                "items": [
                    {
                        "id": kind,
                        "object_key": key,
                        "method": "PUT",
                        "content_type": CONTENT_TYPES[ARTIFACT_OBJECTS[kind]],
                    }
                    for kind, key, _path, _sha, _size in pending
                ],
            },
        )
        by_id = {str(item.get("id")): item for item in signed.get("items", []) if isinstance(item, dict)}
        with _session() as session:
            for kind, key, path, _sha, _size in pending:
                item = by_id.get(kind)
                if not item:
                    raise ReviewCosError(f"missing presigned url for {kind}")
                response = session.put(
                    item["url"],
                    data=path.read_bytes(),
                    headers=item.get("headers") or {},
                    timeout=max(60, settings.market_research_cos_request_timeout_seconds),
                )
                if response.status_code not in (200, 201):
                    raise ReviewCosError(f"upload {kind} failed: HTTP {response.status_code}")
        verified = _post(
            "/internal/review-artifacts/verify",
            {
                "items": [
                    {"object_key": key, "size_bytes": size, "sha256": sha}
                    for _kind, key, _path, sha, size in pending
                ]
            },
        )
        if len(verified.get("verified", [])) != len(pending):
            raise ReviewCosError("artifact verification incomplete")

    manifest = {
        "job_id": job_id,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "artifacts": records,
        "uploaded_count": len(pending),
        "total_bytes": sum(int(item.get("size_bytes") or 0) for item in records),
    }
    _upload_manifest(job_id, manifest)
    manifest["object_key"] = object_key(job_id, MANIFEST_OBJECT)
    return manifest


def signed_download_url(job_id: str, kind: str, filename: str) -> str | None:
    name = ARTIFACT_OBJECTS.get(kind)
    if not name or not is_enabled():
        return None
    data = _post(
        "/internal/review-artifacts/presign",
        {
            "expires_seconds": get_settings().market_research_cos_url_ttl_seconds,
            "items": [
                {
                    "id": kind,
                    "object_key": object_key(job_id, name),
                    "method": "GET",
                    "filename": filename,
                }
            ],
        },
    )
    items = data.get("items") or []
    if not items:
        raise ReviewCosError("COS service returned no signed url")
    return str(items[0].get("url") or "") or None


def delete_artifacts(job_id: str, names: list[str] | None = None) -> list[str]:
    if not is_enabled():
        return []
    targets = names if names is not None else [*ARTIFACT_OBJECTS.values(), MANIFEST_OBJECT]
    keys = [object_key(job_id, name) for name in targets]
    data = _post("/internal/review-artifacts/delete", {"object_keys": keys})
    return [str(item) for item in data.get("deleted", [])]
