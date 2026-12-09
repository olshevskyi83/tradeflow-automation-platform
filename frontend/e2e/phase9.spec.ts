import { expect, test, type Page } from '@playwright/test'
import { screenshotPath, jsonPath } from './evidence'
import { writeFileSync } from 'node:fs'

const password = process.env.TRADEFLOW_E2E_PASSWORD
const admin = { email: 'phase3-admin@synthetic-1.invalid', password }
const observer = { email: 'phase5-viewer@synthetic-1.invalid', password }
const shot = (page: Page, name: string) =>
  page.screenshot({ path: screenshotPath('phase-09', name), fullPage: true })

async function login(page: Page, account: { email: string; password?: string }) {
  if (!account.password) throw new Error('an E2E password is required')
  await page.goto('/login')
  await page.getByLabel('Organization ID *').fill('SYNTHETIC-01')
  await page.getByLabel('Email address *').fill(account.email)
  await page.getByLabel('Password *').fill(account.password)
  await page.getByRole('button', { name: /Sign in/ }).click()
  await expect(page.getByRole('heading', { name: 'Dashboard' })).toBeVisible({ timeout: 20000 })
}

async function openOperations(page: Page, link: 'Operations' | 'Notifications') {
  const menu = page.getByRole('button', { name: 'Open navigation' })
  if (await menu.isVisible().catch(() => false)) await menu.click()
  const target = page.getByRole('navigation', { name: 'Main navigation' }).getByRole('link', { name: link, exact: true })
  await expect(target).toBeVisible({ timeout: 10000 })
  await target.click()
  await expect(
    page.getByRole('heading', { level: 1, name: link === 'Operations' ? 'Operations' : 'Notifications' }),
  ).toBeVisible()
}

test.describe.serial('phase 9 operations and notifications', () => {
  test('shows operational readiness from real scheduler state', async ({ page }) => {
    await login(page, admin)
    await openOperations(page, 'Operations')
    await expect(page.getByRole('table', { name: /Operational readiness checks/i })).toBeVisible()
    const rows = page.getByRole('table', { name: /Operational readiness checks/i }).locator('tbody tr')
    await expect(rows.first()).toBeVisible()
    const names = (await rows.locator('th').allInnerTexts()).map(name => name.toLowerCase())
    expect(names).toEqual(
      expect.arrayContaining(['scheduler', 'worker', 'jobs', 'notifications', 'storage', 'backup']),
    )
    await expect(page.getByRole('heading', { name: 'Scheduler' })).toBeVisible()
    await shot(page, 'operations-health.png')
    writeFileSync(
      jsonPath('phase9-health-checks.json'),
      JSON.stringify({ captured_at: new Date().toISOString(), checks: names }, null, 2),
    )
  })

  test('delivers an inbox with read, acknowledge and escalation state', async ({ page }) => {
    await login(page, admin)
    await openOperations(page, 'Notifications')
    const inbox = page.getByRole('heading', { name: 'Notification inbox' })
    await expect(inbox).toBeVisible()
    const items = page.locator('.inbox-item')
    await expect(items.first()).toBeVisible({ timeout: 15000 })
    const escalation = page
      .locator('.inbox-item', { hasText: 'Background job requires escalation' })
      .first()
    await expect(escalation).toBeVisible({ timeout: 15000 })
    const markRead = escalation.getByRole('button', { name: 'Mark read' })
    if (await markRead.isVisible().catch(() => false)) {
      await markRead.click()
      await expect(page.getByRole('status')).toContainText('marked as read')
    }
    await escalation.getByRole('button', { name: /Acknowledge/ }).click()
    await expect(page.getByRole('status')).toContainText('acknowledged')
    await expect(
      page
        .locator('.inbox-item', { hasText: 'Background job requires escalation' })
        .first()
        .getByRole('button', { name: /Acknowledge/ }),
    ).toHaveCount(0)
    await shot(page, 'notification-inbox.png')
  })

  test('runs a schedule manually and shows automatic execution history', async ({ page }) => {
    await login(page, admin)
    await openOperations(page, 'Operations')
    await page.getByRole('tab', { name: /Schedules & jobs/i }).click()
    const table = page.getByRole('table', { name: /Scheduled background tasks/i })
    await expect(table).toBeVisible()
    const deliveryRow = table.locator('tr', { hasText: 'Notification delivery' })
    await expect(deliveryRow).toBeVisible()
    await deliveryRow.getByRole('button', { name: /Run now/ }).click()
    await expect(page.getByRole('status')).toContainText(/status/i)
    const fxRow = table.locator('tr', { hasText: 'Daily exchange-rate ingestion' })
    await expect(fxRow).toBeVisible()
    await expect(fxRow).toContainText(/\d{1,2}\/\d{1,2}\/\d{4}|\d{4}/)
    await shot(page, 'schedule-execution.png')
    const outcomes = await table.locator('tbody tr td').allInnerTexts()
    writeFileSync(
      jsonPath('phase9-schedule-state.json'),
      JSON.stringify({ captured_at: new Date().toISOString(), cells: outcomes.slice(0, 12) }, null, 2),
    )
  })

  test('evaluates document retention as a dry run with deletion disabled', async ({ page }) => {
    await login(page, admin)
    await openOperations(page, 'Operations')
    await page.getByRole('tab', { name: /Document retention/i }).click()
    const table = page.getByRole('table', { name: /Document retention policies/i })
    await expect(table).toBeVisible()
    const policyRow = table.locator('tr', { hasText: 'Phase 9 synthetic retention' })
    await expect(policyRow).toBeVisible()
    await expect(policyRow).toContainText('30 days')
    await policyRow.getByRole('button', { name: 'Dry run' }).click()
    await expect(page.getByRole('status')).toContainText(/0 deleted/)
    await expect(page.getByRole('heading', { name: 'Evaluation result' })).toBeVisible()
    await shot(page, 'retention-dry-run.png')
  })

  test('keeps destructive operations hidden from a read-only viewer', async ({ page }) => {
    await login(page, observer)
    await openOperations(page, 'Operations')
    await page.getByRole('tab', { name: /Schedules & jobs/i }).click()
    await expect(page.getByRole('table', { name: /Scheduled background tasks/i })).toBeVisible()
    await expect(page.getByRole('button', { name: /Run now/ })).toHaveCount(0)
    await page.getByRole('tab', { name: /Document retention/i }).click()
    await expect(page.getByRole('table', { name: /Document retention policies/i })).toBeVisible()
    await expect(page.getByRole('button', { name: 'Dry run' })).toHaveCount(0)
    await expect(page.getByRole('button', { name: /Create policy/ })).toHaveCount(0)
  })
})
