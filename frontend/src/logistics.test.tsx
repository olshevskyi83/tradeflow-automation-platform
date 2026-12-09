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
    'shipment.read',
    'shipment.write',
    'purchase_order.read',
    'purchase_order.write',
  ],
}
const viewer = {
  ...admin,
  roles: ['Management Viewer'],
  permissions: ['organization.read', 'shipment.read'],
}

const body = (value: unknown, status = 200) => ({ ok: status < 400, status, json: async () => value })

const overview = {
  total_shipments: 4,
  by_status: { in_transit: 1, delivered: 1, draft: 2 },
  in_transit: 1,
  delivered: 1,
  delayed: 1,
  open_discrepancies: 2,
  blocking_discrepancies: 1,
  pending_registrations: 2,
  tracking_stale: 1,
}

const shipment = {
  id: 'shipment-1',
  shipment_number: 'SHP-2026-000001',
  status: 'in_transit',
  mode: 'ocean',
  external_reference: null,
  supplier_name: 'Phase7 Supplier',
  carrier_name: 'Synthetic Carrier',
  carrier_reference: 'SIM-SHP-2026-000001',
  carrier_connection_id: 'connection-1',
  tracking_number: 'SIMTRK000001',
  container_number: 'CONT-1',
  bill_of_lading: 'BL-1',
  air_waybill: null,
  incoterms: 'FOB',
  origin_location: 'Shenzhen',
  destination_location: 'Singapore',
  package_count: 12,
  total_weight_kg: '120.000',
  total_volume_m3: '2.5000',
  currency_code: 'USD',
  transport_cost: '450.00',
  planned_departure: '2026-02-02',
  planned_arrival: '2026-02-20',
  actual_departure: '2026-02-03',
  actual_arrival: null,
  estimated_delivery: '2026-02-24',
  delayed: true,
  tracking_synced_at: '2026-02-10T08:00:00Z',
  last_provider_status: 'in_transit',
  registered_at: '2026-02-02T08:00:00Z',
  notes: null,
  order_numbers: ['PO-2026-000021'],
  orders: [{ id: 'order-1', order_number: 'PO-2026-000021', status: 'confirmed' }],
  items: [
    {
      id: 'item-1',
      order_id: 'order-1',
      order_line_id: 'line-1',
      supplier_sku: 'SUP-SKU-1',
      description: 'Shipped assembly',
      uom: 'PCS',
      quantity_allocated: '4.000',
      package_count: 12,
    },
  ],
  allocated_quantity: '4.000',
  available_transitions: ['customs_clearance', 'delivered', 'exception'],
  timeline: [
    {
      sequence: 1,
      status: 'draft',
      previous_status: null,
      source: 'manual',
      occurred_at: '2026-02-01T08:00:00Z',
      recorded_at: '2026-02-01T08:00:00Z',
      location: null,
      note: 'Shipment created',
    },
  ],
  tracking_events: [
    {
      provider_event_id: 'SHP-2026-000001-01',
      event_code: 'PICKED_UP',
      normalized_status: 'picked_up',
      event_at_utc: '2026-02-03T08:00:00Z',
      retrieved_at: '2026-02-10T08:00:00Z',
      location: 'Shenzhen',
      eta_utc: '2026-02-24T08:00:00Z',
      out_of_order: false,
    },
  ],
  documents: [
    {
      id: 'link-1',
      document_id: 'document-1',
      link_type: 'packing_list',
      status: 'discrepancies',
      filename: 'packing-list.pdf',
      comparison: {
        findings: [
          { code: 'package_count_mismatch', severity: 'medium', expected: '12', found: '99' },
        ],
      },
      verified_at: '2026-02-10T08:00:00Z',
    },
  ],
  discrepancies: [
    {
      id: 'discrepancy-1',
      shipment_id: 'shipment-1',
      category: 'transit_delay',
      severity: 'high',
      status: 'open',
      summary: 'Shipment SHP-2026-000001 is 4 day(s) past its planned arrival',
      original_value: { planned_arrival: '2026-02-20' },
      observed_value: { status: 'in_transit' },
      difference_days: 4,
      difference_amount: null,
      currency_code: 'USD',
      detected_at: '2026-02-24T08:00:00Z',
      resolution_action: null,
      review_comment: null,
    },
  ],
  costs: {
    lines: [
      {
        id: 'cost-1',
        sequence: 1,
        cost_type: 'freight',
        amount: '450.00',
        currency_code: 'USD',
        exchange_rate: null,
        rate_source: null,
        rate_effective_date: null,
        base_amount: '450.00',
        allocation_method: 'by_quantity',
        reconciliation: { amount: '450.00', allocated: '450.00', difference: '0.00', balanced: true },
      },
    ],
    total: '450.00',
    by_currency: { USD: '450.00' },
    per_order: [{ order_id: 'order-1', order_number: 'PO-2026-000021', allocated: '450.00' }],
  },
}

const routeFetch = (options: { session?: typeof admin; onRegister?: () => void } = {}) => {
  const session = options.session || admin
  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const requestUrl = typeof input === 'string' ? input : input.toString()
    const path = requestUrl.replace('http://localhost', '')
    const method = (init?.method || 'GET').toUpperCase()
    if (path.startsWith('/api/v1/auth/me')) return body(session)
    if (path.startsWith('/api/v1/organizations/current')) return body({ name: 'Test Organization' })
    if (path.startsWith('/api/v1/logistics/overview')) return body(overview)
    if (path.startsWith('/api/v1/logistics/shipments/shipment-1/register')) {
      options.onRegister?.()
      return body({ status: 'registered', carrier_reference: 'SIM-SHP-2026-000001' })
    }
    if (path.startsWith('/api/v1/logistics/shipments/shipment-1/costs')) return body({ id: 'cost-2' }, 201)
    if (method === 'POST' && path === '/api/v1/logistics/shipments') {
      return body({ id: 'shipment-1' }, 201)
    }
    if (path.startsWith('/api/v1/logistics/shipments/shipment-1')) return body(shipment)
    if (path.startsWith('/api/v1/logistics/shipments')) {
      return body({ items: [shipment], total: 1, limit: 50, offset: 0 })
    }
    if (path.startsWith('/api/v1/logistics/discrepancies')) return body({ items: [], total: 0 })
    if (path.startsWith('/api/v1/logistics/selectors/orders/order-1/lines')) {
      return body({
        order_number: 'PO-2026-000021',
        items: [
          {
            id: 'line-1',
            line_number: 1,
            supplier_sku: 'SUP-SKU-1',
            description: 'Shipped assembly',
            uom: 'PCS',
            available_quantity: '6.000',
          },
        ],
      })
    }
    if (path.startsWith('/api/v1/logistics/selectors/orders')) {
      return body({
        items: [
          {
            id: 'order-1',
            order_number: 'PO-2026-000021',
            status: 'confirmed',
            supplier_id: 'supplier-1',
            supplier_name: 'Phase7 Supplier',
            currency_code: 'USD',
            incoterms: 'FOB',
          },
        ],
        total: 1,
      })
    }
    if (path.startsWith('/api/v1/logistics/selectors/connections')) {
      return body({ items: [{ id: 'connection-1', partner_id: 'SIM-CARRIER', name: 'Synthetic Carrier' }] })
    }
    if (path.startsWith('/api/v1/logistics/selectors/documents')) {
      return body({ items: [{ id: 'document-1', filename: 'packing-list.pdf', document_type: 'packing_list', status: 'ready_for_review' }] })
    }
    if (method === 'POST') return body({}, 200)
    return body({})
  })
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('logistics workspace', () => {
  it('renders authoritative logistics metrics and the shipment registry', async () => {
    vi.stubGlobal('fetch', routeFetch())
    window.history.pushState({}, '', '/shipments')
    render(<App />)
    expect(await screen.findByText('Open discrepancies')).toBeTruthy()
    expect(screen.getAllByText('In transit').length).toBeGreaterThan(0)
    expect(await screen.findByText('SHP-2026-000001')).toBeTruthy()
    expect(screen.getAllByText('Past planned arrival').length).toBeGreaterThan(0)
    await userEvent.type(screen.getByLabelText('Search shipments'), 'SHP-2026')
    await waitFor(() => expect(screen.getByLabelText('Search shipments')).toHaveProperty('value', 'SHP-2026'))
  })

  it('shows shipment detail with milestones, tracking and delay indicators', async () => {
    vi.stubGlobal('fetch', routeFetch())
    window.history.pushState({}, '', '/shipments')
    render(<App />)
    await userEvent.click(await screen.findByRole('button', { name: /Review SHP-2026-000001/i }))
    expect(await screen.findByRole('heading', { name: 'SHP-2026-000001' })).toBeTruthy()
    expect(screen.getByText('SIMTRK000001')).toBeTruthy()
    expect(screen.getAllByText('Delayed').length).toBeGreaterThan(0)
    await userEvent.click(screen.getByRole('tab', { name: /Tracking \(1\)/ }))
    const trackingTable = await screen.findByRole('table')
    expect(within(trackingTable).getByText('PICKED_UP')).toBeTruthy()
    await userEvent.click(screen.getByRole('tab', { name: /Cargo & milestones/ }))
    expect(await screen.findByText('Shipped assembly')).toBeTruthy()
  })


  it('registers a shipment with the carrier and synchronizes tracking', async () => {
    const onRegister = vi.fn()
    vi.stubGlobal('fetch', routeFetch({ onRegister }))
    window.history.pushState({}, '', '/shipments')
    render(<App />)
    await userEvent.click(await screen.findByRole('button', { name: /Review SHP-2026-000001/i }))
    await screen.findByRole('heading', { name: 'SHP-2026-000001' })
    await userEvent.click(screen.getByRole('button', { name: /Synchronize tracking/i }))
    expect(await screen.findByText('Action completed.')).toBeTruthy()
  })

  it('records a transport cost line with currency provenance', async () => {
    vi.stubGlobal('fetch', routeFetch())
    window.history.pushState({}, '', '/shipments')
    render(<App />)
    await userEvent.click(await screen.findByRole('button', { name: /Review SHP-2026-000001/i }))
    await userEvent.click(await screen.findByRole('tab', { name: /Transport costs/ }))
    expect(await screen.findByText('Balanced')).toBeTruthy()
    await userEvent.type(screen.getByLabelText('Cost amount'), '120')
    await userEvent.click(screen.getByRole('button', { name: /Add cost line/i }))
    await waitFor(() => expect(screen.getByLabelText('Cost amount')).toHaveProperty('value', ''))
  })

  it('shows document comparison findings and resolves a discrepancy', async () => {
    vi.stubGlobal('fetch', routeFetch())
    window.history.pushState({}, '', '/shipments')
    render(<App />)
    await userEvent.click(await screen.findByRole('button', { name: /Review SHP-2026-000001/i }))
    await userEvent.click(await screen.findByRole('tab', { name: /Documents \(1\)/ }))
    expect(await screen.findByText(/package count mismatch/)).toBeTruthy()
    await userEvent.click(screen.getByRole('tab', { name: /Discrepancies \(1\)/ }))
    expect(await screen.findByText(/past its planned arrival/)).toBeTruthy()
    await userEvent.type(screen.getByLabelText('Review comment'), 'carrier confirmed delay')
    await userEvent.click(screen.getByRole('button', { name: 'accept' }))
    await waitFor(() => expect(screen.getByLabelText('Review comment')).toHaveProperty('value', ''))
  })

  it('hides write actions for read-only roles', async () => {
    vi.stubGlobal('fetch', routeFetch({ session: viewer }))
    window.history.pushState({}, '', '/shipments')
    render(<App />)
    await userEvent.click(await screen.findByRole('button', { name: /Review SHP-2026-000001/i }))
    await screen.findByRole('heading', { name: 'SHP-2026-000001' })
    expect(screen.queryByRole('button', { name: /Apply transition/i })).toBeNull()
    expect(screen.queryByRole('button', { name: /Synchronize tracking/i })).toBeNull()
  })

  it('creates a shipment from a confirmed purchase order with a server-searched picker', async () => {
    vi.stubGlobal('fetch', routeFetch())
    window.history.pushState({}, '', '/shipments')
    render(<App />)
    await userEvent.click(await screen.findByRole('button', { name: /New shipment/i }))
    await userEvent.type(screen.getByLabelText('Search confirmed purchase orders'), 'PO-2026')
    await userEvent.click(await screen.findByRole('button', { name: /PO-2026-000021/ }))
    expect(await screen.findByText(/available 6.000 PCS/)).toBeTruthy()
    await userEvent.type(screen.getByLabelText('Allocate quantity for SUP-SKU-1'), '4')
    await userEvent.click(screen.getByRole('button', { name: /Create shipment/i }))
    await screen.findByRole('heading', { name: 'SHP-2026-000001' })
  })
})

