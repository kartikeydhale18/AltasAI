from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.error_handlers import register_error_handlers
from app.api.routes import find, inspect, open as open_route, ui
from app.config import get_settings
from app.database.db import init_db
from app.embedder import init_embedder


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    init_db()
    init_embedder()
    yield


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
    application.include_router(find.router, tags=["find"])
    application.include_router(inspect.router, tags=["inspect"])
    application.include_router(open_route.router, tags=["open"])
    application.include_router(ui.router)
    return application


app = create_app()
