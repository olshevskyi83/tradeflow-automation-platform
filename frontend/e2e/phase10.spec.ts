import { expect, test, type Page } from '@playwright/test'
import { screenshotPath, jsonPath } from './evidence'
import { writeFileSync } from 'node:fs'

const password = process.env.TRADEFLOW_E2E_PASSWORD
const admin = { email: 'phase3-admin@synthetic-1.invalid', password }
const shot = (page: Page, name: string) =>
  page.screenshot({ path: screenshotPath('phase-10', name), fullPage: true })

async function login(page: Page) {
  if (!admin.password) throw new Error('an E2E password is required')
  await page.goto('/login')
  await page.getByLabel('Organization ID *').fill('SYNTHETIC-01')
  await page.getByLabel('Email address *').fill(admin.email)
  await page.getByLabel('Password *').fill(admin.password)
  await page.getByRole('button', { name: /Sign in/ }).click()
  await expect(page.getByRole('heading', { name: 'Dashboard' })).toBeVisible({ timeout: 20000 })
}

test.describe.serial('phase 10 quality and accessibility', () => {
  test('traps dialog focus and restores it on Escape', async ({ page }) => {
    await login(page)
    await page.goto('/users')
    const trigger = page.getByRole('button', { name: /Add user/i })
    await expect(trigger).toBeVisible()
    await trigger.focus()
    await trigger.click()
    const dialog = page.getByRole('dialog', { name: 'Add user' })
    await expect(dialog).toBeVisible()
    const inside = async () =>
      page.evaluate(() => {
        const dialogNode = document.querySelector('[role="dialog"]')
        return !!dialogNode && dialogNode.contains(document.activeElement)
      })
    expect(await inside()).toBe(true)
    for (let step = 0; step < 6; step += 1) {
      await page.keyboard.press('Tab')
      expect(await inside()).toBe(true)
    }
    await page.keyboard.press('Escape')
    await expect(dialog).toBeHidden()
    const restored = await page.evaluate(() => (document.activeElement as HTMLElement)?.textContent)
    expect(restored).toContain('Add user')
    await shot(page, 'dialog-focus.png')
  })

  test('reaches catalogue records beyond the previous 1,000-record window', async ({ page }) => {
    await login(page)
    const cookies = await page.context().cookies()
    const cookieHeader = cookies.map(cookie => `${cookie.name}=${cookie.value}`).join('; ')
    const lastPage = await page.request.get(
      '/api/v1/procurement/lookups/products?limit=1&offset=1049',
      { headers: { cookie: cookieHeader } },
    )
    expect(lastPage.ok()).toBeTruthy()
    const payload = await lastPage.json()
    const lateProduct: { sku: string; description: string } | undefined = payload.items?.[0]
    expect(payload.total).toBeGreaterThan(1000)
    expect(lateProduct).toBeTruthy()
    await page.goto('/supplier-products')
    await page.getByRole('button', { name: /Add record/i }).click()
    const dialog = page.getByRole('dialog', { name: 'Add record' })
    await expect(dialog).toBeVisible()
    const productSearch = dialog.getByRole('textbox', { name: /Product search/i })
    await productSearch.fill(lateProduct!.sku)
    const productSelect = dialog.getByRole('combobox', { name: 'Product' })
    await expect(productSelect).toBeVisible()
    let optionValue = ''
    await expect
      .poll(
        async () => {
          optionValue = await productSelect.evaluate(
            (element, sku) =>
              Array.from((element as HTMLSelectElement).options).find(option =>
                option.text.includes(sku),
              )?.value ?? '',
            lateProduct!.sku,
          )
          return optionValue
        },
        { timeout: 20000 },
      )
      .not.toBe('')
    await productSelect.selectOption(optionValue)
    await expect(productSelect).toHaveValue(optionValue)
    writeFileSync(
      jsonPath('phase10-picker-beyond-1000.json'),
      JSON.stringify(
        {
          captured_at: new Date().toISOString(),
          catalogue_total: payload.total,
          selected_sku: lateProduct!.sku,
          selection_reachable: true,
        },
        null,
        2,
      ),
    )
    await shot(page, 'picker-beyond-1000.png')
  })

  test('navigates a real three-page document preview', async ({ page }) => {
    await login(page)
    await page.goto('/documents')
    await page.getByLabel('Search documents').fill('phase10-multipage-scan')
    await page.keyboard.press('Enter')
    const review = page.getByRole('button', { name: 'Review' }).first()
    await expect(review).toBeVisible({ timeout: 20000 })
    await review.click()
    const preview = page.getByRole('region', { name: /Source preview/i })
    await expect(preview).toBeVisible()
    const image = preview.getByRole('img')
    await expect(image).toHaveAttribute('src', /pages\/1\/image/, { timeout: 20000 })
    const strip = page.getByRole('group', { name: 'Document pages' })
    await expect(strip.getByRole('button', { name: 'Show page 3' })).toBeVisible()
    await strip.getByRole('button', { name: 'Show page 2' }).click()
    await expect(image).toHaveAttribute('src', /pages\/2\/image/)
    await preview.focus()
    await page.keyboard.press('ArrowRight')
    await expect(image).toHaveAttribute('src', /pages\/3\/image/)
    await expect(image).toHaveAttribute('alt', /Rendered page 3 of/)
    await shot(page, 'multipage-preview.png')
  })
})
