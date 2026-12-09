"""Explicit purchase-order state machine with preconditions and side effects."""

from dataclasses import dataclass

# Target states reachable from each state. Shipment/delivery states belong to Phase 7.
ALLOWED: dict[str, set[str]] = {
    "draft": {"pending_approval", "cancelled"},
    "pending_approval": {"approved", "rejected", "draft", "cancelled"},
    "approved": {"sent", "draft", "cancelled"},
    "rejected": {"draft", "cancelled"},
    "sent": {"awaiting_confirmation", "confirmed", "partially_confirmed", "cancelled"},
    "awaiting_confirmation": {
        "confirmed",
        "partially_confirmed",
        "discrepancy_detected",
        "cancelled",
    },
    "confirmed": {"in_fulfillment", "confirmed", "partially_confirmed", "discrepancy_detected"},
    "partially_confirmed": {"confirmed", "discrepancy_detected", "cancelled"},
    "discrepancy_detected": {"confirmed", "partially_confirmed", "approved", "cancelled"},
    "in_fulfillment": {"ready_for_shipment", "discrepancy_detected"},
    "ready_for_shipment": {"discrepancy_detected"},
    "cancelled": set(),
}

# Only these states permit structural edits; anything else needs a revision.
EDITABLE = {"draft", "rejected"}
# States in which the approved snapshot may not be altered.
LOCKED_FINANCIAL = {
    "approved",
    "sent",
    "awaiting_confirmation",
    "confirmed",
    "partially_confirmed",
    "in_fulfillment",
    "ready_for_shipment",
}


class TransitionError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Transition:
    source: str
    target: str
    actor_permission: str | None
    side_effect: str | None = None


def _t(
    source: str, target: str, permission: str | None = None, effect: str | None = None
) -> Transition:
    return Transition(source, target, permission, effect)


TRANSITIONS: dict[tuple[str, str], Transition] = {
    ("draft", "pending_approval"): _t("draft", "pending_approval", "purchase_order.write"),
    ("draft", "cancelled"): _t("draft", "cancelled", "purchase_order.write", "cancel"),
    ("pending_approval", "approved"): _t(
        "pending_approval", "approved", "purchase_order.approve", "snapshot"
    ),
    ("pending_approval", "rejected"): _t("pending_approval", "rejected", "purchase_order.approve"),
    ("pending_approval", "draft"): _t("pending_approval", "draft", "purchase_order.write"),
    ("pending_approval", "cancelled"): _t(
        "pending_approval", "cancelled", "purchase_order.write", "cancel"
    ),
    ("approved", "sent"): _t("approved", "sent", "purchase_order.route", "route"),
    ("approved", "draft"): _t("approved", "draft", "purchase_order.write", "amend"),
    ("approved", "cancelled"): _t("approved", "cancelled", "purchase_order.write", "cancel"),
    ("rejected", "draft"): _t("rejected", "draft", "purchase_order.write", "amend"),
    ("rejected", "cancelled"): _t("rejected", "cancelled", "purchase_order.write", "cancel"),
    ("sent", "awaiting_confirmation"): _t("sent", "awaiting_confirmation"),
    ("sent", "confirmed"): _t("sent", "confirmed"),
    ("sent", "partially_confirmed"): _t("sent", "partially_confirmed"),
    ("sent", "cancelled"): _t("sent", "cancelled", "purchase_order.write", "cancel"),
}

TRANSITIONS.update(
    {
        ("awaiting_confirmation", "confirmed"): _t("awaiting_confirmation", "confirmed"),
        ("awaiting_confirmation", "partially_confirmed"): _t(
            "awaiting_confirmation", "partially_confirmed"
        ),
        ("awaiting_confirmation", "discrepancy_detected"): _t(
            "awaiting_confirmation", "discrepancy_detected"
        ),
        ("awaiting_confirmation", "cancelled"): _t(
            "awaiting_confirmation", "cancelled", "purchase_order.write", "cancel"
        ),
        ("confirmed", "in_fulfillment"): _t("confirmed", "in_fulfillment", "purchase_order.write"),
        ("confirmed", "confirmed"): _t("confirmed", "confirmed"),
        ("confirmed", "partially_confirmed"): _t("confirmed", "partially_confirmed"),
        ("confirmed", "discrepancy_detected"): _t("confirmed", "discrepancy_detected"),
        ("partially_confirmed", "confirmed"): _t("partially_confirmed", "confirmed"),
        ("partially_confirmed", "discrepancy_detected"): _t(
            "partially_confirmed", "discrepancy_detected"
        ),
        ("partially_confirmed", "cancelled"): _t(
            "partially_confirmed", "cancelled", "purchase_order.write", "cancel"
        ),
        ("discrepancy_detected", "confirmed"): _t("discrepancy_detected", "confirmed"),
        ("discrepancy_detected", "partially_confirmed"): _t(
            "discrepancy_detected", "partially_confirmed"
        ),
        ("discrepancy_detected", "approved"): _t(
            "discrepancy_detected", "approved", "purchase_order.approve", "reapprove"
        ),
        ("discrepancy_detected", "cancelled"): _t(
            "discrepancy_detected", "cancelled", "purchase_order.write", "cancel"
        ),
        ("in_fulfillment", "ready_for_shipment"): _t(
            "in_fulfillment", "ready_for_shipment", "purchase_order.write"
        ),
        ("in_fulfillment", "discrepancy_detected"): _t("in_fulfillment", "discrepancy_detected"),
        ("ready_for_shipment", "discrepancy_detected"): _t(
            "ready_for_shipment", "discrepancy_detected"
        ),
    }
)


def can_transition(current: str, target: str) -> bool:
    return target in ALLOWED.get(current, set())


def require_transition(current: str, target: str) -> Transition:
    if current == target:
        raise TransitionError("no_state_change", f"order is already {current}")
    if not can_transition(current, target):
        raise TransitionError(
            "invalid_transition", f"cannot move a purchase order from {current} to {target}"
        )
    return TRANSITIONS[(current, target)]


def require_editable(status: str) -> None:
    if status not in EDITABLE:
        raise TransitionError(
            "order_locked",
            f"purchase order in state {status} cannot be edited; create a revision instead",
        )


def require_unlocked_financials(status: str) -> None:
    if status in LOCKED_FINANCIAL:
        raise TransitionError(
            "financial_snapshot_locked",
            f"approved financial values are frozen in state {status}",
        )
