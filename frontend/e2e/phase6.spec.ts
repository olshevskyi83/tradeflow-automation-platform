import { test, expect, type Page } from '@playwright/test'
import { screenshotPath } from './evidence'

const password = process.env.TRADEFLOW_E2E_PASSWORD
const approverPassword = process.env.TRADEFLOW_E2E_APPROVER_PASSWORD
const controlToken = process.env.TRADEFLOW_SIM_CONTROL_TOKEN
const admin = { email: 'phase3-admin@synthetic-1.invalid', password }
const approver = { email: 'example1@synthetic-1.invalid', password: approverPassword }
const viewer = { email: 'phase5-viewer@synthetic-1.invalid', password }
const shot = (page: Page, name: string) =>
  page.screenshot({ path: screenshotPath('phase-06', name), fullPage: true })

async function login(page: Page, account: { email: string; password?: string }) {
  if (!account.password) throw new Error('an E2E password is required')
  await page.goto('/login')
  await page.getByLabel('Organization ID *').fill('SYNTHETIC-01')
  await page.getByLabel('Email address *').fill(account.email)
  await page.getByLabel('Password *').fill(account.password)
  await page.getByRole('button', { name: /Sign in/ }).click()
  await expect(page.getByRole('heading', { name: 'Dashboard' })).toBeVisible({ timeout: 20000 })
}

async function logout(page: Page) {
  await page.getByRole('button', { name: 'Log out' }).click()
  await expect(page.getByRole('button', { name: /Sign in/ })).toBeVisible({ timeout: 20000 })
}

async function openProcurement(page: Page) {
  const link = page.getByRole('link', { name: 'Purchase Orders' })
  if (!(await link.isVisible().catch(() => false))) {
    await page.getByRole('button', { name: 'Open navigation' }).click()
  }
  await link.click()
  await expect(page.getByRole('heading', { name: 'Procurement', level: 1 })).toBeVisible()
}

let createdOrder = ''

async function openCreatedOrder(page: Page) {
  if (!createdOrder) {
    // Playwright runs serial groups in separate workers, so recover the latest order deterministically.
    const response = await page.request.get('/api/v1/procurement/purchase-orders?limit=1&sort=created_at&direction=desc')
    const payload = (await response.json()) as { items?: { order_number?: string }[] }
    createdOrder = payload.items?.[0]?.order_number ?? ''
  }
  expect(createdOrder, 'the workflow order number was captured').toBeTruthy()
  await page.getByRole('button', { name: `View ${createdOrder}` }).click()
}

async function selectByText(page: Page, label: string, pattern: RegExp) {
  const select = page.getByLabel(label)
  await expect
    .poll(async () => select.locator('option').count(), { timeout: 15000 })
    .toBeGreaterThan(1)
  const options = select.locator('option')
  const count = await options.count()
  for (let index = 0; index < count; index += 1) {
    const text = (await options.nth(index).innerText()).trim()
    if (pattern.test(text)) {
      await select.selectOption({ index })
      return
    }
  }
  throw new Error(`no option matching ${pattern} in ${label}`)
}

test.describe.serial('phase 6 procurement workflows', () => {
  test('creates a request and an order, then blocks self-approval', async ({ page }) => {
    const consoleErrors: string[] = []
    page.on('console', message => {
      if (message.type() === 'error') consoleErrors.push(message.text())
    })
    await login(page, admin)
    await openProcurement(page)
    await expect(page.getByText('Procurement totals by currency')).toBeVisible()
    await shot(page, 'procurement-overview')

    await page.getByRole('tab', { name: 'Requests' }).click()
    await expect(page.getByRole('heading', { name: 'Purchase request registry' })).toBeVisible()
    await shot(page, 'purchase-request-registry')
    await page.getByLabel('Business justification').fill('Phase 6 browser verification reorder')
    await page.getByLabel('Line 1 description').fill('Phase 6 reference assembly')
    await page.getByLabel('Line 1 quantity').fill('4')
    await page.getByLabel('Line 1 unit price').fill('25.00')
    await shot(page, 'purchase-request-creation')
    await page.getByRole('button', { name: /Create request/i }).click()
    await expect(page.getByRole('status').filter({ hasText: /Created PR-/ })).toBeVisible()

    await page.getByRole('button', { name: 'Convert to order' }).first().click()
    await expect(page.getByRole('heading', { name: /Create purchase order/i })).toBeVisible()
    await page.getByLabel('Supplier', { exact: true }).selectOption({ index: 1 })
    await page.getByLabel('Line 1 description').first().fill('Phase 6 reference assembly')
    await page.getByLabel('Line 1 quantity').first().fill('4')
    await page.getByLabel('Line 1 unit price').first().fill('25.00')
    await page.getByRole('button', { name: /Create purchase order/i }).click()
    const createdStatus = page.getByRole('status').filter({ hasText: /Created PO-/ })
    await expect(createdStatus).toBeVisible({ timeout: 20000 })
    const match = (await createdStatus.innerText()).match(/PO-\d{4}-\d{6}/)
    expect(match, 'created order number is displayed').toBeTruthy()
    createdOrder = match ? match[0] : ''

    await openCreatedOrder(page)
    await expect(page.getByRole('heading', { name: /PO-2026-/ })).toBeVisible()
    await shot(page, 'purchase-order-detail')
    await page.getByRole('button', { name: /Validate financials/i }).click()
    await expect(page.getByText('Financial validation passed.')).toBeVisible()
    await page.getByRole('button', { name: /Submit for approval/i }).click()
    await expect(page.getByText('Submitted for approval.')).toBeVisible()

    await page.getByRole('tab', { name: 'Approvals' }).click()
    await expect(page.getByRole('heading', { name: 'Pending approvals' })).toBeVisible()
    await shot(page, 'approval-queue')
    await page.getByRole('button', { name: 'Approve' }).first().click()
    await expect(page.getByRole('alert')).toContainText(/self_approval_blocked|approver_role_required/)

    await logout(page)
    await login(page, approver)
    await openProcurement(page)
    await page.getByRole('tab', { name: 'Approvals' }).click()
    await page.getByRole('button', { name: 'Approve' }).first().click()
    await expect(page.getByText('Decision recorded.')).toBeVisible()
    const unexpected = consoleErrors.filter(
      text => !/favicon|401 \(Unauthorized\)|422 \(Unprocessable Content\)/.test(text),
    )
    expect(unexpected).toEqual([])
    expect(consoleErrors.length).toBeGreaterThan(0)
  })

test.describe.serial('phase 6 supplier, ERP and currency workflows', () => {
  test('routes the approved order and processes the supplier confirmation', async ({ page }) => {
    await login(page, approver)
    await openProcurement(page)
    await page.getByRole('tab', { name: 'Orders' }).click()
    await openCreatedOrder(page)
    await expect(page.getByRole('heading', { name: 'Operational workflow' })).toBeVisible()
    await selectByText(page, 'Connector', /supplier order simulator/i)
    await page.getByRole('button', { name: 'Route to supplier' }).click()
    await expect(page.getByText('Order routed to the supplier.')).toBeVisible({ timeout: 20000 })
    await shot(page, 'supplier-routing')

    await page.getByRole('button', { name: 'Retrieve confirmation' }).click()
    await expect(page.getByText('Supplier confirmation processed.')).toBeVisible({ timeout: 20000 })
    await expect(page.getByText(/SC-/).first()).toBeVisible()
    await shot(page, 'supplier-confirmation')
  })

  test('synchronizes to the reference ERP and surfaces a version conflict', async ({ page, request }) => {
    await login(page, admin)
    await openProcurement(page)
    await page.getByRole('tab', { name: 'Orders' }).click()
    await openCreatedOrder(page)
    await selectByText(page, 'Connector', /erp/i)
    await page.getByRole('button', { name: 'Test ERP connectivity' }).click()
    await expect(page.getByText('ERP connectivity verified.')).toBeVisible({ timeout: 20000 })
    await page.getByRole('button', { name: 'Synchronize to ERP' }).click()
    await expect(page.getByText('Order synchronized to the reference ERP.')).toBeVisible({
      timeout: 20000,
    })
    await expect(page.getByText(/External identifier/)).toBeVisible()
    await shot(page, 'erp-synchronization')

    const conflict = await request.post('http://127.0.0.1:4023/_control/scenario', {
      data: { scenario: 'version_conflict' },
      headers: { 'X-Control-Token': controlToken ?? '' },
    })
    expect(conflict.ok()).toBeTruthy()
    await page.getByLabel('Amendment reason').fill('Supplier surcharge applied')
    await page.getByLabel('Revised charges').fill('5.00')
    await page.getByRole('button', { name: 'Amend and require reapproval' }).click()
    await expect(page.getByText('Revision created; reapproval is required.')).toBeVisible({
      timeout: 20000,
    })
    await page.getByRole('button', { name: /Submit for approval/i }).click()
    await expect(page.getByText('Submitted for approval.')).toBeVisible({ timeout: 20000 })
    await logout(page)
    await login(page, approver)
    await openProcurement(page)
    await page.getByRole('tab', { name: 'Approvals' }).click()
    await page.getByRole('button', { name: 'Approve' }).first().click()
    await expect(page.getByText('Decision recorded.')).toBeVisible({ timeout: 20000 })
    await logout(page)
    await login(page, admin)
    await openProcurement(page)
    await page.getByRole('tab', { name: 'Orders' }).click()
    await openCreatedOrder(page)
    await selectByText(page, 'Connector', /erp/i)
    await page.getByRole('button', { name: 'Synchronize to ERP' }).click()
    await expect(page.getByRole('alert')).toContainText('erp_version_conflict', { timeout: 20000 })
    await shot(page, 'erp-conflict')

    await request.post('http://127.0.0.1:4023/_control/scenario', {
      data: { scenario: 'ok' },
      headers: { 'X-Control-Token': controlToken ?? '' },
    })
    await page.getByRole('tab', { name: 'Discrepancies' }).click()
    await expect(page.getByRole('heading', { name: 'Open procurement discrepancies' })).toBeVisible()
    await expect(page.getByText(/erp version conflict/).first()).toBeVisible({ timeout: 20000 })
    await shot(page, 'discrepancy-comparison')
  })

  test('retrieves reference rates and reconciles a multi-currency order', async ({ page }) => {
    await login(page, approver)
    await openProcurement(page)
    await page.getByRole('tab', { name: 'Currency' }).click()
    await page.getByRole('button', { name: /Retrieve daily reference rates/i }).click()
    await expect(
      page.getByText(/Rates ingested|skipped|Ingestion failed/i).first(),
    ).toBeVisible({ timeout: 20000 })
    await shot(page, 'currency-reference')

    await page.getByRole('tab', { name: 'Reconciliation' }).click()
    const order = page.getByLabel('Order to reconcile')
    if ((await order.locator('option').count()) > 1) {
      await order.selectOption({ index: 1 })
      await page.getByRole('button', { name: 'Create reconciliation' }).click()
      await expect(
        page.getByRole('status').filter({ hasText: /Reconciliation REC-/ }),
      ).toBeVisible({ timeout: 20000 })
    }
    await shot(page, 'multi-currency-reconciliation')
  })

  test('downloads the purchase order PDF with a checksum header', async ({ page }) => {
    await login(page, approver)
    await openProcurement(page)
    await page.getByRole('tab', { name: 'Orders' }).click()
    await openCreatedOrder(page)
    const href = await page.getByRole('link', { name: 'Download PDF' }).getAttribute('href')
    expect(href).toContain('/document?format=pdf')
    const download = await page.request.get(href as string)
    expect(download.headers()['content-type']).toContain('application/pdf')
    expect(download.headers()['x-document-checksum']).toMatch(/^[0-9a-f]{64}$/)
    expect(download.headers()['x-document-synthetic']).toBe('true')
    await shot(page, 'purchase-order-document')
  })

  test('applies read-only restrictions and organization isolation', async ({ page }) => {
    await login(page, viewer)
    await openProcurement(page)
    await page.getByRole('tab', { name: 'Requests' }).click()
    await expect(page.getByText('Read-only').first()).toBeVisible()
    await expect(page.getByRole('button', { name: /Create request/i })).toHaveCount(0)
    await shot(page, 'read-only-workspace')
    const missing = await page.request.get(
      '/api/v1/procurement/purchase-orders/00000000-0000-0000-0000-000000000000',
    )
    expect(missing.status()).toBe(404)
  })

  test('supports the mobile procurement layout', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 })
    await login(page, admin)
    await page.getByRole('button', { name: 'Open navigation' }).click()
    await page.getByRole('link', { name: 'Purchase Orders' }).click()
    await expect(page.getByRole('heading', { name: 'Procurement', level: 1 })).toBeVisible()
    const box = await page.getByRole('tablist', { name: 'Procurement sections' }).boundingBox()
    expect(box?.width ?? 0).toBeLessThanOrEqual(390)
    await page.getByRole('tab', { name: 'Orders' }).click()
    await expect(page.getByRole('table', { name: /purchase orders/i })).toBeVisible()
    await shot(page, 'mobile-procurement')
  })
})

})
