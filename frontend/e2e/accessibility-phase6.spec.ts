import { test, expect } from '@playwright/test'
import AxeBuilder from '@axe-core/playwright'
import { writeFileSync } from 'node:fs'
import { axePath } from './evidence'

const password = process.env.TRADEFLOW_E2E_PASSWORD

test('axe checks on the Phase 6 procurement workspace', async ({ page }) => {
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

  await page.getByRole('link', { name: 'Purchase Orders' }).click()
  await expect(page.getByRole('heading', { name: 'Procurement', level: 1 })).toBeVisible()
  await expect(page.getByText('Procurement totals by currency')).toBeVisible()
  results.overview = summary((await new AxeBuilder({ page }).analyze()).violations)

  await page.getByRole('tab', { name: 'Requests' }).click()
  await expect(page.getByRole('heading', { name: 'Create purchase request' })).toBeVisible()
  results.requests = summary((await new AxeBuilder({ page }).analyze()).violations)

  await page.getByRole('tab', { name: 'Orders' }).click()
  await expect(page.getByRole('table', { name: /purchase orders/i })).toBeVisible()
  results.orders = summary((await new AxeBuilder({ page }).analyze()).violations)

  const view = page.getByRole('button', { name: /View PO-/ }).first()
  if ((await view.count()) > 0) {
    await view.click()
    await expect(page.getByRole('heading', { name: 'Operational workflow' })).toBeVisible()
    results.orderDetail = summary((await new AxeBuilder({ page }).analyze()).violations)
  }

  await page.getByRole('tab', { name: 'Approvals' }).click()
  await expect(page.getByRole('heading', { name: 'Pending approvals' })).toBeVisible()
  results.approvals = summary((await new AxeBuilder({ page }).analyze()).violations)

  await page.getByRole('tab', { name: 'Discrepancies' }).click()
  await expect(page.getByRole('heading', { name: 'Open procurement discrepancies' })).toBeVisible()
  results.discrepancies = summary((await new AxeBuilder({ page }).analyze()).violations)

  await page.getByRole('tab', { name: 'Reconciliation' }).click()
  await expect(page.getByRole('heading', { name: 'Currency reconciliation' })).toBeVisible()
  results.reconciliation = summary((await new AxeBuilder({ page }).analyze()).violations)

  await page.getByRole('tab', { name: 'Currency' }).click()
  await expect(page.getByRole('heading', { name: 'Exchange-rate providers' })).toBeVisible()
  results.currency = summary((await new AxeBuilder({ page }).analyze()).violations)

  await page.setViewportSize({ width: 390, height: 844 })
  await page.getByRole('tab', { name: 'Overview' }).click()
  results.mobile = summary((await new AxeBuilder({ page }).analyze()).violations)

  writeFileSync(axePath('phase-06-axe-results.json'), JSON.stringify(results, null, 2))
  const total = Object.values(results).flat().length
  expect(total).toBe(0)
})
