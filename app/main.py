import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from app.core.cache import cache
from app.core.config import settings
from app.core.database import SessionLocal, engine
from app.core.events import bus
from app.core.exceptions import register_exception_handlers
from app.core.logging import RequestContextMiddleware, get_logger, setup_logging
from app.core.metrics import MetricsMiddleware, metrics_response
from app.modules.payments.reconciler import reconciler_lifespan
from app.modules.registry import ROUTERS, import_models, register_event_handlers

setup_logging()
logger = get_logger("app")
_started_at = time.time()


@asynccontextmanager
async def lifespan(_: FastAPI):
    unsafe = settings.unsafe_production_defaults()
    if unsafe:
        raise RuntimeError(f"Secrets de dev utilisés en production : {', '.join(unsafe)}")
    logger.info(
        "startup",
        version=settings.VERSION,
        environment=settings.ENVIRONMENT,
        cache="redis" if settings.REDIS_URL else "memory",
        payment_mode=settings.PAYMENT_MODE,
    )
    async with reconciler_lifespan():
        yield
    await cache.backend.close()
    await engine.dispose()
    logger.info("shutdown")


def create_app() -> FastAPI:
    import_models()
    register_event_handlers()
    bus.configure(SessionLocal)

    app = FastAPI(
        title=settings.APP_NAME,
        version=settings.VERSION,
        description="API de la marketplace LocalMarket — producteurs locaux du Burkina Faso.",
        openapi_url=f"{settings.API_V1_PREFIX}/openapi.json",
        docs_url=f"{settings.API_V1_PREFIX}/docs",
        redoc_url=f"{settings.API_V1_PREFIX}/redoc",
        lifespan=lifespan,
    )
    app.add_middleware(GZipMiddleware, minimum_size=1024)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID"],
    )
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(MetricsMiddleware)
    register_exception_handlers(app)

    for router in ROUTERS:
        app.include_router(router, prefix=settings.API_V1_PREFIX)

    if settings.MEDIA_STORAGE == "local":
        # En production, préférer S3 + CDN ; nginx relaie /media vers l'API.
        Path(settings.MEDIA_ROOT).mkdir(parents=True, exist_ok=True)
        app.mount(settings.MEDIA_URL, StaticFiles(directory=settings.MEDIA_ROOT), name="media")

    @app.get("/metrics", include_in_schema=False)
    async def metrics():
        return metrics_response()

    @app.get("/health", tags=["health"])
    @app.get(f"{settings.API_V1_PREFIX}/health", tags=["health"], include_in_schema=False)
    async def health() -> dict:
        db_ok = True
        try:
            async with SessionLocal() as session:
                await session.execute(text("SELECT 1"))
        except Exception:
            db_ok = False
            logger.exception("health.database_unreachable")
        return {
            "status": "ok" if db_ok else "degraded",
            "version": settings.VERSION,
            "database": "ok" if db_ok else "error",
            "uptimeSeconds": round(time.time() - _started_at),
        }

    return app


app = create_app()
