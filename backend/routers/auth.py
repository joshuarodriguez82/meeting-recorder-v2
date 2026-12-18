"""
Backend auth middleware: every request must carry the per-launch token
the desktop shell hands to the backend and the frontend. The token, the
opt-out flag and the exempt paths are computed once in server.py and
read from it at call time (see routers/__init__.py), so tests that
patch ``server._AUTH_TOKEN`` reach the middleware.
"""

from fastapi import Request
from fastapi.responses import JSONResponse

from routers import RouteTable, srv

routes = RouteTable()


@routes.middleware("http")
async def require_backend_token(request: Request, call_next):
    _AUTH_DISABLED = srv()._AUTH_DISABLED
    _AUTH_EXEMPT_PATHS = srv()._AUTH_EXEMPT_PATHS
    _AUTH_TOKEN = srv()._AUTH_TOKEN
    _request_presents_token = srv()._request_presents_token
    mcp_bundle_service = srv().mcp_bundle_service
    # Note MCP traffic before the auth decision — an unauthorized call
    # still proves an assistant reached us, which is exactly what the
    # Settings card needs to distinguish "never connected" from
    # "connected but rejected". Never raises; see ClientActivity.record.
    mcp_bundle_service.activity.record(request.headers.get("user-agent"))
    if _AUTH_DISABLED or request.method == "OPTIONS" \
            or request.url.path in _AUTH_EXEMPT_PATHS \
            or (_AUTH_TOKEN and _request_presents_token(request)):
        return await call_next(request)
    # RFC 7807 body, matching the handlers in routers/problems.py.
    return JSONResponse(
        status_code=401,
        media_type="application/problem+json",
        content={
            "type": "tag:meeting-recorder/errors/unauthorized",
            "title": "Unauthorized",
            "status": 401,
            "detail": "Missing or invalid backend auth token.",
            "instance": str(request.url.path),
        },
    )
