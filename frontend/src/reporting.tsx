import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, Download, FileBarChart, RefreshCw } from 'lucide-react'
import { api, ApiError, url, type CurrentUser } from './api'

export interface MetricEntry {
  definition: { label: string; definition: string; unit: string; group: string }
  value: unknown
  previous_value: unknown
  change: { absolute?: number | null; percent?: number | null; reason?: string }
}
interface Group {
  label: string
  metrics: Record<string, MetricEntry>
  breakdowns: Record<string, unknown>
  series?: Array<{ date: string; count: number }>
}
interface DashboardPayload {
  generated_at_utc: string
  period: { start: string; end: string; days: number; label: string; timezone: string }
  previous_period: { start: string; end: string; days: number; label: string }
  completeness: { state: string; is_complete: boolean; days_elapsed: number }
  filters: Record<string, string | null>
  freshness: Record<string, string | null>
  groups: Record<string, Group>
}
interface Execution {
  id: string
  kind: string
  export_format: string
  status: string
  trigger: string
  period_start: string
  period_end: string
  row_count: number | null
  size_bytes: number | null
  duration_ms: number | null
  checksum: string | null
  generated_at: string
}
interface Drilldown {
  metric: string
  columns: string[]
  items: Array<Record<string, unknown>>
  total: number
  limit: number
  offset: number
}

const PRESETS = [
  ['last_7_days', 'Last 7 days'],
  ['last_30_days', 'Last 30 days'],
  ['last_90_days', 'Last 90 days'],
  ['last_12_months', 'Last 12 months'],
] as const
const WORKSPACES = [
  ['procurement_performance', 'Procurement'],
  ['supplier_performance', 'Suppliers'],
  ['shipment_performance', 'Shipments'],
  ['transport_costs', 'Transport costs'],
  ['financial_reconciliation', 'Finance'],
  ['document_processing', 'Documents'],
  ['integration_reliability', 'Integrations'],
  ['operational_discrepancies', 'Exceptions'],
] as const
const KINDS = [
  'dashboard_summary',
  'procurement_performance',
  'supplier_performance',
  'shipment_performance',
  'transport_costs',
  'financial_reconciliation',
  'document_processing',
  'integration_reliability',
  'operational_discrepancies',
] as const

const errorText = (error: unknown) => (error instanceof ApiError ? error.message : 'Request failed.')
const humanLabel = (value: string) =>
  value
    .replaceAll('_', ' ')
    .replaceAll('-', ' ')
    .replace(/\b\w/g, character => character.toUpperCase())
const currencyText = (amount: number, code: string) => {
  try {
    return new Intl.NumberFormat(undefined, {
      style: 'currency',
      currency: code,
      maximumFractionDigits: 2,
    }).format(amount)
  } catch {
    return `${code} ${amount.toLocaleString(undefined, { maximumFractionDigits: 2 })}`
  }
}
const numericValue = (value: unknown) => {
  if (typeof value === 'number') return Number.isFinite(value) ? value : null
  if (typeof value === 'string' && value.trim() !== '' && !Number.isNaN(Number(value))) {
    return Number(value)
  }
  return null
}
const percentFromRatio = (value: unknown) => {
  const numeric = numericValue(value)
  return numeric === null ? null : Math.round(numeric * 1000) / 10
}

interface MetricDisplay {
  value: string
  unit?: string
  context?: string
  empty: boolean
}

/** Turn a metric payload into a human-readable KPI instead of raw numerator/denominator text. */
export function metricDisplay(metric: MetricEntry): MetricDisplay {
  const unit = metric.definition.unit
  const value = metric.value as unknown
  if (value === null || value === undefined) {
    return { value: 'No data', context: 'Nothing recorded for this period', empty: true }
  }
  if (unit === 'ratio') {
    const record = (value ?? {}) as { value?: number | null; numerator?: number; denominator?: number; reason?: string }
    const percent = percentFromRatio(record.value)
    if (percent === null) {
      const reason = record.reason === 'zero_denominator' ? 'No comparable base in this period' : 'No activity recorded in this period'
      return { value: 'No data', context: reason, empty: true }
    }
    const context =
      record.denominator === undefined
        ? undefined
        : `${(record.numerator ?? 0).toLocaleString()} of ${record.denominator.toLocaleString()} records`
    return { value: percent.toLocaleString(undefined, { maximumFractionDigits: 1 }), unit: '%', context, empty: false }
  }
  if (unit === 'money') {
    const entries = Object.entries((value ?? {}) as Record<string, string>)
      .map(([code, amount]) => [code, numericValue(amount)] as const)
      .filter((entry): entry is readonly [string, number] => entry[1] !== null)
    if (entries.length === 0) {
      return { value: 'No amounts', context: 'No monetary records in this period', empty: true }
    }
    const [code, amount] = entries.slice().sort((left, right) => Math.abs(right[1]) - Math.abs(left[1]))[0]
    const context =
      entries.length > 1
        ? entries
            .slice(0, 3)
            .map(([entryCode, entryAmount]) => currencyText(entryAmount, entryCode))
            .join(' · ')
        : code
    return { value: currencyText(amount, code), context, empty: false }
  }
  if (typeof value === 'object') {
    const record = value as Record<string, unknown>
    const total = numericValue(record.total)
    const available = numericValue(record.available)
    if (total !== null && available !== null) {
      const percent = total > 0 ? Math.round((available / total) * 1000) / 10 : null
      return {
        value: `${available.toLocaleString()} of ${total.toLocaleString()}`,
        context: percent === null ? 'No catalog observations' : `${percent}% available in this period`,
        empty: total === 0,
      }
    }
    const amount = numericValue(record.amount)
    if (amount !== null && typeof record.currency === 'string') {
      return { value: currencyText(amount, record.currency), empty: false }
    }
    const primary = numericValue(record.value)
    if (primary !== null) {
      return {
        value: primary.toLocaleString(undefined, { maximumFractionDigits: 2 }),
        unit: unit === 'count' ? undefined : humanLabel(unit),
        empty: false,
      }
    }
    return { value: 'Not reported', context: 'Detailed breakdown available in records', empty: true }
  }
  const numeric = numericValue(value)
  if (numeric !== null) {
    return {
      value: numeric.toLocaleString(undefined, {
        maximumFractionDigits: unit === 'count' ? 0 : 2,
      }),
      unit: unit === 'count' ? undefined : humanLabel(unit),
      empty: false,
    }
  }
  return { value: humanLabel(String(value)), empty: false }
}
const numberText = (value: unknown) => {
  if (value === null || value === undefined) return 'No data'
  if (typeof value === 'number') return value.toLocaleString(undefined, { maximumFractionDigits: 2 })
  if (typeof value === 'object') {
    const display = metricDisplay({
      definition: { label: '', definition: '', unit: 'count', group: '' },
      value,
      previous_value: null,
      change: {},
    })
    return display.empty ? '—' : display.value
  }
  return String(value)
}
const percentText = (metric: MetricEntry) => {
  const percent = metric.change?.percent
  if (percent !== null && percent !== undefined) return `${percent > 0 ? '+' : ''}${percent}%`
  if (metric.change?.reason === 'zero_denominator') return 'n/a (zero base)'
  if (metric.change?.reason === 'no_change') return 'unchanged'
  return 'not comparable'
}

export function useReportingPeriod() {
  const [preset, setPreset] = useState<string>('last_30_days')
  const [start, setStart] = useState('')
  const [end, setEnd] = useState('')
  const params = useMemo(
    () => ({
      preset: start || end ? undefined : preset,
      start: start || undefined,
      end: end || undefined,
    }),
    [preset, start, end],
  )
  const controls = (
    <div className="filters" aria-label="Reporting period">
      <label className="field">
        <span>Period</span>
        <select
          aria-label="Reporting period preset"
          value={preset}
          onChange={event => {
            setPreset(event.target.value)
            setStart('')
            setEnd('')
          }}
        >
          {PRESETS.map(([value, label]) => (
            <option key={value} value={value}>{label}</option>
          ))}
        </select>
      </label>
      <label className="field">
        <span>From</span>
        <input aria-label="Period start" type="date" value={start} onChange={event => setStart(event.target.value)} />
      </label>
      <label className="field">
        <span>To</span>
        <input aria-label="Period end" type="date" value={end} onChange={event => setEnd(event.target.value)} />
      </label>
    </div>
  )
  return { params, controls }
}

export function MetricCard({
  metricId,
  metric,
  onDrill,
}: {
  metricId: string
  metric: MetricEntry
  onDrill: (metricId: string) => void
}) {
  const display = metricDisplay(metric)
  const previous = metricDisplay({
    definition: metric.definition,
    value: metric.previous_value,
    previous_value: null,
    change: {},
  })
  return (
    <div className="card metric" data-metric={metricId}>
      <span className="metric-label">{metric.definition.label}</span>
      <span className={display.empty ? 'metric-empty' : 'metric-value'}>
        {display.value}
        {display.unit ? <span className="metric-unit">{display.unit}</span> : null}
      </span>
      <small className="metric-context">
        {display.context ? `${display.context} · ` : ''}Previous {previous.empty ? 'no data' : previous.value} · {percentText(metric)}
      </small>
      <button
        className="link"
        onClick={() => onDrill(metricId)}
        aria-label={`View records for ${metric.definition.label}`}
      >
        View records <ArrowRight size={12} />
      </button>
    </div>
  )
}

export function BarChart({
  title,
  data,
}: {
  title: string
  data: Array<{ label: string; value: number }>
}) {
  const max = Math.max(1, ...data.map(item => item.value))
  return (
    <figure className="chart" aria-label={title}>
      <figcaption>{title}</figcaption>
      <div className="bar-chart" role="img" aria-label={`${title} bar chart`}>
        {data.map(item => (
          <div className="bar-row" key={item.label}>
            <span>{item.label}</span>
            <div className="bar-track">
              <div
                className="bar-fill"
                style={{ width: `${Math.round((item.value / max) * 100)}%` }}
              />
            </div>
            <strong>{item.value}</strong>
          </div>
        ))}
      </div>
      <div className="sr-only">
      <table className="sr-table" aria-label={`${title} data`}>
        <thead><tr><th>Category</th><th>Value</th></tr></thead>
        <tbody>
          {data.map(item => (
            <tr key={item.label}><td>{item.label}</td><td>{item.value}</td></tr>
          ))}
        </tbody>
      </table>
      </div>
    </figure>
  )
}

export function LineChart({
  title,
  series,
}: {
  title: string
  series: Array<{ date: string; count: number }>
}) {
  const width = 320
  const height = 80
  const max = Math.max(1, ...series.map(point => point.count))
  const step = series.length > 1 ? width / (series.length - 1) : width
  const points = series
    .map((point, index) => `${index * step},${height - (point.count / max) * (height - 8) - 4}`)
    .join(' ')
  const total = series.reduce((sum, point) => sum + point.count, 0)
  return (
    <figure className="chart" aria-label={title}>
      <figcaption>{title}</figcaption>
      <svg
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label={`${title}: ${total} records across ${series.length} days`}
        preserveAspectRatio="none"
      >
        <polyline points={points} fill="none" stroke="currentColor" strokeWidth="2" />
      </svg>
      <div className="sr-only">
      <table className="sr-table" aria-label={`${title} data`}>
        <thead><tr><th>Date (UTC)</th><th>Records</th></tr></thead>
        <tbody>
          {series.map(point => (
            <tr key={point.date}><td>{point.date}</td><td>{point.count}</td></tr>
          ))}
        </tbody>
      </table>
      </div>
    </figure>
  )
}


function PeriodSummary({ payload }: { payload: DashboardPayload }) {
  return (
    <p className="hint" role="status">
      Period {payload.period.start} → {payload.period.end} (UTC, {payload.period.days} days,{' '}
      {payload.completeness.state}) · compared with {payload.previous_period.start} →{' '}
      {payload.previous_period.end} · generated{' '}
      {new Date(payload.generated_at_utc).toLocaleString()}
    </p>
  )
}

function Freshness({ payload }: { payload: DashboardPayload }) {
  const entries = Object.entries(payload.freshness).filter(([key]) => key !== 'evaluated_at_utc')
  return (
    <details className="card freshness">
      <summary>Data freshness</summary>
      <ul>
        {entries.map(([key, value]) => (
          <li key={key}>
            <span>{key.replace(/_/g, ' ')}</span>
            <strong>{value && !value.includes('T') ? value : value ? new Date(value).toLocaleString() : 'no data'}</strong>
          </li>
        ))}
      </ul>
    </details>
  )
}

export function DrilldownPanel({
  metricId,
  params,
  close,
}: {
  metricId: string
  params: Record<string, string | undefined>
  close: () => void
}) {
  const [sort, setSort] = useState('created_at')
  const [direction, setDirection] = useState<'asc' | 'desc'>('desc')
  const [offset, setOffset] = useState(0)
  const query = useQuery({
    queryKey: ['reporting', 'drilldown', metricId, params, sort, direction, offset],
    queryFn: () =>
      api<Drilldown>(
        url('/api/v1/reporting/drilldown', {
          ...params,
          metric: metricId,
          sort,
          direction,
          limit: 25,
          offset,
        }),
      ),
  })
  return (
    <section className="card" aria-label={`Drill-down for ${metricId}`}>
      <header className="card-header">
        <h2>Underlying records</h2>
        <button className="link" onClick={close} aria-label="Close drill-down">Close</button>
      </header>
      {query.error ? (
        <div className="alert error" role="alert">{errorText(query.error)}</div>
      ) : query.isLoading || !query.data ? (
        <div className="loading" role="status">Loading records…</div>
      ) : query.data.items.length === 0 ? (
        <p className="empty">No records in this period for the selected filters.</p>
      ) : (
        <>
          <div className="table-scroll" tabIndex={0}>
            <table aria-label="Drill-down records">
              <thead>
                <tr>
                  {query.data.columns.map(column => (
                    <th key={column}>{column.replace(/_/g, ' ')}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {query.data.items.map((row, index) => (
                  <tr key={String(row.id ?? index)}>
                    {query.data.columns.map(column => (
                      <td key={column}>{numberText(row[column])}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="action-row">
            <label className="field inline">
              <span>Sort by</span>
              <select
                aria-label="Sort drill-down"
                value={sort}
                onChange={event => {
                  setSort(event.target.value)
                  setOffset(0)
                }}
              >
                {query.data.columns.map(column => (
                  <option key={column} value={column}>{column.replace(/_/g, ' ')}</option>
                ))}
              </select>
            </label>
            <button
              className="secondary"
              onClick={() => setDirection(direction === 'asc' ? 'desc' : 'asc')}
              aria-label="Toggle sort direction"
            >
              {direction === 'asc' ? 'Ascending' : 'Descending'}
            </button>
            <button
              className="secondary"
              disabled={offset === 0}
              onClick={() => setOffset(Math.max(0, offset - 25))}
            >
              Previous
            </button>
            <button
              className="secondary"
              disabled={offset + 25 >= query.data.total}
              onClick={() => setOffset(offset + 25)}
            >
              Next
            </button>
            <span className="badge muted">
              {Math.min(offset + 1, query.data.total)}–{Math.min(offset + 25, query.data.total)} of{' '}
              {query.data.total}
            </span>
          </div>
        </>
      )}
    </section>
  )
}


export function ReportingDashboard({ user }: { user: CurrentUser }) {
  const { params, controls } = useReportingPeriod()
  const [drill, setDrill] = useState<string | null>(null)
  const canRead = user.permissions.includes('report.read')
  const overview = useQuery({
    queryKey: ['reporting', 'overview', params],
    queryFn: () => api<DashboardPayload>(url('/api/v1/reporting/overview', params)),
    enabled: canRead,
  })
  const payload = overview.data
  return (
    <>
      <div className="page-header">
        <div>
          <h1>Dashboard</h1>
          <p>
            Authoritative server-side metrics across procurement, suppliers, logistics and
            finance{user.display_name ? ` for ${user.display_name}` : ''}.
          </p>
        </div>
      </div>
      {controls}
      {!canRead && (
        <div className="alert error" role="alert">
          Your role does not include reporting access. Ask an administrator to grant report.read.
        </div>
      )}
      {overview.error ? (
        <div className="alert error" role="alert">{errorText(overview.error)}</div>
      ) : overview.isLoading || !payload ? (
        <div className="loading" role="status">Loading dashboard metrics…</div>
      ) : !payload.period || !payload.groups ? (
        <p className="empty">No reporting metrics available for this organization.</p>
      ) : (
        <>
          <PeriodSummary payload={payload} />
          <div className="metrics" aria-label="Management dashboard metrics">
            {Object.entries(payload.groups || {}).flatMap(([groupName, group]) =>
              Object.entries(group.metrics || {})
                .slice(0, groupName === 'procurement' ? 4 : 2)
                .map(([metricId, metric]) => (
                  <MetricCard
                    key={metricId}
                    metricId={metricId}
                    metric={metric}
                    onDrill={setDrill}
                  />
                )),
            )}
          </div>
          <div className="dashboard-grid">
            <section className="card">
              <header className="card-header"><h2>Orders created per day</h2></header>
              <LineChart
                title="Purchase orders created per day (UTC)"
                series={payload.groups?.procurement?.series || []}
              />
            </section>
            <section className="card">
              <header className="card-header"><h2>Shipments by mode</h2></header>
              <BarChart
                title="Shipments by transport mode"
                data={Object.entries(
                  (payload.groups?.logistics?.breakdowns?.modes as Record<string, number>) || {},
                ).map(([label, value]) => ({ label, value: Number(value) }))}
              />
            </section>
          </div>
          <div className="dashboard-grid">
            <section className="card">
              <header className="card-header"><h2>Order value by currency</h2></header>
              <BarChart
                title="Order value by currency (never merged)"
                data={Object.entries(
                  (payload.groups?.procurement?.metrics?.['procurement.value_by_currency']
                    ?.value as Record<string, string>) || {},
                ).map(([label, value]) => ({ label, value: Number(value) }))}
              />
            </section>
            <section className="card">
              <header className="card-header"><h2>Outstanding exceptions</h2></header>
              <BarChart
                title="Open discrepancies and failed jobs"
                data={Object.entries(
                  (payload.groups?.exceptions?.breakdowns as Record<string, number>) || {},
                ).map(([label, value]) => ({
                  label: label.replace(/_/g, ' '),
                  value: Number(value),
                }))}
              />
            </section>
          </div>
          <Freshness payload={payload} />
          {drill && (
            <DrilldownPanel metricId={drill} params={params} close={() => setDrill(null)} />
          )}
        </>
      )}
    </>
  )
}


export function AnalyticsPage({ user }: { user: CurrentUser | null }) {
  if (!user) return null
  const { params, controls } = useReportingPeriod()
  const canRead = user.permissions.includes('report.read')
  const [workspace, setWorkspace] = useState<string>('procurement_performance')
  const [drill, setDrill] = useState<string | null>(null)
  const analytics = useQuery({
    queryKey: ['reporting', 'analytics', workspace, params],
    queryFn: () => api<DashboardPayload>(url(`/api/v1/reporting/analytics/${workspace}`, params)),
    enabled: workspace !== 'reports' && canRead,
  })
  return (
    <>
      <div className="page-header">
        <div>
          <h1>Analytics &amp; reports</h1>
          <p>Drill-down analytics, period comparison and operational report exports.</p>
        </div>
      </div>
      {controls}
      {!canRead && (
        <div className="alert error" role="alert">
          Your role does not include reporting access. Ask an administrator to grant report.read.
        </div>
      )}
      <div className="tabs" role="tablist" aria-label="Analytics workspaces">
        {WORKSPACES.map(([value, label]) => (
          <button
            key={value}
            role="tab"
            aria-selected={workspace === value}
            className={workspace === value ? 'tab active' : 'tab'}
            onClick={() => {
              setWorkspace(value)
              setDrill(null)
            }}
          >
            {label}
          </button>
        ))}
        <button
          role="tab"
          aria-selected={workspace === 'reports'}
          className={workspace === 'reports' ? 'tab active' : 'tab'}
          onClick={() => {
            setWorkspace('reports')
            setDrill(null)
          }}
        >
          Reports
        </button>
      </div>
      {workspace === 'reports' ? (
        <ReportsPanel user={user} params={params} />
      ) : analytics.error ? (
        <div className="alert error" role="alert">{errorText(analytics.error)}</div>
      ) : analytics.isLoading || !analytics.data ? (
        <div className="loading" role="status">Loading analytics…</div>
      ) : !analytics.data.period || !analytics.data.groups ? (
        <p className="empty">No analytics available for this organization.</p>
      ) : (
        <WorkspaceView payload={analytics.data} onDrill={setDrill} />
      )}
      {drill && workspace !== 'reports' && (
        <DrilldownPanel metricId={drill} params={params} close={() => setDrill(null)} />
      )}
    </>
  )
}

export function WorkspaceView({
  payload,
  onDrill,
}: {
  payload: DashboardPayload
  onDrill: (id: string) => void
}) {
  return (
    <>
      <PeriodSummary payload={payload} />
      {Object.entries(payload.groups || {}).map(([groupName, group]) => (
        <section className="card" key={groupName} aria-label={`${group.label} metrics`}>
          <header className="card-header"><h2>{group.label}</h2></header>
          <div className="metrics">
            {Object.entries(group.metrics || {}).map(([metricId, metric]) => (
              <MetricCard key={metricId} metricId={metricId} metric={metric} onDrill={onDrill} />
            ))}
          </div>
          {Object.entries(group.breakdowns || {}).map(([name, value]) =>
            value && typeof value === 'object' && !Array.isArray(value) ? (
              <BarChart
                key={name}
                title={`${group.label}: ${name.replace(/_/g, ' ')}`}
                data={Object.entries(value as Record<string, unknown>)
                  .filter(([, item]) => typeof item === 'number' || typeof item === 'string')
                  .map(([label, item]) => ({
                    label: label.replace(/_/g, ' '),
                    value: Number(item) || 0,
                  }))}
              />
            ) : null,
          )}
          {group.series && group.series.length > 0 && (
            <LineChart title={`${group.label}: daily volume`} series={group.series} />
          )}
        </section>
      ))}
      <Freshness payload={payload} />
    </>
  )
}


interface Definition {
  id: string
  name: string
  kind: string
  export_format: string
  period_days: number
  cron_interval_hours: number | null
  schedule_enabled: boolean
  last_run_at: string | null
  next_run_at: string | null
}

export function ReportsPanel({
  user,
  params,
}: {
  user: CurrentUser
  params: Record<string, string | undefined>
}) {
  const cache = useQueryClient()
  const [kind, setKind] = useState<string>('dashboard_summary')
  const [format, setFormat] = useState<string>('csv')
  const [name, setName] = useState('')
  const [definitionKind, setDefinitionKind] = useState('dashboard_summary')
  const [intervalHours, setIntervalHours] = useState('24')
  const [error, setError] = useState('')
  const canExport = user.permissions.includes('report.export')
  const canManage = user.permissions.includes('report.manage')
  const executions = useQuery({
    queryKey: ['reporting', 'executions'],
    queryFn: () =>
      api<{ items: Execution[]; total: number }>('/api/v1/reporting/reports/executions'),
  })
  const definitions = useQuery({
    queryKey: ['reporting', 'definitions'],
    queryFn: () => api<{ items: Definition[]; total: number }>('/api/v1/reporting/definitions'),
  })
  const refreshExecutions = () =>
    cache.invalidateQueries({ queryKey: ['reporting', 'executions'] })
  const generate = useMutation({
    mutationFn: () =>
      api<Execution>('/api/v1/reporting/reports', {
        method: 'POST',
        body: JSON.stringify({ kind, export_format: format, ...params }),
      }),
    onSuccess: async () => {
      setError('')
      await refreshExecutions()
    },
    onError: (issue: unknown) => setError(errorText(issue)),
  })
  const createDefinition = useMutation({
    mutationFn: () =>
      api<Definition>('/api/v1/reporting/definitions', {
        method: 'POST',
        body: JSON.stringify({
          name,
          kind: definitionKind,
          export_format: 'csv',
          period_days: 30,
          cron_interval_hours: Number(intervalHours),
          schedule_enabled: true,
        }),
      }),
    onSuccess: async () => {
      setName('')
      setError('')
      await cache.invalidateQueries({ queryKey: ['reporting', 'definitions'] })
    },
    onError: (issue: unknown) => setError(errorText(issue)),
  })
  const runSchedules = useMutation({
    mutationFn: () =>
      api<{ generated: number }>('/api/v1/reporting/schedules/run', { method: 'POST' }),
    onSuccess: async () => {
      setError('')
      await refreshExecutions()
      await cache.invalidateQueries({ queryKey: ['reporting', 'definitions'] })
    },
    onError: (issue: unknown) => setError(errorText(issue)),
  })
  return (
    <>
      {error && <div className="alert error" role="alert">{error}</div>}
      <section className="card" aria-label="Generate report">
        <header className="card-header"><h2>Generate report</h2></header>
        {canExport ? (
          <div className="action-row">
            <label className="field inline">
              <span>Report</span>
              <select aria-label="Report kind" value={kind} onChange={event => setKind(event.target.value)}>
                {KINDS.map(value => (
                  <option key={value} value={value}>{value.replace(/_/g, ' ')}</option>
                ))}
              </select>
            </label>
            <label className="field inline">
              <span>Format</span>
              <select aria-label="Export format" value={format} onChange={event => setFormat(event.target.value)}>
                {['pdf', 'csv', 'xlsx', 'json'].map(value => (
                  <option key={value} value={value}>{value}</option>
                ))}
              </select>
            </label>
            <button className="primary" onClick={() => generate.mutate()} disabled={generate.isPending}>
              <FileBarChart size={16} /> {generate.isPending ? 'Generating…' : 'Generate'}
            </button>
          </div>
        ) : (
          <p className="empty">Your role can view reports but not export them.</p>
        )}
      </section>

      <section className="card" aria-label="Report execution history">
        <header className="card-header">
          <h2>Execution history</h2>
          <button className="link" onClick={() => executions.refetch()} aria-label="Refresh executions">
            <RefreshCw size={14} /> Refresh
          </button>
        </header>
        {executions.error ? (
          <div className="alert error" role="alert">{errorText(executions.error)}</div>
        ) : executions.isLoading || !executions.data ? (
          <div className="loading" role="status">Loading report history…</div>
        ) : executions.data.items.length === 0 ? (
          <p className="empty">No reports generated yet.</p>
        ) : (
          <div className="table-scroll" tabIndex={0}>
            <table aria-label="Report executions">
              <thead>
                <tr>
                  <th>Report</th><th>Format</th><th>Status</th><th>Period</th><th>Trigger</th>
                  <th>Rows</th><th>Duration</th><th><span className="sr-only">Download</span></th>
                </tr>
              </thead>
              <tbody>
                {executions.data.items.map(row => (
                  <tr key={row.id}>
                    <td>{row.kind.replace(/_/g, ' ')}</td>
                    <td>{row.export_format}</td>
                    <td>
                      <span className={`badge ${row.status === 'succeeded' ? 'success' : 'danger'}`}>
                        {row.status}
                      </span>
                    </td>
                    <td>{row.period_start} → {row.period_end}</td>
                    <td>{row.trigger}</td>
                    <td>{row.row_count ?? '—'}</td>
                    <td>{row.duration_ms ?? '—'} ms</td>
                    <td>
                      {canExport && row.status === 'succeeded' && (
                        <a
                          className="secondary"
                          href={`/api/v1/reporting/reports/executions/${row.id}/download`}
                          aria-label={`Download ${row.kind} report`}
                        >
                          <Download size={14} /> Download
                        </a>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      <section className="card" aria-label="Saved report definitions">
        <header className="card-header"><h2>Saved reports</h2></header>
        {definitions.isLoading || !definitions.data ? (
          <div className="loading" role="status">Loading saved reports…</div>
        ) : definitions.data.items.length === 0 ? (
          <p className="empty">No saved report definitions.</p>
        ) : (
          <div className="table-scroll" tabIndex={0}>
            <table aria-label="Saved report definitions">
              <thead>
                <tr>
                  <th>Name</th><th>Report</th><th>Schedule</th><th>Next run</th>
                  <th><span className="sr-only">Run</span></th>
                </tr>
              </thead>
              <tbody>
                {definitions.data.items.map(row => (
                  <tr key={row.id}>
                    <td>{row.name}</td>
                    <td>{row.kind.replace(/_/g, ' ')}</td>
                    <td>{row.schedule_enabled ? `every ${row.cron_interval_hours}h` : 'manual'}</td>
                    <td>{row.next_run_at ? new Date(row.next_run_at).toLocaleString() : '—'}</td>
                    <td>
                      {canExport && (
                        <button
                          className="secondary"
                          aria-label={`Run now: ${row.name}`}
                          onClick={() =>
                            api(`/api/v1/reporting/definitions/${row.id}/run`, { method: 'POST' })
                              .then(() => refreshExecutions())
                              .catch((issue: unknown) => setError(errorText(issue)))
                          }
                        >
                          Run now
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {canManage && (
          <div className="action-row">
            <label className="field inline">
              <span>Name</span>
              <input
                aria-label="Saved report name"
                value={name}
                onChange={event => setName(event.target.value)}
              />
            </label>
            <label className="field inline">
              <span>Report</span>
              <select
                aria-label="Saved report kind"
                value={definitionKind}
                onChange={event => setDefinitionKind(event.target.value)}
              >
                {KINDS.map(value => (
                  <option key={value} value={value}>{value.replace(/_/g, ' ')}</option>
                ))}
              </select>
            </label>
            <label className="field inline">
              <span>Interval (hours)</span>
              <input
                aria-label="Schedule interval hours"
                inputMode="numeric"
                value={intervalHours}
                onChange={event => setIntervalHours(event.target.value)}
              />
            </label>
            <button
              className="primary"
              onClick={() => createDefinition.mutate()}
              disabled={!name || createDefinition.isPending}
            >
              Save scheduled report
            </button>
            <button
              className="secondary"
              onClick={() => runSchedules.mutate()}
              disabled={runSchedules.isPending}
            >
              Run due schedules
            </button>
          </div>
        )}
      </section>
    </>
  )
}

