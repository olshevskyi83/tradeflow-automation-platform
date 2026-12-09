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
    'document.read',
    'document.ingest',
    'document.review',
    'document.generate',
  ],
}
const viewer = { ...admin, roles: ['Management Viewer'], permissions: ['organization.read', 'document.read'] }
const body = (value: unknown, status = 200) => ({ ok: status < 400, status, json: async () => value })
const page = (items: unknown[], total = items.length) => ({ items, limit: 25, offset: 0, total })

const document = {
  id: 'doc-1',
  filename: 'supplier-invoice.pdf',
  document_type: 'commercial_invoice',
  status: 'validation_failed',
  page_count: 1,
  size_bytes: 2048,
  supplier_id: null,
  text_engine: 'pdf-native',
  ocr_engine: null,
  created_at: '2026-03-02T10:00:00Z',
  processed_at: '2026-03-02T10:00:05Z',
  classification_confidence: 0.95,
  sha256: 'a'.repeat(64),
  duplicate_of_id: null,
  warnings: [],
}

const detail = {
  ...document,
  content_type: 'application/pdf',
  extension: '.pdf',
  profile_name: 'shenzhen-electronics',
  profile_version: '1.0.0',
  pages: [{ page_number: 1, text_source: 'native', char_count: 200, ocr_confidence: null, image_available: false }],
  extraction: {
    id: 'ext-1',
    revision: 1,
    text_engine: 'pdf-native',
    engine_version: '7.3.0',
    ocr_languages: null,
    profile_name: 'shenzhen-electronics',
    profile_version: '1.0.0',
    duration_ms: 25,
    completed_at: '2026-03-02T10:00:05Z',
    warnings: [],
    header: { document_number: 'SZ-1', currency: 'USD', total_amount: '32.5000' },
  },
  fields: [
    { id: 'f1', field_name: 'document_number', raw_value: 'SZ-1', normalized_value: 'SZ-1', confidence: 0.9, page_number: 1, corrected: false },
    { id: 'f2', field_name: 'currency', raw_value: 'USD', normalized_value: 'USD', confidence: 0.9, page_number: 1, corrected: false },
  ],
  lines: [
    { id: 'l1', line_number: 1, internal_sku: 'TF-1', supplier_sku: 'SZ-1', description: 'Widget', hs_code: '850440', quantity: 10, uom: 'EA', unit_price: 3.25, line_amount: 32.5, package_quantity: 1, gross_weight: 2, net_weight: 1, country_of_origin: 'CN', corrected: false },
  ],
  issues: [
    { id: 'i1', rule_id: 'FIN-005', category: 'financial', severity: 'error', field_name: 'total_amount', line_number: null, actual_value: '999.99', expected_value: '32.50', message: 'Document total does not reconcile.', resolution_status: 'open' },
  ],
  jobs: [
    { id: 'j1', status: 'succeeded', stage: 'completed', progress: 100, attempts: 1, max_attempts: 3, error_code: null, error_message: null, created_at: '2026-03-02T10:00:00Z', completed_at: '2026-03-02T10:00:05Z', metrics: {} },
  ],
  reviews: [],
}

function fixture(user = admin) {
  const calls: { path: string; method: string }[] = []
  const fetchMock = vi.fn(async (path: string, init?: RequestInit) => {
    const method = init?.method || 'GET'
    calls.push({ path, method })
    if (path.endsWith('/auth/me')) return body(user)
    if (path.endsWith('/organizations/current')) return body({ name: 'Example Organization' })
    if (path.includes('/health/')) return body({ status: 'ready' })
    if (path.includes('/documents/summary')) {
      return body({
        by_status: { validation_failed: 1, approved: 0, ready_for_review: 0 },
        by_type: { commercial_invoice: 1 },
        total: 1,
        open_blocking_issues: 1,
        active_jobs: 0,
      })
    }
    if (path.endsWith('/documents/doc-1')) return body(detail)
    if (path.endsWith('/documents/doc-1/generated')) return body({ invoices: [], packing_lists: [] })
    if (path.includes('/documents/doc-1/validate')) return body(detail)
    if (path.includes('/documents/doc-1/review')) return body({ ...detail, status: 'approved' })
    if (path.includes('/documents') && method === 'POST') return body({ document }, 201)
    if (path.includes('/documents')) return body(page([document], 1))
    return body(page([]))
  })
  vi.stubGlobal('fetch', fetchMock)
  return { calls, fetchMock }
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  history.replaceState(null, '', '/')
})

describe('document processing interface', () => {
  it('renders the registry with backend data and summary metrics', async () => {
    fixture()
    render(<App />)
    await waitFor(() => expect(screen.getByText('Example Organization')).toBeTruthy())
    await userEvent.click(screen.getByRole('link', { name: 'Documents' }))
    expect(await screen.findByRole('heading', { name: 'Documents' })).toBeTruthy()
    const registry = await screen.findByRole('table', { name: 'Document registry' })
    expect(within(registry).getByText('supplier-invoice.pdf')).toBeTruthy()
    expect(within(registry).getByText('Commercial Invoice')).toBeTruthy()
    expect(within(registry).getByText('Blocking issues')).toBeTruthy()
    expect(screen.getByText('Active jobs')).toBeTruthy()
    expect(screen.getByTestId('document-dropzone')).toBeTruthy()
  })

  it('shows extracted fields, line items and validation issues', async () => {
    fixture()
    render(<App />)
    await waitFor(() => expect(screen.getByText('Example Organization')).toBeTruthy())
    await userEvent.click(screen.getByRole('link', { name: 'Documents' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Review' }))
    expect(await screen.findByRole('heading', { name: 'supplier-invoice.pdf' })).toBeTruthy()
    await userEvent.click(screen.getByRole('tab', { name: /Extracted data/ }))
    expect(await screen.findByDisplayValue('SZ-1')).toBeTruthy()
    expect(screen.getByLabelText('Quantity for line 1')).toBeTruthy()
    await userEvent.click(screen.getByRole('tab', { name: /Validation/ }))
    expect(await screen.findByText(/FIN-005/)).toBeTruthy()
    expect(screen.getByText(/Document total does not reconcile/)).toBeTruthy()
  })

  it('blocks generation until the document is approved', async () => {
    fixture()
    render(<App />)
    await waitFor(() => expect(screen.getByText('Example Organization')).toBeTruthy())
    await userEvent.click(screen.getByRole('link', { name: 'Documents' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Review' }))
    await userEvent.click(await screen.findByRole('tab', { name: /Generated documents/ }))
    const generate = await screen.findByRole('button', { name: 'Generate commercial invoice' })
    expect((generate as HTMLButtonElement).disabled).toBe(true)
    expect(screen.getByText(/Approve the document before generating/)).toBeTruthy()
  })

  it('submits review comments and override justification to the backend', async () => {
    const { calls } = fixture()
    render(<App />)
    await waitFor(() => expect(screen.getByText('Example Organization')).toBeTruthy())
    await userEvent.click(screen.getByRole('link', { name: 'Documents' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Review' }))
    await userEvent.click(await screen.findByRole('tab', { name: /Review/ }))
    await userEvent.type(screen.getByLabelText(/Review comments/), 'checked')
    await userEvent.type(screen.getByLabelText(/Override justification/), 'supplier confirmed')
    await userEvent.click(screen.getByRole('button', { name: 'Approve document' }))
    await waitFor(() =>
      expect(calls.some(call => call.path.includes('/documents/doc-1/review') && call.method === 'POST')).toBe(true),
    )
  })

  it('hides write actions for a read-only viewer', async () => {
    fixture(viewer)
    render(<App />)
    await waitFor(() => expect(screen.getByText('Example Organization')).toBeTruthy())
    await userEvent.click(screen.getByRole('link', { name: 'Documents' }))
    await screen.findByRole('table', { name: 'Document registry' })
    expect(screen.queryByTestId('document-dropzone')).toBeNull()
    expect(screen.queryByRole('button', { name: /Upload document/ })).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Review' }))
    await userEvent.click(await screen.findByRole('tab', { name: /Review/ }))
    expect(screen.getByText(/not review it/)).toBeTruthy()
    const approve = screen.getByRole('button', { name: 'Approve document' }) as HTMLButtonElement
    expect(approve.disabled).toBe(true)
  })
})

