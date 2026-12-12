"""Middleware for request correlation, headers, Prometheus metrics, and error handling."""

import logging
import re
import time
import uuid
from collections.abc import Callable
from contextvars import ContextVar

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.config import settings
from app.core.exceptions import AppError
from app.core.metrics import HTTP_REQUEST_DURATION_SECONDS, HTTP_REQUESTS_TOTAL

logger = logging.getLogger(__name__)

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)

_DSN_PATTERN = re.compile(r"(postgresql(?:\+\w+)?://)([^:@\s]+):([^@\s]+)@", re.IGNORECASE)
_BEARER_PATTERN = re.compile(r"(Bearer\s+)[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE)
_SECRET_KV_PATTERN = re.compile(
    r"(password|secret|token|api_key|x-api-key|authorization)\s*[:=]\s*(['\"]?)[^\s,'\";\)]+\2",
    re.IGNORECASE,
)


def redact_sensitive_text(value: str) -> str:
    """Redact DSN credentials, bearer tokens, and secret key-value pairs from text."""
    redacted = _DSN_PATTERN.sub(r"\1***:***@", value)
    redacted = _BEARER_PATTERN.sub(r"\1***", redacted)
    redacted = _SECRET_KV_PATTERN.sub(r"\1=***", redacted)
    return redacted


class RequestIDMiddleware(BaseHTTPMiddleware):
    """Generate and propagate request ID for correlation."""

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        token = request_id_var.set(request_id)
        request.state.request_id = request_id

        try:
            response = await call_next(request)
            response.headers["X-Request-ID"] = request_id
            return response
        finally:
            request_id_var.reset(token)


class ErrorHandlerMiddleware(BaseHTTPMiddleware):
    """Global error handler that prevents leaking internal DB/credential details."""

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        try:
            return await call_next(request)
        except AppError as e:
            req_id = getattr(request.state, "request_id", None) or request_id_var.get()
            logger.warning(
                "Application error [%s]: %s",
                req_id,
                redact_sensitive_text(e.message),
            )
            return JSONResponse(
                status_code=getattr(e, "status_code", 400),
                content={"detail": e.message, "request_id": req_id},
            )
        except IntegrityError as e:
            req_id = getattr(request.state, "request_id", None) or request_id_var.get()
            logger.error(
                "Database integrity error [%s]: %s",
                req_id,
                redact_sensitive_text(str(getattr(e, "orig", e))),
            )
            return JSONResponse(
                status_code=409,
                content={
                    "detail": "Resource conflict",
                    "request_id": req_id,
                },
            )
        except OperationalError as e:
            req_id = getattr(request.state, "request_id", None) or request_id_var.get()
            logger.error(
                "Database operational error [%s]: %s",
                req_id,
                redact_sensitive_text(str(getattr(e, "orig", e))),
            )
            return JSONResponse(
                status_code=503,
                content={
                    "detail": "Database service temporarily unavailable",
                    "request_id": req_id,
                },
            )
        except SQLAlchemyError as e:
            req_id = getattr(request.state, "request_id", None) or request_id_var.get()
            logger.error(
                "Database error [%s]: %s",
                req_id,
                redact_sensitive_text(str(e)),
            )
            return JSONResponse(
                status_code=500,
                content={
                    "detail": "Internal database error",
                    "request_id": req_id,
                },
            )
        except Exception as e:
            req_id = getattr(request.state, "request_id", None) or request_id_var.get()
            logger.error(
                "Unhandled error [%s]: %s",
                req_id,
                redact_sensitive_text(str(e)),
                exc_info=True,
            )
            return JSONResponse(
                status_code=500,
                content={
                    "detail": "Internal server error",
                    "request_id": req_id,
                },
            )


def _route_group(path: str) -> str:
    """Collapse paths with dynamic UUIDs into low-cardinality route groups for Prometheus."""
    if path.startswith("/api/v1/traces"):
        return "/api/v1/traces"
    if path.startswith("/api/v1/auth"):
        return "/api/v1/auth"
    if path.startswith("/api/v1/organizations"):
        return "/api/v1/organizations"
    if path.startswith("/api/v1/projects"):
        if "/jobs" in path:
            return "/api/v1/projects/jobs"
        if "/operations" in path:
            return "/api/v1/projects/operations"
        if "/traces" in path:
            return "/api/v1/projects/traces"
        if "/analytics" in path:
            return "/api/v1/projects/analytics"
        if "/api-keys" in path:
            return "/api/v1/projects/api-keys"
        return "/api/v1/projects"
    if path.startswith("/api/v1/analytics"):
        return "/api/v1/analytics"
    if path.startswith("/api/v1/api-keys"):
        return "/api/v1/api-keys"
    if path.startswith("/api/v1/system"):
        return "/api/v1/system"
    return "other"


class SecurityAndObservabilityMiddleware(BaseHTTPMiddleware):
    """Attach security headers and record low-cardinality HTTP Prometheus metrics."""

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        start = time.monotonic()
        response = await call_next(request)
        duration = max(0.0, time.monotonic() - start)

        group = _route_group(request.url.path)
        HTTP_REQUESTS_TOTAL.labels(
            method=request.method,
            route_group=group,
            status_code=str(response.status_code),
        ).inc()
        HTTP_REQUEST_DURATION_SECONDS.labels(
            method=request.method,
            route_group=group,
        ).observe(duration)

        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        for hk, hv in getattr(request.state, "rate_limit_headers", {}).items():
            response.headers.setdefault(hk, hv)
        if request.url.path.startswith("/api/v1/auth") or request.url.path.startswith(
            "/api/v1/api-keys"
        ):
            response.headers.setdefault("Cache-Control", "no-store")
        if settings.effective_cookie_secure:
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        return response
