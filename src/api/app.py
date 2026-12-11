"""FastAPI factory; lifespan owns only lightweight server resources."""

import asyncio
from contextlib import asynccontextmanager
import logging
from pathlib import Path
import sys
import uuid

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.exceptions import HTTPException

from api.presenters import error_response, present_error, present_result
from api.runner import ExperimentBusy, ExperimentRunner, ServerClosing
from api.schemas import CapabilitiesResponse, ErrorResponse, QueryRequest, QueryResponse, StreamEvent
from api.transport import EVENT_TYPES, EventChannel, ExperimentResponse, NDJSONResponse, stream_event_schema
from application import run_query
from instrumentation import RunMetrics
from logging_config import LoggingFailure, close_logging, configure_logging
from query_options import LANGUAGES, MODE_SOURCES, MODES
from settings import ServerSettings, VERSION

logger = logging.getLogger("bionoesis.api")
WEB_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
ERROR_RESPONSES = {code: {"model": ErrorResponse} for code in (409, 422, 500, 502, 503, 504)}


def execute_query(options, experiment_id, *, control=None, channel=None):
    """Validate and serialize inside the owning worker, including failure payloads."""
    metrics = RunMetrics(control=control, on_progress=(
        (lambda data: channel.publish(control, "progress", data)) if channel is not None else None))
    try:
        if channel is not None:
            channel.wait_started(control)
        on_chunk = ((lambda text: channel.publish(control, "chunk", {"text": text}))
                    if channel is not None else None)
        outcome = run_query(options, metrics, experiment_id, on_chunk=on_chunk)
        metrics.checkpoint()
        return JSONResponse(present_result(outcome).model_dump(mode="json"))
    except (Exception, SystemExit) as error:
        try:
            logger.error("event=run_failed error_type=%s", type(error).__name__)
        except LoggingFailure:
            pass
        status, body = present_error(error, metrics, experiment_id)
        return JSONResponse(body.model_dump(mode="json"), status_code=status)


def capabilities(settings):
    return CapabilitiesResponse(
        software_version=VERSION,
        modes=[{"mode": mode, "sources": list(sources)} for mode, sources in MODE_SOURCES.items()],
        languages=list(LANGUAGES), default_model=settings.default_model,
        allowed_models=list(settings.allowed_models),
        streaming={"available": True, "events": EVENT_TYPES},
        request_schema=QueryRequest.model_json_schema(),
        parameter_applicability={
            name: (["document", "hybrid"] if name in ("limit", "top_k", "abstracts_only") else list(MODES))
            for name in QueryRequest.model_fields},
    )


class HealthResponse(BaseModel):
    status: str
    version: str
    busy: bool


def create_app(settings: ServerSettings | None = None):
    """Construct an isolated server; do not check external dependencies here."""
    settings = settings if settings is not None else ServerSettings.from_env()

    @asynccontextmanager
    async def lifespan(app):
        path = settings.log_file
        try:
            if path is not None:
                path = Path(path).absolute()
                path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        except OSError:
            raise RuntimeError("Cannot create the requested server log directory.") from None
        try:
            configuration = configure_logging(level=settings.log_level, path=path)
        except FileExistsError:
            raise RuntimeError("Server log destination already exists; choose a new file.") from None
        except OSError:
            raise RuntimeError("Cannot create or open the requested server log file.") from None
        runner = None
        try:
            if path is not None:
                print(f"BioNoesis application log: {str(path)!r}", file=sys.stderr, flush=True)
            runner = ExperimentRunner()
            app.state.runner = runner
            yield
        finally:
            try:
                if runner is not None:
                    closing = asyncio.create_task(asyncio.to_thread(runner.close))
                    interrupted = False
                    while not closing.done():
                        try:
                            await asyncio.shield(closing)
                        except asyncio.CancelledError:
                            # Do not close log handlers while the worker still uses them.
                            interrupted = True
                    closing.result()
                    if interrupted:
                        raise asyncio.CancelledError
            finally:
                close_logging(configuration)

    app = FastAPI(title="BioNoesis", version=VERSION, lifespan=lifespan)
    app.state.settings = settings

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, error):
        # Pydantic's default errors include input values and arbitrary exception text.
        allowed = {"body", *QueryRequest.model_fields}
        details = [{"location": [part if isinstance(part, int) or part in allowed else "<unknown>"
                                  for part in item["loc"]], "kind": item["type"]}
                   for item in error.errors()]
        body = error_response("invalid_request", "Request parameters are invalid.", details=details)
        return JSONResponse(body.model_dump(mode="json"), status_code=422)

    @app.exception_handler(HTTPException)
    async def http_error(request, error):
        body = error_response("http_error", "The requested HTTP operation is not available.")
        return JSONResponse(body.model_dump(mode="json"), status_code=error.status_code,
                            headers=error.headers)

    @app.get("/api/v1/health", response_model=HealthResponse, tags=["Server"])
    async def health():
        """Process liveness only; no model, database, network or readiness probe."""
        return HealthResponse(status="ok", version=VERSION, busy=app.state.runner.busy)

    @app.get("/api/v1/capabilities", response_model=CapabilitiesResponse, tags=["Server"])
    async def get_capabilities():
        """Configured capabilities only; installed model availability is not checked."""
        return capabilities(settings)

    def admit(payload, *, stream):
        if payload.model is not None and payload.model not in settings.allowed_models:
            body = error_response("model_not_allowed", "The selected model is not allowed by this server.")
            return JSONResponse(body.model_dump(mode="json"), status_code=422)
        experiment_id = str(uuid.uuid4())
        options = payload.options(settings, stream=stream)
        channel = EventChannel(settings) if stream else None
        try:
            future, control = app.state.runner.submit(
                experiment_id, lambda control: execute_query(options, experiment_id, control=control, channel=channel))
        except ExperimentBusy:
            body = error_response("experiment_in_progress", "Another experiment is still running.")
            return JSONResponse(body.model_dump(mode="json"), status_code=409)
        except ServerClosing:
            body = error_response("server_closing", "The server is shutting down.")
            return JSONResponse(body.model_dump(mode="json"), status_code=503)
        return ExperimentResponse(future, control, experiment_id, channel=channel, mode=payload.mode)

    @app.post("/api/v1/query", response_model=QueryResponse, responses=ERROR_RESPONSES, tags=["Query"])
    async def query(payload: QueryRequest):
        """Execute one experiment. Concurrent experiments are rejected, never queued."""
        return admit(payload, stream=False)

    @app.post("/api/v1/query/stream", response_model=StreamEvent, response_class=NDJSONResponse,
              responses={200: {"description": "One versioned event per NDJSON line.", "content": {
                  "application/x-ndjson": {"schema": stream_event_schema()}}}, **{
                  code: {"content": {"application/json": {
                  "schema": {"$ref": "#/components/schemas/ErrorResponse"}}}}
                  for code in (409, 422, 503)}}, tags=["Query"])
    async def stream_query(payload: QueryRequest):
        """Stream NDJSON; failures after HTTP 200 are terminal error events."""
        return admit(payload, stream=True)

    index = WEB_DIST / "index.html"
    assets = WEB_DIST / "assets"
    if index.is_file() and assets.is_dir():
        @app.get("/", include_in_schema=False)
        async def web_index():
            return FileResponse(index, headers={"Cache-Control": "no-cache"})

        app.mount("/assets", StaticFiles(directory=assets), name="assets")

    return app
