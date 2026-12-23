"""FastAPI entry point for ServicePilot."""

from __future__ import annotations

import logging
import os
import json
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from prometheus_client import CollectorRegistry, Counter, Histogram, CONTENT_TYPE_LATEST, generate_latest

from . import __version__
from .ai_engine import AIEngineError
from .config import Settings
from .context import AppContext
from .api.routes import (
    SlidingWindowLimiter,
    SESSION_COOKIE,
    router,
)
from .services import ServiceError


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        data = {
            "time": self.formatTime(record, "%Y-%m-%d %H:%M:%S"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            data["exception"] = self.formatException(record.exc_info)
        return json.dumps(data, ensure_ascii=False)


_handler = logging.StreamHandler()
_handler.setFormatter(_JsonFormatter())
logging.basicConfig(level=logging.INFO, handlers=[_handler])
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger("servicepilot")


def create_app(
    settings: Settings | None = None,
    *,
    ai_engine: Any | None = None,
    bootstrap: bool = True,
    today_provider: Any | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    ctx = AppContext.create(
        settings,
        ai_engine=ai_engine,
        bootstrap=bootstrap,
        today_provider=today_provider,
    )
    app = FastAPI(
        title="ServicePilot API",
        version=__version__,
        description="可追溯的设备售后智能工单助手（合成数据演示）",
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.state.ctx = ctx
    app.state.login_limiter = SlidingWindowLimiter()
    app.state.turn_limiter = SlidingWindowLimiter()
    app.state.decision_limiter = SlidingWindowLimiter()
    metrics_registry = CollectorRegistry()
    request_metric = Counter(
        "servicepilot_http_requests_total",
        "HTTP requests processed",
        ["method", "route", "status"],
        registry=metrics_registry,
    )
    latency_metric = Histogram(
        "servicepilot_http_request_duration_seconds",
        "HTTP request latency",
        ["method", "route"],
        registry=metrics_registry,
    )

    @app.middleware("http")
    async def request_context(request: Request, call_next: Any):
        request_id = f"req_{uuid4().hex[:12]}"
        request.state.request_id = request_id
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            logger.exception("Unhandled error request_id=%s path=%s", request_id, request.url.path)
            response = JSONResponse(
                status_code=500,
                content={
                    "error": {
                        "code": "INTERNAL_ERROR",
                        "message": "服务暂时无法处理该请求，请稍后重试。",
                        "request_id": request_id,
                    }
                },
            )
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'"
        )
        response.headers["Server-Timing"] = f"app;dur={round((__import__('time').perf_counter()-started)*1000,2)}"
        route = request.scope.get("route")
        route_label = getattr(route, "path", "unmatched")
        request_metric.labels(request.method, route_label, str(response.status_code)).inc()
        latency_metric.labels(request.method, route_label).observe(time.perf_counter() - started)
        return response

    @app.exception_handler(ServiceError)
    async def service_error_handler(request: Request, exc: ServiceError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.message,
                    "request_id": getattr(request.state, "request_id", ""),
                }
            },
        )

    @app.exception_handler(AIEngineError)
    async def ai_error_handler(request: Request, exc: AIEngineError) -> JSONResponse:
        status_code = 504 if exc.code == "MODEL_TIMEOUT" else 502
        return JSONResponse(
            status_code=status_code,
            content={
                "error": {
                    "code": exc.code,
                    "message": exc.public_message,
                    "request_id": getattr(request.state, "request_id", ""),
                }
            },
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        fields = [
            {"location": ".".join(str(x) for x in err.get("loc", [])), "message": err.get("msg", "invalid")}
            for err in exc.errors()
        ]
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "VALIDATION_ERROR",
                    "message": "请求参数不合法，请检查输入。",
                    "fields": fields,
                    "request_id": getattr(request.state, "request_id", ""),
                }
            },
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED", 401: "UNAUTHENTICATED"}.get(exc.status_code, "HTTP_ERROR")
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": {
                    "code": code,
                    "message": str(exc.detail) if exc.detail else "请求失败",
                    "request_id": getattr(request.state, "request_id", ""),
                }
            },
        )

    app.include_router(router)

    @app.get("/metrics", include_in_schema=False)
    def metrics() -> Response:
        return Response(generate_latest(metrics_registry), media_type=CONTENT_TYPE_LATEST)

    frontend_dir: Path = settings.frontend_dir
    if frontend_dir.exists():
        app.mount("/static", StaticFiles(directory=str(frontend_dir)), name="static")

        @app.get("/", include_in_schema=False)
        def index() -> FileResponse:
            return FileResponse(frontend_dir / "index.html")

        @app.get("/favicon.ico", include_in_schema=False)
        def favicon() -> FileResponse:
            return FileResponse(frontend_dir / "favicon.svg", media_type="image/svg+xml")

    return app


if os.getenv("SERVICEPILOT_SKIP_DEFAULT_APP") != "1":
    app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=False)
