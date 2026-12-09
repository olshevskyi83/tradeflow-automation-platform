import { test, expect } from '@playwright/test'
import AxeBuilder from '@axe-core/playwright'
import { writeFileSync } from 'node:fs'
import { axePath, screenshotPath } from './evidence'

const password = process.env.TRADEFLOW_E2E_PASSWORD

test('axe checks on the Phase 4 document workspace', async ({ page }) => {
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

  await page.getByRole('link', { name: 'Documents' }).click()
  await expect(page.getByRole('heading', { name: 'Documents', level: 1 })).toBeVisible()
  await expect(page.getByTestId('document-dropzone')).toBeVisible()
  const registry = await new AxeBuilder({ page }).analyze()
  results.registry = summary(registry.violations)

  const reviewButtons = page.getByRole('button', { name: 'Review' })
  if ((await reviewButtons.count()) > 0) {
    await reviewButtons.first().click()
    await expect(page.getByRole('tab', { name: /Validation/ })).toBeVisible()
    const overview = await new AxeBuilder({ page }).analyze()
    results.workspaceOverview = summary(overview.violations)
    await page.getByRole('tab', { name: /Extracted data/ }).click()
    const data = await new AxeBuilder({ page }).analyze()
    results.workspaceData = summary(data.violations)
    await page.getByRole('tab', { name: /Validation/ }).click()
    const validation = await new AxeBuilder({ page }).analyze()
    results.workspaceValidation = summary(validation.violations)
    await page.screenshot({
      path: screenshotPath('phase-04', 'document-a11y-workspace'),
      fullPage: true,
    })
  }

  writeFileSync(axePath('phase-04-axe-results.json'), JSON.stringify(results, null, 2))
  const states = Object.entries(results) as Array<[string, ReturnType<typeof summary>]>
  expect(states.length).toBeGreaterThan(0)
  for (const [name, findings] of states) {
    const serious = findings.filter(
      finding => finding.impact === 'serious' || finding.impact === 'critical',
    )
    expect(serious.length, name).toBe(0)
  }
})
