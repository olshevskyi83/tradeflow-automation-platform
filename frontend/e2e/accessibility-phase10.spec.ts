import { test, expect } from '@playwright/test'
import AxeBuilder from '@axe-core/playwright'
import { writeFileSync } from 'node:fs'
import { axePath } from './evidence'

const password = process.env.TRADEFLOW_E2E_PASSWORD

test('axe checks on the Phase 10 scalable pickers and multipage preview', async ({ page }) => {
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

  await page.goto('/supplier-products')
  await page.getByRole('button', { name: /Add record/i }).click()
  const dialog = page.getByRole('dialog', { name: 'Add record' })
  await expect(dialog).toBeVisible()
  results.pickerDialog = summary((await new AxeBuilder({ page }).analyze()).violations)
  await page.keyboard.press('Escape')

  await page.goto('/documents')
  await page.getByRole('button', { name: 'Review' }).first().click()
  await expect(page.getByRole('region', { name: /Source preview/i })).toBeVisible({
    timeout: 20000,
  })
  results.documentPreview = summary((await new AxeBuilder({ page }).analyze()).violations)

  const violations = Object.values(results).flat() as unknown[]
  writeFileSync(
    axePath('phase10-pickers-axe.json'),
    JSON.stringify({ captured_at: new Date().toISOString(), violations, results }, null, 2),
  )
  expect(violations).toEqual([])
})
