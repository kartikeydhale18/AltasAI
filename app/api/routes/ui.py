from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter()

_INDEX_PATH = Path(__file__).resolve().parents[2] / "ui" / "index.html"


@router.get("/ui", response_class=HTMLResponse, include_in_schema=False)
async def test_ui() -> HTMLResponse:
    """Serve the local interactive workbench for /find -> /inspect -> /open."""
    return HTMLResponse(content=_INDEX_PATH.read_text(encoding="utf-8"))
