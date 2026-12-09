import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { App } from './App'

const admin = {
  id: 'admin',
  organization_id: 'test-org',
  email: 'admin@example.test',
  display_name: 'Test Admin',
  active: true,
  roles: ['Administrator'],
  permissions: ['organization.read', 'notification.read', 'notification.manage', 'operations.read', 'operations.manage', 'retention.read', 'retention.manage'],
}
const viewer = {
  ...admin,
  roles: ['Management Viewer'],
  permissions: ['organization.read', 'notification.read', 'operations.read'],
}
const body = (value: unknown, status = 200) => ({ ok: status < 400, status, json: async () => value })

const notification = (overrides: Record<string, unknown> = {}) => ({
  id: 'notification-1',
  category: 'operations',
  severity: 'high',
  title: 'Background job failed: fx_rates',
  body: 'Job failed after 3 attempts with rate_provider_timeout',
  status: 'open',
  link_path: null,
  recipient_role: 'administrator',
  delivery_channel: 'smtp',
  delivery_status: 'delivered',
  delivery_attempts: 1,
  delivered_at: '2026-02-01T09:00:00+00:00',
  read_at: null,
  acknowledged_at: null,
  escalation_level: 0,
  created_at: '2026-02-01T08:55:00+00:00',
  ...overrides,
})

const summary = {
  unread: 2,
  by_severity: { info: 0, low: 0, medium: 0, high: 2, critical: 0 },
  by_category: { operations: 2 },
  delivery: { delivered: 1, pending: 1 },
}

const task = (overrides: Record<string, unknown> = {}) => ({
  id: 'task-1',
  kind: 'report_schedule',
  name: 'Scheduled report generation',
  interval_seconds: 3600,
  enabled: true,
  next_run_at: '2026-02-01T10:00:00+00:00',
  last_run_at: '2026-02-01T09:00:00+00:00',
  last_outcome: 'succeeded',
  last_error: null,
  max_attempts: 3,
  timeout_seconds: 120,
  ...overrides,
})

const policy = {
  id: 'policy-1',
  name: 'Invoice retention',
  mode: 'document_types',
  document_types: ['commercial_invoice'],
  statuses: [],
  retain_days: 365,
  enabled: false,
  allow_deletion: false,
  last_evaluated_at: null,
  last_deleted_count: null,
  notes: null,
}

const health = {
  status: 'degraded',
  generated_at: '2026-02-01T09:05:00+00:00',
  checks: [
    { name: 'scheduler', status: 'ok', detail: '6 enabled schedule(s)' },
    { name: 'worker', status: 'ok', detail: 'last job completed 12s ago' },
    { name: 'jobs', status: 'warn', detail: 'pending=1 running=0 failed=1 dead_letter=0' },
    { name: 'notifications', status: 'ok', detail: 'unread=2 delivered=1' },
    { name: 'integrations', status: 'ok', detail: 'healthy=1' },
    { name: 'storage', status: 'ok', detail: '34.5% free under /var/lib/tradeflow/documents' },
    { name: 'backup', status: 'ok', detail: 'last backup 2026-02-01T07:00:00+00:00' },
  ],
  schedules: { total: 6, enabled: 6, disabled: 0, overdue: 0 },
  jobs: { succeeded: 12, failed: 1, pending: 1 },
  notifications: { delivered: 1, pending: 1, unread: 2 },
  integrations: { healthy: 1 },
  storage: { free_percent: 34.5 },
  backup: { taken_at: '2026-02-01T07:00:00+00:00', checksum: 'sha256:abc' },
}

const routeFetch = (options: { session?: typeof admin; onRun?: () => void; onAcknowledge?: () => void } = {}) => {
  const session = options.session || admin
  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const raw = typeof input === 'string' ? input : input.toString()
    const path = raw.replace('http://localhost', '')
    const method = (init?.method || 'GET').toUpperCase()
    if (path.startsWith('/api/v1/auth/me')) return body(session)
    if (path.startsWith('/api/v1/organizations/current')) return body({ name: 'Test Organization' })
    if (path.startsWith('/api/v1/notifications/summary')) return body(summary)
    if (path.startsWith('/api/v1/notifications/rules')) {
      return body([
        { id: 'rule-1', category: 'operations', min_severity: 'high', channel: 'smtp', recipient_role: 'administrator', enabled: true, escalate_after_minutes: 15 },
      ])
    }
    if (path.includes('/acknowledge')) {
      options.onAcknowledge?.()
      return body(notification({ acknowledged_at: '2026-02-01T09:10:00+00:00', read_at: '2026-02-01T09:10:00+00:00', status: 'acknowledged' }))
    }
    if (path.includes('/read')) return body(notification({ read_at: '2026-02-01T09:09:00+00:00' }))
    if (path.startsWith('/api/v1/notifications/dispatch')) return body({ delivered: 1, dead_lettered: 0 })
    if (path.startsWith('/api/v1/notifications')) return body([notification()])
    if (path.startsWith('/api/v1/operations/health')) return body(health)
    if (path.startsWith('/api/v1/operations/jobs/summary')) return body({ counts: { succeeded: 12, failed: 1 }, dead_letters: [] })
    if (path.startsWith('/api/v1/operations/tasks') && path.endsWith('/run')) {
      options.onRun?.()
      return body({
        ...task(), status: 'succeeded', trigger: 'manual', attempts: 1,
        available_at: '2026-02-01T09:00:00+00:00', completed_at: '2026-02-01T09:00:05+00:00',
        duration_ms: 5000, error_code: null, error_message: null, result: {}, scheduled_task_id: 'task-1',
      })
    }
    if (path.startsWith('/api/v1/operations/tasks')) {
      if (method === 'PATCH') return body(task({ enabled: false }))
      return body([task()])
    }
    if (path.startsWith('/api/v1/operations/retention/policies') && path.includes('/evaluate')) {
      return body({ policy: 'Invoice retention', dry_run: true, evaluated: 4, expired: 2, candidates: 2, preserved: 1, deleted: 0, failures: [] })
    }
    if (path.startsWith('/api/v1/operations/retention/policies')) {
      if (method === 'POST') return body(policy)
      return body([policy])
    }
    return body({ items: [], total: 0 })
  })
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('operations workspace', () => {
  it('shows operational readiness checks and an unread notification badge', async () => {
    vi.stubGlobal('fetch', routeFetch())
    window.history.pushState({}, '', '/operations')
    render(<App />)
    expect(await screen.findByText('Operational readiness')).toBeTruthy()
    expect(screen.getByTestId('health-status').textContent).toBe('degraded')
    expect(screen.getByText('last job completed 12s ago')).toBeTruthy()
    expect((await screen.findByTestId('notification-count')).textContent).toBe('2')
  })

  it('lists notifications and acknowledges an escalation', async () => {
    let acknowledged = false
    vi.stubGlobal('fetch', routeFetch({ onAcknowledge: () => { acknowledged = true } }))
    window.history.pushState({}, '', '/notifications')
    render(<App />)
    expect(await screen.findByText('Background job failed: fx_rates')).toBeTruthy()
    const item = screen.getByText('Background job failed: fx_rates').closest('li')!
    await userEvent.click(within(item).getByRole('button', { name: /acknowledge/i }))
    expect(acknowledged).toBe(true)
    expect((await screen.findByRole('status')).textContent).toMatch(/acknowledged/i)
  })

  it('runs a schedule manually and reports the outcome', async () => {
    let ran = false
    vi.stubGlobal('fetch', routeFetch({ onRun: () => { ran = true } }))
    window.history.pushState({}, '', '/operations')
    render(<App />)
    await userEvent.click(await screen.findByRole('tab', { name: /schedules & jobs/i }))
    expect(await screen.findByText('Scheduled report generation')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: /run now/i }))
    expect(ran).toBe(true)
    expect((await screen.findByRole('status')).textContent).toMatch(/succeeded/i)
  })

  it('evaluates retention policies as a dry run without deletion', async () => {
    vi.stubGlobal('fetch', routeFetch())
    window.history.pushState({}, '', '/operations')
    render(<App />)
    await userEvent.click(await screen.findByRole('tab', { name: /document retention/i }))
    expect(await screen.findByText('Invoice retention')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: /dry run/i }))
    expect((await screen.findByRole('status')).textContent).toMatch(/0 deleted/i)
  })

  it('hides destructive actions from a read-only operations viewer', async () => {
    vi.stubGlobal('fetch', routeFetch({ session: viewer }))
    window.history.pushState({}, '', '/operations')
    render(<App />)
    await userEvent.click(await screen.findByRole('tab', { name: /schedules & jobs/i }))
    expect(await screen.findByText('Scheduled report generation')).toBeTruthy()
    expect(screen.queryByRole('button', { name: /run now/i })).toBeNull()
    await userEvent.click(screen.getByRole('tab', { name: /document retention/i }))
    expect(await screen.findByText('Invoice retention')).toBeTruthy()
    expect(screen.queryByRole('button', { name: /create policy/i })).toBeNull()
  })
})
