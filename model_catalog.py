"""共享模型目录。

Anthropic / OpenAI 两个 Python 代理都从这里取模型列表，避免各自维护导致漂移。
"""

from __future__ import annotations

from typing import Any

# (id, display_name, anthropic_created_at, openai_created_unix)
MODELS: tuple[tuple[str, str, str, int], ...] = (
    ("claude-opus-4-6", "Claude Opus 4.6", "2026-02-05T00:00:00Z", 1770249600),
    ("claude-sonnet-4-6", "Claude Sonnet 4.6", "2026-02-05T00:00:00Z", 1770249600),
    ("claude-opus-4-5-20251101", "Claude Opus 4.5", "2025-11-01T00:00:00Z", 1761955200),
    ("claude-sonnet-4-5-20250929", "Claude Sonnet 4.5", "2025-09-29T00:00:00Z", 1759104000),
    ("claude-sonnet-4-20250514", "Claude Sonnet 4", "2025-05-14T00:00:00Z", 1747180800),
    ("claude-haiku-4-5-20251001", "Claude Haiku 4.5", "2025-10-01T00:00:00Z", 1759276800),
    ("claude-3-7-sonnet-20250219", "Claude 3.7 Sonnet", "2025-02-19T00:00:00Z", 1740009600),
    ("claude-3-5-sonnet-20241022", "Claude 3.5 Sonnet", "2024-10-22T00:00:00Z", 1729555200),
    ("claude-3-5-haiku-20241022", "Claude 3.5 Haiku", "2024-10-22T00:00:00Z", 1729555200),
)


def anthropic_models() -> dict[str, Any]:
    """Anthropic GET /v1/models 响应。"""
    data = [
        {
            "id": model_id,
            "type": "model",
            "display_name": display_name,
            "created_at": created_at,
        }
        for model_id, display_name, created_at, _ in MODELS
    ]
    return {
        "data": data,
        "has_more": False,
        "first_id": data[0]["id"] if data else None,
        "last_id": data[-1]["id"] if data else None,
    }


def openai_models() -> dict[str, Any]:
    """OpenAI GET /v1/models 响应。"""
    return {
        "object": "list",
        "data": [
            {
                "id": model_id,
                "object": "model",
                "created": created,
                "owned_by": "anthropic",
            }
            for model_id, _, _, created in MODELS
        ],
    }


def model_ids() -> list[str]:
    return [model_id for model_id, _, _, _ in MODELS]
