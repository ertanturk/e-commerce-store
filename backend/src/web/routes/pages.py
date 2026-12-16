"""Website page routes."""

from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from ...api.dependencies import CatalogServiceDep
from ...schemas.catalog import ProductListQuery

router = APIRouter()

BASE_DIR = Path(__file__).resolve().parents[1]

templates = Jinja2Templates(
    directory=BASE_DIR / "templates",
)


@router.get("/", response_class=HTMLResponse)
async def home(
    request: Request,
    catalog_service: CatalogServiceDep,
) -> HTMLResponse:
    """Render the storefront homepage."""
    result = await catalog_service.products_get(ProductListQuery(limit=8))

    return templates.TemplateResponse(
        request=request,
        name="pages/home.html",
        context={
            "request": request,
            "products": result.items,
        },
    )
