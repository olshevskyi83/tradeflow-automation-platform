import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { AlertTriangle, Bell, CheckCircle2, PlayCircle, RefreshCw, ShieldCheck } from 'lucide-react'
import { api, type CurrentUser } from './api'

function Failure({ error }: { error: unknown }) {
  return <div className="alert error" role="alert">{(error as Error)?.message || 'Request failed.'}</div>
}

function Loading({ label }: { label: string }) {
  return <div className="loading" role="status">{label}</div>
}

type Severity = 'info' | 'low' | 'medium' | 'high' | 'critical'

interface NotificationRow {
  id: string
  category: string
  severity: Severity
  title: string
  body: string
  status: string
  link_path: string | null
  recipient_role: string
  delivery_channel: string
  delivery_status: string
  delivery_attempts: number
  delivered_at: string | null
  read_at: string | null
  acknowledged_at: string | null
  escalation_level: number
  created_at: string
}

interface NotificationSummary {
  unread: number
  by_severity: Record<string, number>
  by_category: Record<string, number>
  delivery: Record<string, number>
}

interface RuleRow {
  id: string
  category: string
  min_severity: Severity
  channel: 'in_app' | 'smtp'
  recipient_role: string | null
  enabled: boolean
  escalate_after_minutes: number
}

interface TaskRow {
  id: string
  kind: string
  name: string
  interval_seconds: number
  enabled: boolean
  next_run_at: string
  last_run_at: string | null
  last_outcome: string | null
  last_error: string | null
  max_attempts: number
  timeout_seconds: number
}

interface JobRow {
  id: string
  kind: string
  status: string
  trigger: string
  attempts: number
  max_attempts: number
  available_at: string
  completed_at: string | null
  duration_ms: number | null
  error_code: string | null
  error_message: string | null
  result: Record<string, unknown>
}

interface PolicyRow {
  id: string
  name: string
  mode: string
  document_types: string[]
  statuses: string[]
  retain_days: number
  enabled: boolean
  allow_deletion: boolean
  last_evaluated_at: string | null
  last_deleted_count: number | null
  notes: string | null
}

interface HealthRow {
  status: 'ok' | 'degraded' | 'fail'
  generated_at: string
  checks: { name: string; status: 'ok' | 'warn' | 'fail'; detail: string }[]
  schedules: Record<string, number>
  jobs: Record<string, number>
  notifications: Record<string, number>
  integrations: Record<string, number>
  storage: Record<string, unknown>
  backup: Record<string, string | null>
}

const TABS = ['health', 'notifications', 'schedules', 'retention'] as const
type Tab = (typeof TABS)[number]

const TAB_LABELS: Record<Tab, string> = {
  health: 'System health',
  notifications: 'Notification inbox',
  schedules: 'Schedules & jobs',
  retention: 'Document retention',
}

const INTERVALS = [
  { value: '300', label: 'Every 5 minutes' },
  { value: '900', label: 'Every 15 minutes' },
  { value: '3600', label: 'Every hour' },
  { value: '86400', label: 'Daily' },
]

function SeverityBadge({ severity }: { severity: Severity }) {
  const tone = severity === 'critical' || severity === 'high' ? 'danger' : severity === 'medium' ? 'warning' : 'muted'
  return <span className={`badge ${tone}`}>{severity}</span>
}

function StatusBadge({ status }: { status: string }) {
  const tone = status === 'ok' || status === 'succeeded' || status === 'delivered'
    ? 'success'
    : status === 'warn' || status === 'pending' || status === 'failed'
      ? 'warning'
      : status === 'fail' || status === 'dead_letter'
        ? 'danger'
        : 'muted'
  return <span className={`badge ${tone}`}>{status.replaceAll('_', ' ')}</span>
}

function formatTime(value: string | null) {
  if (!value) return '—'
  return new Date(value).toLocaleString()
}

function HealthPanel() {
  const health = useQuery({ queryKey: ['operations-health'], queryFn: () => api<HealthRow>('/api/v1/operations/health'), refetchInterval: 30_000 })
  if (health.isLoading) return <Loading label="Checking operational readiness…" />
  if (health.error) return <Failure error={health.error} />
  const data = health.data!
  return <>
    <section className="card">
      <div className="card-head"><div><h2>Operational readiness</h2><p>Worker, scheduler, notification and storage status for this organization.</p></div><span className={`badge ${data.status === 'ok' ? 'success' : data.status === 'degraded' ? 'warning' : 'danger'}`} data-testid="health-status">{data.status}</span></div>
      <div className="table-scroll" tabIndex={0}><table><caption className="sr-only">Operational readiness checks</caption><thead><tr><th scope="col">Check</th><th scope="col">Status</th><th scope="col">Detail</th></tr></thead><tbody>
        {data.checks.map(check => <tr key={check.name}><th scope="row">{check.name}</th><td><StatusBadge status={check.status}/></td><td>{check.detail}</td></tr>)}
      </tbody></table></div>
    </section>
    <div className="ops-grid">
      <section className="card"><h2>Scheduler</h2><dl className="stat-list">{Object.entries(data.schedules).map(([key, value]) => <div key={key}><dt>{key}</dt><dd>{value}</dd></div>)}</dl></section>
      <section className="card"><h2>Background jobs</h2><dl className="stat-list">{Object.entries(data.jobs).map(([key, value]) => <div key={key}><dt>{key.replaceAll('_', ' ')}</dt><dd>{value}</dd></div>)}</dl></section>
      <section className="card"><h2>Notifications</h2><dl className="stat-list">{Object.entries(data.notifications).map(([key, value]) => <div key={key}><dt>{key.replaceAll('_', ' ')}</dt><dd>{value}</dd></div>)}</dl></section>
      <section className="card"><h2>Backup</h2><p className="muted">Last backup: {formatTime(data.backup.taken_at ?? null)}</p><p className="muted">Checksum: {data.backup.checksum ?? 'not recorded'}</p><p className="muted">Storage free: {String(data.storage.free_percent ?? 'unknown')}%</p></section>
    </div>
  </>
}

function InboxPanel({ user }: { user: CurrentUser }) {
  const queryClient = useQueryClient()
  const [unreadOnly, setUnreadOnly] = useState(false)
  const [category, setCategory] = useState('')
  const [page, setPage] = useState(0)
  const pageSize = 25
  const [notice, setNotice] = useState('')
  const inbox = useQuery({ queryKey: ['notifications', unreadOnly, category, page], queryFn: () => api<NotificationRow[]>(`/api/v1/notifications?limit=${pageSize}&offset=${page * pageSize}${unreadOnly ? '&unread_only=true' : ''}${category ? `&category=${category}` : ''}`) })
  const summary = useQuery({ queryKey: ['notification-summary'], queryFn: () => api<NotificationSummary>('/api/v1/notifications/summary') })
  const manage = user.permissions.includes('notification.manage')
  const canDispatch = user.permissions.includes('operations.manage')
  const rules = useQuery({ queryKey: ['notification-rules'], queryFn: () => api<RuleRow[]>('/api/v1/notifications/rules'), enabled: manage })
  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ['notifications'] })
    queryClient.invalidateQueries({ queryKey: ['notification-summary'] })
    queryClient.invalidateQueries({ queryKey: ['operations-health'] })
    queryClient.invalidateQueries({ queryKey: ['notification-rules'] })
  }
  const markRead = useMutation({ mutationFn: (id: string) => api(`/api/v1/notifications/${id}/read`, { method: 'POST' }), onSuccess: () => { setNotice('Notification marked as read.'); refresh() } })
  const markAllRead = useMutation({ mutationFn: () => api<{ marked_read: number }>(`/api/v1/notifications/read-all${category ? `?category=${category}` : ''}`, { method: 'POST' }), onSuccess: result => { setNotice(`${result.marked_read} notification(s) marked as read.`); refresh() } })
  const acknowledge = useMutation({ mutationFn: (id: string) => api(`/api/v1/notifications/${id}/acknowledge`, { method: 'POST' }), onSuccess: () => { setNotice('Notification acknowledged; escalation stopped.'); refresh() } })
  const dispatch = useMutation({ mutationFn: () => api<{ delivered: number; dead_lettered: number }>('/api/v1/notifications/dispatch', { method: 'POST' }), onSuccess: result => { setNotice(`Delivery run complete: ${result.delivered} delivered, ${result.dead_lettered} dead-lettered.`); refresh() } })
  const updateRule = useMutation({ mutationFn: (input: { category: string; body: Record<string, unknown> }) => api(`/api/v1/notifications/rules/${input.category}`, { method: 'PUT', body: JSON.stringify(input.body) }), onSuccess: () => { setNotice('Notification rule updated.'); refresh() } })
  const failure = markRead.error || acknowledge.error || dispatch.error || updateRule.error
  if (inbox.isLoading) return <Loading label="Loading notifications…" />
  if (inbox.error) return <Failure error={inbox.error} />
  return <>
    {notice && <div className="alert success" role="status">{notice}</div>}
    {failure ? <Failure error={failure}/> : null}
    <section className="card">
      <div className="card-head">
        <div><h2>Notification inbox</h2><p>{summary.data ? `${summary.data.unread} unread · ${summary.data.delivery.delivered ?? 0} delivered · ${summary.data.delivery.dead_letter ?? 0} dead-lettered` : 'Loading summary…'}</p></div>
        <div className="toolbar">
          <label className="switch"><input type="checkbox" checked={unreadOnly} onChange={event => setUnreadOnly(event.target.checked)}/> Unread only</label>
          <select aria-label="Filter by category" value={category} onChange={event => setCategory(event.target.value)}>
            <option value="">All categories</option>
            {Object.keys(summary.data?.by_category ?? {}).map(key => <option key={key} value={key}>{key}</option>)}
          </select>
          <button className="button secondary" onClick={refresh}><RefreshCw size={16}/> Refresh</button>
          <button className="button secondary" onClick={() => markAllRead.mutate()} disabled={markAllRead.isPending}>{markAllRead.isPending ? 'Clearing…' : 'Mark all read'}</button>
          {canDispatch && <button className="button primary" onClick={() => dispatch.mutate()} disabled={dispatch.isPending}>{dispatch.isPending ? 'Delivering…' : 'Run delivery'}</button>}
        </div>
      </div>
      {inbox.data!.length === 0 ? <p className="empty">No notifications match this filter.</p> : <ul className="inbox-list">
        {inbox.data!.map(row => <li key={row.id} className={`inbox-item ${row.read_at ? 'read' : 'unread'}`}>
          <div className="inbox-head"><SeverityBadge severity={row.severity}/> <strong>{row.title}</strong> <StatusBadge status={row.delivery_status}/></div>
          <p>{row.body}</p>
          <p className="inbox-meta"><span>{row.category}</span><span>{row.recipient_role}</span><span>{formatTime(row.created_at)}</span><span>{row.delivery_channel}</span>{row.escalation_level > 0 && <span>Escalation {row.escalation_level}</span>}</p>
          <div className="inbox-actions">
            {row.link_path && <Link className="button secondary" to={row.link_path}>Open record</Link>}
            {!row.read_at && <button className="button secondary" onClick={() => markRead.mutate(row.id)}>Mark read</button>}
            {manage && !row.acknowledged_at && <button className="button primary" onClick={() => acknowledge.mutate(row.id)}><CheckCircle2 size={16}/> Acknowledge</button>}
          </div>
        </li>)}
      </ul>}
      <div className="inbox-pager">
        <span>Page {page + 1} · {inbox.data!.length} on this page · {summary.data?.unread ?? 0} unread in total</span>
        <span className="inline-actions">
          <button className="button secondary" disabled={page === 0} onClick={() => setPage(current => Math.max(0, current - 1))}>Previous</button>
          <button className="button secondary" disabled={inbox.data!.length < pageSize} onClick={() => setPage(current => current + 1)}>Next</button>
        </span>
      </div>
    </section>
    {manage && <section className="card">
      <h2>Routing rules</h2>
      <p className="muted">Rules set the delivery channel and escalation role per category. External recipients stay blocked until client policy is approved.</p>
      <div className="table-scroll" tabIndex={0}><table><caption className="sr-only">Notification routing rules</caption>
        <thead><tr><th scope="col">Category</th><th scope="col">Minimum severity</th><th scope="col">Channel</th><th scope="col">Recipient role</th><th scope="col">Escalate after</th><th scope="col">State</th></tr></thead>
        <tbody>{(rules.data ?? []).map(rule => <tr key={rule.id}><th scope="row">{rule.category}</th><td>{rule.min_severity}</td><td>{rule.channel}</td><td>{rule.recipient_role ?? 'administrator'}</td><td>{rule.escalate_after_minutes} min</td>
          <td><button className="button secondary" onClick={() => updateRule.mutate({ category: rule.category, body: { enabled: !rule.enabled } })}>{rule.enabled ? 'Disable' : 'Enable'}</button></td></tr>)}
        </tbody></table></div>
    </section>}
  </>
}


function SchedulesPanel({ user }: { user: CurrentUser }) {
  const queryClient = useQueryClient()
  const [notice, setNotice] = useState('')
  const manage = user.permissions.includes('operations.manage')
  const tasks = useQuery({ queryKey: ['operations-tasks'], queryFn: () => api<TaskRow[]>('/api/v1/operations/tasks'), refetchInterval: 60_000 })
  const deadLetters = useQuery({ queryKey: ['operations-dead-letters'], queryFn: () => api<{ counts: Record<string, number>; dead_letters: JobRow[] }>('/api/v1/operations/jobs/summary'), refetchInterval: 60_000 })
  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ['operations-tasks'] })
    queryClient.invalidateQueries({ queryKey: ['operations-dead-letters'] })
    queryClient.invalidateQueries({ queryKey: ['operations-health'] })
    queryClient.invalidateQueries({ queryKey: ['notifications'] })
    queryClient.invalidateQueries({ queryKey: ['notification-summary'] })
  }
  const update = useMutation({ mutationFn: (input: { id: string; body: Record<string, unknown> }) => api(`/api/v1/operations/tasks/${input.id}`, { method: 'PATCH', body: JSON.stringify(input.body) }), onSuccess: () => { setNotice('Schedule updated.'); refresh() } })
  const run = useMutation({ mutationFn: (id: string) => api<JobRow>(`/api/v1/operations/tasks/${id}/run`, { method: 'POST' }), onSuccess: job => { setNotice(`Run finished with status ${job.status}.`); refresh() } })
  const retry = useMutation({ mutationFn: (id: string) => api(`/api/v1/operations/jobs/${id}/retry`, { method: 'POST' }), onSuccess: () => { setNotice('Job requeued for retry.'); refresh() } })
  const failure = update.error || run.error || retry.error
  if (tasks.isLoading) return <Loading label="Loading schedules…" />
  if (tasks.error) return <Failure error={tasks.error} />
  return <>
    {notice && <div className="alert success" role="status">{notice}</div>}
    {failure ? <Failure error={failure}/> : null}
    <section className="card">
      <div className="card-head"><div><h2>Scheduled automation</h2><p>Durable schedules execute automatically in the operations worker; manual runs use the same handler.</p></div>
        <button className="button secondary" onClick={refresh}><RefreshCw size={16}/> Refresh</button></div>
      <div className="table-scroll" tabIndex={0}><table><caption className="sr-only">Scheduled background tasks</caption>
        <thead><tr><th scope="col">Task</th><th scope="col">Interval</th><th scope="col">Next run</th><th scope="col">Last run</th><th scope="col">Last outcome</th><th scope="col">State</th><th scope="col">Actions</th></tr></thead>
        <tbody>{tasks.data!.map(task => <tr key={task.id}>
          <th scope="row">{task.name}<br/><small className="muted">{task.kind}</small></th>
          <td>{manage ? <select aria-label={`Interval for ${task.name}`} value={String(task.interval_seconds)} onChange={event => update.mutate({ id: task.id, body: { interval_seconds: Number(event.target.value) } })}>
            {!INTERVALS.some(option => option.value === String(task.interval_seconds)) && <option value={String(task.interval_seconds)}>{task.interval_seconds}s</option>}
            {INTERVALS.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
          </select> : `${Math.round(task.interval_seconds / 60)} min`}</td>
          <td>{formatTime(task.next_run_at)}</td>
          <td>{formatTime(task.last_run_at)}</td>
          <td>{task.last_outcome ? <StatusBadge status={task.last_outcome}/> : '—'}{task.last_error ? <p className="muted">{task.last_error}</p> : null}</td>
          <td><StatusBadge status={task.enabled ? 'ok' : 'muted'}/></td>
          <td><div className="row-actions">
            {manage && <button className="button secondary" onClick={() => update.mutate({ id: task.id, body: { enabled: !task.enabled } })}>{task.enabled ? 'Disable' : 'Enable'}</button>}
            {manage && <button className="button primary" onClick={() => run.mutate(task.id)} disabled={run.isPending}><PlayCircle size={16}/> Run now</button>}
          </div></td>
        </tr>)}</tbody></table></div>
    </section>
    <section className="card">
      <h2>Failed and dead-letter jobs</h2>
      {deadLetters.data && Object.keys(deadLetters.data.counts).length > 0
        ? <p className="muted">{Object.entries(deadLetters.data.counts).map(([key, value]) => `${key}: ${value}`).join(' · ')}</p>
        : <p className="muted">No background job history yet.</p>}
      {deadLetters.data && deadLetters.data.dead_letters.length > 0
        ? <div className="table-scroll" tabIndex={0}><table><caption className="sr-only">Dead-letter background jobs</caption>
          <thead><tr><th scope="col">Task</th><th scope="col">Attempts</th><th scope="col">Error</th><th scope="col">Completed</th><th scope="col">Actions</th></tr></thead>
          <tbody>{deadLetters.data.dead_letters.map(job => <tr key={job.id}>
            <th scope="row">{job.kind}</th><td>{job.attempts}/{job.max_attempts}</td><td>{job.error_code}<br/><small className="muted">{job.error_message}</small></td><td>{formatTime(job.completed_at)}</td>
            <td>{manage && <button className="button secondary" onClick={() => retry.mutate(job.id)}>Retry</button>}</td>
          </tr>)}</tbody></table></div>
        : <p className="empty">No dead-letter jobs. Terminal failures appear here and raise an operations notification.</p>}
    </section>
  </>
}


function RetentionPanel({ user }: { user: CurrentUser }) {
  const queryClient = useQueryClient()
  const [notice, setNotice] = useState('')
  const [evaluation, setEvaluation] = useState<Record<string, unknown> | null>(null)
  const manage = user.permissions.includes('retention.manage')
  const policies = useQuery({ queryKey: ['retention-policies'], queryFn: () => api<PolicyRow[]>('/api/v1/operations/retention/policies') })
  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: ['retention-policies'] })
    queryClient.invalidateQueries({ queryKey: ['operations-health'] })
  }
  const create = useMutation({
    mutationFn: (body: Record<string, unknown>) => api<PolicyRow>('/api/v1/operations/retention/policies', { method: 'POST', body: JSON.stringify(body) }),
    onSuccess: policy => { setNotice(`Policy ${policy.name} created with deletion disabled.`); refresh() },
  })
  const update = useMutation({ mutationFn: (input: { id: string; body: Record<string, unknown> }) => api(`/api/v1/operations/retention/policies/${input.id}`, { method: 'PATCH', body: JSON.stringify(input.body) }), onSuccess: () => { setNotice('Retention policy updated.'); refresh() } })
  const evaluate = useMutation({
    mutationFn: (input: { id: string; dryRun: boolean }) => api<Record<string, unknown>>(`/api/v1/operations/retention/policies/${input.id}/evaluate?dry_run=${input.dryRun}`, { method: 'POST' }),
    onSuccess: result => { setEvaluation(result); setNotice(`Evaluation complete: ${String(result.candidates)} candidate(s), ${String(result.deleted)} deleted.`); refresh() },
  })
  const failure = create.error || update.error || evaluate.error
  if (policies.isLoading) return <Loading label="Loading retention policies…" />
  if (policies.error) return <Failure error={policies.error} />
  return <>
    {notice && <div className="alert success" role="status">{notice}</div>}
    {failure ? <Failure error={failure}/> : null}
    <section className="card">
      <h2>Document retention</h2>
      <p className="muted">New policies start disabled with deletion off. Destructive runs also need the deployment retention flag and never touch documents under preservation hold.</p>
      {policies.data!.length === 0 ? <p className="empty">No retention policies configured. Existing documents are never deleted automatically.</p> : <div className="table-scroll" tabIndex={0}><table><caption className="sr-only">Document retention policies</caption>
        <thead><tr><th scope="col">Policy</th><th scope="col">Scope</th><th scope="col">Retain</th><th scope="col">Enabled</th><th scope="col">Deletion</th><th scope="col">Last evaluation</th><th scope="col">Actions</th></tr></thead>
        <tbody>{policies.data!.map(policy => <tr key={policy.id}>
          <th scope="row">{policy.name}</th>
          <td>{policy.mode === 'document_types' ? policy.document_types.join(', ') || 'all types' : policy.mode === 'statuses' ? policy.statuses.join(', ') : 'all documents'}</td>
          <td>{policy.retain_days} days</td>
          <td><StatusBadge status={policy.enabled ? 'ok' : 'muted'}/></td>
          <td><StatusBadge status={policy.allow_deletion ? 'fail' : 'ok'}/></td>
          <td>{formatTime(policy.last_evaluated_at)}{policy.last_deleted_count ? ` · ${policy.last_deleted_count} deleted` : ''}</td>
          <td><div className="row-actions">
            {manage && <button className="button secondary" onClick={() => evaluate.mutate({ id: policy.id, dryRun: true })}>Dry run</button>}
            {manage && <button className="button secondary" onClick={() => update.mutate({ id: policy.id, body: { enabled: !policy.enabled } })}>{policy.enabled ? 'Disable' : 'Enable'}</button>}
          </div></td>
        </tr>)}</tbody></table></div>}
    </section>
    {evaluation && <section className="card">
      <h2>Evaluation result</h2>
      <dl className="stat-list">{Object.entries(evaluation).filter(([key]) => key !== 'failures').map(([key, value]) => <div key={key}><dt>{key.replaceAll('_', ' ')}</dt><dd>{String(value)}</dd></div>)}</dl>
    </section>}
  </>
}


export function OperationsPage({
  user,
  mode = 'operations',
}: {
  user: CurrentUser | null
  mode?: 'operations' | 'notifications'
}) {
  const [tab, setTab] = useState<Tab>(mode === 'notifications' ? 'notifications' : 'health')
  if (!user) return null
  if (mode === 'notifications') {
    return <>
      <div className="page-header">
        <div><h1>Notifications</h1><p>Operational inbox: review, acknowledge and clear alerts</p></div>
        <span className="badge muted"><Bell size={14}/> In-app inbox</span>
      </div>
      <InboxPanel user={user}/>
    </>
  }
  const visible = TABS.filter(value => value !== 'notifications')
  return <>
    <div className="page-header"><div><h1>Operations</h1><p>System health, scheduled jobs and document retention</p></div>
      <span className="badge muted"><ShieldCheck size={14}/> Phase 9 automation</span></div>
    <div className="tab-bar" role="tablist" aria-label="Operations sections">
      {visible.map(value => <button key={value} role="tab" aria-selected={tab === value} aria-controls={`panel-${value}`} id={`tab-${value}`} className={`tab ${tab === value ? 'active' : ''}`} onClick={() => setTab(value)}>
        {value === 'health' ? <CheckCircle2 size={15}/> : value === 'schedules' ? <RefreshCw size={15}/> : <AlertTriangle size={15}/>} {TAB_LABELS[value]}
      </button>)}
    </div>
    <div id={`panel-${tab}`} role="tabpanel" aria-labelledby={`tab-${tab}`}>
      {tab === 'health' && <HealthPanel/>}
      {tab === 'schedules' && <SchedulesPanel user={user}/>}
      {tab === 'retention' && <RetentionPanel user={user}/>}
    </div>
  </>
}

export function NotificationBadge({ user }: { user: CurrentUser | null }) {
  const enabled = !!user?.permissions.includes('notification.read')
  const summary = useQuery({ queryKey: ['notification-summary'], queryFn: () => api<NotificationSummary>('/api/v1/notifications/summary'), enabled, refetchInterval: 60_000 })
  const unread = summary.data?.unread ?? 0
  return <Link className="icon-button bell" to="/notifications" aria-label={unread ? `Notifications, ${unread} unread` : 'Notifications'}>
    <Bell size={18}/>{unread > 0 && <span className="bell-count" data-testid="notification-count">{unread}</span>}
  </Link>
}


