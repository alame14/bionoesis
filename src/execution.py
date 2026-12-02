"""Small cooperative cancellation primitive for synchronous application work."""

from threading import Event


class ExecutionCancelled(RuntimeError):
    """The owner requested that execution stop at its next safe checkpoint."""


class OutputBlocked(ExecutionCancelled):
    """A bounded output channel could not accept an event before its deadline."""


class RunControl:
    """Never attempt to kill a thread or close another thread's HTTP connection."""

    def __init__(self):
        self._cancelled = Event()

    def cancel(self):
        self._cancelled.set()

    @property
    def cancelled(self):
        return self._cancelled.is_set()

    def checkpoint(self):
        if self._cancelled.is_set():
            raise ExecutionCancelled("Execution cancelled")

    def wait(self, seconds):
        """Wait for a retry delay, waking immediately when cancellation is requested."""
        self._cancelled.wait(seconds)
        self.checkpoint()
