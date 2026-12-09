import { expect, test, type Page } from '@playwright/test'
import { screenshotPath } from './evidence'

const password = process.env.TRADEFLOW_E2E_PASSWORD
const admin = { email: 'phase3-admin@synthetic-1.invalid', password }
const viewer = { email: 'phase5-viewer@synthetic-1.invalid', password }
const otherOrgAdmin = { email: 'example0@synthetic-2.invalid', password }
const shot = (page: Page, name: string) =>
  page.screenshot({ path: screenshotPath('phase-08', name), fullPage: true })

async function login(page: Page, account: { email: string; password?: string }, org = 'SYNTHETIC-01') {
  if (!account.password) throw new Error('an E2E password is required')
  await page.goto('/login')
  await page.getByLabel('Organization ID *').fill(org)
  await page.getByLabel('Email address *').fill(account.email)
  await page.getByLabel('Password *').fill(account.password)
  await page.getByRole('button', { name: /Sign in/ }).click()
  await expect(page.getByRole('heading', { name: 'Dashboard' })).toBeVisible({ timeout: 20000 })
}

async function openAnalytics(page: Page) {
  const menu = page.getByRole('button', { name: 'Open navigation' })
  if (await menu.isVisible().catch(() => false)) {
    await menu.click()
  }
  const link = page.getByRole('link', { name: 'Reports' })
  await expect(link).toBeVisible({ timeout: 10000 })
  await link.click()
  await expect(page.getByRole('heading', { name: 'Analytics & reports' })).toBeVisible()
}

test.describe.serial('phase 8 reporting workflows', () => {
  test('shows authoritative dashboard metrics with comparison and drill-down', async ({ page }) => {
    await login(page, admin)
    const metrics = page.getByLabel('Management dashboard metrics')
    await expect(metrics).toBeVisible({ timeout: 20000 })
    await expect(page.getByRole('status').first()).toContainText('compared with')
    await expect(page.getByText('100+')).toHaveCount(0)
    await page.getByLabel('Reporting period preset').selectOption('last_7_days')
    await expect(page.getByRole('status').first()).toContainText('days')
    await page.getByLabel('Reporting period preset').selectOption('last_30_days')
    await page.getByRole('button', { name: /View records for Purchase orders/i }).click()
    const drill = page.getByLabel(/Drill-down for procurement.orders/)
    await expect(drill).toBeVisible({ timeout: 20000 })
    await expect(drill.getByRole('table', { name: 'Drill-down records' })).toBeVisible()
    await shot(page, 'dashboard-metrics-drilldown')
    await page.getByRole('button', { name: 'Close drill-down' }).click()
  })

  test('generates and downloads a report from the analytics workspace', async ({ page }) => {
    await login(page, admin)
    await openAnalytics(page)
    await page.getByRole('tab', { name: 'Shipments' }).click()
    await expect(page.getByLabel('Logistics metrics')).toBeVisible({ timeout: 20000 })
    await page.getByRole('tab', { name: 'Reports' }).click()
    await page.getByLabel('Report kind', { exact: true }).selectOption('dashboard_summary')
    await page.getByLabel('Export format').selectOption('csv')
    await page.getByRole('button', { name: /Generate/ }).click()
    const history = page.getByRole('table', { name: 'Report executions' })
    await expect(history).toBeVisible({ timeout: 20000 })
    await expect(history).toContainText('succeeded')
    await page.getByLabel('Saved report name').fill('Weekly reporting summary')
    await page.getByRole('button', { name: 'Save scheduled report' }).click()
    const saved = page.getByRole('table', { name: 'Saved report definitions' })
    await expect(saved).toContainText('Weekly reporting summary', { timeout: 20000 })
    const download = page.waitForEvent('download')
    await history.getByRole('link', { name: /Download .* report/ }).first().click()
    const file = await download
    expect(file.suggestedFilename()).toMatch(/dashboard_summary-.*\.csv/)
    await shot(page, 'analytics-report-export')
  })

  test('restricts read-only roles and isolates organizations', async ({ page }) => {
    await login(page, viewer)
    await expect(page.getByLabel('Management dashboard metrics')).toBeVisible({ timeout: 20000 })
    await openAnalytics(page)
    await page.getByRole('tab', { name: 'Reports' }).click()
    await expect(page.getByRole('table', { name: 'Report executions' })).toBeVisible({
      timeout: 20000,
    })
    await expect(page.getByRole('button', { name: /Generate/ })).toHaveCount(0)
    await expect(page.getByLabel('Saved report name')).toHaveCount(0)
    await shot(page, 'analytics-read-only')
    await page.getByRole('button', { name: 'Log out' }).click()
    await login(page, otherOrgAdmin, 'SYNTHETIC-02')
    await openAnalytics(page)
    await page.getByRole('tab', { name: 'Reports' }).click()
    await expect(page.getByLabel('Generate report')).toBeVisible({ timeout: 20000 })
    await expect(page.getByText('Weekly reporting summary')).toHaveCount(0)
    await page.getByRole('tab', { name: 'Procurement' }).click()
    await expect(page.getByLabel('Procurement metrics')).toBeVisible({ timeout: 20000 })
  })

  test('renders the analytics workspace on a mobile viewport', async ({ page }) => {
    await login(page, admin)
    await page.setViewportSize({ width: 390, height: 844 })
    await openAnalytics(page)
    await expect(page.getByLabel('Procurement metrics')).toBeVisible({ timeout: 20000 })
    await page.getByRole('tab', { name: 'Finance' }).click()
    await expect(page.getByLabel('Financial reconciliation metrics')).toBeVisible({ timeout: 20000 })
    await shot(page, 'analytics-mobile')
  })
})

