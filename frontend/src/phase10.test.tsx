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
    'supplier.write',
    'product.read',
    'product.write',
    'user.read',
    'user.write',
    'role.read',
    'role.write',
    'document.read',
    'document.review',
  ],
}
const body = (value: unknown, status = 200) => ({ ok: status < 400, status, json: async () => value })
const page = (items: unknown[], total = items.length) => ({ items, limit: 25, offset: 0, total })

const multiPageDetail = {
  id: 'doc-multi',
  filename: 'multi-page-scan.pdf',
  document_type: 'commercial_invoice',
  status: 'validation_failed',
  page_count: 3,
  size_bytes: 4096,
  supplier_id: null,
  text_engine: 'ocr-tesseract',
  ocr_engine: 'tesseract',
  created_at: '2026-03-02T10:00:00Z',
  processed_at: '2026-03-02T10:00:05Z',
  classification_confidence: 0.8,
  sha256: 'b'.repeat(64),
  duplicate_of_id: null,
  warnings: [],
  content_type: 'application/pdf',
  extension: '.pdf',
  profile_name: 'generic',
  profile_version: '1.0.0',
  pages: [
    { page_number: 1, text_source: 'ocr', char_count: 120, ocr_confidence: 0.7, image_available: true },
    { page_number: 2, text_source: 'ocr', char_count: 130, ocr_confidence: 0.6, image_available: true },
    { page_number: 3, text_source: 'ocr', char_count: 90, ocr_confidence: 0.5, image_available: true },
  ],
  extraction: {
    id: 'ext-multi',
    revision: 1,
    text_engine: 'ocr-tesseract',
    engine_version: '5.5.0',
    ocr_languages: 'eng',
    profile_name: 'generic',
    profile_version: '1.0.0',
    duration_ms: 812,
    completed_at: '2026-03-02T10:00:05Z',
    warnings: ['low OCR confidence on page 3'],
    header: { document_number: 'TF10-0001', currency: 'USD' },
  },
  fields: [],
  lines: [],
  issues: [],
  jobs: [],
  reviews: [],
}

const supplier = {
  id: 'supplier-1',
  organization_id: 'test-org',
  name: 'Pacific Fictional Trading',
  external_id: 'PFT',
  country: 'SG',
  currency_code: 'USD',
  active: true,
}
const product = {
  id: 'product-777',
  organization_id: 'test-org',
  sku: 'PFT-9001',
  description: 'Held-out widget',
  unit: 'EA',
  hs_code: '850440',
  active: true,
}
const mapping = {
  id: 'mapping-5',
  supplier_product_id: 'mapping-5',
  supplier_id: supplier.id,
  supplier_name: supplier.name,
  supplier_sku: 'PFT-9001-A',
  product_id: product.id,
  product_sku: product.sku,
  description: product.description,
}

function fixture() {
  const calls: { path: string; method: string; body?: string }[] = []
  const fetchMock = vi.fn(async (path: string, init?: RequestInit) => {
    const method = init?.method || 'GET'
    calls.push({ path, method, body: init?.body as string | undefined })
    if (path.endsWith('/auth/me')) return body(admin)
    if (path.endsWith('/organizations/current')) return body({ name: 'Example Organization' })
    if (path.includes('/health/')) return body({ status: 'ready' })
    if (path.includes('/procurement/lookups/supplier-products')) return body(page([mapping], 1))
    if (path.includes('/procurement/lookups/products')) return body(page([product]))
    if (path.includes('/procurement/lookups/')) return body(page([supplier]))
    if (path.includes('/documents/summary')) {
      return body({ by_status: {}, by_type: {}, total: 1, open_blocking_issues: 1, active_jobs: 0 })
    }
    if (path.includes('/documents/doc-multi')) return body(multiPageDetail)
    if (path.includes('/documents')) return body(page([multiPageDetail], 1))
    if (path.includes('/supplier-products') && method === 'POST') return body(mapping, 201)
    if (path.includes('/supplier-products')) return body(page([mapping], 1))
    if (path.includes('/suppliers')) return body(page([supplier], 1))
    if (path.includes('/currencies')) {
      return body([{ code: 'USD', name: 'US Dollar', minor_units: 2 }])
    }
    if (path.includes('/users')) {
      return body(
        page([
          {
            id: 'u1',
            display_name: 'Test Admin',
            email: admin.email,
            roles: ['Administrator'],
            active: true,
          },
        ]),
      )
    }
    if (path.includes('/roles')) return body([{ id: 'r1', name: 'Administrator' }])
    return body(page([]))
  })
  vi.stubGlobal('fetch', fetchMock)
  return { calls }
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('phase 10 accessibility and scalability', () => {
  it('traps focus inside dialogs and restores it on close', async () => {
    fixture()
    window.history.pushState({}, '', '/users')
    render(<App />)
    const trigger = await screen.findByRole('button', { name: /Add user/i })
    trigger.focus()
    await userEvent.click(trigger)
    const dialog = await screen.findByRole('dialog', { name: 'Add user' })
    await waitFor(() => expect(dialog.contains(document.activeElement)).toBe(true))
    for (let step = 0; step < 8; step += 1) {
      await userEvent.tab()
      expect(dialog.contains(document.activeElement)).toBe(true)
    }
    await userEvent.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(document.activeElement).toBe(trigger)
  })

  it('searches the supplier catalogue on the server for large pickers', async () => {
    const { calls } = fixture()
    window.history.pushState({}, '', '/supplier-products')
    render(<App />)
    await userEvent.click(await screen.findByRole('button', { name: /Add record/i }))
    const dialog = await screen.findByRole('dialog', { name: 'Add record' })
    await userEvent.type(within(dialog).getByRole('textbox', { name: /Supplier search/i }), 'PFT')
    await waitFor(() =>
      expect(
        calls.some(call =>
          call.path.includes('/procurement/lookups/suppliers?limit=25&search=PFT'),
        ),
      ).toBe(true),
    )
    const supplierSelect = within(dialog).getByRole('combobox', { name: 'Supplier' })
    await userEvent.selectOptions(supplierSelect, supplier.id)
    await userEvent.type(
      within(dialog).getByRole('textbox', { name: /Product search/i }),
      'PFT-9001',
    )
    const productSelect = within(dialog).getByRole('combobox', { name: 'Product' })
    await waitFor(() =>
      expect(within(productSelect).getByRole('option', { name: /PFT-9001/ })).toBeTruthy(),
    )
    await userEvent.selectOptions(productSelect, product.id)
    await userEvent.type(within(dialog).getByLabelText(/Supplier SKU/), 'PFT-9001-A')
    await userEvent.click(within(dialog).getByRole('button', { name: /Save/i }))
    await waitFor(() => {
      const create = calls.find(
        call => call.method === 'POST' && call.path.includes('/supplier-products'),
      )
      expect(create).toBeTruthy()
      const payload = JSON.parse(create?.body || '{}')
      expect(payload.supplier_id).toBe(supplier.id)
      expect(payload.product_id).toBe(product.id)
      expect(payload.supplier_sku).toBe('PFT-9001-A')
    })
  })

  it('navigates multipage document previews with filmstrip and keyboard', async () => {
    fixture()
    window.history.pushState({}, '', '/documents')
    render(<App />)
    await userEvent.click(await screen.findByRole('button', { name: 'Review' }))
    const preview = await screen.findByRole('region', { name: /Source preview/i })
    expect(within(preview).getByRole('img').getAttribute('src')).toBe(
      '/api/v1/documents/doc-multi/pages/1/image',
    )
    const strip = screen.getByRole('group', { name: /Document pages/i })
    await userEvent.click(within(strip).getByRole('button', { name: 'Show page 2' }))
    await waitFor(() =>
      expect(within(preview).getByRole('img').getAttribute('src')).toBe(
        '/api/v1/documents/doc-multi/pages/2/image',
      ),
    )
    expect(
      within(strip).getByRole('button', { name: 'Show page 2' }).getAttribute('aria-current'),
    ).toBe('page')
    preview.focus()
    await userEvent.keyboard('{ArrowRight}')
    await waitFor(() =>
      expect(within(preview).getByRole('img').getAttribute('src')).toBe(
        '/api/v1/documents/doc-multi/pages/3/image',
      ),
    )
    const jump = screen.getByRole('spinbutton', { name: /Go to page/i })
    expect(jump.getAttribute('min')).toBe('1')
    expect(jump.getAttribute('max')).toBe('3')
    await userEvent.click(within(strip).getByRole('button', { name: 'Show page 1' }))
    await waitFor(() =>
      expect(within(preview).getByRole('img').getAttribute('src')).toBe(
        '/api/v1/documents/doc-multi/pages/1/image',
      ),
    )
  })
})

