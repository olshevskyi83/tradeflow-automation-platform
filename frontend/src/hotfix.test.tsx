import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { OperationsPage } from './operations'
import { metricDisplay, type MetricEntry } from './reporting'

const response = (value: unknown) => ({ ok: true, status: 200, json: async () => value })
vi.stubGlobal('fetch', vi.fn(async (path: string) => {
  if (path.includes('/notifications/summary')) {
    return response({ unread: 0, by_severity: {}, by_category: {}, delivery: {} })
  }
  if (path.includes('/notifications/rules')) return response([])
  if (path.includes('/notifications')) return response([])
  if (path.includes('/operations/')) return response({ status: 'ok', checks: [], schedules: {}, jobs: {}, notifications: {}, integrations: {}, storage: {}, backup: {} })
  return response({})
}))

const renderPage = (mode: 'operations' | 'notifications') => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <OperationsPage user={admin} mode={mode}/>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const admin = {
  id: 'admin',
  organization_id: 'test-org',
  email: 'admin@example.test',
  display_name: 'Test Admin',
  active: true,
  roles: ['Administrator'],
  permissions: ['organization.read', 'notification.read', 'notification.manage', 'operations.read', 'operations.manage'],
}

const entry = (unit: string, value: unknown): MetricEntry => ({
  definition: { label: 'Metric', definition: 'Metric definition', unit, group: 'procurement' },
  value,
  previous_value: null,
  change: {},
})

afterEach(() => cleanup())

describe('metric display formatting', () => {
  it('renders ratios as percentages instead of numerator and denominator pairs', () => {
    const display = metricDisplay(entry('ratio', { value: 0.8235, numerator: 28, denominator: 34 }))
    expect(display.value).toBe('82.4')
    expect(display.unit).toBe('%')
    expect(display.context).toBe('28 of 34 records')
    expect(JSON.stringify(display)).not.toContain('numerator')
  })

  it('renders currency maps as formatted amounts', () => {
    const display = metricDisplay(entry('money', { USD: '10450.50', HKD: '2000' }))
    expect(display.value).toContain('10,450.50')
    expect(display.empty).toBe(false)
    expect(JSON.stringify(display)).not.toContain('USD":')
  })

  it('renders catalogue availability as a readable observation count', () => {
    const display = metricDisplay(entry('count', { available: 78, unavailable: 22, total: 100 }))
    expect(display.value).toBe('78 of 100')
    expect(display.context).toBe('78% available in this period')
  })

  it('uses a concise empty state instead of raw reasons', () => {
    const zeroBase = metricDisplay(entry('ratio', { value: null, numerator: 0, denominator: 0, reason: 'zero_denominator' }))
    expect(zeroBase.value).toBe('No data')
    expect(zeroBase.context).toBe('No comparable base in this period')
    const missing = metricDisplay(entry('count', null))
    expect(missing.empty).toBe(true)
  })
})

describe('notifications and operations navigation', () => {
  it('opens the notification inbox as its own page', () => {
    renderPage('notifications')
    expect(screen.getByRole('heading', { level: 1, name: 'Notifications' })).toBeTruthy()
    expect(screen.queryByRole('tablist', { name: 'Operations sections' })).toBeNull()
    expect(screen.queryByRole('heading', { level: 1, name: 'Operations' })).toBeNull()
  })

  it('keeps operations focused on health, schedules and retention', () => {
    renderPage('operations')
    expect(screen.getByRole('heading', { level: 1, name: 'Operations' })).toBeTruthy()
    const tabs = screen.getAllByRole('tab').map(tab => tab.textContent)
    expect(tabs.join(' ')).not.toContain('Notifications')
    expect(tabs.join(' ')).toContain('System health')
  })
})
