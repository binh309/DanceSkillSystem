from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.models.schemas import ErrorBody, ErrorCode, ErrorEnvelope


class ServiceError(Exception):
    def __init__(
        self,
        *,
        status_code: int,
        code: ErrorCode,
        message: str,
        stage: str = "validating",
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.body = ErrorBody(
            code=code,
            message=message,
            stage=stage,
            retryable=retryable,
        )


def _format_validation_error(exc: RequestValidationError) -> str:
    parts: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(item) for item in err.get("loc", []) if item != "body")
        msg = err.get("msg", "Invalid value")
        parts.append(f"{loc}: {msg}" if loc else msg)
    return "; ".join(parts) if parts else "Request validation failed."


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(ServiceError)
    async def handle_service_error(_request: Request, exc: ServiceError) -> JSONResponse:
        payload = ErrorEnvelope(error=exc.body).model_dump(mode="json")
        return JSONResponse(status_code=exc.status_code, content=payload)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        body = ErrorBody(
            code=ErrorCode.INVALID_REQUEST,
            message=_format_validation_error(exc),
            stage="validating",
            retryable=False,
        )
        payload = ErrorEnvelope(error=body).model_dump(mode="json")
        return JSONResponse(status_code=400, content=payload)

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_request: Request, _exc: Exception) -> JSONResponse:
        body = ErrorBody(
            code=ErrorCode.INTERNAL_ERROR,
            message="An unexpected internal error occurred.",
            stage="failed",
            retryable=True,
        )
        payload = ErrorEnvelope(error=body).model_dump(mode="json")
        return JSONResponse(status_code=500, content=payload)
