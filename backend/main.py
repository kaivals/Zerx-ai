"""
ZERX Backend — FastAPI application entry point.
"""
import asyncio
import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from src.config.settings import settings
from src.models.db import create_tables
from src.registry.store import init_registry
from src.providers.provider_registry import adapters, close_adapters
from src.providers.discovery import run_forever as refresh_providers_forever
from src.storage.r2_storage import r2_storage

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    logger.info("ZERX starting up...")
    await create_tables()
    logger.info("Database tables ready")

    await init_registry()
    from src.quota.fair_use import restore_provider_counters
    await restore_provider_counters()
    from src.api.limits import load as load_limits
    await load_limits()  # limits an admin changed in the app
    from src.skills import seed as seed_skills
    await seed_skills()  # built-in skills and agents  # providers whose free quota is spent today stay skipped after a restart
    from src.api.owl_index import seed as seed_owl, crawl_forever as owl_crawl_forever
    await seed_owl()  # Owl's default news sources

    # Log which providers are configured
    configured = adapters()
    if configured:
        logger.info("Configured providers: %s", list(configured.keys()))
    else:
        logger.warning(
            "No provider API keys configured! "
            "Add at least ZERX_OPENROUTER_API_KEY (or ZERX_OLLAMA_BASE_URL) to .env to enable AI responses."
        )
    # First pass runs in the background too: a slow provider must not block startup.
    refresh_task = asyncio.create_task(refresh_providers_forever())
    tasks_loop = asyncio.create_task(run_tasks_forever())
    owl_loop = asyncio.create_task(owl_crawl_forever())

    if r2_storage.enabled:
        if await r2_storage.check_connection():
            logger.info("R2 storage connected (bucket %s)", settings.zerx_r2_bucket_name)
        else:
            logger.error("R2 storage configured but unreachable — uploads will fail")
    else:
        logger.warning("R2 storage not configured — file uploads disabled")

    yield

    # Shutdown
    logger.info("ZERX shutting down")
    refresh_task.cancel()
    tasks_loop.cancel()
    owl_loop.cancel()
    await close_adapters()


app = FastAPI(
    title="ZERX AI Assistant",
    description="Universal AI assistant powered by a free model pool",
    version="1.0.0",
    lifespan=lifespan,
    # API docs only outside production; the public API is documented in the README.
    docs_url=None if settings.is_production else "/docs",
    redoc_url=None if settings.is_production else "/redoc",
    openapi_url=None if settings.is_production else "/openapi.json",
)

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Routers
from src.api.auth import router as auth_router
from src.api.connections import router as connections_router
from src.api.memory import router as memory_router
from src.api.tasks import router as tasks_router, run_tasks_forever
from src.api.images import router as images_router
from src.api.google_auth import router as google_router
from src.api.gmail import router as gmail_router
from src.api.limits import router as limits_router
from src.api.agents import router as agents_router
from src.api.chat import router as chat_router
from src.api.admin import router as admin_router
from src.api.usage import router as usage_router
from src.api.files import router as files_router
from src.api.tokens import router as tokens_router
from src.api.models import router as models_router
from src.api.owl_index import router as owl_router
from src.api.owl_api import router as owl_api_router

app.include_router(auth_router, prefix="/api")
app.include_router(chat_router, prefix="/api")
app.include_router(admin_router, prefix="/api")
app.include_router(usage_router, prefix="/api")
app.include_router(files_router, prefix="/api")
app.include_router(tokens_router, prefix="/api")
app.include_router(models_router, prefix="/api")
app.include_router(memory_router, prefix="/api")
app.include_router(tasks_router, prefix="/api")
app.include_router(images_router, prefix="/api")
app.include_router(connections_router, prefix="/api")
app.include_router(google_router, prefix="/api")
app.include_router(gmail_router, prefix="/api")
app.include_router(limits_router, prefix="/api")
app.include_router(agents_router, prefix="/api")
app.include_router(owl_router, prefix="/api")
app.include_router(owl_api_router, prefix="/api")


@app.get("/api/health")
async def health():
    from src.cache.kv import cache
    return {"status": "ok", "version": "1.0.0", "file_storage": r2_storage.enabled, "cache": cache.backend}
