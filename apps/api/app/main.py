"""Main FastAPI application entry point."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.v1 import api_router
from app.api.v1.system import liveness as system_health
from app.api.v1.system import prometheus_metrics
from app.api.v1.system import readiness as system_ready
from app.core.config import settings
from app.core.migrate import wait_for_schema_head
from app.middleware import (
    ErrorHandlerMiddleware,
    RequestIDMiddleware,
    SecurityAndObservabilityMiddleware,
    request_id_var,
)

logging.basicConfig(level=logging.INFO)

structlog.configure(
    processors=[
        structlog.processors.TimeStamper(fmt="iso"),
        (
            structlog.processors.JSONRenderer()
            if (settings.JSON_LOGS or settings.is_production)
            else structlog.dev.ConsoleRenderer()
        ),
    ],
    logger_factory=structlog.stdlib.LoggerFactory(),
    wrapper_class=structlog.stdlib.BoundLogger,
)

logger = structlog.get_logger()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings.validate_production_security()
    if settings.REQUIRE_SCHEMA_HEAD_ON_STARTUP:
        wait_for_schema_head(max_wait_seconds=60.0)
    logger.info("api_startup_complete", environment=settings.APP_ENV)
    yield
    logger.info("api_shutdown_complete")


def get_application() -> FastAPI:
    """Create and configure FastAPI application."""
    settings.validate_production_security()

    app = FastAPI(
        title="Agent Reliability Platform API",
        version="0.1.0",
        description="API for observing and managing AI agents in production",
        docs_url=None if settings.is_production else "/api/docs",
        redoc_url=None if settings.is_production else "/api/redoc",
        openapi_url=None if settings.is_production else "/api/openapi.json",
        lifespan=lifespan,
    )

    app.add_middleware(SecurityAndObservabilityMiddleware)
    app.add_middleware(ErrorHandlerMiddleware)
    app.add_middleware(RequestIDMiddleware)

    sensitive_loc_keys = {
        "password",
        "api_key",
        "token",
        "refresh_token",
        "secret",
        "hashed_password",
    }

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        req_id = getattr(request.state, "request_id", None) or request_id_var.get()
        sanitized_errors = []
        for err in exc.errors():
            item = {
                "loc": err.get("loc"),
                "msg": err.get("msg"),
                "type": err.get("type"),
            }
            loc_parts = {str(p).lower() for p in (err.get("loc") or ())}
            if not (loc_parts & sensitive_loc_keys) and "input" in err:
                raw_input = err["input"]
                if isinstance(raw_input, (str, int, float, bool)) or raw_input is None:
                    item["input"] = raw_input
            sanitized_errors.append(item)
        return JSONResponse(
            status_code=422,
            content={"detail": sanitized_errors, "request_id": req_id},
        )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.ALLOWED_ORIGINS,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "X-API-Key",
            "X-Request-ID",
            "X-CSRF-Token",
        ],
    )

    app.include_router(api_router, prefix="/api/v1")

    # Root-level convenience endpoints for Docker / Prometheus scrapers
    app.add_api_route("/health", system_health, methods=["GET"], include_in_schema=False)
    app.add_api_route("/ready", system_ready, methods=["GET"], include_in_schema=False)
    app.add_api_route("/metrics", prometheus_metrics, methods=["GET"], include_in_schema=False)

    return app


app = get_application()
