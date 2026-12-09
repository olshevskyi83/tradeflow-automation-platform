import { test, expect } from '@playwright/test'
import AxeBuilder from '@axe-core/playwright'
import { writeFileSync } from 'node:fs'
import { axePath, screenshotPath } from './evidence'

const password = process.env.TRADEFLOW_E2E_PASSWORD

test('axe checks on the Phase 5 integration workspace', async ({ page }) => {
  if (!password) throw new Error('TRADEFLOW_E2E_PASSWORD is required')
  const results: Record<string, unknown> = {}
  const summary = (violations: Awaited<ReturnType<AxeBuilder['analyze']>>['violations']) =>
    violations.map(violation => ({
      id: violation.id,
      impact: violation.impact,
      nodes: violation.nodes.map(node => ({
        target: node.target,
        contrast: node.any.map(check => check.data),
      })),
    }))

  await page.goto('/login')
  await page.getByLabel('Organization ID *').fill('SYNTHETIC-01')
  await page.getByLabel('Email address *').fill('phase3-admin@synthetic-1.invalid')
  await page.getByLabel('Password *').fill(password)
  await page.getByRole('button', { name: /Sign in/ }).click()
  await expect(page.getByRole('heading', { name: 'Dashboard' })).toBeVisible()

  await page.getByRole('link', { name: 'Integrations' }).click()
  await expect(page.getByRole('heading', { name: 'Integrations', level: 1 })).toBeVisible()
  await expect(page.getByText('Configured connectors')).toBeVisible({ timeout: 20000 })
  results.overview = summary((await new AxeBuilder({ page }).analyze()).violations)

  await page.getByRole('tab', { name: 'Connections' }).click()
  await expect(page.getByText('Alpha REST catalog')).toBeVisible({ timeout: 20000 })
  results.connections = summary((await new AxeBuilder({ page }).analyze()).violations)

  await page.getByRole('button', { name: 'New connection' }).click()
  await expect(page.getByLabel('Connector name')).toBeVisible()
  results.connectionForm = summary((await new AxeBuilder({ page }).analyze()).violations)
  await page.getByRole('button', { name: 'Cancel' }).click()

  await page.getByRole('tab', { name: 'Synchronizations' }).click()
  await expect(page.getByRole('heading', { name: 'Execution history' })).toBeVisible({
    timeout: 20000,
  })
  results.executions = summary((await new AxeBuilder({ page }).analyze()).violations)

  await page.getByRole('tab', { name: 'Imports' }).click()
  await expect(page.getByRole('heading', { name: 'Import batches' })).toBeVisible({
    timeout: 20000,
  })
  results.imports = summary((await new AxeBuilder({ page }).analyze()).violations)

  await page.getByRole('tab', { name: 'Discrepancies' }).click()
  await expect(page.getByRole('heading', { name: 'Supplier discrepancies' })).toBeVisible({
    timeout: 20000,
  })
  results.discrepancies = summary((await new AxeBuilder({ page }).analyze()).violations)

  const resolveButton = page.getByRole('button', { name: 'Resolve' }).first()
  if (await resolveButton.isVisible().catch(() => false)) {
    await resolveButton.click()
    await expect(page.getByRole('button', { name: 'Record resolution' })).toBeVisible()
    results.resolutionForm = summary((await new AxeBuilder({ page }).analyze()).violations)
  }

  await page.getByRole('tab', { name: 'Supplier catalog' }).click()
  await expect(page.getByRole('heading', { name: 'Supplier catalog state' })).toBeVisible({
    timeout: 20000,
  })
  results.supplierCatalog = summary((await new AxeBuilder({ page }).analyze()).violations)
  await page.screenshot({
    path: screenshotPath('phase-05', 'integration-a11y'),
    fullPage: true,
  })

  writeFileSync(axePath('phase-05-axe-results.json'), JSON.stringify(results, null, 2))
  const states = Object.entries(results) as Array<[string, ReturnType<typeof summary>]>
  expect(states.length).toBeGreaterThan(0)
  for (const [name, findings] of states) {
    const serious = findings.filter(
      finding => finding.impact === 'serious' || finding.impact === 'critical',
    )
    expect(serious.length, name).toBe(0)
  }
})
