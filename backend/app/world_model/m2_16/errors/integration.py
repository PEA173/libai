"""Integration layer errors (contract violations, preview, commit)."""
from dataclasses import dataclass


class IntegrationContractError(Exception):
    """Raised when Narrative output violates Intervention Contract."""
    pass


class PreviewError(Exception):
    """Preview stage error."""
    pass


class CommitError(Exception):
    """Commit stage error."""
    pass


@dataclass
class PreviewGenerationError(PreviewError):
    """Preview generation failed."""
    intervention_id: str
    reason: str
    retryable: bool = True


@dataclass
class CommitFailedError(CommitError):
    """Commit execution failed."""
    intervention_id: str
    preview_id: str
    reason: str
    retryable: bool = True