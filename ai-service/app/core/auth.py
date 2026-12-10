from __future__ import annotations

import secrets
from typing import Optional

from fastapi import Header, Request

from app.core.errors import ServiceError
from app.models.schemas import ErrorCode


def require_api_key(
    request: Request,
    x_api_key: Optional[str] = Header(default=None, alias="X-API-Key"),
) -> None:
    """Enforce X-API-Key when configured (or always in real mode)."""
    settings = request.app.state.settings
    expected = settings.api_key

    if not expected:
        if settings.ai_mode == "real":
            raise ServiceError(
                status_code=503,
                code=ErrorCode.SERVICE_UNAVAILABLE,
                message="AI_API_KEY must be configured in real mode.",
                stage="validating",
                retryable=True,
            )
        return

    if not x_api_key or not secrets.compare_digest(x_api_key, expected):
        raise ServiceError(
            status_code=401,
            code=ErrorCode.UNAUTHORIZED,
            message="Missing or invalid X-API-Key header.",
            stage="validating",
            retryable=False,
        )
