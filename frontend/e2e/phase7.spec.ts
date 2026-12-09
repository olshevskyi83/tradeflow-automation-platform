import { readFileSync } from 'node:fs'
import { expect, test, type Page } from '@playwright/test'
import { screenshotPath } from './evidence'

const password = process.env.TRADEFLOW_E2E_PASSWORD
const controlToken = process.env.TRADEFLOW_SIM_CONTROL_TOKEN
const state = JSON.parse(
  readFileSync(new URL('../../evidence/phase-07/e2e-state.json', import.meta.url), 'utf8'),
) as { order_number: string; document_filename: string }
const admin = { email: 'phase3-admin@synthetic-1.invalid', password }
const viewer = { email: 'phase5-viewer@synthetic-1.invalid', password }
const manager = { email: 'example2@synthetic-2.invalid', password }
const shot = (page: Page, name: string) =>
  page.screenshot({ path: screenshotPath('phase-07', name), fullPage: true })

async function login(
  page: Page,
  account: { email: string; password?: string },
  org = 'SYNTHETIC-01',
) {
  if (!account.password) throw new Error('an E2E password is required')
  await page.goto('/login')
  await page.getByLabel('Organization ID *').fill(org)
  await page.getByLabel('Email address *').fill(account.email)
  await page.getByLabel('Password *').fill(account.password)
  await page.getByRole('button', { name: /Sign in/ }).click()
  await expect(page.getByRole('heading', { name: 'Dashboard' })).toBeVisible({ timeout: 20000 })
}

async function openLogistics(page: Page) {
  const menu = page.getByRole('button', { name: 'Open navigation' })
  if (await menu.isVisible().catch(() => false)) {
    await menu.click()
  }
  const link = page.getByRole('link', { name: 'Shipments' })
  await expect(link).toBeVisible({ timeout: 10000 })
  await link.click()
  await expect(page.getByRole('heading', { name: 'Logistics & shipments' })).toBeVisible()
}

async function openShipment(page: Page) {
  await openLogistics(page)
  await page.getByLabel('Search shipments').fill(shipmentNumber)
  await page.getByRole('button', { name: `Review ${shipmentNumber}` }).click()
  await expect(page.getByLabel('Shipment summary')).toBeVisible({ timeout: 20000 })
}

let shipmentNumber = ''

test.describe.serial('phase 7 logistics workflows', () => {
  test('creates a partial shipment from a confirmed purchase order', async ({ page }) => {
    await login(page, admin)
    await openLogistics(page)
    await expect(page.getByLabel('Logistics metrics')).toBeVisible()
    await page.getByRole('button', { name: 'New shipment' }).click()
    const dialog = page.getByRole('dialog', { name: 'Create shipment' })
    await dialog.getByLabel('Transport mode').selectOption('ocean')
    await dialog.getByLabel('Search confirmed purchase orders').fill(state.order_number)
    await dialog.getByRole('button', { name: new RegExp(state.order_number) }).click()
    await dialog.getByLabel('Allocate quantity for E2E7-SKU').fill('2')
    await dialog.getByLabel('Carrier connection').selectOption({ label: 'Synthetic carrier' })
    await dialog.getByLabel('Origin location').fill('Shenzhen')
    await dialog.getByLabel('Destination location').fill('Singapore')
    await dialog.getByLabel('Container number').fill('CONT-E2E7-1')
    await dialog.getByLabel('Package count').fill('12')
    const past = new Date()
    past.setDate(past.getDate() - 9)
    await dialog.getByLabel('Planned arrival').fill(past.toISOString().slice(0, 10))
    await dialog.getByRole('button', { name: 'Create shipment' }).click()
    const heading = page.getByRole('heading', { level: 1 })
    await expect(heading).toContainText('SHP-', { timeout: 20000 })
    shipmentNumber = (await heading.innerText()).trim()
    await expect(page.getByLabel('Shipment summary')).toContainText('Draft')
    await expect(page.getByLabel('Cargo details')).toContainText('Synthetic shipped assembly')
    await shot(page, 'shipment-created-partial')
  })

  test('registers with the carrier and synchronizes delayed tracking', async ({ page, request }) => {
    test.skip(!controlToken, 'carrier simulator control token is required')
    const scenario = await request.post('http://127.0.0.1:4024/control/scenario', {
      headers: { 'X-Control-Token': controlToken ?? '' },
      data: { scenario: 'delayed' },
    })
    expect(scenario.ok()).toBeTruthy()
    await login(page, admin)
    await openShipment(page)
    await page.getByRole('button', { name: 'Register with carrier' }).click()
    await expect(page.getByRole('status').filter({ hasText: 'Action completed' })).toBeVisible({
      timeout: 20000,
    })
    await expect(page.getByLabel('Shipment summary')).toContainText('Synthetic carrier')
    await page.getByRole('button', { name: 'Synchronize tracking' }).click()
    await expect(page.getByRole('status').filter({ hasText: 'Action completed' })).toBeVisible({
      timeout: 20000,
    })
    await page.getByRole('tab', { name: /Tracking \(/ }).click()
    const tracking = page.getByRole('table').first()
    await expect(tracking).toContainText('PICKED_UP')
    await expect(tracking).toContainText('DELAYED')
    await page.getByRole('tab', { name: /Cargo & milestones/ }).click()
    await expect(page.getByLabel('Shipment milestones')).toContainText('In transit')
    await shot(page, 'shipment-tracking-delay')
    await request.post('http://127.0.0.1:4024/control/scenario', {
      headers: { 'X-Control-Token': controlToken ?? '' },
      data: { scenario: 'normal' },
    })
  })


  test('records transport costs with currency provenance', async ({ page }) => {
    await login(page, admin)
    await openShipment(page)
    await page.getByRole('tab', { name: 'Transport costs' }).click()
    await page.getByLabel('Cost type').selectOption('freight')
    await page.getByLabel('Cost amount').fill('700')
    await page.getByLabel('Cost currency').selectOption('CNY')
    await page.getByLabel('Cost description').fill('Ocean freight, synthetic carrier')
    await page.getByRole('button', { name: 'Add cost line' }).click()
    const costs = page.getByLabel('Transport costs')
    await expect(costs).toContainText('Balanced', { timeout: 20000 })
    await expect(costs).toContainText('CNY')
    await expect(costs).toContainText('reference')
    await shot(page, 'shipment-costs-provenance')
  })

  test('links a packing list and reviews document findings', async ({ page }) => {
    await login(page, admin)
    await openShipment(page)
    await page.getByRole('tab', { name: /Documents \(/ }).click()
    await page.getByLabel('Search documents').fill(state.document_filename)
    await page.getByLabel('Document to link').selectOption({ label: state.document_filename })
    await page.getByLabel('Document link type').selectOption('packing_list')
    await page.getByRole('button', { name: 'Link document' }).click()
    const documents = page.getByLabel('Shipment documents')
    await expect(documents).toContainText(state.document_filename, { timeout: 20000 })
    await expect(documents).toContainText('package count mismatch')
    await expect(documents).toContainText('container mismatch')
    await shot(page, 'shipment-document-comparison')
  })

  test('reviews and resolves logistics discrepancies', async ({ page }) => {
    await login(page, admin)
    await openShipment(page)
    await page.getByRole('tab', { name: /Discrepancies \(/ }).click()
    const panel = page.getByLabel('Logistics discrepancies')
    await expect(panel).toContainText('transit delay', { timeout: 20000 })
    await expect(panel).toContainText('eta change')
    await panel.getByLabel('Review comment').first().fill('Carrier confirmed the delay by email')
    await panel.getByRole('button', { name: 'accept' }).first().click()
    await expect(panel).toContainText('Carrier confirmed the delay by email', { timeout: 20000 })
    await shot(page, 'shipment-discrepancy-resolution')
  })

  test('exports the shipment summary as PDF and CSV', async ({ page }) => {
    await login(page, admin)
    await openShipment(page)
    const listing = await page.request.get(
      `/api/v1/logistics/shipments?search=${encodeURIComponent(shipmentNumber)}`,
    )
    expect(listing.ok()).toBeTruthy()
    const shipmentId = (await listing.json()).items[0].id as string
    const pdf = await page.request.get(`/api/v1/logistics/shipments/${shipmentId}/pdf`)
    expect(pdf.status()).toBe(200)
    expect(pdf.headers()['content-type']).toContain('application/pdf')
    expect(pdf.headers()['x-document-class']).toBe('internal-reference-summary')
    const csv = await page.request.get(
      `/api/v1/logistics/shipments/${shipmentId}/export?format=csv`,
    )
    expect(csv.status()).toBe(200)
    expect(await csv.text()).toContain(shipmentNumber)
    const download = page.waitForEvent('download')
    await page.getByRole('link', { name: 'Summary PDF' }).click()
    expect((await download).suggestedFilename()).toContain('summary.pdf')
  })


  test('restricts read-only roles and isolates organizations', async ({ page }) => {
    await login(page, viewer)
    await openShipment(page)
    await expect(page.getByRole('button', { name: 'New shipment' })).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Apply transition' })).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Synchronize tracking' })).toHaveCount(0)
    await shot(page, 'shipment-read-only')
    await page.getByRole('button', { name: 'Log out' }).click()
    await login(page, manager, 'SYNTHETIC-02')
    await openLogistics(page)
    await page.getByLabel('Search shipments').fill(shipmentNumber)
    await expect(page.getByText('No shipments match these filters.')).toBeVisible({
      timeout: 20000,
    })
  })

  test('renders the shipment workspace responsively on mobile', async ({ page }) => {
    await login(page, admin)
    await page.setViewportSize({ width: 390, height: 844 })
    await openShipment(page)
    await expect(page.getByLabel('Shipment summary')).toBeVisible()
    await shot(page, 'shipment-mobile-layout')
  })
})

