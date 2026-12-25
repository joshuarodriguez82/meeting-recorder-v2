"""
RFC 7807 exception handlers: HTTPException, request validation errors
and uncaught exceptions all answer with application/problem+json.
AnswerUncaughtErrors sends the last of these from inside CORS. The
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


class AnswerUncaughtErrors:
    """Sends the 500 for an uncaught exception from inside CORSMiddleware.

    Starlette runs the handler for Exception in a layer of its own that
    is outside every middleware an app adds, so those replies had no CORS
    headers and the window saw "Failed to fetch" instead of the reason.
    Plain ASGI, so a streamed response passes straight through."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def note_start(message):
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, receive, note_start)
        except Exception as exc:
            if started:
                # Half a reply is out: only closing the connection is left.
                raise
            response = await _problem_unhandled_handler(Request(scope), exc)
            await response(scope, receive, send)
