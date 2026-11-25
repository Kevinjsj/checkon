"""Problem Details(RFC 9457) 오류 응답.

스택 트레이스·SQL·제공자 원문 오류는 응답에 포함하지 않는다.
"""

from __future__ import annotations

from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from paper_company.logging_config import get_logger, request_id_var

PROBLEM_JSON = "application/problem+json"
log = get_logger("errors")


class ProblemError(Exception):
    def __init__(self, status: int, code: str, detail: str,
                 extra: dict[str, Any] | None = None) -> None:
        super().__init__(detail)
        self.status = status
        self.code = code
        self.detail = detail
        self.extra = extra or {}


def problem_body(status: int, code: str, detail: str, instance: str | None = None,
                 extra: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        title = HTTPStatus(status).phrase
    except ValueError:
        title = "Error"
    body: dict[str, Any] = {
        "type": f"urn:paper-company:problem:{code}",
        "title": title,
        "status": status,
        "detail": detail,
        "code": code,
    }
    if instance:
        body["instance"] = instance
    rid = request_id_var.get()
    if rid:
        body["request_id"] = rid
        body["trace_id"] = rid
    if extra:
        body.update(extra)
    return body


def problem_response(status: int, code: str, detail: str, instance: str | None = None,
                     extra: dict[str, Any] | None = None) -> JSONResponse:
    return JSONResponse(problem_body(status, code, detail, instance, extra),
                        status_code=status, media_type=PROBLEM_JSON)


def install_handlers(app: FastAPI) -> None:
    @app.exception_handler(ProblemError)
    async def _problem(request: Request, exc: ProblemError):
        return problem_response(exc.status, exc.code, exc.detail, request.url.path, exc.extra)

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException):
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
        detail = exc.detail if isinstance(exc.detail, str) else HTTPStatus(exc.status_code).phrase
        return problem_response(exc.status_code, code, detail, request.url.path)

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError):
        errors = [
            {"loc": [str(p) for p in e.get("loc", ())], "msg": e.get("msg", ""), "type": e.get("type", "")}
            for e in exc.errors()
        ]
        return problem_response(422, "validation_error", "요청 형식이 올바르지 않습니다.",
                                request.url.path, {"errors": errors})

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception):
        log.error("unhandled_exception", exc_info=exc,
                  extra={"fields": {"path": request.url.path}})
        return problem_response(500, "internal_error", "서버 내부 오류가 발생했습니다.",
                                request.url.path)

