"""Deterministic document classification with an explicit unknown fallback."""

import re
from dataclasses import dataclass

from backend.app.documents.profiles import ParserProfile

TYPE_LABELS = {
    "commercial_invoice": "Commercial Invoice",
    "proforma_invoice": "Proforma Invoice",
    "packing_list": "Packing List",
    "purchase_order": "Purchase Order",
    "supplier_quotation": "Supplier Quotation",
    "supplier_price_list": "Supplier Price List",
    "bill_of_lading": "Bill of Lading",
    "air_waybill": "Air Waybill",
    "unknown": "Unknown Document",
}

# Title/semantic markers with deterministic weights. Higher weight wins; ties prefer titles.
RULES: dict[str, tuple[tuple[str, float], ...]] = {
    "proforma_invoice": (
        ("proforma invoice", 6.0),
        ("proforma", 3.0),
        ("pro-forma", 3.0),
    ),
    "commercial_invoice": (
        ("commercial invoice", 6.0),
        ("tax invoice", 5.0),
        ("invoice no", 2.0),
        ("invoice number", 2.0),
        ("invoice date", 1.5),
        ("amount due", 1.0),
        ("rechnung", 5.0),
        ("rechnungsnummer", 3.0),
        ("gesamtbetrag", 2.0),
    ),
    "packing_list": (
        ("packing list", 6.0),
        ("packing slip", 4.0),
        ("gross weight", 1.5),
        ("net weight", 1.5),
        ("total packages", 2.0),
        ("cartons", 1.0),
    ),
    "purchase_order": (
        ("purchase order", 6.0),
        ("po number", 2.5),
        ("po no", 2.5),
        ("order confirmation", 2.0),
    ),
    "supplier_quotation": (
        ("quotation", 5.0),
        ("quote", 2.5),
        ("valid until", 1.5),
        ("offer no", 2.0),
    ),
    "supplier_price_list": (
        ("price list", 5.5),
        ("pricelist", 4.0),
        ("unit price list", 4.0),
    ),
    "bill_of_lading": (
        ("bill of lading", 6.0),
        ("b/l no", 3.0),
        ("port of loading", 2.0),
        ("vessel", 1.5),
    ),
    "air_waybill": (
        ("air waybill", 6.0),
        ("airway bill", 5.0),
        ("awb", 2.0),
        ("airport of departure", 2.5),
    ),
}
TITLE_TYPES = {"commercial_invoice", "proforma_invoice", "packing_list", "purchase_order"}

NORMALIZE = re.compile(r"\s+")


@dataclass(frozen=True)
class Classification:
    document_type: str
    confidence: float
    signals: list[str]
    alternatives: list[dict[str, object]]


def classify(text: str, profile: ParserProfile | None = None) -> Classification:
    haystack = NORMALIZE.sub(" ", (text or "").lower())
    scores: dict[str, float] = {}
    signals: list[str] = []
    for document_type, markers in RULES.items():
        score = 0.0
        for marker, weight in markers:
            if marker in haystack:
                score += weight
                signals.append(f"{document_type}:{marker}")
        if profile and document_type in profile.document_types:
            score += 0.5
        if score:
            scores[document_type] = score
    if not scores:
        return Classification("unknown", 0.0, [], [])
    ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
    best_type, best_score = ranked[0]
    title_bonus = 1.0 if best_type in TITLE_TYPES else 0.0
    confidence = min(0.95, 0.35 + 0.08 * best_score + 0.05 * title_bonus)
    alternatives = [
        {"document_type": name, "score": round(value, 2)} for name, value in ranked[1:4]
    ]
    return Classification(best_type, round(confidence, 2), signals[:12], alternatives)
