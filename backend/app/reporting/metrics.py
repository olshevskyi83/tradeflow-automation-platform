"""Authoritative metric definitions shared by the dashboard, workspaces and exports."""

from typing import Any

GROUP_LABELS = {
    "procurement": "Procurement",
    "suppliers": "Supplier performance",
    "logistics": "Logistics",
    "finance": "Financial reconciliation",
    "documents": "Documents",
    "integrations": "Integrations",
    "exceptions": "Operational exceptions",
}

METRICS: dict[str, dict[str, str]] = {
    "procurement.requests": {
        "label": "Purchase requests",
        "definition": "Purchase requests created in the period, grouped by current status.",
        "unit": "count",
        "group": "procurement",
    },
    "procurement.orders": {
        "label": "Purchase orders",
        "definition": "Purchase orders created in the period, grouped by current status.",
        "unit": "count",
        "group": "procurement",
    },
    "procurement.pending_approvals": {
        "label": "Pending approvals",
        "definition": "Approval requests still pending for orders created in the period.",
        "unit": "count",
        "group": "procurement",
    },
    "procurement.value_by_currency": {
        "label": "Order value by currency",
        "definition": "Sum of order total_amount grouped by currency; currencies are never merged.",
        "unit": "money",
        "group": "procurement",
    },
    "procurement.avg_approval_hours": {
        "label": "Average approval time",
        "definition": "Mean of decided_at minus created_at for approvals decided in the period.",
        "unit": "hours",
        "group": "procurement",
    },
    "procurement.confirmation_rate": {
        "label": "Supplier confirmation rate",
        "definition": "Orders with a complete confirmation divided by orders routed in the period.",
        "unit": "ratio",
        "group": "procurement",
    },
    "procurement.open_discrepancies": {
        "label": "Open procurement discrepancies",
        "definition": "Discrepancies detected in the period that remain open.",
        "unit": "count",
        "group": "procurement",
    },
    "suppliers.active": {
        "label": "Active suppliers",
        "definition": "Suppliers flagged active for the organization.",
        "unit": "count",
        "group": "suppliers",
    },
    "suppliers.catalog_items": {
        "label": "Catalog availability",
        "definition": "Catalog snapshots captured in the period, split by availability.",
        "unit": "count",
        "group": "suppliers",
    },
    "suppliers.price_changes": {
        "label": "Price changes",
        "definition": "Catalog snapshots whose amount differs from the previous snapshot.",
        "unit": "count",
        "group": "suppliers",
    },
    "suppliers.lead_time_changes": {
        "label": "Lead-time changes",
        "definition": "Catalog snapshots whose lead time differs from the previous snapshot.",
        "unit": "count",
        "group": "suppliers",
    },
    "suppliers.confirmation_accuracy": {
        "label": "Confirmation accuracy",
        "definition": "Confirmations without material variance divided by processed confirmations.",
        "unit": "ratio",
        "group": "suppliers",
    },
    "suppliers.discrepancies": {
        "label": "Supplier discrepancies",
        "definition": "Supplier catalog discrepancies detected in the period, by status.",
        "unit": "count",
        "group": "suppliers",
    },
    "suppliers.integration_success_rate": {
        "label": "Supplier integration success",
        "definition": "Successful terminal supplier executions divided by all terminal executions.",
        "unit": "ratio",
        "group": "suppliers",
    },
}

METRICS.update(
    {
        "logistics.active_shipments": {
            "label": "Active shipments",
            "definition": "Shipments created in the period that are not delivered or cancelled.",
            "unit": "count",
            "group": "logistics",
        },
        "logistics.shipments_by_mode": {
            "label": "Shipments by transport mode",
            "definition": "Shipments in the period grouped by transport mode.",
            "unit": "count",
            "group": "logistics",
        },
        "logistics.shipments_by_status": {
            "label": "Shipments by status",
            "definition": "Shipments in the period grouped by lifecycle status.",
            "unit": "count",
            "group": "logistics",
        },
        "logistics.on_time_delivery_rate": {
            "label": "On-time delivery rate",
            "definition": (
                "Delivered shipments arriving by the planned arrival divided by delivered shipments with "
                "a planned arrival. "
            ),
            "unit": "ratio",
            "group": "logistics",
        },
        "logistics.delayed_shipments": {
            "label": "Delayed shipments",
            "definition": "Shipments past the planned arrival that are not delivered or cancelled.",
            "unit": "count",
            "group": "logistics",
        },
        "logistics.avg_transit_days": {
            "label": "Average transit time",
            "definition": (
                "Mean of actual arrival minus actual departure for shipments delivered in the period. "
            ),
            "unit": "days",
            "group": "logistics",
        },
        "logistics.transport_cost_by_currency": {
            "label": "Transport costs by currency",
            "definition": (
                "Sum of shipment cost lines grouped by currency; currencies are never merged. "
            ),
            "unit": "money",
            "group": "logistics",
        },
        "logistics.open_discrepancies": {
            "label": "Logistics discrepancies",
            "definition": "Logistics discrepancies detected in the period that remain open.",
            "unit": "count",
            "group": "logistics",
        },
        "finance.reconciled_orders": {
            "label": "Reconciled orders",
            "definition": "Reconciliation records with a balanced status in the period.",
            "unit": "count",
            "group": "finance",
        },
        "finance.unreconciled_orders": {
            "label": "Unreconciled orders",
            "definition": (
                "Confirmed orders in the period without a balanced reconciliation record. "
            ),
            "unit": "count",
            "group": "finance",
        },
        "finance.financial_discrepancies": {
            "label": "Financial discrepancies",
            "definition": "Reconciliation records whose difference exceeds the recorded tolerance.",
            "unit": "count",
            "group": "finance",
        },
        "finance.rate_coverage": {
            "label": "Exchange rate coverage",
            "definition": (
                "Currencies used by orders with a rate on or before the period end, plus missing and "
                "stale counts. "
            ),
            "unit": "count",
            "group": "finance",
        },
        "finance.amounts_by_currency": {
            "label": "Amounts by currency",
            "definition": "Order totals by currency with the applied rate, rate date and source.",
            "unit": "money",
            "group": "finance",
        },
        "finance.normalized_total": {
            "label": "Normalized total",
            "definition": (
                "Order totals converted with the latest rate on or before the period end; unconverted "
                "currencies are listed, never estimated. "
            ),
            "unit": "money",
            "group": "finance",
        },
    }
)


METRICS.update(
    {
        "documents.processed": {
            "label": "Processed documents",
            "definition": "Documents uploaded in the period grouped by processing status.",
            "unit": "count",
            "group": "documents",
        },
        "documents.ocr_success_rate": {
            "label": "OCR success rate",
            "definition": (
                "Succeeded extraction revisions divided by all revisions for documents in the period. "
            ),
            "unit": "ratio",
            "group": "documents",
        },
        "documents.awaiting_review": {
            "label": "Documents awaiting review",
            "definition": "Documents in the period that are ready for review or failed validation.",
            "unit": "count",
            "group": "documents",
        },
        "documents.failed_jobs": {
            "label": "Failed processing jobs",
            "definition": "Document processing jobs in the period with a failed status.",
            "unit": "count",
            "group": "documents",
        },
        "integrations.executions": {
            "label": "Integration executions",
            "definition": "Integration executions completed in the period grouped by outcome.",
            "unit": "count",
            "group": "integrations",
        },
        "integrations.success_rate": {
            "label": "Integration success rate",
            "definition": "Succeeded executions divided by terminal executions in the period.",
            "unit": "ratio",
            "group": "integrations",
        },
        "integrations.recent_failures": {
            "label": "Recent integration failures",
            "definition": "Failed executions in the period with connection, mode and error code.",
            "unit": "count",
            "group": "integrations",
        },
        "exceptions.open_total": {
            "label": "Outstanding operational exceptions",
            "definition": (
                "Open procurement, supplier and logistics discrepancies plus failed document jobs at "
                "evaluation time. "
            ),
            "unit": "count",
            "group": "exceptions",
        },
    }
)


def metric_catalog() -> list[dict[str, Any]]:
    """Return the full metric catalogue ordered by group then identifier."""
    return [
        {"id": key, **value, "group_label": GROUP_LABELS[value["group"]]}
        for key, value in sorted(METRICS.items(), key=lambda item: (item[1]["group"], item[0]))
    ]


def definitions_for(ids: list[str]) -> dict[str, dict[str, str]]:
    """Return label and definition for the requested metric identifiers."""
    return {
        key: {"label": METRICS[key]["label"], "definition": METRICS[key]["definition"]}
        for key in ids
        if key in METRICS
    }
