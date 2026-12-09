import { test, expect } from '@playwright/test'
import AxeBuilder from '@axe-core/playwright'
import { writeFileSync } from 'node:fs'
import { axePath } from './evidence'

const password = process.env.TRADEFLOW_E2E_PASSWORD

test('axe checks on authenticated interface', async ({ page }) => {
  if (!password) throw new Error('TRADEFLOW_E2E_PASSWORD is required')
  const results: Record<string, unknown> = {}
  await page.goto('/login')
  const login = await new AxeBuilder({ page }).analyze()
  const summary = (violations: typeof login.violations) => violations.map(v => ({ id: v.id, impact: v.impact, nodes: v.nodes.map(n => ({ target: n.target, contrast: n.any.map(a => a.data) })) }))
  results.login = summary(login.violations)
  await page.getByLabel('Organization ID *').fill('SYNTHETIC-01')
  await page.getByLabel('Email address *').fill('phase3-admin@synthetic-1.invalid')
  await page.getByLabel('Password *').fill(password)
  await page.getByRole('button', { name: /Sign in/ }).click()
  await expect(page.getByRole('heading', { name: 'Dashboard' })).toBeVisible()
  await expect(page.locator('.metric-value, .metric-empty').first()).not.toHaveText('…')
  const dashboard = await new AxeBuilder({ page }).analyze()
  results.dashboard = summary(dashboard.violations)
  await page.getByRole('button', { name: 'Toggle theme' }).click()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  const darkDashboard = await new AxeBuilder({ page }).analyze()
  results.darkDashboard = summary(darkDashboard.violations)
  await page.getByRole('button', { name: 'Toggle theme' }).click()
  await page.getByRole('link', { name: 'Suppliers', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Suppliers' })).toBeVisible()
  await page.getByRole('button', { name: '+ Add record' }).click()
  const form = await new AxeBuilder({ page }).analyze()
  results.supplierForm = summary(form.violations)
  await page.keyboard.press('Escape')
  await page.getByRole('link', { name: 'Purchase Orders' }).click()
  await expect(page.getByRole('heading', { name: 'Procurement', level: 1 })).toBeVisible()
  await expect(page.getByRole('tablist', { name: 'Procurement sections' })).toBeVisible()
  await expect(page.getByText('Procurement totals by currency')).toBeVisible({ timeout: 20000 })
  const procurement = await new AxeBuilder({ page }).analyze()
  results.procurementWorkspace = summary(procurement.violations)
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Dashboard' })).toBeVisible()
  await expect(page.locator('.metric-value, .metric-empty').first()).not.toHaveText('…')
  const mobile = await new AxeBuilder({ page }).analyze()
  results.mobileDashboard = summary(mobile.violations)
  writeFileSync(axePath('phase-03-axe-results.json'), JSON.stringify(results, null, 2))
  const states = [['login', login], ['dashboard', dashboard], ['darkDashboard', darkDashboard], ['supplierForm', form], ['procurementWorkspace', procurement], ['mobileDashboard', mobile]] as const
  for (const [name, result] of states) {
    expect(result.violations.filter(v => v.impact === 'serious' || v.impact === 'critical').length, name).toBe(0)
  }
})
