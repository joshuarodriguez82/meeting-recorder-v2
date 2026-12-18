"""
RFC 7807 exception handlers: HTTPException, request validation errors
and uncaught exceptions all answer with application/problem+json. The
response builder and status phrases stay in server.py and are read from
it at call time (see routers/__init__.py).
"""

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from routers import RouteTable, srv

routes = RouteTable()


@routes.exception_handler(StarletteHTTPException)
async def _problem_http_exception_handler(
    request: Request, exc: StarletteHTTPException,
):
    """Convert FastAPI/Starlette HTTPException → RFC 7807. Existing
    `raise HTTPException(status_code=…, detail=…)` calls keep working
    unchanged; they just produce richer responses."""
    _problem_response = srv()._problem_response
    _status_phrase = srv()._status_phrase
    detail = exc.detail if isinstance(exc.detail, str) else ""
    return _problem_response(
        request,
        status=exc.status_code,
        title=_status_phrase(exc.status_code),
        detail=detail,
    )


@routes.exception_handler(RequestValidationError)
async def _problem_validation_handler(
    request: Request, exc: RequestValidationError,
):
    """Pydantic validation errors get the field-level detail attached
    as an `errors` extension so the frontend can highlight the offending
    field rather than just say "422"."""
    _problem_response = srv()._problem_response
    return _problem_response(
        request,
        status=422,
        title="Request validation failed",
        detail="One or more fields failed validation; see `errors`.",
        problem_type="tag:meeting-recorder/errors/validation",
        errors=exc.errors(),
    )


@routes.exception_handler(Exception)
async def _problem_unhandled_handler(request: Request, exc: Exception):
    """Catch-all for uncaught exceptions. Logs the full traceback then
    returns a structured 500 with the exception class name as an
    extension — useful for hardware errors ("Microphone in use by
    another app"), library bugs, and anything else that bypassed an
    explicit raise."""
    _problem_response = srv()._problem_response
    logger = srv().logger
    logger.exception(
        f"Unhandled {exc.__class__.__name__} during "
        f"{request.method} {request.url.path}")
    return _problem_response(
        request,
        status=500,
        title="Internal server error",
        detail=str(exc) or exc.__class__.__name__,
        problem_type="tag:meeting-recorder/errors/unhandled",
        exception_class=exc.__class__.__name__,
    )
