from app.core.access_cookies import cookie_secure
from contextlib import asynccontextmanager
from pathlib import Path
import logging
from fastapi import FastAPI, Depends
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException
from app.web import templates
from sqlalchemy import text
from alembic.config import Config
from alembic.script import ScriptDirectory
from app.core.config import ENV, INTEGRATIONS_MODE
from app.core.database import engine
from app.core.logging import setup_logging
from app.core.mostral_pos import is_pos_path, private_transport_allowed
from app.services.dys_catalog import configured_fetch, configured_product_fetch
from app.api import expiry_chat, expiry_notices, invoice, mp, page, page_reports_statistics
from app.api import access, business, dashboard, registers, credits, expiries, restock, settings as settings_routes
from app.api import mostral_pos, mostral_pos_web, received_orders, supplier_price_review, supplier_prices, suppliers_hub
from app.services.mostral_pos_access import AccessDenied
from app.services.mostral_pos_cash import PosCashError

setup_logging()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app):
    # El esquema se cambia exclusivamente mediante Alembic.
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))
        revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    expected = ScriptDirectory.from_config(Config("alembic.ini")).get_current_head()
    if revision != expected:
        raise RuntimeError("La base no está en la revisión esperada; aplicar las migraciones antes de iniciar")
    logger.info("Inicio | entorno=%s | integraciones=%s | migración=%s", ENV, INTEGRATIONS_MODE, revision)
    from app.core.database import SessionLocal
    from app.services.access import ensure_local_admin
    with SessionLocal() as db:
        ensure_local_admin(db)
    app.state.workers = None
    if ENV != "test":
        from app.services.worker import Workers
        app.state.workers = Workers()
        app.state.workers.start()
    try:
        yield
    finally:
        if app.state.workers:
            app.state.workers.close()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None,
              dependencies=[Depends(access.require_web_access)])
app.state.integrations_mode = INTEGRATIONS_MODE
app.state.restock_catalog_fetch = configured_fetch()
app.state.restock_product_fetch = configured_product_fetch()
from app.core.request_limits import RequestLimits
app.add_middleware(RequestLimits)
app.include_router(mp.router)
app.include_router(page.router)
app.include_router(invoice.router)
app.include_router(page_reports_statistics.router)
app.include_router(access.router)
app.include_router(settings_routes.router)
app.include_router(business.router)
app.include_router(dashboard.router)
app.include_router(registers.router)
app.include_router(credits.router)
app.include_router(restock.router)
app.include_router(expiry_notices.router)
app.include_router(expiries.router)
app.include_router(expiry_chat.router)
app.include_router(mostral_pos.router)
app.include_router(mostral_pos_web.router)
app.include_router(suppliers_hub.router)
app.include_router(supplier_prices.router)
app.include_router(received_orders.router)
app.include_router(supplier_price_review.router)
app.add_exception_handler(AccessDenied, mostral_pos.access_error)
app.add_exception_handler(PosCashError, mostral_pos.cash_error)
assets = Path(__file__).resolve().parent / "assets"


@app.get("/sw.js")
def service_worker():
    return Response((assets / "sw.js").read_bytes(), media_type="application/javascript",
                    headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-store"})


if assets.is_dir():
    app.mount("/assets", StaticFiles(directory=assets), name="assets")
if ENV in {"development", "test"} and INTEGRATIONS_MODE == "mock":
    from app.api import dev, test_errors
    app.include_router(dev.router)
    app.include_router(test_errors.router)


@app.get("/", include_in_schema=False)
def home():
    return RedirectResponse("/page/invoice")


@app.get("/health", include_in_schema=False)
def health():
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))
    return {"status": "ok", "environment": ENV, "integrations": INTEGRATIONS_MODE}


@app.get("/health/workers", include_in_schema=False)
def worker_health():
    workers = getattr(app.state, "workers", None)
    report = workers.status() if workers else {"status": "inactive", "tasks": {}}
    return JSONResponse(report, status_code=200 if report["status"] == "ok" else 503)


@app.middleware("http")
async def privacy_headers(request, call_next):
    if is_pos_path(request.scope["path"]) and not private_transport_allowed(request):
        response = mostral_pos.error_response(404, "not_found", "No encontramos esa ruta.")
    else:
        response = await call_next(request)
    if getattr(request.state, "new_session_token", None):
        from app.services.access import COOKIE
        response.set_cookie(COOKIE, request.state.new_session_token, max_age=43200,
                            httponly=True, secure=cookie_secure(request, production=ENV == "production"), samesite="lax")
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
    if not request.url.path.startswith("/assets/"):
        response.headers["Cache-Control"] = "no-store"
    return response


def error_response(request, status, message, headers=None):
    if status == 303:
        return Response(status_code=303, headers=headers)
    if "text/html" in request.headers.get("accept", "") and not request.url.path.startswith("/mp/"):
        title = "No encontramos esa página" if status == 404 else "No pudimos completar la operación"
        return templates.TemplateResponse(request=request, name="error.html", context={"title": title, "message": message},
                                          status_code=status, headers=headers)
    return JSONResponse({"detail": message}, status_code=status, headers=headers)


@app.exception_handler(StarletteHTTPException)
async def http_error(request, error):
    if is_pos_path(request.scope["path"]) and error.status_code == 404:
        return mostral_pos.error_response(404, "not_found", "No encontramos esa operación.")
    message = error.detail if isinstance(error.detail, str) else "Revisá los datos y volvé a intentarlo"
    return error_response(request, error.status_code, message, error.headers)


@app.exception_handler(RequestValidationError)
async def invalid_request(request, error):
    if is_pos_path(request.scope["path"]):
        return mostral_pos.error_response(422, "invalid_request", "Revisá los datos de la solicitud.")
    return error_response(request, 422, "Revisá los filtros y los datos del formulario; algún valor no es válido.")


@app.exception_handler(Exception)
async def unexpected_error(request, error):
    logger.error("Error web inesperado | tipo=%s", type(error).__name__)
    if is_pos_path(request.scope["path"]):
        return mostral_pos.error_response(503, "temporarily_unavailable", "La operación no pudo confirmarse.")
    return error_response(request, 500, "La operación no pudo confirmarse. Si estabas facturando, revisá las solicitudes guardadas antes de repetirla.")
