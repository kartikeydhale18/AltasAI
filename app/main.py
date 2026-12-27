from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import os

import httpx
from fastapi import FastAPI

from app.api.error_handlers import register_error_handlers
from app.api.routes import find, inspect, open as open_route, ui
from app.config import get_settings
from app.database.db import init_db


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    init_db()
    limits = httpx.Limits(max_connections=1, max_keepalive_connections=1, keepalive_expiry=30)
    async with httpx.AsyncClient(limits=limits) as client:
        _app.state.wiki_client = client
        try:
            yield
        finally:
            del _app.state.wiki_client
            if hasattr(_app.state, "search_service"):
                _app.state.search_service.wiki_client = None


def create_app() -> FastAPI:
    settings = get_settings()
    application = FastAPI(
        title="Agent-Oriented Web Retrieval Middleware",
        version="1.0.0",
        debug=settings.debug,
        lifespan=lifespan,
        redirect_slashes=False,
    )
    register_error_handlers(application)
    if os.getenv("FLAME_TRACE") == "1":
        from app.benchmark_trace import BenchmarkTrace
        application.add_middleware(BenchmarkTrace)
    application.include_router(find.router, tags=["find"])
    application.include_router(inspect.router, tags=["inspect"])
    application.include_router(open_route.router, tags=["open"])
    application.include_router(ui.router)
    return application


app = create_app()
