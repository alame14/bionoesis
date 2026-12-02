"""Application errors independent of terminal exit codes and HTTP responses."""


class ModelUnavailable(RuntimeError):
    """The selected generation model is not installed on the configured server."""


class ProteinResolutionError(ValueError):
    """An invalid, missing, ambiguous or nonhuman protein cannot be resolved."""


class ContextBudgetError(ValueError):
    """The fixed prompt and question exceed the existing hybrid budget."""


class EmbeddingUnavailable(ValueError):
    """A complete supported local embedding snapshot is required."""
