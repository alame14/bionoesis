"""One immediately admitted experiment per server instance, without a waiting queue."""

from concurrent.futures import ThreadPoolExecutor
import logging
import sys
from threading import Lock

from starlette.responses import Response

from execution import RunControl
from logging_config import LoggingFailure, experiment_logging

logger = logging.getLogger("bionoesis.api")


class ExperimentBusy(RuntimeError):
    """Another experiment still owns this server's execution capacity."""


class ServerClosing(RuntimeError):
    """The lifespan is draining and no longer admits experiments."""


class ExperimentRunner:
    def __init__(self):
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="bionoesis")
        self._lock = Lock()
        self._active = None
        self._closing = False

    @property
    def busy(self):
        with self._lock:
            return self._active is not None

    def submit(self, experiment_id, work):
        """Reserve capacity before submission; work receives its cancellation control."""
        with self._lock:
            if self._closing:
                raise ServerClosing("Server is shutting down")
            if self._active is not None:
                raise ExperimentBusy("An experiment is already running")
            control = RunControl()
            self._active = control
            try:
                future = self._executor.submit(self._run, experiment_id, control, work)
            except BaseException:
                self._active = None
                raise
        return future, control

    def _run(self, experiment_id, control, work):
        result = None
        try:
            with experiment_logging(experiment_id):
                logger.info("event=run_started")
                try:
                    result = work(control)
                    return result
                finally:
                    pending_error = sys.exc_info()[0] is not None
                    try:
                        logger.info("event=run_finished outcome=%s",
                                    "error_or_interruption" if pending_error else "returned")
                    except LoggingFailure:
                        # The HTTP adapter has already classified pipeline errors.
                        # Preserve those just as we preserve propagating exceptions.
                        returned_error = isinstance(result, Response) and result.status_code >= 400
                        if not pending_error and not returned_error:
                            raise
        finally:
            # HTTP cancellation must never release capacity on the worker's behalf.
            with self._lock:
                self._active = None

    def close(self):
        """Stop admissions and wait for actual cleanup; cancellation is cooperative."""
        with self._lock:
            self._closing = True
            if self._active is not None:
                self._active.cancel()
        self._executor.shutdown(wait=True)
