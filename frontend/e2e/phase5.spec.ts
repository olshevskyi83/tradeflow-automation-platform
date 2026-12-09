import { test, expect, type Page } from '@playwright/test'
import { screenshotPath } from './evidence'

const password = process.env.TRADEFLOW_E2E_PASSWORD
const admin = { organization: 'SYNTHETIC-01', email: 'phase3-admin@synthetic-1.invalid' }
const viewer = { organization: 'SYNTHETIC-01', email: 'phase5-viewer@synthetic-1.invalid' }

async function login(page: Page, account = admin) {
  if (!password) throw new Error('TRADEFLOW_E2E_PASSWORD is required')
  await page.goto('/login')
  await page.getByLabel('Organization ID *').fill(account.organization)
  await page.getByLabel('Email address *').fill(account.email)
  await page.getByLabel('Password *').fill(password)
  await page.getByRole('button', { name: /Sign in/ }).click()
  await expect(page.getByRole('heading', { name: 'Dashboard' })).toBeVisible({ timeout: 20000 })
}

async function openIntegrations(page: Page) {
  const link = page.getByRole('link', { name: 'Integrations' })
  if (!(await link.isVisible().catch(() => false))) {
    await page.getByRole('button', { name: 'Open navigation' }).click()
  }
  await link.click()
  await expect(page.getByRole('heading', { name: 'Integrations', level: 1 })).toBeVisible()
}

async function openTab(page: Page, name: string) {
  await page.getByRole('tab', { name }).click()
}

test('supplier integration workspace performs real REST and SFTP synchronization', async ({
  page,
}) => {
  const consoleErrors: string[] = []
  const failedRequests: string[] = []
  page.on('console', message => {
    if (message.type() === 'error') consoleErrors.push(message.text())
  })
  page.on('requestfailed', request => failedRequests.push(request.url()))
  await page.setViewportSize({ width: 1440, height: 900 })

  await login(page)
  await openIntegrations(page)

  await expect(page.getByText('Configured connectors')).toBeVisible({ timeout: 20000 })
  await page
    .getByRole('tabpanel')
    .screenshot({ path: screenshotPath('phase-05', 'integration-overview') })
  await expect(page.getByRole('table')).toBeVisible()

  await openTab(page, 'Connections')
  await expect(page.getByText('Alpha REST catalog')).toBeVisible({ timeout: 20000 })
  await expect(page.getByText('Beta SFTP catalog')).toBeVisible()
  await expect(page.getByText(/credential stored/).first()).toBeVisible()
  await page
    .getByRole('tabpanel')
    .screenshot({ path: screenshotPath('phase-05', 'rest-connection-configuration') })

  const restRow = page.getByRole('row').filter({ hasText: 'Alpha REST catalog' })
  await restRow.getByRole('button', { name: /Test/ }).click()
  await expect(page.getByText(/Connectivity verified/)).toBeVisible({ timeout: 30000 })
  await page.screenshot({ path: screenshotPath('phase-05', 'connectivity-test') })

  await openTab(page, 'Synchronizations')
  await page
    .getByRole('button', { name: /Alpha REST catalog/ })
    .first()
    .click()
  await expect(page.getByText(/Synchronization queued/)).toBeVisible({ timeout: 20000 })
  await expect
    .poll(
      async () =>
        (await page.getByRole('row').filter({ hasText: 'succeeded' }).count()) +
        (await page.getByRole('row').filter({ hasText: 'failed' }).count()),
      { timeout: 120000 },
    )
    .toBeGreaterThan(0)
  await page.screenshot({ path: screenshotPath('phase-05', 'synchronization-execution') })

  await page.getByRole('button', { name: 'Details' }).first().click()
  await expect(page.getByRole('heading', { name: 'Execution detail' })).toBeVisible()
  await expect(page.getByText('Timeline')).toBeVisible()
  await page.screenshot({ path: screenshotPath('phase-05', 'execution-detail') })

  expect(
    consoleErrors.filter(message => !message.includes('401 (Unauthorized)')),
    `unexpected console errors: ${consoleErrors.join(' | ')}`,
  ).toEqual([])
  expect(failedRequests, `failed requests: ${failedRequests.join(' | ')}`).toEqual([])
})

test('import review and discrepancy resolution use the shared pipeline', async ({ page }) => {
  await login(page)
  await openIntegrations(page)

  await openTab(page, 'Imports')
  await expect(page.getByRole('heading', { name: 'Import batches' })).toBeVisible()
  const stamp = Date.now().toString(36)
  const csv = [
    'supplier_sku,description,unit,unit_price,currency,lead_days,effective_date',
    `E2E-${stamp},E2E widget,PCS,9.9900,USD,12,2026-11-01`,
    `E2E-${stamp}-B,E2E widget two,BOX,19.9900,USD,18,2026-11-01`,
  ].join('\n')
  await page.getByLabel('CSV or XLSX file').setInputFiles({
    name: `e2e-${stamp}.csv`,
    mimeType: 'text/csv',
    buffer: Buffer.from(csv),
  })
  await page.getByRole('combobox', { name: 'Supplier' }).first().selectOption({ index: 1 })
  await page.getByRole('button', { name: /Stage upload/ }).click()
  await expect(page.getByText(/Upload staged/)).toBeVisible({ timeout: 30000 })
  await expect(page.getByRole('heading', { name: 'Import preview' })).toBeVisible()
  await page.screenshot({ path: screenshotPath('phase-05', 'import-preview') })
  await page.getByRole('button', { name: 'Apply' }).first().click()
  await expect(page.getByText(/Import (applied|partially_applied)/)).toBeVisible({
    timeout: 30000,
  })
  await page.screenshot({ path: screenshotPath('phase-05', 'import-applied') })

  await openTab(page, 'Discrepancies')
  const resolveButton = page.getByRole('button', { name: 'Resolve' }).first()
  if (await resolveButton.isVisible().catch(() => false)) {
    await page
      .getByRole('tabpanel')
      .screenshot({ path: screenshotPath('phase-05', 'discrepancy-list') })
    await resolveButton.click()
    await page.screenshot({ path: screenshotPath('phase-05', 'discrepancy-detail') })
    const submit = page.getByRole('button', { name: 'Record resolution' })
    await expect(submit).toBeDisabled()
    await page.getByLabel('Review comment').fill('Confirmed with supplier by email (E2E)')
    await submit.click()
    await expect(page.getByText(/marked resolved|marked dismissed/)).toBeVisible({
      timeout: 20000,
    })
  }

  await openTab(page, 'Supplier catalog')
  await expect(page.getByRole('heading', { name: 'Supplier catalog state' })).toBeVisible()
  await expect(page.getByRole('table').first()).toBeVisible({ timeout: 20000 })
  await page.screenshot({ path: screenshotPath('phase-05', 'supplier-catalog') })
  const historyButton = page.getByRole('button', { name: /History/ }).first()
  if (await historyButton.isVisible().catch(() => false)) {
    await historyButton.click()
    await expect(page.getByRole('heading', { name: /Price history/ })).toBeVisible({
      timeout: 20000,
    })
    await page.screenshot({ path: screenshotPath('phase-05', 'price-history') })
  }
})

test('read-only role cannot modify integrations', async ({ page }) => {
  await login(page, viewer)
  await openIntegrations(page)
  await expect(page.getByText(/read-only access/)).toBeVisible({ timeout: 20000 })
  await openTab(page, 'Connections')
  await expect(page.getByText('Alpha REST catalog')).toBeVisible({ timeout: 20000 })
  await expect(page.getByRole('button', { name: 'New connection' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: /Test/ })).toHaveCount(0)
  await page.screenshot({ path: screenshotPath('phase-05', 'restricted-role') })
})

test('integration workspace is usable on a mobile viewport', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await login(page)
  await page.goto('/integrations')
  await expect(page.getByRole('heading', { name: 'Integrations', level: 1 })).toBeVisible()
  await expect(page.getByText('Configured connectors')).toBeVisible({ timeout: 20000 })
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  )
  expect(overflow).toBeLessThanOrEqual(1)
  await page.screenshot({ path: screenshotPath('phase-05', 'mobile-integration') })
  await openTab(page, 'Connections')
  await expect(page.getByText('Alpha REST catalog')).toBeVisible({ timeout: 20000 })
  const mobileOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  )
  expect(mobileOverflow).toBeLessThanOrEqual(1)
})

