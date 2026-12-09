# Reporting and analytics architecture (engineering Phase 8)

Scope: management reporting over the operational modules delivered in Phases 2–7. Metrics describe the
organization's own records; no client operational data or production capacity claim exists.

## Module layout

```
backend/app/reporting/
  periods.py       period presets, explicit ranges, previous window, completeness, change semantics
  metrics.py       metric catalogue (id, label, definition, unit, group)
  aggregations.py  shared SQL helpers: counts, grouped counts, money by currency, daily series,
                   exchange-rate coverage and normalisation
  domains.py       seven domain metric groups computed with bounded SQL queries
  service.py       dashboard composition, comparison and freshness
  drilldown.py     bounded, sortable, paginated record queries per metric
  exports.py       CSV/XLSX/JSON/PDF renderers with formula-injection protection
  reports.py       payload construction, durable execution, definitions and schedule execution
backend/app/api/reporting.py   /api/v1/reporting endpoints and permissions
frontend/src/reporting.tsx     dashboard, analytics workspace, drill-down, report panel
```

## Aggregation rules

All totals are computed with SQL aggregate functions inside PostgreSQL; no endpoint loads a full record
set to count it in Python or the browser. Money groups by currency, and normalisation converts with the
latest rate on or before the period end, listing unconverted currencies instead of estimating them. Ratios
expose numerator, denominator and a `no_data`/`zero_denominator` reason. Periods are UTC windows with an
inclusive start and exclusive end boundary, and a window that has not finished is flagged `in_progress`.

## Consistency guarantees

The dashboard, workspaces, drill-downs and exports all resolve metrics through `service.dashboard()`, so a
report cannot disagree with the screen it was generated from; drill-down builders reuse the same window and
filter helpers. Every query is organization-scoped and every endpoint requires `report.read`, with
`report.export` for generation/downloads and `report.manage` for definitions and schedules.

## Exports and scheduling

`reports.generate()` builds the payload once, flattens it into the shared tabular structure, renders the
requested format, persists the artefact with a SHA-256 checksum and returns metadata; the download endpoint
streams the stored bytes. Definitions carry optional `cron_interval_hours`; `run_due()` generates every due
report, advances `next_run_at` and is invoked by the authenticated schedule endpoint today, with a durable
periodic scheduler tracked as TD-023 (related to TD-015). Notification delivery remains Phase 9 (TD-018).
