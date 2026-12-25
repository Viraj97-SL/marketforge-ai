"""
MarketForge AI — API error replies.

Every error has the same three fields: `detail` (a fixed message that is safe to
show), `code` (stable, for programs) and `request_id` (also in the logs). What
went wrong inside is logged, never sent. The website shows `detail`.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, NamedTuple

import structlog
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError
from starlette.exceptions import HTTPException as StarletteHTTPException

from marketforge.web.request_id import request_id_of

logger = structlog.get_logger(__name__)


class _Error(NamedTuple):
    status: int
    message: str


ERRORS: Mapping[str, _Error] = {
    "bad_request": _Error(400, "The request could not be read."),
    "consent_required": _Error(
        403,
        "GDPR consent is required. Set consent=true to confirm you agree to the privacy notice.",
    ),
    "not_found": _Error(404, "Not found."),
    "no_data": _Error(404, "There is no data for this request yet."),
    "method_not_allowed": _Error(405, "This method is not available here."),
    "body_too_large": _Error(413, "The request is too large."),
    "invalid_request": _Error(422, "One or more values are missing or not valid."),
    "input_rejected": _Error(422, "This text cannot be used. Please reword it and try again."),
    "cv_file_too_large": _Error(422, "The file is too large. The limit is 5 MB."),
    "cv_wrong_type": _Error(422, "Please upload a PDF or DOCX file."),
    "cv_encrypted": _Error(422, "The file has a password. Please remove it and try again."),
    "cv_not_accepted": _Error(
        422,
        "The file has content that we do not accept, such as scripts or macros. "
        "Please export it again as a plain PDF or DOCX.",
    ),
    "cv_too_long": _Error(422, "The file has too many pages. Please upload a shorter CV."),
    "cv_unreadable": _Error(
        422, "The file could not be read. Please export it again as a simple PDF or DOCX."
    ),
    "cv_no_text": _Error(
        422,
        "No extractable text was found in this file. It may be a scanned image rather than a "
        "text-based document — please upload a text-based PDF or DOCX.",
    ),
    "rate_limited": _Error(429, "Too many requests. Please try again later."),
    "internal_error": _Error(500, "Something went wrong. Please try again."),
    "unavailable": _Error(503, "The service is busy. Please try again in a moment."),
}

_CODE_BY_STATUS: Mapping[int, str] = {
    400: "bad_request",
    403: "consent_required",
    404: "not_found",
    405: "method_not_allowed",
    413: "body_too_large",
    422: "invalid_request",
    429: "rate_limited",
    503: "unavailable",
}

# Reasons given by cv.scanner and cv.sandbox. Any other reason means "unreadable".
_CV_CODES: Mapping[str, str] = {
    "file_too_large": "cv_file_too_large",
    "unsupported_file_type": "cv_wrong_type",
    "pdf_encrypted": "cv_encrypted",
    "pdf_dangerous_content": "cv_not_accepted",
    "docx_macro_detected": "cv_not_accepted",
    "docx_zipbomb": "cv_not_accepted",
    "virus_detected": "cv_not_accepted",
    "too_many_pages": "cv_too_long",
    "too_much_text": "cv_too_long",
    "busy": "unavailable",
}


class ApiError(HTTPException):
    """An error reply, named by its code."""

    def __init__(self, code: str) -> None:
        super().__init__(status_code=ERRORS[code].status, detail=ERRORS[code].message)
        self.code = code


def cv_error(reason: str | None) -> ApiError:
    """The reply for a CV that was refused or could not be read."""
    return ApiError(_CV_CODES.get(reason or "", "cv_unreadable"))


def error_response(
    code: str, request_id: str, headers: Mapping[str, str] | None = None
) -> JSONResponse:
    status, message = ERRORS[code]
    return JSONResponse(
        status_code=status,
        content={"detail": message, "code": code, "request_id": request_id},
        headers={"Cache-Control": "no-store", **(headers or {})},
    )


def _code_of(exc: StarletteHTTPException) -> str:
    if isinstance(exc, ApiError):
        return exc.code
    fallback = "internal_error" if exc.status_code >= 500 else "bad_request"
    return _CODE_BY_STATUS.get(exc.status_code, fallback)


def install_error_handlers(app: FastAPI) -> None:
    """Give every error the common form, whatever raised it."""

    async def on_http_error(request: Request, exc: Any) -> JSONResponse:
        return error_response(_code_of(exc), request_id_of(request.scope), exc.headers)

    async def on_invalid_request(request: Request, _exc: Any) -> JSONResponse:
        return error_response("invalid_request", request_id_of(request.scope))

    async def on_database_error(request: Request, exc: Any) -> JSONResponse:
        # The message holds the query and its values, so only the types are logged.
        logger.error("api.database_error", error_type=type(exc.orig or exc).__name__)
        return error_response("unavailable", request_id_of(request.scope))

    app.add_exception_handler(StarletteHTTPException, on_http_error)
    app.add_exception_handler(RequestValidationError, on_invalid_request)
    app.add_exception_handler(OperationalError, on_database_error)
