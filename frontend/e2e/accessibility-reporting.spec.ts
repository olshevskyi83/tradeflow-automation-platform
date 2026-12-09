import { test, expect } from '@playwright/test'
import AxeBuilder from '@axe-core/playwright'
import { writeFileSync } from "node:fs"
import { axePath } from './evidence'

const password = process.env.TRADEFLOW_E2E_PASSWORD

test('axe checks on the Phase 8 reporting workspace', async ({ page }) => {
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
  await expect(page.getByLabel('Management dashboard metrics')).toBeVisible({ timeout: 20000 })
  results.dashboard = summary((await new AxeBuilder({ page }).analyze()).violations)

  await page.getByRole('link', { name: 'Reports' }).click()
  await expect(page.getByRole('heading', { name: 'Analytics & reports' })).toBeVisible()
  await expect(page.getByLabel('Procurement metrics')).toBeVisible()
  results.analytics = summary((await new AxeBuilder({ page }).analyze()).violations)

  await page.getByRole('tab', { name: 'Shipments' }).click()
  await expect(page.getByLabel('Logistics metrics')).toBeVisible({ timeout: 20000 })
  results.shipments = summary((await new AxeBuilder({ page }).analyze()).violations)

  await page.getByRole('tab', { name: 'Reports' }).click()
  await expect(page.getByLabel('Generate report')).toBeVisible()
  results.reports = summary((await new AxeBuilder({ page }).analyze()).violations)

  const axeFile = axePath('phase-08/axe-reporting.json')

  writeFileSync(
    axeFile,
    `${JSON.stringify({ captured_at_utc: new Date().toISOString(), results }, null, 2)}\n`,
  )
  for (const violations of Object.values(results) as Array<Array<{ id: string }>>) {
    expect(violations.filter(item => item.id !== 'region')).toEqual([])
  }
})
