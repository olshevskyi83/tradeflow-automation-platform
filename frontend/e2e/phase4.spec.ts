import { test, expect, type Page } from '@playwright/test'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { screenshotPath } from './evidence'

const password = process.env.TRADEFLOW_E2E_PASSWORD
const dataset = join(process.cwd(), '..', 'datasets', 'synthetic', 'phase-04', 'files')

async function login(
  page: Page,
  organization = 'SYNTHETIC-01',
  email = 'phase3-admin@synthetic-1.invalid',
) {
  if (!password) throw new Error('TRADEFLOW_E2E_PASSWORD is required')
  await page.goto('/login')
  await page.getByLabel('Organization ID *').fill(organization)
  await page.getByLabel('Email address *').fill(email)
  await page.getByLabel('Password *').fill(password)
  await page.getByRole('button', { name: /Sign in/ }).click()
  await expect(page.getByRole('heading', { name: 'Dashboard' })).toBeVisible({ timeout: 20000 })
}

async function openDocuments(page: Page) {
  await page.getByRole('link', { name: 'Documents' }).click()
  await expect(page.getByRole('heading', { name: 'Documents', level: 1 })).toBeVisible()
}

async function upload(page: Page, filename: string) {
  const suffix = Date.now().toString(36)
  const base = readFileSync(join(dataset, filename))
  const stamp = Buffer.from(`\n% tradeflow-e2e-${suffix}-${Math.random().toString(36).slice(2)}\n`)
  const buffer = Buffer.concat([base, stamp])
  const name = `${suffix}-${filename}`
  const mime = filename.endsWith('.pdf')
    ? 'application/pdf'
    : filename.endsWith('.xlsx')
      ? 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
      : 'text/csv'
  await page
    .getByTestId('document-dropzone')
    .locator('input[type="file"]')
    .setInputFiles({ name, mimeType: mime, buffer })
  await expect(page.getByRole('status').filter({ hasText: 'queued for processing' })).toBeVisible({
    timeout: 20000,
  })
  return name
}

async function waitForProcessing(page: Page, filename: string) {
  const row = page.getByRole('row').filter({ hasText: filename })
  await expect(row).toBeVisible({ timeout: 20000 })
  await expect(row.getByText(/Ready for review|Blocking issues|Approved|Failed/)).toBeVisible({
    timeout: 90000,
  })
  return row
}

test('document ingestion, extraction, review and generation against local API', async ({
  page,
}) => {
  const consoleErrors: string[] = []
  const failedRequests: string[] = []
  page.on('console', message => {
    if (message.type() === 'error') consoleErrors.push(message.text())
  })
  page.on('requestfailed', request => failedRequests.push(`${request.method()} ${request.url()}`))
  await login(page)
  await openDocuments(page)
  await expect(page.getByTestId('document-dropzone')).toBeVisible()
  await page.screenshot({
    path: screenshotPath('phase-04', 'documents-registry'),
    fullPage: true,
  })

  const nativeName = await upload(page, 'shenzhen-electronics-invoice-01.pdf')
  await waitForProcessing(page, nativeName)
  await page.screenshot({
    path: screenshotPath('phase-04', 'documents-uploaded'),
    fullPage: true,
  })

  const scannedName = await upload(page, 'shenzhen-electronics-scanned-01.pdf')
  await waitForProcessing(page, scannedName)
  const sheetName = await upload(page, 'shenzhen-electronics-price-list.xlsx')
  await waitForProcessing(page, sheetName)

  await page
    .getByRole('row')
    .filter({ hasText: nativeName })
    .getByRole('button', { name: 'Review' })
    .click()
  await expect(page.getByRole('heading', { name: nativeName })).toBeVisible()
  const workspace = page.getByRole('region', { name: /Document workspace for/ })
  await expect(workspace).toContainText('pdf-native')
  await page.screenshot({
    path: screenshotPath('phase-04', 'document-overview'),
    fullPage: true,
  })
  await page.getByRole('tab', { name: /Extracted data/ }).click()
  await expect(page.getByLabel('Normalized value for document_number')).toHaveValue(/SZ-INV/)
  await expect(page.getByLabel('Quantity for line 1')).not.toHaveValue('')
  await page.screenshot({
    path: screenshotPath('phase-04', 'document-extracted-data'),
    fullPage: true,
  })
  await page.getByRole('tab', { name: /Validation/ }).click()
  await page.screenshot({
    path: screenshotPath('phase-04', 'document-validation'),
    fullPage: true,
  })

  await page.getByRole('tab', { name: /Extracted data/ }).click()
  const currencyField = page.getByLabel('Normalized value for currency')
  if ((await currencyField.count()) > 0) {
    await currencyField.fill('USD')
    await page
      .getByRole('row')
      .filter({ has: currencyField })
      .getByRole('button', { name: 'Save' })
      .click()
    await expect(page.getByRole('status').filter({ hasText: 'Field corrected' })).toBeVisible()
  }
  await page.getByRole('button', { name: 'Revalidate document' }).click()
  await expect(page.getByRole('status').filter({ hasText: 'Validation re-run' })).toBeVisible()

  await page.getByRole('tab', { name: /Review/ }).click()
  await page.getByLabel(/Review comments/).fill('Verified against the supplier document.')
  await page
    .getByLabel(/Override justification/)
    .fill('Supplier confirmed values by phone on 2026-03-02.')
  await page.getByRole('button', { name: 'Approve document' }).click()
  await expect(page.getByRole('status').filter({ hasText: 'Document approved.' })).toBeVisible()
  await page.screenshot({
    path: screenshotPath('phase-04', 'document-approved'),
    fullPage: true,
  })

  await page.getByRole('tab', { name: /Generated documents/ }).click()
  await page.getByRole('button', { name: 'Generate commercial invoice' }).click()
  await expect(
    page.getByRole('status').filter({ hasText: 'Commercial invoice generated.' }),
  ).toBeVisible()
  // A commercial invoice carries no carton or weight data, so packing list generation must
  // fail explicitly rather than invent shipping measurements.
  await page.getByRole('button', { name: 'Generate packing list' }).click()
  await expect(page.getByRole('alert')).toContainText(/package/i)
  await page.screenshot({
    path: screenshotPath('phase-04', 'document-generated'),
    fullPage: true,
  })

  const invoiceRow = page.getByRole('row').filter({ hasText: 'Invoice TFCI' })
  const invoiceHref = await invoiceRow.getByRole('link', { name: 'PDF' }).getAttribute('href')
  const invoiceResponse = await page.request.get(invoiceHref as string)
  expect(invoiceResponse.status()).toBe(200)
  expect((await invoiceResponse.body()).subarray(0, 5).toString()).toBe('%PDF-')
  const packingRow = page.getByRole('row').filter({ hasText: 'Packing list TFPL' })
  await expect(packingRow).toHaveCount(0)
  const jsonHref = await invoiceRow.getByRole('link', { name: 'JSON' }).getAttribute('href')
  const jsonExport = await page.request.get(jsonHref as string)
  expect(jsonExport.status()).toBe(200)
  expect((await jsonExport.json()).invoice_number).toContain('TFCI')

  await page.setViewportSize({ width: 390, height: 844 })
  await expect(page.getByRole('heading', { name: nativeName })).toBeVisible()
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)
  expect(overflow).toBe(false)
  await page.screenshot({
    path: screenshotPath('phase-04', 'document-mobile'),
    fullPage: true,
  })
  await page.setViewportSize({ width: 1280, height: 720 })

  // The deliberate packing-list rejection returns HTTP 422, which Chromium logs as a failed
  // resource load; every other console error and failed request must be absent.
  expect(
    consoleErrors.filter(
      message => !message.includes('401 (Unauthorized)') && !message.includes('422 (Unprocessable'),
    ),
  ).toEqual([])
  expect(failedRequests).toEqual([])
})


test('restricted role and organization isolation for document operations', async ({ page }) => {
  await login(page)
  const suffix = Date.now().toString(36)
  const viewerEmail = `phase4-viewer-${suffix}@synthetic-1.invalid`
  const viewerPassword = `${password}Z9!`
  const csrf = (await page.context().cookies()).find(cookie => cookie.name === 'tradeflow_csrf')
    ?.value
  const headers = { 'X-CSRF-Token': csrf ?? '' }
  const created = await page.request.post('/api/v1/users', {
    headers,
    data: {
      email: viewerEmail,
      display_name: 'Phase 4 Viewer',
      password: viewerPassword,
    },
  })
  expect(created.status()).toBe(201)
  const userId = (await created.json()).id as string
  const roles = await page.request.get('/api/v1/roles')
  const viewerRole = (await roles.json()).find(
    (role: { name: string }) => role.name === 'Management Viewer',
  )
  const assigned = await page.request.put(`/api/v1/users/${userId}/roles`, {
    headers,
    data: { role_ids: [viewerRole.id] },
  })
  expect(assigned.ok()).toBeTruthy()

  await openDocuments(page)
  const nativeName = await upload(page, 'shenzhen-electronics-invoice-02.pdf')
  await waitForProcessing(page, nativeName)
  await page.getByRole('button', { name: 'Log out' }).click()
  const viewerLogin = await page.request.post('/api/v1/auth/login', {
    data: { organization: 'SYNTHETIC-01', email: viewerEmail, password: viewerPassword },
  })
  expect(viewerLogin.status()).toBe(200)
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Dashboard' })).toBeVisible({ timeout: 20000 })
  await openDocuments(page)
  await expect(page.getByTestId('document-dropzone')).toHaveCount(0)
  await expect(page.getByRole('button', { name: /Upload document/ })).toHaveCount(0)
  await page.getByLabel('Search documents').fill(nativeName)
  const row = page.getByRole('row').filter({ hasText: nativeName })
  await expect(row).toBeVisible({ timeout: 20000 })
  await row.getByRole('button', { name: 'Review' }).click()
  await page.getByRole('tab', { name: /Review/ }).click()
  await expect(page.getByText(/not review it/)).toBeVisible()
  const approve = page.getByRole('button', { name: 'Approve document' })
  await expect(approve).toBeDisabled()
  await page.screenshot({
    path: screenshotPath('phase-04', 'documents-restricted-role'),
    fullPage: true,
  })
  await page.getByRole('button', { name: 'Log out' }).click()

  const secondOrg = await page.request.post('/api/v1/auth/login', {
    data: {
      organization: 'SYNTHETIC-02',
      email: 'phase3-admin@synthetic-2.invalid',
      password,
    },
  })
  expect(secondOrg.status()).toBe(200)
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Dashboard' })).toBeVisible({ timeout: 20000 })
  await openDocuments(page)
  await page.getByLabel('Search documents').fill(nativeName)
  await expect(page.getByText('No documents match the current filters.')).toBeVisible({
    timeout: 20000,
  })
  const foreign = await page.request.get(`/api/v1/documents?search=${encodeURIComponent(nativeName)}`)
  expect((await foreign.json()).total).toBe(0)
  await page.screenshot({
    path: screenshotPath('phase-04', 'documents-tenant-isolation'),
    fullPage: true,
  })
})

test('malformed upload is rejected with a clear error and the workspace recovers', async ({
  page,
}) => {
  await login(page)
  await openDocuments(page)
  const buffer = readFileSync(join(dataset, 'malformed-truncated.pdf'))
  await page
    .getByTestId('document-dropzone')
    .locator('input[type="file"]')
    .setInputFiles({ name: 'broken-upload.pdf', mimeType: 'application/pdf', buffer })
  const error = page.getByRole('alert')
  await expect(error).toBeVisible({ timeout: 20000 })
  await expect(error).toContainText(/malformed_document|unreadable/i)
  await page.screenshot({
    path: screenshotPath('phase-04', 'documents-upload-failure'),
    fullPage: true,
  })
  const valid = await upload(page, 'hongkong-trading-invoice-01.pdf')
  await waitForProcessing(page, valid)
  await page.screenshot({
    path: screenshotPath('phase-04', 'documents-recovered'),
    fullPage: true,
  })
})


test('packing list document generates a downloadable packing list PDF', async ({ page }) => {
  await login(page)
  await openDocuments(page)
  const name = await upload(page, 'shenzhen-electronics-packing-01.pdf')
  await waitForProcessing(page, name)
  await page.getByRole('row').filter({ hasText: name }).getByRole('button', { name: 'Review' }).click()
  await expect(page.getByRole('heading', { name })).toBeVisible()
  await page.getByRole('tab', { name: /Review/ }).click()
  await page.getByLabel(/Review comments/).fill('Packing list checked for carton counts.')
  await page
    .getByLabel(/Override justification/)
    .fill('Carton and weight values verified against the supplier packing list.')
  await page.getByRole('button', { name: 'Approve document' }).click()
  await expect(page.getByRole('status').filter({ hasText: 'Document approved.' })).toBeVisible()
  await page.getByRole('tab', { name: /Generated documents/ }).click()
  await page.getByRole('button', { name: 'Generate packing list' }).click()
  await expect(
    page.getByRole('status').filter({ hasText: 'Packing list generated.' }),
  ).toBeVisible()
  const row = page.getByRole('row').filter({ hasText: 'Packing list TFPL' })
  const href = await row.getByRole('link', { name: 'PDF' }).getAttribute('href')
  const response = await page.request.get(href as string)
  expect(response.status()).toBe(200)
  expect(response.headers()['content-type']).toContain('application/pdf')
  expect((await response.body()).subarray(0, 5).toString()).toBe('%PDF-')
  await page.screenshot({
    path: screenshotPath('phase-04', 'packing-list-generated'),
    fullPage: true,
  })
})

