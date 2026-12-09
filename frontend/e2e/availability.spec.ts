import { test, expect } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import { screenshotPath } from './evidence'

const enabled = process.env.TRADEFLOW_E2E_AVAILABILITY === '1'
const password = process.env.TRADEFLOW_E2E_PASSWORD

test('backend unavailability and recovery in local Compose', async ({ page }) => {
  test.skip(!enabled, 'Run separately with TRADEFLOW_E2E_AVAILABILITY=1')
  if (!password) throw new Error('TRADEFLOW_E2E_PASSWORD is required')
  await page.goto('/login')
  await page.getByLabel('Organization ID *').fill('SYNTHETIC-01')
  await page.getByLabel('Email address *').fill('phase3-admin@synthetic-1.invalid')
  await page.getByLabel('Password *').fill(password)
  await page.getByRole('button', { name: /Sign in/ }).click()
  await page.getByRole('link', { name: 'Suppliers', exact: true }).click()
  await expect(page.locator('tbody tr').first()).toBeVisible()
  try {
    execFileSync('docker', ['compose', 'stop', 'backend'], { cwd: '..', stdio: 'pipe' })
    await page.getByLabel('Search records').fill('unavailable-check')
    await expect(page.getByRole('alert')).toBeVisible()
    await page.screenshot({ path: screenshotPath('phase-03', 'backend-unavailable') })
  } finally {
    execFileSync('docker', ['compose', 'start', 'backend'], { cwd: '..', stdio: 'pipe' })
  }
  await page.getByLabel('Search records').fill('Fictional Supplier')
  await expect(page.locator('tbody tr').first()).toBeVisible()
  await page.screenshot({ path: screenshotPath('phase-03', 'backend-recovered') })
})
