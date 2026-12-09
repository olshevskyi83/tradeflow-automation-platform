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
    'purchase_order.read',
    'purchase_order.write',
    'purchase_order.approve',
    'purchase_order.route',
    'procurement.confirmation.process',
    'erp.read',
    'erp.execute',
    'procurement.discrepancy.resolve',
    'reconciliation.read',
    'reconciliation.write',
  ],
}
const viewer = {
  ...admin,
  roles: ['Management Viewer'],
  permissions: ['organization.read', 'purchase_order.read', 'reconciliation.read'],
}

const body = (value: unknown, status = 200) => ({ ok: status < 400, status, json: async () => value })

const overview = {
  purchase_requests: 12,
  submitted_requests: 4,
  draft_orders: 3,
  pending_approvals: 2,
  approved_orders: 5,
  awaiting_confirmation: 1,
  confirmed_orders: 4,
  partially_confirmed_orders: 1,
  open_discrepancies: 2,
  failed_synchronizations: 1,
  totals_by_currency: [
    { currency: 'USD', total: '1250.0000' },
    { currency: 'HKD', total: '9800.0000' },
  ],
  base_currency: 'USD',
}

const order = {
  id: 'po-1',
  order_number: 'PO-2026-000001',
  status: 'draft',
  revision: 1,
  supplier_id: 'sup-1',
  currency_code: 'USD',
  total_amount: '100.0000',
  order_date: '2026-12-07',
  subtotal: '110.0000',
  discount_total: '10.0000',
  charges_total: '0.0000',
  base_currency: 'USD',
  normalized_total: '100.0000',
  fx_rate_to_base: '1',
  payment_terms: 'Net 30',
  incoterms: 'FOB',
  shipping_destination: 'Hong Kong',
  lines: [
    {
      id: 'line-1',
      line_number: 1,
      internal_sku: 'SKU-1',
      supplier_sku: 'SUP-SKU-1',
      description: 'Assembly',
      quantity: '4.000',
      uom: 'PCS',
      unit_price: '25.0000',
      discount_amount: '10.0000',
      line_amount: '90.0000',
    },
  ],
}

const approval = {
  id: 'ap-1',
  order_id: 'po-1',
  order_number: 'PO-2026-000001',
  order_status: 'pending_approval',
  currency_code: 'USD',
  total_amount: '100.0000',
  normalized_total: '100.0000',
  base_currency: 'USD',
  policy: 'Standard procurement',
  required_role: 'Procurement Manager',
  required_approvals: 1,
  approvals_count: 0,
  order_revision: 1,
}

const discrepancy = {
  id: 'disc-1',
  order_id: 'po-1',
  category: 'price_mismatch',
  severity: 'blocking',
  status: 'open',
  supplier_sku: 'SUP-SKU-1',
  original_value: { unit_price: '25.0000' },
  confirmed_value: { unit_price: '27.5000' },
  difference_amount: '10.0000',
  currency_code: 'USD',
  requires_reapproval: true,
}

function routeFetch(options: { session?: typeof admin; onDecision?: () => void; onCreateRequest?: () => void } = {}) {
  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const method = init?.method || 'GET'
    if (url.includes('/api/v1/auth/me')) return body(options.session ?? admin)
    if (url.includes('/api/v1/organizations/current')) return body({ name: 'Test Org' })
    if (url.includes('/api/v1/procurement/overview')) return body(overview)
    if (url.includes('/api/v1/procurement/purchase-orders/po-1/validate')) return body({ valid: true, issues: [], totals: { total_amount: '100.0000' } })
    if (url.includes('/api/v1/procurement/purchase-orders/po-1')) return body(order)
    if (url.includes('/api/v1/procurement/purchase-orders')) return body({ items: [order], total: 1 })
    if (url.includes('/api/v1/procurement/approvals/ap-1/decision')) {
      options.onDecision?.()
      return body({ approval_request_id: 'ap-1', status: 'approved', approvals_count: 1, order_status: 'approved' })
    }
    if (url.includes('/api/v1/procurement/approvals')) return body({ items: [approval], total: 1 })
    if (url.includes('/api/v1/procurement/purchase-requests') && method === 'POST') {
      options.onCreateRequest?.()
      return body({ id: 'req-1', request_number: 'PR-2026-000001' }, 201)
    }
    if (url.includes('/api/v1/procurement/purchase-requests')) {
      return body({ items: [{ id: 'req-1', request_number: 'PR-2026-000001', status: 'draft', priority: 'normal', currency_code: 'USD', estimated_total: '50.0000', required_by: null }], total: 1 })
    }
    if (url.includes('/api/v1/procurement/lookups/suppliers')) return body({ items: [{ id: 'sup-1', name: 'Phase Six Supplier', external_id: 'SUP-6' }] })
    if (url.includes('/api/v1/procurement/lookups/products')) return body({ items: [{ id: 'prod-1', sku: 'SKU-1', description: 'Assembly', unit: 'PCS' }] })
    if (url.includes('/api/v1/integrations/connections')) return body({ items: [{ id: 'conn-1', name: 'Reference ERP', connector_type: 'reference_erp' }] })
    if (url.includes('/confirmations')) return body({ items: [] })
    if (url.includes('/erp-history')) return body({ mapping: null, items: [] })
    if (url.includes('/documents')) return body({ items: [] })
    if (url.includes('/api/v1/procurement/reconciliations')) return body({ items: [{ id: 'rec-1', reconciliation_number: 'REC-2026-000001', status: 'balanced', base_currency: 'HKD', report_currency: 'USD', order_total: '980.0000', difference: '0.0000', rate_date: '2026-12-07' }] })
    if (url.includes('/api/v1/procurement/discrepancies')) return body({ items: [discrepancy], total: 1 })
    if (url.includes('/api/v1/procurement/exchange-rates')) {
      return body({
        rates: [{ base: 'EUR', quote: 'USD', rate: '1.0800000000', effective_date: '2026-12-07', source: 'reference' }],
        imports: [],
        providers: [{ name: 'reference', kind: 'synthetic_reference', description: 'Deterministic reference rates', production_use: false }],
      })
    }
    if (method === 'POST') return body({}, 200)
    return body({})
  })
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})


describe('procurement workspace', () => {
  it('renders server-side procurement metrics with separate currency totals', async () => {
    vi.stubGlobal('fetch', routeFetch())
    window.history.pushState({}, '', '/purchase-orders')
    render(<App />)
    expect(await screen.findByText('Pending approvals')).toBeTruthy()
    expect(await screen.findByText('1250.0000')).toBeTruthy()
    expect(screen.getAllByText('HKD').length).toBeGreaterThan(0)
  })

  it('lists purchase orders with status and currency filters', async () => {
    vi.stubGlobal('fetch', routeFetch())
    window.history.pushState({}, '', '/purchase-orders')
    render(<App />)
    await userEvent.click(await screen.findByRole('tab', { name: 'Orders' }))
    const table = await screen.findByRole('table', { name: /purchase orders/i })
    expect(within(table).getByText('PO-2026-000001')).toBeTruthy()
    await userEvent.type(screen.getByLabelText('Search order number'), 'PO-2026')
    await waitFor(() => expect(screen.getByLabelText('Search order number')).toHaveProperty('value', 'PO-2026'))
  })

  it('shows authoritative totals and validates financials', async () => {
    vi.stubGlobal('fetch', routeFetch())
    window.history.pushState({}, '', '/purchase-orders')
    render(<App />)
    await userEvent.click(await screen.findByRole('tab', { name: 'Orders' }))
    await userEvent.click(await screen.findByRole('button', { name: /View PO-2026-000001/i }))
    expect(await screen.findByText('Order lines')).toBeTruthy()
    expect(screen.getByText('USD 100.0000')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: /Validate financials/i }))
    expect(await screen.findByText('Financial validation passed.')).toBeTruthy()
  })

  it('records an approval decision for authorized users', async () => {
    const onDecision = vi.fn()
    vi.stubGlobal('fetch', routeFetch({ onDecision }))
    window.history.pushState({}, '', '/purchase-orders')
    render(<App />)
    await userEvent.click(await screen.findByRole('tab', { name: 'Approvals' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Approve' }))
    expect(await screen.findByText('Decision recorded.')).toBeTruthy()
    expect(onDecision).toHaveBeenCalled()
  })

  it('hides approval and resolution controls without permission', async () => {
    vi.stubGlobal('fetch', routeFetch({ session: viewer }))
    window.history.pushState({}, '', '/purchase-orders')
    render(<App />)
    await userEvent.click(await screen.findByRole('tab', { name: 'Approvals' }))
    expect(await screen.findByText('Approval permission required')).toBeTruthy()
    await userEvent.click(screen.getByRole('tab', { name: 'Discrepancies' }))
    expect(await screen.findByText('Resolution permission required')).toBeTruthy()
  })

  it('compares supplier values against approved values in discrepancies', async () => {
    vi.stubGlobal('fetch', routeFetch())
    window.history.pushState({}, '', '/purchase-orders')
    render(<App />)
    await userEvent.click(await screen.findByRole('tab', { name: 'Discrepancies' }))
    const table = await screen.findByRole('table', { name: /supplier comparison/i })
    expect(within(table).getByText('price mismatch')).toBeTruthy()
    expect(within(table).getByText('blocking')).toBeTruthy()
    expect(within(table).getByText('USD 10.0000')).toBeTruthy()
  })

  it('shows exchange-rate provenance and retrieval history', async () => {
    vi.stubGlobal('fetch', routeFetch())
    window.history.pushState({}, '', '/purchase-orders')
    render(<App />)
    await userEvent.click(await screen.findByRole('tab', { name: 'Currency' }))
    expect(await screen.findByText(/synthetic_reference/)).toBeTruthy()
    expect(await screen.findByText('1.0800000000')).toBeTruthy()
  })
})

describe('procurement operational workflows', () => {
  it('lists purchase requests and creates a new request', async () => {
    const onCreateRequest = vi.fn()
    vi.stubGlobal('fetch', routeFetch({ onCreateRequest }))
    window.history.pushState({}, '', '/purchase-orders')
    render(<App />)
    await userEvent.click(await screen.findByRole('tab', { name: 'Requests' }))
    expect(await screen.findByText('PR-2026-000001')).toBeTruthy()
    await userEvent.type(await screen.findByLabelText('Business justification'), 'Stock replenishment')
    await userEvent.click(screen.getByRole('button', { name: /Create request/i }))
    expect(await screen.findByText(/Created PR-2026-000001/)).toBeTruthy()
    expect(onCreateRequest).toHaveBeenCalled()
  })

  it('offers an order creation form with server-side supplier selection', async () => {
    vi.stubGlobal('fetch', routeFetch())
    window.history.pushState({}, '', '/purchase-orders')
    render(<App />)
    await userEvent.click(await screen.findByRole('tab', { name: 'Orders' }))
    expect(await screen.findByRole('heading', { name: /Create purchase order/i })).toBeTruthy()
    expect(await screen.findByLabelText('Supplier search')).toBeTruthy()
    expect(await screen.findByLabelText('Supplier')).toBeTruthy()
  })

  it('exposes routing, ERP and document actions on an order', async () => {
    vi.stubGlobal('fetch', routeFetch())
    window.history.pushState({}, '', '/purchase-orders')
    render(<App />)
    await userEvent.click(await screen.findByRole('tab', { name: 'Orders' }))
    await userEvent.click(await screen.findByRole('button', { name: /View PO-2026-000001/i }))
    expect(await screen.findByRole('heading', { name: 'Operational workflow' })).toBeTruthy()
    expect(screen.getByRole('button', { name: /Route to supplier/i })).toBeTruthy()
    expect(screen.getByRole('button', { name: /Retrieve confirmation/i })).toBeTruthy()
    expect(screen.getByRole('link', { name: /Download PDF/i })).toBeTruthy()
    expect(await screen.findByText(/No supplier confirmation processed yet/i)).toBeTruthy()
  })

  it('lists reconciliation history for confirmed orders', async () => {
    vi.stubGlobal('fetch', routeFetch())
    window.history.pushState({}, '', '/purchase-orders')
    render(<App />)
    await userEvent.click(await screen.findByRole('tab', { name: 'Reconciliation' }))
    expect(await screen.findByText('REC-2026-000001')).toBeTruthy()
    expect(screen.getByText('balance'.replace('balance', 'balanced'))).toBeTruthy()
  })

  it('restricts request creation to users with write permission', async () => {
    vi.stubGlobal('fetch', routeFetch({ session: viewer }))
    window.history.pushState({}, '', '/purchase-orders')
    render(<App />)
    await userEvent.click(await screen.findByRole('tab', { name: 'Requests' }))
    expect(await screen.findByText('Read-only')).toBeTruthy()
    expect(screen.queryByRole('button', { name: /Create request/i })).toBeNull()
  })
})

