"""Configure application-only text logging without changing library loggers."""

from datetime import datetime, timezone
import logging
import sys


class LoggingFailure(OSError):
    """A requested log destination stopped accepting events."""


class StrictStreamHandler(logging.StreamHandler):
    """Fail visibly instead of printing logging's potentially sensitive traceback."""

    def handleError(self, record):
        raise LoggingFailure("Cannot write application logs") from None


class RunFilter(logging.Filter):
    def __init__(self, experiment_id):
        super().__init__()
        self.experiment_id = experiment_id

    def filter(self, record):
        record.experiment_id = self.experiment_id
        return True


class UTCFormatter(logging.Formatter):
    def formatTime(self, record, datefmt=None):
        return datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def configure_logging(experiment_id, level="INFO", path=None):
    """Attach owned handlers; exclusive file creation also protects symlinks."""
    logger = logging.getLogger("bionoesis")
    previous = (logger.level, logger.propagate)
    handlers = []
    stream = None
    try:
        if path is not None:
            stream = open(path, "x", encoding="utf-8")
        formatter = UTCFormatter("%(asctime)s %(levelname)s %(name)s experiment_id=%(experiment_id)s %(message)s")
        for output in ([sys.stderr, stream] if stream is not None else [sys.stderr]):
            handler = StrictStreamHandler(output)
            handler.setLevel(level)
            handler.setFormatter(formatter)
            handler.addFilter(RunFilter(experiment_id))
            logger.addHandler(handler)
            handlers.append(handler)
        logger.setLevel(level)
        logger.propagate = False
    except BaseException:
        for handler in handlers:
            logger.removeHandler(handler)
            handler.close()
        if stream is not None:
            stream.close()
        raise
    return logger, handlers, stream, previous


def close_logging(configuration):
    """Remove only our handlers and restore the host logger configuration."""
    logger, handlers, stream, previous = configuration
    try:
        for handler in handlers:
            logger.removeHandler(handler)
            handler.close()
    finally:
        logger.setLevel(previous[0])
        logger.propagate = previous[1]
        if stream is not None:
            try:
                stream.close()
            except OSError:
                raise LoggingFailure("Cannot close application logs") from None
