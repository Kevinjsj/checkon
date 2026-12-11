"""FastAPI 앱 진입점.

실행: uvicorn checkon.main:app --host 127.0.0.1 --reload
"""

from __future__ import annotations

import time
import uuid

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from checkon.api import analyses, assistant, cases, health, jobs, models_api, playbooks, results, uploads
from checkon.errors import install_handlers
from checkon.logging_config import configure_logging, get_logger, request_id_var
from checkon.settings import get_settings

log = get_logger("http")


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_dir)

    app = FastAPI(title="CHECKON API", version="0.1.0")
    install_handlers(app)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Content-Type", "Idempotency-Key", "X-Request-ID"],
        expose_headers=["X-Checkon-Consistency", "Content-Disposition"],
    )

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        incoming = request.headers.get("X-Request-ID", "")
        rid = incoming if 0 < len(incoming) <= 64 and incoming.isascii() else uuid.uuid4().hex
        token = request_id_var.set(rid)
        started = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers["X-Request-ID"] = rid
            return response
        finally:
            # 본문·쿼리 문자열은 기록하지 않는다.
            log.info("http_request", extra={"fields": {
                "method": request.method,
                "path": request.url.path,
                "status": status,
                "duration_ms": round((time.perf_counter() - started) * 1000, 1),
            }})
            request_id_var.reset(token)

    app.include_router(health.router)
    app.include_router(models_api.router)
    app.include_router(uploads.router)
    app.include_router(jobs.router)
    app.include_router(analyses.router)
    app.include_router(results.router)
    app.include_router(cases.router)
    app.include_router(assistant.router)
    app.include_router(playbooks.router)
    return app


app = create_app()
