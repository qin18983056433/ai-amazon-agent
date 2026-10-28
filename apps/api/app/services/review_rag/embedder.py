"""
Embedding 服务：调用本地 Ollama 的 qwen3-embedding 生成向量。

- 端点/模型/维度全部从 Settings 读取（可配，换模型只改配置）。
- 调用失败抛出 EmbeddingUnavailable，调用方据此降级为关键词检索，
  不阻断评论分析主流程（对应方案第 9 节）。
- 批量输入，Ollama /api/embed 一次可编码多条文本。
"""

from __future__ import annotations

import logging
from typing import Any

import requests

from app.core.config import get_settings

logger = logging.getLogger(__name__)


class EmbeddingUnavailable(Exception):
    """向量服务不可用。调用方应降级为关键词检索。"""


def _settings():
    return get_settings()


def is_embedding_enabled() -> bool:
    return _settings().review_rag_embedding_enabled


def storage_dim() -> int:
    settings = _settings()
    return max(1, int(getattr(settings, "review_rag_storage_dim", settings.review_rag_embedding_dim)))


def embed_texts(texts: list[str]) -> list[list[float]]:
    """对一批文本生成向量。返回与输入顺序一致的向量列表。"""
    if not texts:
        return []
    settings = _settings()
    if not settings.review_rag_embedding_enabled:
        raise EmbeddingUnavailable("embedding 已禁用（review_rag_embedding_enabled=false）")

    endpoint = settings.review_rag_embedding_endpoint.rstrip("/") + "/api/embed"
    payload: dict[str, Any] = {
        "model": settings.review_rag_embedding_model,
        "input": texts,
    }
    try:
        resp = requests.post(
            endpoint,
            json=payload,
            headers={"Content-Type": "application/json"},
            timeout=settings.review_rag_embedding_timeout_seconds,
        )
        resp.raise_for_status()
        envelope = resp.json()
    except Exception as exc:  # 网络 / 超时 / 非 2xx 都视为不可用
        logger.warning("embedding 服务不可用: %s", exc)
        raise EmbeddingUnavailable(str(exc)) from exc

    embeddings = envelope.get("embeddings")
    if not isinstance(embeddings, list) or len(embeddings) != len(texts):
        raise EmbeddingUnavailable(
            f"embedding 返回数量不符: 期望 {len(texts)}, 实际 {len(embeddings) if isinstance(embeddings, list) else 'none'}"
        )
    dim = storage_dim()
    result: list[list[float]] = []
    for vec in embeddings:
        values = list(map(float, vec))
        if len(values) < dim:
            raise EmbeddingUnavailable(
                f"embedding 维度不足: 需要 {dim}, 实际 {len(values)}"
            )
        result.append(values[:dim])
    return result


def embed_one(text: str) -> list[float]:
    """单条文本向量（供检索查询使用）。"""
    result = embed_texts([text])
    if not result:
        raise EmbeddingUnavailable("embedding 返回空")
    return result[0]
