"""Generate contractual requirement catalog and Phase 1 reference traceability."""

from pathlib import Path

rows = {
    "BPA": (
        1,
        "business-analysis",
        [
            "Cross-border import/export order lifecycle",
            "Commercial documentation workflows",
            "Approval touchpoints",
            "Manual data-entry bottlenecks",
            "Supplier quotation workflows",
            "Purchase order workflows",
            "Customs documentation workflows",
            "Automation architecture blueprint",
            "Integration specifications",
            "Milestone delivery schedule",
        ],
    ),
    "DOC": (
        2,
        "documents",
        [
            "Supplier PDF ingestion",
            "Supplier spreadsheet ingestion",
            "OCR and structured data extraction",
            "Normalized document records",
            "HS-code validation",
            "SKU validation",
            "Quantity validation",
            "Pricing validation",
            "Commercial invoice generation",
            "Packing list generation",
            "Document review and approval",
            "OCR regression datasets",
            "Measurable OCR accuracy verification",
        ],
    ),
    "SUP": (
        3,
        "integrations",
        [
            "Supplier REST API connector",
            "Supplier SFTP connector",
            "Supplier catalog ingestion",
            "Supplier price list ingestion",
            "Supplier lead-time ingestion",
            "Supplier confirmation discrepancy alerts",
        ],
    ),
    "ERP": (3, "integrations", ["ERP synchronization", "ERP API integration contract"]),
    "PRC": (
        3,
        "procurement",
        [
            "Procurement order routing",
            "Purchase order status tracking",
            "Structured procurement audit trails",
        ],
    ),
    "FX": (
        3,
        "procurement",
        [
            "USD, HKD and CNY currency reconciliation",
            "Daily exchange-rate ingestion",
            "Currency rounding and stale-rate handling",
        ],
    ),
    "SHP": (
        4,
        "logistics",
        [
            "Ocean freight tracking",
            "Air freight tracking",
            "Carrier tracking webhooks",
            "Normalized shipment milestones",
            "Customs hold notifications",
            "Transit delay detection",
            "ETA change detection",
        ],
    ),
    "RPT": (
        4,
        "reporting",
        ["Weekly procurement summaries", "Weekly shipment summaries", "Management reporting"],
    ),
    "ORC": (
        5,
        "workers",
        [
            "Containerized automation workers",
            "Asynchronous task orchestration",
            "Retry policies",
            "Dead-letter queues",
        ],
    ),
    "SEC": (
        5,
        "security",
        [
            "Centralized secrets management",
            "Encrypted API credential storage",
            "Role-based access control",
        ],
    ),
    "OBS": (5, "infrastructure", ["Uptime monitoring"]),
    "OPS": (
        5,
        "runbooks",
        ["End-to-end verification", "Administrator runbooks", "Operational handover documentation"],
    ),
}
root = Path(__file__).parent
ba = "../business-analysis/"
refs = {
    "BPA": (
        "BUSINESS_PROCESS_ANALYSIS.md",
        "TRADE_LIFECYCLE.md",
        "BR-017",
        "PurchaseOrder",
        "INTEGRATION_PROCESS_SPECIFICATION.md",
        "SC-001",
        "../../reports/module-01/BUSINESS_PROCESS_ANALYSIS_REPORT.pdf",
    ),
    "DOC": (
        "PROCESS_AUTOMATION_BLUEPRINT.md",
        "TRADE_LIFECYCLE.md",
        "BR-011",
        "TradeDocument",
        "INTEGRATION_PROCESS_SPECIFICATION.md",
        "SC-008",
        "../../reports/module-01/BUSINESS_RULES_AND_EXCEPTION_MANAGEMENT.pdf",
    ),
    "SUP": (
        "REFERENCE_OPERATING_MODEL.md",
        "TRADE_LIFECYCLE.md",
        "BR-002",
        "SupplierProduct",
        "INTEGRATION_PROCESS_SPECIFICATION.md",
        "SC-012",
        "../../reports/module-01/INTEGRATION_SPECIFICATION.pdf",
    ),
    "ERP": (
        "PROCESS_AUTOMATION_BLUEPRINT.md",
        "TO_BE_PROCESS_MODEL.md",
        "BR-014",
        "IntegrationExecution",
        "INTEGRATION_PROCESS_SPECIFICATION.md",
        "SC-013",
        "../../reports/module-01/INTEGRATION_SPECIFICATION.pdf",
    ),
    "PRC": (
        "PROCESS_AUTOMATION_BLUEPRINT.md",
        "TRADE_LIFECYCLE.md",
        "BR-010",
        "PurchaseOrder",
        "INTEGRATION_PROCESS_SPECIFICATION.md",
        "SC-001",
        "../../reports/module-01/TRADE_WORKFLOW_MAPPING.pdf",
    ),
    "FX": (
        "PROCESS_AUTOMATION_BLUEPRINT.md",
        "TO_BE_PROCESS_MODEL.md",
        "BR-009",
        "ExchangeRate",
        "INTEGRATION_PROCESS_SPECIFICATION.md",
        "SC-003",
        "../../reports/module-01/DATA_AND_DOMAIN_ARCHITECTURE.pdf",
    ),
    "SHP": (
        "TO_BE_PROCESS_MODEL.md",
        "TRADE_LIFECYCLE.md",
        "BR-019",
        "Shipment",
        "INTEGRATION_PROCESS_SPECIFICATION.md",
        "SC-014",
        "../../reports/module-01/TRADE_WORKFLOW_MAPPING.pdf",
    ),
    "RPT": (
        "KPI_DEFINITIONS.md",
        "TO_BE_PROCESS_MODEL.md",
        "BR-026",
        "ReportExecution",
        "INTEGRATION_PROCESS_SPECIFICATION.md",
        "SC-020",
        "../../reports/module-01/BUSINESS_PROCESS_ANALYSIS_REPORT.pdf",
    ),
    "ORC": (
        "PROCESS_AUTOMATION_BLUEPRINT.md",
        "STATE_TRANSITION_SPECIFICATIONS.md",
        "BR-017",
        "WorkflowExecution",
        "INTEGRATION_PROCESS_SPECIFICATION.md",
        "SC-021",
        "../../reports/module-01/PROCESS_AUTOMATION_BLUEPRINT.pdf",
    ),
    "SEC": (
        "BUSINESS_ACTORS_AND_RACI.md",
        "TO_BE_PROCESS_MODEL.md",
        "BR-018",
        "Role",
        "INTEGRATION_PROCESS_SPECIFICATION.md",
        "SC-018",
        "../../reports/module-01/PROCESS_AUTOMATION_BLUEPRINT.pdf",
    ),
    "OBS": (
        "KPI_DEFINITIONS.md",
        "TO_BE_PROCESS_MODEL.md",
        "BR-026",
        "WorkflowExecution",
        "INTEGRATION_PROCESS_SPECIFICATION.md",
        "SC-021",
        "../../reports/module-01/PROCESS_AUTOMATION_BLUEPRINT.pdf",
    ),
    "OPS": (
        "PROCESS_AUTOMATION_BLUEPRINT.md",
        "STATE_TRANSITION_SPECIFICATIONS.md",
        "BR-026",
        "AuditEvent",
        "INTEGRATION_PROCESS_SPECIFICATION.md",
        "SC-021",
        "../../reports/module-01/PROCESS_AUTOMATION_BLUEPRINT.pdf",
    ),
}
bpa_specific = {
    1: ("TRADE_LIFECYCLE.md", "BR-017", "SC-001"),
    2: ("TRADE_LIFECYCLE.md", "BR-011", "SC-022"),
    3: ("BUSINESS_ACTORS_AND_RACI.md", "BR-018", "SC-001"),
    4: ("AS_IS_PROCESS_MODEL.md", "BR-013", "SC-010"),
    5: ("TRADE_LIFECYCLE.md", "BR-002", "SC-002"),
    6: ("STATE_TRANSITION_SPECIFICATIONS.md", "BR-010", "SC-001"),
    7: ("TRADE_LIFECYCLE.md", "BR-003", "SC-016"),
    8: ("PROCESS_AUTOMATION_BLUEPRINT.md", "BR-026", "SC-021"),
    9: ("INTEGRATION_PROCESS_SPECIFICATION.md", "BR-014", "SC-013"),
    10: ("ASSUMPTIONS_REGISTER.md", "N/A", "N/A"),
}
requirements = [
    "# Requirements catalog",
    "",
    "All items below are contractual scope for milestone **Phase 1 — Trade Process & Workflow Automation**. Internal engineering Phase 1 produced a reference analysis for Module 1; client-specific audit and application implementation remain pending. IDs are permanent and may be superseded, never reused.",
    "",
]
header = [
    "ID",
    "Contract module",
    "Requirement",
    "Proposed component",
    "Acceptance criterion",
    "Planned test ID",
    "Planned evidence",
    "Implementation",
    "Verification",
    "External dependency",
    "Business analysis",
    "Process model",
    "Rule",
    "Domain entity",
    "Integration specification",
    "Scenario",
    "Generated report",
    "Analysis status",
]
trace = [
    "# Requirements traceability matrix",
    "",
    "**Status boundary:** Application implementation remains Planned and contractual verification Unverified for all 58 requirements. Module 1 reference documentation is locally validated, but no client process audit or acceptance occurred. Test/evidence IDs are reservations, not test results. Paths are relative to this file; source documents in `docs/business-analysis/` are reference designs.",
    "",
    "| " + " | ".join(header) + " |",
    "|" + "|".join("---" for _ in header) + "|",
]
acceptance = [
    "# Acceptance criteria",
    "",
    "The following are proposed, testable criteria. Client-specific thresholds and contractual acceptance require client confirmation. Documentation validation is separate from application verification.",
    "",
]
for prefix, (module, component, descriptions) in rows.items():
    requirements.append(f"## {prefix} — Contract module {module}\n")
    for number, description in enumerate(descriptions, 1):
        rid = f"{prefix}-{number:03d}"
        test, evidence = f"T-{rid}", f"E-{rid}"
        analysis, process, rule, entity, integration, scenario, report = refs[prefix]
        if prefix == "BPA":
            process, rule, scenario = bpa_specific[number]
        analysis_status = (
            "Reference analysis locally validated; client confirmation open"
            if module == 1
            else "Reference design linked"
        )
        requirements.append(f"- **{rid}** {description}.")
        row = [
            rid,
            str(module),
            description,
            f"`{component}`",
            "Normal and exception behavior documented",
            test,
            evidence,
            "Planned",
            "Unverified",
            "Client process confirmation" if module == 1 else "Simulator/live contract pending",
            f"[{analysis}]({ba}{analysis})",
            f"[{process}]({ba}{process})",
            rule,
            entity,
            f"[Integration spec]({ba}{integration})",
            scenario,
            f"[PDF]({report})",
            analysis_status,
        ]
        trace.append("| " + " | ".join(row) + " |")
        acceptance.append(
            f"- **{rid}:** A reviewer can exercise and verify {description.lower()} against a documented normal case and a relevant failure/exception case. Record {test} result, actual timestamp, commit SHA and {evidence} artifact. Agree numeric thresholds before execution."
        )
    requirements.append("")
(root / "REQUIREMENTS.md").write_text("\n".join(requirements) + "\n")
(root / "REQUIREMENTS_TRACEABILITY_MATRIX.md").write_text("\n".join(trace) + "\n")
(root / "ACCEPTANCE_CRITERIA.md").write_text("\n".join(acceptance) + "\n")
print(sum(len(v[2]) for v in rows.values()))
