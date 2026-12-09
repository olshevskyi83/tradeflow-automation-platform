import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { App } from './App'

const admin = {
  id: 'admin',
  organization_id: 'test-org',
  email: 'admin@example.test',
  display_name: 'Test Admin',
  active: true,
  roles: ['Administrator'],
  permissions: ['organization.read', 'report.read', 'report.export', 'report.manage', 'audit.read'],
}
const viewer = { ...admin, roles: ['Management Viewer'], permissions: ['organization.read', 'report.read'] }
const body = (value: unknown, status = 200) => ({ ok: status < 400, status, json: async () => value })
const metric = (label: string, value: unknown, previous: unknown, percent: number | null = null, reason = 'zero_denominator') => ({
  definition: { label, definition: `${label} definition`, unit: 'count', group: 'procurement' },
  value,
  previous_value: previous,
  change: { absolute: percent === null ? null : 1, percent, reason: percent === null ? reason : undefined },
})
const groups = {
  procurement: {
    label: 'Procurement',
    metrics: {
      'procurement.requests': metric('Purchase requests', 120, 110, 9.09),
      'procurement.orders': metric('Purchase orders', 125, 3, 4066.67),
      'procurement.pending_approvals': metric('Pending approvals', 2, 1, 100),
      'procurement.value_by_currency': metric('Order value by currency', { USD: '10000.00', HKD: '2000.00' }, {}, null, 'non_scalar_metric'),
    },
    breakdowns: { order_status: { approved: 60, confirmed: 40 } },
    series: [{ date: '2026-01-31', count: 2 }, { date: '2026-02-01', count: 3 }],
  },
  logistics: {
    label: 'Logistics',
    metrics: {
      'logistics.active_shipments': metric('Active shipments', 1, 0),
      'logistics.on_time_delivery_rate': { ...metric('On-time delivery rate', { value: 0.5 }, { value: null }, null, 'value_missing') },
    },
    breakdowns: { modes: { ocean: 3, air: 1 } },
    series: [],
  },
  exceptions: {
    label: 'Operational exceptions',
    metrics: { 'exceptions.open_total': metric('Outstanding operational exceptions', 4, 2, 100) },
    breakdowns: { procurement_open: 2, logistics_open: 1, document_jobs_failed: 1 },
  },
}
const overview = {
  generated_at_utc: '2026-02-01T00:00:00+00:00',
  period: { start: '2026-01-03', end: '2026-02-01', days: 30, label: 'last_30_days', timezone: 'UTC' },
  previous_period: { start: '2025-12-04', end: '2026-01-02', days: 30, label: 'previous' },
  completeness: { state: 'complete', is_complete: true, days_elapsed: 30 },
  filters: {},
  freshness: { purchase_orders_updated_at: '2026-02-01T00:00:00+00:00', shipments_updated_at: null, documents_created_at: null, integrations_completed_at: null, latest_exchange_rate_date: '2026-01-31' },
  groups,
  metric_catalog: [],
}
const drilldown = {
  metric: 'procurement.orders',
  columns: ['order_number', 'status', 'currency_code'],
  items: [{ id: '1', order_number: 'KPI-0001', status: 'approved', currency_code: 'USD' }],
  total: 125,
  limit: 25,
  offset: 0,
  sort: 'created_at',
  direction: 'desc',
}
const execution = {
  id: 'execution-1', definition_id: null, kind: 'dashboard_summary', export_format: 'csv', status: 'succeeded',
  trigger: 'manual', period_start: '2026-01-03', period_end: '2026-02-01', comparison_start: null, comparison_end: null,
  reporting_currency: 'USD', filters: {}, file_name: 'dashboard_summary.csv', content_type: 'text/csv',
  size_bytes: 2048, row_count: 36, duration_ms: 42, checksum: 'abc123', error_code: null, generated_at: '2026-02-01T00:00:00+00:00',
}
const definition = {
  id: 'definition-1', name: 'Weekly logistics summary', kind: 'shipment_performance', description: null,
  export_format: 'csv', period_days: 30, filters: {}, cron_interval_hours: 24, schedule_enabled: true,
  last_run_at: null, next_run_at: '2026-02-02T00:00:00+00:00',
}

const routeFetch = (options: { session?: typeof admin; onGenerate?: () => void } = {}) => {
  const session = options.session || admin
  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const raw = typeof input === 'string' ? input : input.toString()
    const path = raw.replace('http://localhost', '')
    const method = (init?.method || 'GET').toUpperCase()
    if (path.startsWith('/api/v1/auth/me')) return body(session)
    if (path.startsWith('/api/v1/organizations/current')) return body({ name: 'Test Organization' })
    if (path.startsWith('/api/v1/reporting/overview')) return body(overview)
    if (path.startsWith('/api/v1/reporting/analytics/')) {
      const workspace = path.split('/analytics/')[1]?.split('?')[0]
      const subset =
        workspace === 'transport_costs'
          ? {
              logistics: groups.logistics,
              finance: {
                label: 'Financial reconciliation',
                metrics: { 'finance.reconciled_orders': metric('Reconciled orders', 1, 0) },
                breakdowns: {},
                series: [],
              },
            }
          : { procurement: groups.procurement }
      return body({ ...overview, workspace, groups: subset })
    }
    if (path.startsWith('/api/v1/reporting/drilldown')) return body(drilldown)
    if (path.startsWith('/api/v1/reporting/reports/executions')) return body({ items: [execution], total: 1 })
    if (path.startsWith('/api/v1/reporting/definitions')) return body({ items: [definition], total: 1 })
    if (path.startsWith('/api/v1/reporting/schedules/run')) return body({ generated: 1, items: [execution] })
    if (path.startsWith('/api/v1/reporting/reports') && method === 'POST') {
      options.onGenerate?.()
      return body(execution, 201)
    }
    return body({ items: [], total: 0 })
  })
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('reporting workspace', () => {
  it('renders authoritative dashboard metrics without a 100+ cap', async () => {
    vi.stubGlobal('fetch', routeFetch())
    window.history.pushState({}, '', '/')
    render(<App />)
    expect(await screen.findByText('Purchase orders')).toBeTruthy()
    expect(screen.getByText('125')).toBeTruthy()
    expect(screen.queryByText('100+')).toBeNull()
    expect(screen.getByText(/\+4066\.67%/)).toBeTruthy()
  })

  it('shows period comparison, freshness and preset control', async () => {
    vi.stubGlobal('fetch', routeFetch())
    window.history.pushState({}, '', '/')
    render(<App />)
    expect(await screen.findByText(/compared with 2025-12-04/)).toBeTruthy()
    await userEvent.click(screen.getByText('Data freshness'))
    expect(await screen.findByText(/purchase orders updated at/i)).toBeTruthy()
    await userEvent.selectOptions(screen.getByLabelText('Reporting period preset'), 'last_7_days')
    await waitFor(() =>
      expect(screen.getByLabelText('Reporting period preset')).toHaveProperty('value', 'last_7_days'),
    )
  })

  it('drills down from a dashboard metric to the underlying records', async () => {
    vi.stubGlobal('fetch', routeFetch())
    window.history.pushState({}, '', '/')
    render(<App />)
    await userEvent.click(
      await screen.findByRole('button', { name: /View records for Purchase orders/i }),
    )
    const panel = await screen.findByLabelText(/Drill-down for procurement.orders/)
    expect(panel).toBeTruthy()
    expect(await screen.findByRole('table', { name: 'Drill-down records' })).toBeTruthy()
    expect(screen.getByText('KPI-0001')).toBeTruthy()
    expect(screen.getByText(/of 125/)).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Close drill-down' }))
    await waitFor(() => expect(screen.queryByLabelText(/Drill-down for/)).toBeNull())
  })

  it('switches analytics workspaces and shows breakdown charts', async () => {
    vi.stubGlobal('fetch', routeFetch())
    window.history.pushState({}, '', '/reports')
    render(<App />)
    expect(await screen.findByRole('heading', { name: 'Analytics & reports' })).toBeTruthy()
    expect(await screen.findByLabelText('Procurement metrics')).toBeTruthy()
    expect(screen.getByLabelText('Procurement: daily volume')).toBeTruthy()
    await userEvent.click(screen.getByRole('tab', { name: 'Transport costs' }))
    expect(await screen.findByLabelText('Financial reconciliation metrics')).toBeTruthy()
  })

  it('generates a report and lists execution history for exporters', async () => {
    const onGenerate = vi.fn()
    vi.stubGlobal('fetch', routeFetch({ onGenerate }))
    window.history.pushState({}, '', '/reports')
    render(<App />)
    await userEvent.click(await screen.findByRole('tab', { name: 'Reports' }))
    await userEvent.selectOptions(screen.getByLabelText('Export format'), 'pdf')
    await userEvent.click(screen.getByRole('button', { name: /Generate/ }))
    await waitFor(() => expect(onGenerate).toHaveBeenCalled())
    expect(await screen.findByRole('table', { name: 'Report executions' })).toBeTruthy()
    expect(screen.getByRole('link', { name: /Download dashboard_summary report/i })).toBeTruthy()
    expect(screen.getByRole('table', { name: 'Saved report definitions' })).toBeTruthy()
  })

  it('restricts reporting actions for read-only roles', async () => {
    vi.stubGlobal('fetch', routeFetch({ session: viewer }))
    window.history.pushState({}, '', '/reports')
    render(<App />)
    await userEvent.click(await screen.findByRole('tab', { name: 'Reports' }))
    expect(await screen.findByText(/view reports but not export/i)).toBeTruthy()
    expect(screen.queryByRole('button', { name: /Generate/ })).toBeNull()
    expect(screen.queryByLabelText('Saved report name')).toBeNull()
    expect(screen.queryByRole('link', { name: /Download/ })).toBeNull()
  })
})

