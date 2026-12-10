from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator, Optional

from fastapi import FastAPI

from app.adapters.base import PipelineRunner
from app.adapters.mock_pipeline import MockPipelineRunner
from app.adapters.real_pipeline import RealPipelineRunner
from app.api.routes import router as v1_router
from app.config import SERVICE_VERSION, Settings
from app.core.errors import register_exception_handlers
from app.core.queue import SingleWorkerQueue
from app.storage.job_store import JobStore

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger("ai_service.main")


def _build_runner(settings: Settings) -> PipelineRunner:
    if settings.ai_mode == "real":
        return RealPipelineRunner(settings)
    return MockPipelineRunner(settings)


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    cfg = settings or Settings.from_env()
    store = JobStore(
        db_path=cfg.db_path,
        artifacts_dir=cfg.artifacts_dir,
        retention_hours=cfg.artifact_retention_hours,
    )
    runner = _build_runner(cfg)
    worker_queue = SingleWorkerQueue(store=store, runner=runner)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        recovered = store.recover_interrupted_jobs()
        if recovered:
            logger.warning("recovered_interrupted_jobs count=%d", recovered)
        cleaned = store.cleanup_expired()
        if cleaned:
            logger.info("cleaned_expired_jobs count=%d", cleaned)
        worker_queue.start()
        logger.info("ai_service_started mode=%s storage=%s", cfg.ai_mode, cfg.storage_dir)
        try:
            yield
        finally:
            worker_queue.stop()
            logger.info("ai_service_stopped")

    app = FastAPI(
        title="Dance Skill AI Service",
        version=SERVICE_VERSION,
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.store = store
    app.state.runner = runner
    app.state.worker_queue = worker_queue

    register_exception_handlers(app)
    app.include_router(v1_router)
    return app


app = create_app()
