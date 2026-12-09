import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { App } from './App'

const admin = { id: 'admin', organization_id: 'test-org', email: 'admin@example.test', display_name: 'Test Admin', active: true, roles: ['Administrator'], permissions: ['organization.read','supplier.read','supplier.write','product.read','product.write','currency.read','user.read','user.write','role.read','role.write','audit.read','report.read','report.export','report.manage'] }
const body = (value: unknown, status = 200) => ({ ok: status < 400, status, json: async () => value })
const page = (items: unknown[]) => ({ items, limit: 25, offset: 0 })
afterEach(() => { cleanup(); vi.unstubAllGlobals(); history.replaceState(null, '', '/') })

function fixture() {
  const calls: { path: string; method: string; body: unknown }[] = []
  const suppliers = [{ id: 'supplier1', name: 'Example Supplier', external_id: 'EX-1', country: 'US', currency_code: 'USD', active: true }]
  const products = [{ id: 'product1', sku: 'EX-1', description: 'Example product', unit: 'EA', hs_code: null, active: true }]
  const fetchMock = vi.fn(async (path: string, init?: RequestInit) => {
    const method = init?.method || 'GET'
    calls.push({ path, method, body: init?.body ? JSON.parse(String(init.body)) : null })
    if (path.endsWith('/auth/me')) return body(admin)
    if (path.endsWith('/organizations/current')) return body({ name: 'Example Organization' })
    if (path.includes('/health/')) return body({ status: 'ready' })
    if (path.includes('/reporting/overview')) {
      return body({
        generated_at_utc: '2026-02-01T00:00:00+00:00',
        period: { start: '2026-01-03', end: '2026-02-01', days: 30, label: 'last_30_days', timezone: 'UTC' },
        previous_period: { start: '2025-12-04', end: '2026-01-02', days: 30, label: 'previous' },
        completeness: { state: 'complete', is_complete: true, days_elapsed: 30 },
        filters: {},
        freshness: { purchase_orders_updated_at: '2026-02-01T00:00:00+00:00' },
        groups: {
          procurement: {
            label: 'Procurement',
            metrics: {
              'procurement.orders': {
                definition: { label: 'Purchase orders', definition: 'Orders created', unit: 'count', group: 'procurement' },
                value: 125,
                previous_value: 3,
                change: { absolute: 122, percent: 4066.67 },
              },
            },
            breakdowns: {},
            series: [],
          },
        },
        metric_catalog: [],
      })
    }
    if (path.includes('/audit-events')) return body(page([]))
    if (path.includes('/currencies')) return body([{ code: 'USD', name: 'US Dollar', minor_units: 2, active: true }])
    if (path.includes('/suppliers') && method === 'POST') { const data = JSON.parse(String(init?.body)); suppliers.push({ ...data, id: 'supplier2' }); return body(suppliers.at(-1), 201) }
    if (path.includes('/suppliers')) return body(page(suppliers))
    if (path.includes('/products') && method === 'POST') { const data = JSON.parse(String(init?.body)); products.push({ ...data, id: 'product2' }); return body(products.at(-1), 201) }
    if (path.includes('/products')) return body(page(products))
    if (path.includes('/users')) return body(page([admin]))
    if (path.includes('/roles')) return body([{ id: 'role1', name: 'Administrator', permissions: admin.permissions }])
    if (path.includes('/permissions')) return body(admin.permissions.map(code => ({ code, description: code })))
    return body(page([]))
  })
  vi.stubGlobal('fetch', fetchMock)
  return { calls, fetchMock }
}

describe('administration interface with API fixtures', () => {
  it('renders authoritative dashboard metrics and organization identity', async () => {
    fixture()
    render(<App />)
    expect(await screen.findByText('Example Organization')).toBeTruthy()
    expect(await screen.findByText('Purchase orders')).toBeTruthy()
    expect(screen.getByText('125')).toBeTruthy()
    expect(screen.queryByText('100+')).toBeNull()
    expect(screen.getByText(/\+4066\.67%/)).toBeTruthy()
  })

  it('creates suppliers through the centralized API client', async () => {
    history.replaceState(null, '', '/suppliers')
    const { calls } = fixture()
    render(<App />)
    const user = userEvent.setup()
    await screen.findByText('Example Supplier')
    await user.click(screen.getByRole('button', { name: '+ Add record' }))
    await user.type(screen.getByLabelText('Supplier name *'), 'New Supplier')
    await user.type(screen.getByLabelText('External ID *'), 'NEW-1')
    await user.type(screen.getByLabelText('Country (ISO 2) *'), 'US')
    await user.selectOptions(screen.getByLabelText('Currency *'), 'USD')
    await user.click(within(screen.getByRole('dialog', { name: 'Add record' })).getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Record saved.')).toBeTruthy()
    expect(calls.some(call => call.path === '/api/v1/suppliers' && call.method === 'POST' && (call.body as { name: string }).name === 'New Supplier')).toBe(true)
  })

  it('creates products and preserves optional HS code as null', async () => {
    history.replaceState(null, '', '/products')
    const { calls } = fixture()
    render(<App />)
    const user = userEvent.setup()
    await screen.findByText('Example product')
    await user.click(screen.getByRole('button', { name: '+ Add record' }))
    await user.type(screen.getByLabelText('Internal SKU *'), 'NEW-2')
    await user.type(screen.getByLabelText('Description *'), 'New product')
    await user.type(screen.getByLabelText('Unit of measure *'), 'EA')
    await user.click(within(screen.getByRole('dialog', { name: 'Add record' })).getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Record saved.')).toBeTruthy()
    expect(calls.some(call => call.path === '/api/v1/products' && (call.body as { hs_code: null }).hs_code === null)).toBe(true)
  })

  it('clears the session and redirects after a protected API returns 401', async () => {
    history.replaceState(null, '', '/suppliers')
    vi.stubGlobal('fetch', vi.fn(async (path: string) => path.endsWith('/auth/me') ? body({ ...admin, organization_id: 'expired-org' }) : path.includes('/suppliers') ? body({ error: { code: 'unauthenticated', message: 'Session expired' } }, 401) : body({ name: 'Org' })))
    render(<App />)
    expect(await screen.findByRole('heading', { name: 'Welcome back' })).toBeTruthy()
  })
})
