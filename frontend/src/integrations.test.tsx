import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { App } from './App'

const admin = {
  id: 'admin',
  organization_id: 'test-org',
  email: 'admin@example.test',
  display_name: 'Test Admin',
  active: true,
  roles: ['Administrator'],
  permissions: [
    'organization.read',
    'supplier.read',
    'integration.read',
    'integration.write',
    'integration.execute',
    'integration.import.review',
    'integration.import.approve',
    'integration.discrepancy.resolve',
  ],
}
const viewer = {
  ...admin,
  roles: ['Management Viewer'],
  permissions: ['organization.read', 'supplier.read', 'integration.read'],
}

const body = (value: unknown, status = 200) => ({ ok: status < 400, status, json: async () => value })
const page = (items: unknown[], total = items.length) => ({ items, limit: 50, offset: 0, total })

const connection = {
  id: 'conn-1',
  name: 'Alpha REST catalog',
  connector_type: 'supplier_rest',
  supplier_id: 'sup-1',
  partner_id: 'SUP-ALPHA-ELEC',
  enabled: true,
  base_url: 'http://supplier-api-sim:4021',
  host: null,
  port: null,
  auth_method: 'bearer',
  remote_directory: null,
  file_patterns: [],
  parser_profile: 'supplier_catalog_v1',
  page_size: 100,
  request_timeout_seconds: 30,
  max_retries: 3,
  schedule_interval_seconds: 3600,
  known_hosts_path: null,
  allow_private_network: false,
  config_version: 2,
  health_status: 'healthy',
  health_checked_at: '2026-12-08T09:00:00Z',
  last_success_at: '2026-12-08T08:55:00Z',
  last_failure_at: null,
  last_error_code: null,
  last_error_message: null,
  has_stored_credential: true,
  created_at: '2026-12-08T08:00:00Z',
  updated_at: '2026-12-08T08:30:00Z',
}

const execution = {
  id: 'exec-1',
  connection_id: 'conn-1',
  external_key: 'manual-incremental-1',
  trigger_type: 'manual',
  mode: 'incremental',
  outcome: 'succeeded',
  started_at: '2026-12-08T08:55:00Z',
  completed_at: '2026-12-08T08:55:02Z',
  duration_ms: 2100,
  records_retrieved: 150,
  records_parsed: 150,
  records_valid: 148,
  records_invalid: 2,
  records_inserted: 12,
  records_updated: 30,
  records_unchanged: 106,
  records_skipped: 0,
  discrepancy_count: 3,
  page_count: 2,
  request_count: 2,
  retry_count: 0,
  error_code: null,
  error_message: null,
  source_reference: 'http://supplier-api-sim:4021/reference/catalog',
  cursor_before: null,
  cursor_after: '100',
  metrics: {},
  retry_of_id: null,
  events: [
    { sequence: 1, stage: 'started', level: 'info', message: 'synchronization started', detail: {}, occurred_at: '2026-12-08T08:55:00Z' },
    { sequence: 2, stage: 'completed', level: 'info', message: 'synchronization completed', detail: {}, occurred_at: '2026-12-08T08:55:02Z' },
  ],
  import_batches: [],
}

const batch = {
  id: 'batch-1',
  connection_id: 'conn-1',
  supplier_id: 'sup-1',
  execution_id: 'exec-1',
  source_type: 'rest',
  status: 'review_required',
  parser_profile: 'supplier_catalog_v1',
  mode: 'incremental',
  total_records: 3,
  valid_records: 2,
  invalid_records: 1,
  records_inserted: 0,
  records_updated: 0,
  records_unchanged: 0,
  records_skipped: 0,
  discrepancy_count: 1,
  duplicate_of_id: null,
  error_code: null,
  error_message: null,
  notes: null,
  applied_at: null,
  created_at: '2026-12-08T08:55:01Z',
  preview: {
    counts: { new: 1, update: 1, invalid: 1 },
    sample: [
      { row_number: 2, supplier_sku: 'AE-00001', outcome: 'update', changes: [{ field: 'unit_price', from: '10.0000', to: '14.7000' }], applied: false },
    ],
    issues: [
      { rule_id: 'invalid_price', severity: 'error', field_name: 'unit_price', message: 'unit price could not be parsed', raw_value: 'abc' },
    ],
  },
  discrepancies: { invalid_price: 1 },
}

const discrepancy = {
  id: 'disc-1',
  batch_id: 'batch-1',
  connection_id: 'conn-1',
  supplier_id: 'sup-1',
  product_id: null,
  supplier_sku: 'AE-00001',
  category: 'unexpected_price_increase',
  severity: 'high',
  status: 'open',
  original_value: { amount: '10.0000' },
  proposed_value: { amount: '14.7000', change_percent: '47.00' },
  resolution_action: null,
  resolved_at: null,
  resolved_by_id: null,
  review_comment: null,
  detected_at: '2026-12-08T08:55:01Z',
}

const overview = {
  connections: { total: 2, enabled: 1, healthy: 1, unreachable: 0 },
  executions: { succeeded: 3, failed: 1 },
  active_executions: 0,
  queued_jobs: 1,
  imports: { applied: 2, review_required: 1 },
  pending_imports: 1,
  open_discrepancies: { high: 1, medium: 2 },
  open_discrepancy_total: 3,
  last_successful_execution_at: '2026-12-08T08:55:02Z',
  recent_executions: [execution],
}

function fixture(user = admin) {
  const calls: Array<{ path: string; method: string; body?: unknown }> = []
  const fetchMock = vi.fn(async (path: string, init?: RequestInit) => {
    const method = init?.method || 'GET'
    calls.push({ path, method, body: init?.body })
    if (path.endsWith('/auth/me')) return body(user)
    if (path.endsWith('/organizations/current')) return body({ name: 'Example Organization' })
    if (path.includes('/health/')) return body({ status: 'ready' })
    if (path.endsWith('/integrations/overview')) return body(overview)
    if (path.includes('/integrations/connections/conn-1/test'))
      return body({
        result: 'ok',
        status_code: 200,
        duration_ms: 42,
        endpoint: 'http://sim/health',
      })
    if (path.includes('/integrations/connections/conn-1/synchronizations'))
      return body({ job_id: 'job-1', status: 'queued', mode: 'incremental' }, 202)
    if (path.includes('/integrations/connections/conn-1')) return body(connection)
    if (path.includes('/integrations/connections')) {
      if (method === 'POST') return body({ ...connection, name: 'New connector' }, 201)
      return body(page([connection], 1))
    }
    if (path.includes('/integrations/executions/exec-1')) return body(execution)
    if (path.includes('/integrations/executions')) return body(page([execution], 1))
    if (path.includes('/integrations/imports/batch-1/apply'))
      return body(
        { batch_id: 'batch-1', status: 'applied', inserted: 1, updated: 1, unchanged: 0, skipped: 0 },
        200,
      )
    if (path.includes('/integrations/imports/batch-1')) return body(batch)
    if (path.includes('/integrations/imports')) return body(page([batch], 1))
    if (path.includes('/integrations/discrepancies/disc-1/resolve'))
      return body({
        ...discrepancy,
        status: 'resolved',
        review_comment: 'Confirmed with supplier',
        resolution_action: 'accept',
      })
    if (path.includes('/integrations/discrepancies')) return body(page([discrepancy], 1))
    if (path.includes('/integrations/suppliers/sup-1/catalog')) {
      return body({
        items: [
          {
            supplier_product_id: 'sp-1',
            product_id: 'prod-1',
            supplier_sku: 'AE-00001',
            internal_sku: 'AE-00001',
            description: 'Passive Components item 0001',
            unit: 'SET',
            hs_code: '856498',
            active: true,
            product_active: true,
            amount: '14.7000',
            currency_code: 'USD',
            minimum_order_quantity: '499.000',
            lead_days: 21,
            effective_from: '2026-10-01',
            recorded_at: '2026-12-08T08:55:02Z',
          },
        ],
        total: 1,
        limit: 50,
        offset: 0,
        connection,
      })
    }
    if (path.includes('/integrations/price-history')) {
      return body({
        supplier_product_id: 'sp-1',
        supplier_sku: 'AE-00001',
        revisions: [
          {
            amount: '14.7000',
            currency_code: 'USD',
            minimum_order_quantity: '499.000',
            lead_days: 21,
            valid_from: '2026-10-01',
            valid_to: null,
            recorded_at: '2026-12-08T08:55:02Z',
          },
          {
            amount: '10.0000',
            currency_code: 'USD',
            minimum_order_quantity: '499.000',
            lead_days: 14,
            valid_from: '2026-09-01',
            valid_to: '2026-09-30',
            recorded_at: '2026-09-01T07:00:00Z',
          },
        ],
      })
    }
    if (path.includes('/suppliers'))
      return body(page([{ id: 'sup-1', name: 'Alpha Electronics Trading' }], 1))
    return body(page([]))
  })
  vi.stubGlobal('fetch', fetchMock)
  return { calls }
}

async function openIntegrations() {
  render(<App />)
  await waitFor(() => expect(screen.getByText('Example Organization')).toBeTruthy())
  await userEvent.click(screen.getByRole('link', { name: 'Integrations' }))
  await screen.findByRole('heading', { name: 'Integrations' })
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  history.replaceState(null, '', '/')
})


describe('supplier integration workspace', () => {
  it('renders backend-derived overview metrics and recent executions', async () => {
    fixture()
    await openIntegrations()
    expect(await screen.findByText('Configured connectors')).toBeTruthy()
    expect(screen.getByText('Open discrepancies')).toBeTruthy()
    expect(screen.getByText('1 enabled')).toBeTruthy()
    expect(screen.getByText(/1 high severity/)).toBeTruthy()
    const table = screen.getByRole('table')
    expect(within(table).getByText('succeeded')).toBeTruthy()
    expect(within(table).getByText('150')).toBeTruthy()
  })

  it('lists connectors with health state and never renders the credential', async () => {
    fixture()
    await openIntegrations()
    await userEvent.click(screen.getByRole('tab', { name: 'Connections' }))
    expect(await screen.findByText('Alpha REST catalog')).toBeTruthy()
    expect(screen.getByText(/credential stored/)).toBeTruthy()
    expect(screen.getByText('healthy')).toBeTruthy()
    expect(document.body.textContent).not.toContain('sim-bearer-token')
  })

  it('creates a REST connection with a write-only credential', async () => {
    const { calls } = fixture()
    await openIntegrations()
    await userEvent.click(screen.getByRole('tab', { name: 'Connections' }))
    await userEvent.click(await screen.findByRole('button', { name: 'New connection' }))
    await userEvent.type(screen.getByLabelText('Connector name'), 'Beta REST')
    await userEvent.selectOptions(screen.getByLabelText('Supplier'), 'sup-1')
    await userEvent.type(screen.getByLabelText('Base URL'), 'https://beta.example.invalid')
    await userEvent.type(screen.getByLabelText('Credential'), 'sim-bearer-token')
    await userEvent.click(screen.getByRole('button', { name: 'Create connection' }))
    await waitFor(() => {
      const posted = calls.find(
        call => call.method === 'POST' && call.path.includes('/integrations/connections'),
      )
      expect(posted).toBeTruthy()
      const payload = JSON.parse(String(posted?.body))
      expect(payload.connector_type).toBe('supplier_rest')
      expect(payload.base_url).toBe('https://beta.example.invalid')
      expect(payload.credentials).toEqual({ bearer_token: 'sim-bearer-token' })
    })
    expect(await screen.findByText(/created/i)).toBeTruthy()
  })

  it('tests connectivity and starts a synchronization', async () => {
    const { calls } = fixture()
    await openIntegrations()
    await userEvent.click(screen.getByRole('tab', { name: 'Connections' }))
    await userEvent.click(await screen.findByRole('button', { name: /Test/ }))
    await waitFor(() => expect(calls.some(call => call.path.includes('/test'))).toBe(true))
    expect(await screen.findByText(/Connectivity verified/)).toBeTruthy()
    await userEvent.click(screen.getByRole('tab', { name: 'Synchronizations' }))
    const startButtons = await screen.findAllByRole('button', { name: /Alpha REST catalog/ })
    await userEvent.click(startButtons[0])
    await waitFor(() =>
      expect(calls.some(call => call.path.includes('/synchronizations'))).toBe(true),
    )
    expect(await screen.findByText(/Synchronization queued/)).toBeTruthy()
  })
})


describe('supplier integration review workflows', () => {
  it('shows import preview issues and applies an approved import', async () => {
    const { calls } = fixture()
    await openIntegrations()
    await userEvent.click(screen.getByRole('tab', { name: 'Imports' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Preview' }))
    expect(await screen.findByText('Import preview')).toBeTruthy()
    expect(screen.getByText('invalid_price')).toBeTruthy()
    expect(screen.getByText(/unit price could not be parsed/)).toBeTruthy()
    expect(screen.getByText(/unit_price: 10.0000 → 14.7000/)).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Apply' }))
    await waitFor(() =>
      expect(calls.some(call => call.path.includes('/imports/batch-1/apply'))).toBe(true),
    )
    expect(await screen.findByText(/Import applied/)).toBeTruthy()
  })

  it('requires a review comment before resolving a discrepancy', async () => {
    const { calls } = fixture()
    await openIntegrations()
    await userEvent.click(screen.getByRole('tab', { name: 'Discrepancies' }))
    expect(await screen.findByText('unexpected_price_increase')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: 'Resolve' }))
    const submit = screen.getByRole('button', { name: 'Record resolution' })
    expect((submit as HTMLButtonElement).disabled).toBe(true)
    await userEvent.type(screen.getByLabelText('Review comment'), 'Confirmed with supplier by email')
    await userEvent.click(submit)
    await waitFor(() =>
      expect(calls.some(call => call.path.includes('/discrepancies/disc-1/resolve'))).toBe(true),
    )
    expect(await screen.findByText(/marked resolved/)).toBeTruthy()
    const resolveCall = calls.find(call => call.path.includes('/discrepancies/disc-1/resolve'))
    const payload = JSON.parse(String(resolveCall?.body))
    expect(payload.action).toBe('accept')
    expect(payload.comment).toBe('Confirmed with supplier by email')
  })

  it('shows supplier catalog terms and price history revisions', async () => {
    fixture()
    await openIntegrations()
    await userEvent.click(screen.getByRole('tab', { name: 'Supplier catalog' }))
    expect(await screen.findByText('Passive Components item 0001')).toBeTruthy()
    expect(screen.getByText('21 days')).toBeTruthy()
    expect(screen.getByText('499.000')).toBeTruthy()
    expect(screen.getByText(/last synchronized/)).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: /History/ }))
    expect(await screen.findByText(/Price history · AE-00001/)).toBeTruthy()
    expect(screen.getAllByText('14.7000').length).toBeGreaterThan(0)
    expect(screen.getByText('10.0000')).toBeTruthy()
    expect(screen.getByText('open')).toBeTruthy()
    expect(screen.getByText('2026-09-30')).toBeTruthy()
  })

  it('hides write, execution and approval actions for read-only roles', async () => {
    fixture(viewer)
    await openIntegrations()
    expect(await screen.findByText(/read-only access/)).toBeTruthy()
    await userEvent.click(screen.getByRole('tab', { name: 'Connections' }))
    await screen.findByText('Alpha REST catalog')
    expect(screen.queryByRole('button', { name: 'New connection' })).toBeNull()
    expect(screen.queryByRole('button', { name: /Test/ })).toBeNull()
    await userEvent.click(screen.getByRole('tab', { name: 'Discrepancies' }))
    await screen.findByText('unexpected_price_increase')
    expect(screen.queryByRole('button', { name: 'Resolve' })).toBeNull()
  })
})

