import { test, expect } from '@playwright/test'
import AxeBuilder from '@axe-core/playwright'
import { readFileSync, writeFileSync } from 'node:fs'
import { axePath } from './evidence'

const password = process.env.TRADEFLOW_E2E_PASSWORD
const state = JSON.parse(
  readFileSync(new URL('../../evidence/phase-07/e2e-state.json', import.meta.url), 'utf8'),
) as { order_number: string }

test('axe checks on the Phase 7 logistics workspace', async ({ page }) => {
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

  await page.getByRole('link', { name: 'Shipments' }).click()
  await expect(page.getByRole('heading', { name: 'Logistics & shipments' })).toBeVisible()
  await expect(page.getByLabel('Shipment registry')).toBeVisible()
  results.registry = summary((await new AxeBuilder({ page }).analyze()).violations)

  await page.getByRole('button', { name: 'New shipment' }).click()
  await expect(page.getByRole('dialog', { name: 'Create shipment' })).toBeVisible()
  await page.getByLabel('Search confirmed purchase orders').fill(state.order_number)
  results.createDialog = summary((await new AxeBuilder({ page }).analyze()).violations)
  await page.getByRole('button', { name: 'Cancel' }).click()

  const open = page.getByRole('button', { name: /^Review SHP-/ }).first()
  if ((await open.count()) > 0) {
    await open.click()
    await expect(page.getByLabel('Shipment summary')).toBeVisible({ timeout: 20000 })
    results.detail = summary((await new AxeBuilder({ page }).analyze()).violations)
    await page.getByRole('tab', { name: /Transport costs/ }).click()
    results.costs = summary((await new AxeBuilder({ page }).analyze()).violations)
    await page.getByRole('tab', { name: /Discrepancies \(/ }).click()
    results.discrepancies = summary((await new AxeBuilder({ page }).analyze()).violations)
  }

  writeFileSync(
    axePath('phase-07/axe-logistics.json'),
    `${JSON.stringify({ captured_at_utc: new Date().toISOString(), results }, null, 2)}\n`,
  )
  for (const violations of Object.values(results) as Array<Array<{ id: string }>>) {
    expect(violations.filter(item => item.id !== 'region')).toEqual([])
  }
})
