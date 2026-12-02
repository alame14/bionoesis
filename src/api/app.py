"""FastAPI factory; lifespan owns only lightweight server resources."""

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from pydantic import BaseModel

from api.runner import ExperimentRunner
from logging_config import close_logging, configure_logging
from settings import ServerSettings, VERSION


class HealthResponse(BaseModel):
    status: str
    version: str
    busy: bool


def create_app(settings: ServerSettings | None = None):
    """Construct an isolated server; do not check external dependencies here."""
    settings = settings if settings is not None else ServerSettings.from_env()

    @asynccontextmanager
    async def lifespan(app):
        configuration = configure_logging(level=settings.log_level, path=settings.log_file)
        runner = None
        try:
            runner = ExperimentRunner()
            app.state.runner = runner
            yield
        finally:
            try:
                if runner is not None:
                    await asyncio.to_thread(runner.close)
            finally:
                close_logging(configuration)

    app = FastAPI(title="BioNoesis", version=VERSION, lifespan=lifespan)
    app.state.settings = settings

    @app.get("/api/v1/health", response_model=HealthResponse, tags=["Server"])
    async def health():
        """Process liveness only; no model, database, network or readiness probe."""
        return HealthResponse(status="ok", version=VERSION, busy=app.state.runner.busy)

    return app
