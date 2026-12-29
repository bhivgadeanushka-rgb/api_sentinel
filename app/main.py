"""FastAPI application entrypoint for API Sentinel."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app import db
from app.config import get_settings
from app.routes import router
from app.scheduler import scheduler

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger("api_sentinel")

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings = get_settings()
    if settings.database_url:
        try:
            db.init_db()
            logger.info("Database schema initialized.")
        except Exception:
            logger.exception("Database initialization failed during startup.")
    else:
        logger.warning("DATABASE_URL is not set; skipping DB schema initialization.")

    if settings.enable_scheduler and settings.database_url:
        scheduler.start()
    elif not settings.enable_scheduler:
        logger.info("Scheduler disabled via ENABLE_SCHEDULER=false.")

    yield

    await scheduler.stop()


app = FastAPI(
    title="API Sentinel",
    description="API Monitoring & Failure Detection System",
    version="1.0.0",
    lifespan=lifespan,
)

app.include_router(router)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
def serve_dashboard() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "index.html"))
