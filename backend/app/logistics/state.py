"""Explicit shipment state machine with cancellation restrictions."""

from dataclasses import dataclass

ALLOWED: dict[str, set[str]] = {
    "draft": {"booked", "awaiting_pickup", "cancelled"},
    "booked": {
        "awaiting_pickup",
        "picked_up",
        "in_transit",
        "customs_clearance",
        "exception",
        "cancelled",
    },
    "awaiting_pickup": {
        "picked_up",
        "in_transit",
        "customs_clearance",
        "exception",
        "cancelled",
    },
    "picked_up": {"in_transit", "customs_clearance", "out_for_delivery", "exception"},
    "in_transit": {"customs_clearance", "out_for_delivery", "delivered", "exception"},
    "customs_clearance": {"in_transit", "out_for_delivery", "delivered", "exception"},
    "out_for_delivery": {"delivered", "exception"},
    "delivered": set(),
    "cancelled": set(),
    "exception": {"in_transit", "customs_clearance", "out_for_delivery", "delivered", "cancelled"},
}

CANCELLABLE = {"draft", "booked", "awaiting_pickup"}
# Statuses where an exception is an expected operational outcome rather than a transition target.
EXCEPTION_CAPABLE = {
    "booked",
    "awaiting_pickup",
    "picked_up",
    "in_transit",
    "customs_clearance",
    "out_for_delivery",
}
TERMINAL = {"delivered", "cancelled"}

# Provider event code to normalized shipment status. Unknown codes keep the current status.
EVENT_STATUS_MAP: dict[str, str] = {
    "REGISTERED": "booked",
    "BOOKED": "booked",
    "AWAITING_PICKUP": "awaiting_pickup",
    "PICKED_UP": "picked_up",
    "DEPARTED": "in_transit",
    "ARRIVED_PORT": "in_transit",
    "IN_TRANSIT": "in_transit",
    "CUSTOMS_HOLD": "customs_clearance",
    "CUSTOMS_CLEARED": "in_transit",
    "OUT_FOR_DELIVERY": "out_for_delivery",
    "DELIVERED": "delivered",
    "DELIVERY_FAILED": "exception",
    "EXCEPTION": "exception",
    "DELAYED": "",
    "ETA_CHANGED": "",
}


@dataclass(frozen=True)
class Transition:
    source: str
    target: str


class ShipmentStateError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


def can_transition(current: str, target: str) -> bool:
    return target in ALLOWED.get(current, set())


def require_transition(current: str, target: str) -> Transition:
    if current == target:
        raise ShipmentStateError("no_state_change", f"shipment is already {current}")
    if current in TERMINAL:
        raise ShipmentStateError("shipment_finalised", f"a {current} shipment cannot change state")
    if not can_transition(current, target):
        raise ShipmentStateError(
            "invalid_transition", f"cannot move a shipment from {current} to {target}"
        )
    return Transition(current, target)


def require_cancellable(current: str) -> None:
    if current in {"delivered", "cancelled"}:
        raise ShipmentStateError("shipment_finalised", f"a {current} shipment cannot be cancelled")
    if current not in CANCELLABLE:
        raise ShipmentStateError(
            "cancellation_not_permitted",
            f"shipment in state {current} can no longer be cancelled",
        )


def normalize_event_code(event_code: str) -> str:
    """Map a provider event code onto a shipment status, or an empty string when no transition."""
    return EVENT_STATUS_MAP.get(event_code.upper(), "")
