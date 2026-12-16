"""Practice Desk FastAPI application entrypoint."""

from contextlib import asynccontextmanager
import threading

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.database import init_db
from app.logging_utils import get_logger, log_event
from app.routers import (
    auth_router,
    clients_router,
    documents_router,
    firms_router,
    observability_router,
    search_chat_router,
)

logger = get_logger("practicedesk.api")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    settings = get_settings()
    if settings.embedded_worker:
        from app.seed import seed_demo_data
        from app.worker import run_worker_loop

        # Create demo firms/users synchronously (<0.3s), then sequentially import fixtures & run worker loop
        # so extraction never overlaps in memory on constrained hosts.
        seed_demo_data(import_fixtures=False)

        def _seed_and_run_worker() -> None:
            try:
                seed_demo_data(import_fixtures=True)
            except Exception as exc:
                log_event(logger, "error", "Demo fixture seed failed", error=str(exc))
            run_worker_loop(register_signals=False)

        threading.Thread(target=_seed_and_run_worker, daemon=True).start()
        log_event(logger, "info", "Embedded background worker and seed thread started")
    log_event(logger, "info", "Practice Desk API initialized")
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Practice Desk API",
        version="1.0.0",
        description="Multi-tenant Document Intelligence for Accounting Practices",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(auth_router.router)
    app.include_router(firms_router.router)
    app.include_router(clients_router.router)
    app.include_router(documents_router.router)
    app.include_router(search_chat_router.router)
    app.include_router(observability_router.router)
    return app


app = create_app()
