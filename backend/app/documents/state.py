"""Explicit document lifecycle transitions; invalid transitions are rejected."""

from backend.app.documents.ingest import IngestError

STATUSES = (
    "uploaded",
    "queued",
    "processing",
    "extracted",
    "validation_failed",
    "ready_for_review",
    "approved",
    "rejected",
    "failed",
    "archived",
)

TRANSITIONS: dict[str, set[str]] = {
    "uploaded": {"queued", "processing", "failed", "archived"},
    "queued": {"processing", "failed", "archived"},
    "processing": {"extracted", "failed", "queued"},
    "extracted": {"ready_for_review", "validation_failed", "processing", "archived"},
    "validation_failed": {"ready_for_review", "approved", "rejected", "processing", "archived"},
    "ready_for_review": {"approved", "rejected", "processing", "archived"},
    "approved": {"processing", "archived"},
    "rejected": {"processing", "archived"},
    "failed": {"queued", "processing", "archived"},
    "archived": set(),
}

REVIEWABLE = {"extracted", "validation_failed", "ready_for_review"}


class TransitionError(IngestError):
    def __init__(self, current: str, target: str) -> None:
        super().__init__(
            "invalid_transition",
            f"document status {current!r} cannot change to {target!r}",
            status_code=409,
        )


def can_transition(current: str, target: str) -> bool:
    return target in TRANSITIONS.get(current, set())


def transition(document: object, target: str) -> None:
    current = document.status
    if not can_transition(current, target):
        raise TransitionError(current, target)
    document.status = target
