import { test, expect } from '@playwright/test'
import AxeBuilder from '@axe-core/playwright'
import { writeFileSync } from 'node:fs'
import { axePath } from './evidence'

const password = process.env.TRADEFLOW_E2E_PASSWORD

test('axe checks on the Phase 9 operations workspace', async ({ page }) => {
  if (!password) throw new Error('TRADEFLOW_E2E_PASSWORD is required')
  const results: Record<string, unknown> = {}
  const summary = (violations: Awaited<ReturnType<AxeBuilder['analyze']>>['violations']) =>
    violations.map(violation => ({
      id: violation.id,
      impact: violation.impact,
      nodes: violation.nodes.map(node => ({ target: node.target })),
    }))

  await page.goto('/login')
  await page.getByLabel('Organization ID *').fill('SYNTHETIC-01')
  await page.getByLabel('Email address *').fill('phase3-admin@synthetic-1.invalid')
  await page.getByLabel('Password *').fill(password)
  await page.getByRole('button', { name: /Sign in/ }).click()
  await expect(page.getByRole('heading', { name: 'Dashboard' })).toBeVisible({ timeout: 20000 })

  await page.goto('/operations')
  await expect(page.getByRole('heading', { name: 'Operational readiness' })).toBeVisible({
    timeout: 20000,
  })
  results.health = summary((await new AxeBuilder({ page }).analyze()).violations)

  await page.goto('/notifications')
  await expect(page.getByRole('heading', { name: 'Notification inbox' })).toBeVisible({
    timeout: 20000,
  })
  results.notifications = summary((await new AxeBuilder({ page }).analyze()).violations)

  await page.goto('/operations')
  await expect(page.getByRole('heading', { name: 'Operational readiness' })).toBeVisible({
    timeout: 20000,
  })
  await page.getByRole('tab', { name: /Schedules & jobs/i }).click()
  await expect(page.getByRole('table', { name: /Scheduled background tasks/i })).toBeVisible()
  results.schedules = summary((await new AxeBuilder({ page }).analyze()).violations)

  await page.getByRole('tab', { name: /Document retention/i }).click()
  await expect(page.getByRole('heading', { name: 'Document retention' })).toBeVisible()
  results.retention = summary((await new AxeBuilder({ page }).analyze()).violations)

  const violations = Object.values(results).flat() as unknown[]
  writeFileSync(
    axePath('phase9-operations-axe.json'),
    JSON.stringify({ captured_at: new Date().toISOString(), violations, results }, null, 2),
  )
  expect(violations).toEqual([])
})
