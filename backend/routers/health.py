"""Liveness probe: the one route that needs no token (/health)."""

from routers import RouteTable, srv

routes = RouteTable()


@routes.get("/health")
async def health():
    """Liveness, and which build is answering.

    The only endpoint that needs no token, so it is what every external
    client probes first — including the MCP server's --doctor. The
    version it reports is the real one; see health_payload's docstring
    for why it wasn't.
    """
    diagnostics_bundle = srv().diagnostics_bundle
    return diagnostics_bundle.health_payload()
