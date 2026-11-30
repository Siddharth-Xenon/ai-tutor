"""Global exception handlers: AppError -> structured JSON, anything else -> 500."""

import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.core.exceptions import AppError

logger = logging.getLogger(__name__)


def _body(code: str, message: str) -> dict[str, dict[str, str]]:
    return {"error": {"code": code, "message": message}}


async def _app_error(_request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, AppError):  # only registered for AppError
        return await _unexpected(_request, exc)
    return JSONResponse(_body(exc.code, exc.message), status_code=exc.status_code)


async def _unexpected(_request: Request, exc: Exception) -> JSONResponse:
    # Never leak internals: log the stack trace, return a generic body.
    logger.exception("Unhandled error", exc_info=exc)
    return JSONResponse(
        _body("internal_error", "Something went wrong."), status_code=500
    )


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _app_error)
    app.add_exception_handler(Exception, _unexpected)
