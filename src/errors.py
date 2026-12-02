"""Application errors independent of terminal exit codes and HTTP responses."""


class ModelUnavailable(RuntimeError):
    """The selected generation model is not installed on the configured server."""
