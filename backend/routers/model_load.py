"""Kick off the background model load (/models/load)."""

from routers import RouteTable, srv

routes = RouteTable()


@routes.post("/models/load")
async def trigger_model_load():
    """Kick off async model load."""
    _load_models_async = srv()._load_models_async
    _load_models_async()
    return {"loading": True}
