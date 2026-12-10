import logging
import mimetypes
import threading
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from .config import Settings
from .core import Engine
from .llm import LLMProvider, build_llm
from .memory import make_store
from .routes_admin import router as admin_router
from .routes_dashboard import router as dashboard_router
from .routes_hooks import router as hooks_router

log = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "dashboard" / "static"
DASHBOARD_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-cache",
}


def _sweep_loop(engine: Engine, stop: threading.Event) -> None:
    while not stop.wait(60):
        try:
            closed = engine.close_idle_sessions()
            if closed:
                log.info("Menutup %d sesi idle", closed)
        except Exception:
            log.exception("Sweeper sesi idle gagal")


KEEP_ALIVE_SECONDS = 600  # Render gratis menidurkan layanan setelah 15 menit tanpa permintaan masuk


def _keep_alive_loop(engine: Engine, stop: threading.Event) -> None:
    """Panggil alamat publik sendiri supaya host gratis tidak menidurkan server."""
    url = f"{engine.settings.public_base_url}/healthz"
    while not stop.wait(KEEP_ALIVE_SECONDS):
        try:
            engine.http.get(url, timeout=30)
        except httpx.HTTPError as exc:
            log.warning("Keep-alive gagal: %s", exc)


def create_app(
    settings: Settings | None = None,
    llm: LLMProvider | None = None,
    store=None,
    http: httpx.Client | None = None,
    **engine_kwargs,
) -> FastAPI:
    settings = settings or Settings.from_env()
    engine = Engine(
        settings,
        llm or build_llm(settings),
        store or make_store(settings.redis_url),
        http,
        **engine_kwargs,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        stop = threading.Event()
        if settings.idle_sweeper:
            threading.Thread(target=_sweep_loop, args=(engine, stop), daemon=True).start()
        if settings.keep_alive and settings.public_base_url.startswith("https://"):
            threading.Thread(target=_keep_alive_loop, args=(engine, stop), daemon=True).start()
        yield
        stop.set()

    app = FastAPI(title="Persona AI Engine", lifespan=lifespan)
    app.state.engine = engine
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.cors_origins),
            allow_methods=["GET", "POST"],
            allow_headers=["Content-Type"],
        )

    @app.middleware("http")
    async def dashboard_security_headers(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/dashboard"):
            response.headers.update(DASHBOARD_HEADERS)
        return response

    @app.get("/", include_in_schema=False)
    def root():
        return RedirectResponse("/dashboard/")

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    app.include_router(admin_router)
    app.include_router(dashboard_router)
    app.include_router(hooks_router)
    mimetypes.add_type("text/javascript", ".js")  # registri Windows kadang memberi text/plain
    mimetypes.add_type("text/css", ".css")
    app.mount("/dashboard", StaticFiles(directory=STATIC_DIR, html=True), name="dashboard")
    return app
