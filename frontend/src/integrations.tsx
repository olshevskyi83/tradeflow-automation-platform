import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { AlertTriangle, Cable, History, Play, RefreshCw, Upload, Wifi } from 'lucide-react'
import { LookupField, SearchSelect } from './procurement-workflows'
import {
  api,
  ApiError,
  url,
  type CurrentUser,
  type DiscrepancyView,
  type ImportBatchView,
  type IntegrationConnection,
  type IntegrationExecution,
  type IntegrationOverview,
  type Page,
  type SupplierCatalogItem,
} from './api'

type Tab = 'overview' | 'connections' | 'synchronizations' | 'imports' | 'discrepancies' | 'catalog'

const TABS: Array<{ id: Tab; label: string }> = [
  { id: 'overview', label: 'Overview' },
  { id: 'connections', label: 'Connections' },
  { id: 'synchronizations', label: 'Synchronizations' },
  { id: 'imports', label: 'Imports' },
  { id: 'discrepancies', label: 'Discrepancies' },
  { id: 'catalog', label: 'Supplier catalog' },
]

const CONNECTOR_LABELS: Record<string, string> = {
  supplier_rest: 'Supplier REST API',
  supplier_sftp: 'Supplier SFTP',
  manual_upload: 'Manual upload',
}

const OUTCOME_CLASS: Record<string, string> = {
  succeeded: 'badge success',
  running: 'badge info',
  failed: 'badge danger',
  partial: 'badge warning',
  cancelled: 'badge muted',
}

const can = (user: CurrentUser | null, permission: string) => !!user?.permissions.includes(permission)

function timestamp(value: string | null | undefined): string {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString()
}

function duration(value: number | null): string {
  if (value === null || value === undefined) return '—'
  return value >= 1000 ? `${(value / 1000).toFixed(1)} s` : `${value} ms`
}

function Notice({ message, tone = 'info' }: { message: string | null; tone?: 'info' | 'error' }) {
  if (!message) return null
  return (
    <div
      className={tone === 'error' ? 'alert error' : 'alert'}
      role={tone === 'error' ? 'alert' : 'status'}
    >
      {message}
    </div>
  )
}

function errorMessage(error: unknown): string | null {
  if (!error) return null
  if (error instanceof ApiError) return error.message
  return (error as Error)?.message || 'Request failed.'
}


export function IntegrationsPage() {
  const [tab, setTab] = useState<Tab>('overview')
  const me = useQuery({
    queryKey: ['integrations-me'],
    queryFn: () => api<CurrentUser>('/api/v1/auth/me'),
  })
  const user = me.data ?? null
  return (
    <>
      <div className="page-header">
        <div>
          <h1>Integrations</h1>
          <p>
            Supplier connector configuration, catalog synchronization and discrepancy review. Reference simulators
            are simulated supplier systems, not live third-party connections.
          </p>
        </div>
      </div>
      <div className="tabs" role="tablist" aria-label="Integration workspace sections">
        {TABS.map(entry => (
          <button
            key={entry.id}
            role="tab"
            id={`tab-${entry.id}`}
            aria-selected={tab === entry.id}
            aria-controls={`panel-${entry.id}`}
            className={tab === entry.id ? 'tab active' : 'tab'}
            onClick={() => setTab(entry.id)}
          >
            {entry.label}
          </button>
        ))}
      </div>
      <div role="tabpanel" id={`panel-${tab}`} aria-labelledby={`tab-${tab}`}>
        {tab === 'overview' && <OverviewPanel user={user} />}
        {tab === 'connections' && <ConnectionsPanel user={user} />}
        {tab === 'synchronizations' && <SynchronizationsPanel user={user} />}
        {tab === 'imports' && <ImportsPanel user={user} />}
        {tab === 'discrepancies' && <DiscrepanciesPanel user={user} />}
        {tab === 'catalog' && <CatalogPanel user={user} />}
      </div>
    </>
  )
}

function OverviewPanel({ user }: { user: CurrentUser | null }) {
  const overview = useQuery({
    queryKey: ['integration-overview'],
    queryFn: () => api<IntegrationOverview>('/api/v1/integrations/overview'),
    refetchInterval: 20000,
  })
  if (overview.isLoading) return <div className="loading" role="status">Loading integration status…</div>
  if (overview.error) return <Notice message={errorMessage(overview.error)} tone="error" />
  const data = overview.data
  if (!data) return null
  return (
    <>
      <div className="metrics" aria-live="polite">
        <div className="metric card">
          <span className="metric-label">Configured connectors</span>
          <strong>{data.connections.total}</strong>
          <small>{data.connections.enabled} enabled</small>
        </div>
        <div className="metric card">
          <span className="metric-label">Connection health</span>
          <strong>{data.connections.healthy}</strong>
          <small>{data.connections.unreachable} unreachable</small>
        </div>
        <div className="metric card">
          <span className="metric-label">Active executions</span>
          <strong>{data.active_executions}</strong>
          <small>{data.queued_jobs} queued</small>
        </div>
        <div className="metric card">
          <span className="metric-label">Pending imports</span>
          <strong>{data.pending_imports}</strong>
          <small>{data.imports.applied ?? 0} applied</small>
        </div>
        <div className="metric card">
          <span className="metric-label">Open discrepancies</span>
          <strong>{data.open_discrepancy_total}</strong>
          <small>{data.open_discrepancies.high ?? 0} high severity</small>
        </div>
        <div className="metric card">
          <span className="metric-label">Executions</span>
          <strong>{data.executions.succeeded ?? 0}</strong>
          <small>{data.executions.failed ?? 0} failed</small>
        </div>
      </div>
      <div className="card">
        <div className="card-header">
          <h2>Recent executions</h2>
          <span className="muted">Last successful run {timestamp(data.last_successful_execution_at)}</span>
        </div>
        {data.recent_executions.length === 0 ? (
          <p className="muted">No synchronization has run yet for this organization.</p>
        ) : (
          <div className="table-scroll" tabIndex={0}>
            <table>
              <thead>
                <tr>
                  <th>Started</th>
                  <th>Trigger</th>
                  <th>Mode</th>
                  <th>Outcome</th>
                  <th>Records</th>
                  <th>Discrepancies</th>
                  <th>Duration</th>
                </tr>
              </thead>
              <tbody>
                {data.recent_executions.map(execution => (
                  <tr key={execution.id}>
                    <td>{timestamp(execution.started_at)}</td>
                    <td>{execution.trigger_type}</td>
                    <td>{execution.mode}</td>
                    <td>
                      <span className={OUTCOME_CLASS[execution.outcome] ?? 'badge'}>
                        {execution.outcome}
                      </span>
                    </td>
                    <td>{execution.records_retrieved}</td>
                    <td>{execution.discrepancy_count}</td>
                    <td>{duration(execution.duration_ms)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {!can(user, 'integration.execute') && (
          <p className="muted">Your role has read-only access to integrations.</p>
        )}
      </div>
    </>
  )
}



function ConnectionsPanel({ user }: { user: CurrentUser | null }) {
  const cache = useQueryClient()
  const [formOpen, setFormOpen] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  const [noticeTone, setNoticeTone] = useState<'info' | 'error'>('info')
  const connections = useQuery({
    queryKey: ['integration-connections'],
    queryFn: () =>
      api<Page<IntegrationConnection>>('/api/v1/integrations/connections?limit=50&offset=0'),
  })
  const test = useMutation({
    mutationFn: (connectionId: string) =>
      api<{ result: string; duration_ms?: number }>(
        `/api/v1/integrations/connections/${connectionId}/test`,
        { method: 'POST' },
      ),
    onSuccess: result => {
      setNoticeTone('info')
      setNotice(`Connectivity verified in ${duration(result.duration_ms ?? null)}.`)
      void cache.invalidateQueries({ queryKey: ['integration-connections'] })
      void cache.invalidateQueries({ queryKey: ['integration-overview'] })
    },
    onError: error => {
      setNoticeTone('error')
      setNotice(errorMessage(error))
      void cache.invalidateQueries({ queryKey: ['integration-connections'] })
    },
  })
  const toggle = useMutation({
    mutationFn: (input: { id: string; enabled: boolean }) =>
      api<IntegrationConnection>(`/api/v1/integrations/connections/${input.id}`, {
        method: 'PATCH',
        body: JSON.stringify({ enabled: input.enabled }),
      }),
    onSuccess: updated => {
      setNoticeTone('info')
      setNotice(`${updated.name ?? 'Connector'} is now ${updated.enabled ? 'enabled' : 'disabled'}.`)
      void cache.invalidateQueries({ queryKey: ['integration-connections'] })
      void cache.invalidateQueries({ queryKey: ['integration-overview'] })
    },
    onError: error => {
      setNoticeTone('error')
      setNotice(errorMessage(error))
    },
  })
  const create = useMutation({
    mutationFn: (payload: Record<string, unknown>) =>
      api<IntegrationConnection>('/api/v1/integrations/connections', {
        method: 'POST',
        body: JSON.stringify(payload),
      }),
    onSuccess: created => {
      setFormOpen(false)
      setNoticeTone('info')
      setNotice(`${created.name ?? 'Connector'} created. Test connectivity before enabling it.`)
      void cache.invalidateQueries({ queryKey: ['integration-connections'] })
      void cache.invalidateQueries({ queryKey: ['integration-overview'] })
    },
    onError: error => {
      setNoticeTone('error')
      setNotice(errorMessage(error))
    },
  })

  return (
    <>
      <Notice message={notice} tone={noticeTone} />
      <div className="card">
        <div className="card-header">
          <h2>Supplier connectors</h2>
          {can(user, 'integration.write') && (
            <button className="button" onClick={() => setFormOpen(!formOpen)}>
              {formOpen ? 'Cancel' : 'New connection'}
            </button>
          )}
        </div>
        {formOpen && can(user, 'integration.write') && (
          <ConnectionForm
            submitting={create.isPending}
            onSubmit={payload => create.mutate(payload)}
          />
        )}
        {connections.isLoading ? (
          <div className="loading" role="status">Loading connectors…</div>
        ) : connections.error ? (
          <Notice message={errorMessage(connections.error)} tone="error" />
        ) : (connections.data?.items.length ?? 0) === 0 ? (
          <p className="muted">No connectors are configured for this organization.</p>
        ) : (
          <ConnectionsTable
            connections={connections.data?.items ?? []}
            user={user}
            onTest={id => test.mutate(id)}
            onToggle={input => toggle.mutate(input)}
            testing={test.isPending}
            toggling={toggle.isPending}
          />
        )}
      </div>
    </>
  )
}



function ConnectionsTable({
  connections,
  user,
  onTest,
  onToggle,
  testing,
  toggling,
}: {
  connections: IntegrationConnection[]
  user: CurrentUser | null
  onTest: (id: string) => void
  onToggle: (input: { id: string; enabled: boolean }) => void
  testing: boolean
  toggling: boolean
}) {
  return (
    <div className="table-scroll" tabIndex={0}>
      <table>
        <thead>
          <tr>
            <th>Name</th>
            <th>Type</th>
            <th>Status</th>
            <th>Health</th>
            <th>Last success</th>
            <th>Schedule</th>
            <th>Actions</th>
          </tr>
        </thead>
        <tbody>
          {connections.map(connection => (
            <tr key={connection.id}>
              <td>
                <strong>{connection.name ?? 'Unnamed connector'}</strong>
                <div className="muted small">
                  {connection.base_url ?? connection.host ?? 'manual upload'}
                  {connection.has_stored_credential ? ' · credential stored' : ''}
                </div>
              </td>
              <td>{CONNECTOR_LABELS[connection.connector_type] ?? connection.connector_type}</td>
              <td>
                <span className={connection.enabled ? 'badge success' : 'badge muted'}>
                  {connection.enabled ? 'Enabled' : 'Disabled'}
                </span>
              </td>
              <td>
                <span
                  className={
                    connection.health_status === 'healthy'
                      ? 'badge success'
                      : connection.health_status === 'unreachable'
                        ? 'badge danger'
                        : 'badge muted'
                  }
                >
                  {connection.health_status}
                </span>
                {connection.last_error_message && (
                  <div className="muted small">{connection.last_error_message}</div>
                )}
              </td>
              <td>{timestamp(connection.last_success_at)}</td>
              <td>
                {connection.schedule_interval_seconds
                  ? `every ${Math.round(connection.schedule_interval_seconds / 60)} min`
                  : 'manual'}
              </td>
              <td>
                <div className="row-actions">
                  {can(user, 'integration.execute') &&
                    connection.connector_type !== 'manual_upload' && (
                      <button
                        className="button secondary"
                        onClick={() => onTest(connection.id)}
                        disabled={testing}
                      >
                        <Wifi size={14} /> Test
                      </button>
                    )}
                  {can(user, 'integration.write') && (
                    <button
                      className="button secondary"
                      onClick={() => onToggle({ id: connection.id, enabled: !connection.enabled })}
                      disabled={toggling}
                    >
                      {connection.enabled ? 'Disable' : 'Enable'}
                    </button>
                  )}
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}



function ConnectionForm({
  submitting,
  onSubmit,
}: {
  submitting: boolean
  onSubmit: (payload: Record<string, unknown>) => void
}) {
  const [connectorType, setConnectorType] = useState<
    'supplier_rest' | 'supplier_sftp' | 'manual_upload'
  >('supplier_rest')
  const [authMethod, setAuthMethod] = useState('bearer')
  const [enabled, setEnabled] = useState(false)
  const [schedule, setSchedule] = useState('')
  const [credential, setCredential] = useState('')
  const [basicUsername, setBasicUsername] = useState('')
  const [error, setError] = useState<string | null>(null)

  const authOptions =
    connectorType === 'supplier_rest'
      ? ['none', 'bearer', 'api_key', 'basic']
      : connectorType === 'supplier_sftp'
        ? ['password', 'private_key']
        : ['none']

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setError(null)
    const data = new FormData(event.currentTarget)
    const text = (name: string) => String(data.get(name) ?? '').trim()
    const payload: Record<string, unknown> = {
      name: text('name'),
      connector_type: connectorType,
      supplier_id: text('supplier_id'),
      enabled,
      auth_method: connectorType === 'manual_upload' ? 'none' : authMethod,
      parser_profile: text('parser_profile') || 'supplier_catalog_v1',
      page_size: Number(text('page_size') || 100),
      request_timeout_seconds: Number(text('request_timeout_seconds') || 30),
      max_retries: Number(text('max_retries') || 3),
    }
    if (connectorType === 'supplier_rest') payload.base_url = text('base_url')
    if (connectorType === 'supplier_sftp') {
      payload.host = text('host')
      payload.port = Number(text('port') || 22)
      payload.remote_directory = text('remote_directory') || '/'
      payload.known_hosts_path = text('known_hosts_path')
      payload.file_patterns = text('file_patterns')
        ? text('file_patterns')
            .split(',')
            .map(pattern => pattern.trim())
            .filter(Boolean)
        : []
      payload.allow_private_network = data.get('allow_private_network') === 'on'
    }
    if (schedule) payload.schedule_interval_seconds = Number(schedule) * 60
    if (credential) {
      payload.credentials =
        authMethod === 'bearer'
          ? { bearer_token: credential }
          : authMethod === 'api_key'
            ? { api_key: credential }
            : authMethod === 'basic'
              ? { basic_username: basicUsername, password: credential }
              : authMethod === 'private_key'
                ? { private_key: credential }
                : { password: credential }
    }
    if (payload.auth_method !== 'none' && !credential) {
      setError('Enter the credential for the selected authentication method.')
      return
    }
    onSubmit(payload)
  }


  return (
    <form className="stack" onSubmit={submit} aria-label="Create integration connection">
      {error && (
        <div className="alert error" role="alert">
          {error}
        </div>
      )}
      <div className="grid-2">
        <label>
          Connector name
          <input name="name" required maxLength={120} placeholder="Alpha REST catalog" />
        </label>
        <label>
          Connector type
          <select
            name="connector_type"
            value={connectorType}
            onChange={event => {
              const value = event.target.value as typeof connectorType
              setConnectorType(value)
              setAuthMethod(
                value === 'supplier_rest'
                  ? 'bearer'
                  : value === 'supplier_sftp'
                    ? 'password'
                    : 'none',
              )
            }}
          >
            <option value="supplier_rest">Supplier REST API</option>
            <option value="supplier_sftp">Supplier SFTP</option>
            <option value="manual_upload">Manual upload</option>
          </select>
        </label>
<LookupField label="Supplier" kind="suppliers" name="supplier_id" required />
        <label>
          Parser profile
          <select name="parser_profile" defaultValue="supplier_catalog_v1">
            <option value="supplier_catalog_v1">supplier_catalog_v1</option>
            <option value="supplier_catalog_eu">supplier_catalog_eu</option>
            <option value="supplier_catalog_us">supplier_catalog_us</option>
          </select>
        </label>
      </div>
      {connectorType === 'supplier_rest' && (
        <label>
          Base URL
          <input name="base_url" type="url" required placeholder="http://supplier-api-sim:4021" />
        </label>
      )}
      {connectorType === 'supplier_sftp' && (
        <div className="grid-2">
          <label>
            SFTP host
            <input name="host" required placeholder="supplier-sftp-sim" />
          </label>
          <label>
            Port
            <input name="port" type="number" min={1} max={65535} defaultValue={22} />
          </label>
          <label>
            Remote directory
            <input name="remote_directory" defaultValue="/" />
          </label>
          <label>
            File patterns
            <input name="file_patterns" defaultValue="*.csv,*.xlsx" />
          </label>
          <label>
            known_hosts path
            <input
              name="known_hosts_path"
              required
              placeholder="/var/lib/tradeflow/integrations/sim-ssh/known_hosts"
            />
          </label>
          <label className="checkbox">
            <input name="allow_private_network" type="checkbox" /> Local reference simulator host
          </label>
        </div>
      )}
      {connectorType !== 'manual_upload' && (
        <div className="grid-2">
          <label>
            Authentication
            <select
              name="auth_method"
              value={authMethod}
              onChange={event => setAuthMethod(event.target.value)}
            >
              {authOptions.map(option => (
                <option key={option} value={option}>
                  {option}
                </option>
              ))}
            </select>
          </label>
          {authMethod !== 'none' && (
            <label>
              {authMethod === 'basic'
                ? 'Password'
                : authMethod === 'private_key'
                  ? 'Private key'
                  : 'Credential'}
              <input
                name="credential"
                type="password"
                autoComplete="new-password"
                value={credential}
                onChange={event => setCredential(event.target.value)}
              />
            </label>
          )}
          {authMethod === 'basic' && (
            <label>
              Basic username
              <input value={basicUsername} onChange={event => setBasicUsername(event.target.value)} />
            </label>
          )}
          <label>
            Request timeout (s)
            <input name="request_timeout_seconds" type="number" min={1} max={300} defaultValue={30} />
          </label>
          <label>
            Max retries
            <input name="max_retries" type="number" min={0} max={10} defaultValue={3} />
          </label>
          <label>
            Page size
            <input name="page_size" type="number" min={1} max={1000} defaultValue={100} />
          </label>
        </div>
      )}
      <div className="grid-2">
        <label>
          Schedule (minutes, blank for manual)
          <input
            type="number"
            min={1}
            max={10080}
            value={schedule}
            onChange={event => setSchedule(event.target.value)}
          />
        </label>
        <label className="checkbox">
          <input
            type="checkbox"
            checked={enabled}
            onChange={event => setEnabled(event.target.checked)}
          />{' '}
          Enable after saving
        </label>
      </div>
      <p className="muted small">
        Credentials are encrypted at rest and never returned to the browser. Values are only sent when you
        save.
      </p>
      <div className="row-actions">
        <button className="button" type="submit" disabled={submitting}>
          {submitting ? 'Saving…' : 'Create connection'}
        </button>
      </div>
    </form>
  )
}



function SynchronizationsPanel({ user }: { user: CurrentUser | null }) {
  const cache = useQueryClient()
  const [notice, setNotice] = useState<string | null>(null)
  const [tone, setTone] = useState<'info' | 'error'>('info')
  const [selected, setSelected] = useState<string | null>(null)
  const executions = useQuery({
    queryKey: ['integration-executions'],
    queryFn: () =>
      api<Page<IntegrationExecution>>(
        url('/api/v1/integrations/executions', { limit: 25, offset: 0, sort: '-started_at' }),
      ),
    refetchInterval: 10000,
  })
  const connections = useQuery({
    queryKey: ['integration-connections'],
    queryFn: () =>
      api<Page<IntegrationConnection>>('/api/v1/integrations/connections?limit=50&offset=0'),
  })
  const detail = useQuery({
    queryKey: ['integration-execution', selected],
    queryFn: () => api<IntegrationExecution>(`/api/v1/integrations/executions/${selected}`),
    enabled: !!selected,
  })
  const start = useMutation({
    mutationFn: (input: { id: string; mode: string }) =>
      api<{ job_id: string }>(`/api/v1/integrations/connections/${input.id}/synchronizations`, {
        method: 'POST',
        body: JSON.stringify({ mode: input.mode }),
      }),
    onSuccess: () => {
      setTone('info')
      setNotice('Synchronization queued. The worker executes it through the shared pipeline.')
      void cache.invalidateQueries({ queryKey: ['integration-executions'] })
      void cache.invalidateQueries({ queryKey: ['integration-overview'] })
    },
    onError: error => {
      setTone('error')
      setNotice(errorMessage(error))
    },
  })
  const retry = useMutation({
    mutationFn: (executionId: string) =>
      api<{ job_id: string }>(`/api/v1/integrations/executions/${executionId}/retry`, {
        method: 'POST',
      }),
    onSuccess: () => {
      setTone('info')
      setNotice('Retry queued for the failed execution.')
      void cache.invalidateQueries({ queryKey: ['integration-executions'] })
    },
    onError: error => {
      setTone('error')
      setNotice(errorMessage(error))
    },
  })
  const runnable = (connections.data?.items ?? []).filter(
    connection => connection.enabled && connection.connector_type !== 'manual_upload',
  )

  return (
    <>
      <Notice message={notice} tone={tone} />
      {can(user, 'integration.execute') && (
        <div className="card">
          <div className="card-header">
            <h2>Start a synchronization</h2>
          </div>
          {runnable.length === 0 ? (
            <p className="muted">Enable a REST or SFTP connector to start a synchronization.</p>
          ) : (
            <div className="row-actions">
              {runnable.map(connection => (
                <span key={connection.id} className="inline-group">
                  <button
                    className="button"
                    onClick={() => start.mutate({ id: connection.id, mode: 'incremental' })}
                    disabled={start.isPending}
                  >
                    <Play size={14} /> {connection.name ?? 'Connector'}
                  </button>
                  <button
                    className="button secondary"
                    onClick={() => start.mutate({ id: connection.id, mode: 'full' })}
                    disabled={start.isPending}
                  >
                    Full snapshot
                  </button>
                </span>
              ))}
            </div>
          )}
        </div>
      )}
      <div className="card">
        <div className="card-header">
          <h2>Execution history</h2>
          <span className="muted">Auto-refreshes every 10 seconds</span>
        </div>
        {executions.isLoading ? (
          <div className="loading" role="status">Loading executions…</div>
        ) : (executions.data?.items.length ?? 0) === 0 ? (
          <p className="muted">No executions recorded.</p>
        ) : (
          <ExecutionsTable
            executions={executions.data?.items ?? []}
            user={user}
            onSelect={setSelected}
            onRetry={id => retry.mutate(id)}
            retrying={retry.isPending}
          />
        )}
      </div>
      {selected && detail.data && (
        <ExecutionDetail execution={detail.data} onClose={() => setSelected(null)} />
      )}
    </>
  )
}



function ExecutionsTable({
  executions,
  user,
  onSelect,
  onRetry,
  retrying,
}: {
  executions: IntegrationExecution[]
  user: CurrentUser | null
  onSelect: (id: string) => void
  onRetry: (id: string) => void
  retrying: boolean
}) {
  return (
    <div className="table-scroll" tabIndex={0}>
      <table>
        <thead>
          <tr>
            <th>Started</th>
            <th>Trigger</th>
            <th>Mode</th>
            <th>Outcome</th>
            <th>Retrieved</th>
            <th>Applied</th>
            <th>Discrepancies</th>
            <th>Duration</th>
            <th>Actions</th>
          </tr>
        </thead>
        <tbody>
          {executions.map(execution => (
            <tr key={execution.id}>
              <td>{timestamp(execution.started_at)}</td>
              <td>{execution.trigger_type}</td>
              <td>{execution.mode}</td>
              <td>
                <span className={OUTCOME_CLASS[execution.outcome] ?? 'badge'}>
                  {execution.outcome}
                </span>
                {execution.error_code && <div className="muted small">{execution.error_code}</div>}
              </td>
              <td>{execution.records_retrieved}</td>
              <td>{execution.records_inserted + execution.records_updated}</td>
              <td>{execution.discrepancy_count}</td>
              <td>{duration(execution.duration_ms)}</td>
              <td>
                <div className="row-actions">
                  <button className="button secondary" onClick={() => onSelect(execution.id)}>
                    Details
                  </button>
                  {can(user, 'integration.execute') &&
                    (execution.outcome === 'failed' || execution.outcome === 'cancelled') && (
                      <button
                        className="button secondary"
                        onClick={() => onRetry(execution.id)}
                        disabled={retrying}
                      >
                        <RefreshCw size={14} /> Retry
                      </button>
                    )}
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function ExecutionDetail({
  execution,
  onClose,
}: {
  execution: IntegrationExecution
  onClose: () => void
}) {
  return (
    <div className="card">
      <div className="card-header">
        <h2>Execution detail</h2>
        <button className="button secondary" onClick={onClose}>
          Close
        </button>
      </div>
      <dl className="detail-grid">
        <div>
          <dt>Outcome</dt>
          <dd>{execution.outcome}</dd>
        </div>
        <div>
          <dt>Source</dt>
          <dd>{execution.source_reference ?? '—'}</dd>
        </div>
        <div>
          <dt>Requests / pages</dt>
          <dd>
            {execution.request_count} / {execution.page_count}
          </dd>
        </div>
        <div>
          <dt>Cursor</dt>
          <dd>
            {execution.cursor_before ?? '—'} → {execution.cursor_after ?? '—'}
          </dd>
        </div>
      </dl>
      {execution.error_message && (
        <div className="alert error" role="alert">
          {execution.error_code}: {execution.error_message}
        </div>
      )}
      <h3>Timeline</h3>
      <ol className="timeline">
        {(execution.events ?? []).map(event => (
          <li key={event.sequence} className={`timeline-item ${event.level}`}>
            <span>{event.stage}</span> {event.message}
            <small className="muted"> {timestamp(event.occurred_at)}</small>
          </li>
        ))}
      </ol>
    </div>
  )
}



function ImportsPanel({ user }: { user: CurrentUser | null }) {
  const cache = useQueryClient()
  const [notice, setNotice] = useState<string | null>(null)
  const [tone, setTone] = useState<'info' | 'error'>('info')
  const [selected, setSelected] = useState<string | null>(null)
  const batches = useQuery({
    queryKey: ['integration-imports'],
    queryFn: () =>
      api<Page<ImportBatchView>>(url('/api/v1/integrations/imports', { limit: 25, offset: 0 })),
  })
  const detail = useQuery({
    queryKey: ['integration-import', selected],
    queryFn: () => api<ImportBatchView>(`/api/v1/integrations/imports/${selected}`),
    enabled: !!selected,
  })
  const upload = useMutation({
    mutationFn: async (input: { file: File; supplierId: string; mode: string }) => {
      const data = new FormData()
      data.append('file', input.file)
      data.append('supplier_id', input.supplierId)
      data.append('mode', input.mode)
      return api<ImportBatchView>('/api/v1/integrations/imports/upload', {
        method: 'POST',
        body: data,
      })
    },
    onSuccess: batch => {
      setTone('info')
      setNotice(
        batch.status === 'cancelled'
          ? 'Duplicate source file detected; nothing was staged.'
          : `Upload staged: ${batch.total_records} records, ${batch.invalid_records} rejected.`,
      )
      setSelected(batch.id)
      void cache.invalidateQueries({ queryKey: ['integration-imports'] })
      void cache.invalidateQueries({ queryKey: ['integration-overview'] })
    },
    onError: error => {
      setTone('error')
      setNotice(errorMessage(error))
    },
  })
  const apply = useMutation({
    mutationFn: (batchId: string) =>
      api<{ status: string; inserted: number; updated: number }>(
        `/api/v1/integrations/imports/${batchId}/apply`,
        { method: 'POST' },
      ),
    onSuccess: result => {
      setTone('info')
      setNotice(`Import ${result.status}: ${result.inserted} inserted, ${result.updated} updated.`)
      void cache.invalidateQueries({ queryKey: ['integration-imports'] })
      void cache.invalidateQueries({ queryKey: ['integration-overview'] })
    },
    onError: error => {
      setTone('error')
      setNotice(errorMessage(error))
    },
  })

  function submitUpload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    const file = data.get('file')
    const supplierId = String(data.get('supplier_id') ?? '')
    if (!(file instanceof File) || file.size === 0) {
      setTone('error')
      setNotice('Choose a CSV or XLSX file to upload.')
      return
    }
    if (!supplierId) {
      setTone('error')
      setNotice('Select the supplier this catalog belongs to.')
      return
    }
    upload.mutate({ file, supplierId, mode: String(data.get('mode') ?? 'full') })
  }

  return (
    <>
      <Notice message={notice} tone={tone} />
      {can(user, 'integration.import.approve') && (
        <UploadForm
          submitting={upload.isPending}
          onSubmit={submitUpload}
        />
      )}
      <div className="card">
        <div className="card-header">
          <h2>Import batches</h2>
        </div>
        {batches.isLoading ? (
          <div className="loading" role="status">Loading imports…</div>
        ) : (batches.data?.items.length ?? 0) === 0 ? (
          <p className="muted">No catalog import has been staged.</p>
        ) : (
          <BatchesTable
            batches={batches.data?.items ?? []}
            user={user}
            onPreview={setSelected}
            onApply={id => apply.mutate(id)}
            applying={apply.isPending}
          />
        )}
      </div>
      {selected && detail.data && (
        <ImportPreview batch={detail.data} onClose={() => setSelected(null)} />
      )}
    </>
  )
}



function UploadForm({
  submitting,
  onSubmit,
}: {
  submitting: boolean
  onSubmit: (event: FormEvent<HTMLFormElement>) => void
}) {
  return (
    <div className="card">
      <div className="card-header">
        <h2>Upload a supplier catalog</h2>
      </div>
      <form className="stack" onSubmit={onSubmit} aria-label="Upload supplier catalog">
        <div className="grid-2">
          <label>
            CSV or XLSX file
            <input name="file" type="file" accept=".csv,.xlsx,.xlsm" required />
          </label>
<LookupField label="Supplier" kind="suppliers" name="supplier_id" required />
          <label>
            Synchronization mode
            <select name="mode" defaultValue="full">
              <option value="full">Full snapshot</option>
              <option value="incremental">Incremental</option>
            </select>
          </label>
        </div>
        <p className="muted small">
          Uploads use the same staging, validation and reconciliation pipeline as API and SFTP imports.
        </p>
        <div className="row-actions">
          <button className="button" type="submit" disabled={submitting}>
            <Upload size={14} /> {submitting ? 'Uploading…' : 'Stage upload'}
          </button>
        </div>
      </form>
    </div>
  )
}

function BatchesTable({
  batches,
  user,
  onPreview,
  onApply,
  applying,
}: {
  batches: ImportBatchView[]
  user: CurrentUser | null
  onPreview: (id: string) => void
  onApply: (id: string) => void
  applying: boolean
}) {
  return (
    <div className="table-scroll" tabIndex={0}>
      <table>
        <thead>
          <tr>
            <th>Created</th>
            <th>Source</th>
            <th>Status</th>
            <th>Records</th>
            <th>Rejected</th>
            <th>Discrepancies</th>
            <th>Applied</th>
            <th>Actions</th>
          </tr>
        </thead>
        <tbody>
          {batches.map(batch => (
            <tr key={batch.id}>
              <td>{timestamp(batch.created_at)}</td>
              <td>{batch.source_type}</td>
              <td>
                <span
                  className={
                    batch.status === 'failed'
                      ? 'badge danger'
                      : batch.status === 'applied'
                        ? 'badge success'
                        : 'badge'
                  }
                >
                  {batch.status}
                </span>
                {batch.error_code && <div className="muted small">{batch.error_code}</div>}
              </td>
              <td>
                {batch.valid_records}/{batch.total_records}
              </td>
              <td>{batch.invalid_records}</td>
              <td>{batch.discrepancy_count}</td>
              <td>{timestamp(batch.applied_at)}</td>
              <td>
                <div className="row-actions">
                  <button className="button secondary" onClick={() => onPreview(batch.id)}>
                    Preview
                  </button>
                  {can(user, 'integration.import.approve') &&
                    ['ready_to_apply', 'review_required'].includes(batch.status) && (
                      <button className="button" onClick={() => onApply(batch.id)} disabled={applying}>
                        Apply
                      </button>
                    )}
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}



function ImportPreview({ batch, onClose }: { batch: ImportBatchView; onClose: () => void }) {
  const counts = batch.preview?.counts ?? {}
  const issues = batch.preview?.issues ?? []
  const sample = batch.preview?.sample ?? []
  return (
    <div className="card">
      <div className="card-header">
        <h2>Import preview</h2>
        <button className="button secondary" onClick={onClose}>
          Close
        </button>
      </div>
      <dl className="detail-grid">
        <div>
          <dt>Status</dt>
          <dd>{batch.status}</dd>
        </div>
        <div>
          <dt>Parser profile</dt>
          <dd>{batch.parser_profile}</dd>
        </div>
        <div>
          <dt>Mode</dt>
          <dd>{batch.mode}</dd>
        </div>
        <div>
          <dt>Duplicate of</dt>
          <dd>{batch.duplicate_of_id ?? '—'}</dd>
        </div>
      </dl>
      <ul className="chip-row" aria-label="Proposed change counts">
        {Object.entries(counts).length === 0 ? (
          <li className="muted">No staged records.</li>
        ) : (
          Object.entries(counts).map(([outcome, count]) => (
            <li key={outcome} className="chip">
              {outcome}: <strong>{count}</strong>
            </li>
          ))
        )}
      </ul>
      {issues.length > 0 && (
        <>
          <h3>
            <AlertTriangle size={16} /> Validation issues
          </h3>
          <div className="table-scroll" tabIndex={0}>
            <table>
              <thead>
                <tr>
                  <th>Rule</th>
                  <th>Severity</th>
                  <th>Field</th>
                  <th>Message</th>
                </tr>
              </thead>
              <tbody>
                {issues.slice(0, 50).map((issue, index) => (
                  <tr key={`${issue.rule_id}-${index}`}>
                    <td>{issue.rule_id}</td>
                    <td>{issue.severity}</td>
                    <td>{issue.field_name ?? '—'}</td>
                    <td>{issue.message}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
      {sample.length > 0 && (
        <>
          <h3>Proposed changes</h3>
          <div className="table-scroll" tabIndex={0}>
            <table>
              <thead>
                <tr>
                  <th>Row</th>
                  <th>Supplier SKU</th>
                  <th>Outcome</th>
                  <th>Changes</th>
                </tr>
              </thead>
              <tbody>
                {sample.slice(0, 50).map(row => (
                  <tr key={`${row.row_number}-${row.supplier_sku ?? 'none'}`}>
                    <td>{row.row_number}</td>
                    <td>{row.supplier_sku ?? '—'}</td>
                    <td>{row.outcome}</td>
                    <td>
                      {row.changes.length === 0
                        ? '—'
                        : row.changes
                            .map(change => `${change.field}: ${String(change.from)} → ${String(change.to)}`)
                            .join('; ')}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  )
}



function DiscrepanciesPanel({ user }: { user: CurrentUser | null }) {
  const cache = useQueryClient()
  const [severity, setSeverity] = useState('')
  const [status, setStatus] = useState('open')
  const [notice, setNotice] = useState<string | null>(null)
  const [tone, setTone] = useState<'info' | 'error'>('info')
  const [resolving, setResolving] = useState<DiscrepancyView | null>(null)
  const list = useQuery({
    queryKey: ['integration-discrepancies', severity, status],
    queryFn: () =>
      api<Page<DiscrepancyView>>(
        url('/api/v1/integrations/discrepancies', { limit: 50, offset: 0, severity, status }),
      ),
  })
  const resolve = useMutation({
    mutationFn: (input: { id: string; action: string; comment: string }) =>
      api<DiscrepancyView>(`/api/v1/integrations/discrepancies/${input.id}/resolve`, {
        method: 'POST',
        body: JSON.stringify({ action: input.action, comment: input.comment || null }),
      }),
    onSuccess: updated => {
      setTone('info')
      setNotice(`Discrepancy ${updated.category} marked ${updated.status}.`)
      setResolving(null)
      void cache.invalidateQueries({ queryKey: ['integration-discrepancies'] })
      void cache.invalidateQueries({ queryKey: ['integration-overview'] })
    },
    onError: error => {
      setTone('error')
      setNotice(errorMessage(error))
    },
  })

  return (
    <>
      <Notice message={notice} tone={tone} />
      <div className="card">
        <div className="card-header">
          <h2>Supplier discrepancies</h2>
        </div>
        <div className="filters">
          <label>
            Severity
            <select value={severity} onChange={event => setSeverity(event.target.value)}>
              <option value="">All</option>
              <option value="high">High</option>
              <option value="medium">Medium</option>
              <option value="low">Low</option>
              <option value="info">Info</option>
            </select>
          </label>
          <label>
            Status
            <select value={status} onChange={event => setStatus(event.target.value)}>
              <option value="open">Open</option>
              <option value="resolved">Resolved</option>
              <option value="dismissed">Dismissed</option>
              <option value="">All</option>
            </select>
          </label>
        </div>
        {list.isLoading ? (
          <div className="loading" role="status">Loading discrepancies…</div>
        ) : (list.data?.items.length ?? 0) === 0 ? (
          <p className="muted">No discrepancies match the selected filters.</p>
        ) : (
          <DiscrepancyTable
            items={list.data?.items ?? []}
            user={user}
            onResolve={setResolving}
          />
        )}
      </div>
      {resolving && (
        <ResolutionForm
          discrepancy={resolving}
          submitting={resolve.isPending}
          onCancel={() => setResolving(null)}
          onSubmit={(action, comment) => resolve.mutate({ id: resolving.id, action, comment })}
        />
      )}
    </>
  )
}



function DiscrepancyTable({
  items,
  user,
  onResolve,
}: {
  items: DiscrepancyView[]
  user: CurrentUser | null
  onResolve: (discrepancy: DiscrepancyView) => void
}) {
  return (
    <div className="table-scroll" tabIndex={0}>
      <table>
        <thead>
          <tr>
            <th>Detected</th>
            <th>Supplier SKU</th>
            <th>Category</th>
            <th>Severity</th>
            <th>Original</th>
            <th>Proposed</th>
            <th>Status</th>
            <th>Actions</th>
          </tr>
        </thead>
        <tbody>
          {items.map(discrepancy => (
            <tr key={discrepancy.id}>
              <td>{timestamp(discrepancy.detected_at)}</td>
              <td>{discrepancy.supplier_sku ?? '—'}</td>
              <td>{discrepancy.category}</td>
              <td>
                <span className={discrepancy.severity === 'high' ? 'badge danger' : 'badge'}>
                  {discrepancy.severity}
                </span>
              </td>
              <td className="mono small">{JSON.stringify(discrepancy.original_value)}</td>
              <td className="mono small">{JSON.stringify(discrepancy.proposed_value)}</td>
              <td>
                {discrepancy.status}
                {discrepancy.review_comment && (
                  <div className="muted small">{discrepancy.review_comment}</div>
                )}
              </td>
              <td>
                {can(user, 'integration.discrepancy.resolve') && discrepancy.status === 'open' && (
                  <button className="button secondary" onClick={() => onResolve(discrepancy)}>
                    Resolve
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function ResolutionForm({
  discrepancy,
  submitting,
  onCancel,
  onSubmit,
}: {
  discrepancy: DiscrepancyView
  submitting: boolean
  onCancel: () => void
  onSubmit: (action: string, comment: string) => void
}) {
  const [action, setAction] = useState('accept')
  const [comment, setComment] = useState('')
  return (
    <form
      className="card stack"
      aria-label="Resolve discrepancy"
      onSubmit={event => {
        event.preventDefault()
        onSubmit(action, comment)
      }}
    >
      <div className="card-header">
        <h2>Resolve {discrepancy.category}</h2>
        <button type="button" className="button secondary" onClick={onCancel}>
          Cancel
        </button>
      </div>
      <dl className="detail-grid">
        <div>
          <dt>Supplier SKU</dt>
          <dd>{discrepancy.supplier_sku ?? '—'}</dd>
        </div>
        <div>
          <dt>Severity</dt>
          <dd>{discrepancy.severity}</dd>
        </div>
        <div>
          <dt>Original value</dt>
          <dd className="mono small">{JSON.stringify(discrepancy.original_value)}</dd>
        </div>
        <div>
          <dt>Proposed value</dt>
          <dd className="mono small">{JSON.stringify(discrepancy.proposed_value)}</dd>
        </div>
      </dl>
      <label>
        Resolution
        <select value={action} onChange={event => setAction(event.target.value)}>
          <option value="accept">Accept supplier value</option>
          <option value="reject">Reject supplier value</option>
          <option value="dismiss">Dismiss without change</option>
        </select>
      </label>
      <label>
        Review comment
        <textarea
          value={comment}
          onChange={event => setComment(event.target.value)}
          rows={3}
          maxLength={500}
          required={action !== 'dismiss'}
        />
      </label>
      <div className="row-actions">
        <button
          className="button"
          type="submit"
          disabled={submitting || (action !== 'dismiss' && comment.trim().length === 0)}
        >
          {submitting ? 'Saving…' : 'Record resolution'}
        </button>
      </div>
    </form>
  )
}



function CatalogPanel({ user }: { user: CurrentUser | null }) {
  const [supplierId, setSupplierId] = useState('')
  const [expanded, setExpanded] = useState<string | null>(null)
  const firstSupplier = useQuery({
    queryKey: ['lookup', 'suppliers', ''],
    queryFn: () =>
      api<{ items: Array<{ id: string }> }>('/api/v1/procurement/lookups/suppliers?limit=1'),
    select: data => data.items[0]?.id ?? '',
  })
  const effectiveSupplier = supplierId || firstSupplier.data || ''
  const catalog = useQuery({
    queryKey: ['integration-supplier-catalog', effectiveSupplier],
    queryFn: () =>
      api<{ items: SupplierCatalogItem[]; total: number; connection: IntegrationConnection | null }>(
        url(`/api/v1/integrations/suppliers/${effectiveSupplier}/catalog`, {
          limit: 50,
          offset: 0,
        }),
      ),
    enabled: !!effectiveSupplier,
  })
  const history = useQuery({
    queryKey: ['integration-price-history', expanded],
    queryFn: () =>
      api<{
        supplier_sku: string
        revisions: Array<{
          amount: string
          currency_code: string
          minimum_order_quantity: string
          lead_days: number
          valid_from: string
          valid_to: string | null
          recorded_at: string
        }>
      }>(url('/api/v1/integrations/price-history', { supplier_product_id: expanded ?? '' })),
    enabled: !!expanded,
  })

  return (
    <>
      <div className="card">
        <div className="card-header">
          <h2>Supplier catalog state</h2>
          <div className="inline-label">
            <SearchSelect
              label="Supplier"
              kind="suppliers"
              value={effectiveSupplier}
              onChange={next => setSupplierId(next)}
            />
          </div>
        </div>
        {catalog.data?.connection ? (
          <p className="muted">
            Source connector: {catalog.data.connection.name ?? 'unnamed'} ·{' '}
            {CONNECTOR_LABELS[catalog.data.connection.connector_type] ?? ''} · last synchronized{' '}
            {timestamp(catalog.data.connection.last_success_at)}
          </p>
        ) : (
          <p className="muted">No connector is linked to this supplier yet.</p>
        )}
        {catalog.isLoading ? (
          <div className="loading" role="status">Loading supplier catalog…</div>
        ) : (catalog.data?.items.length ?? 0) === 0 ? (
          <p className="muted">No supplier products are mapped for this supplier.</p>
        ) : (
          <CatalogTable
            items={catalog.data?.items ?? []}
            expanded={expanded}
            onToggle={id => setExpanded(expanded === id ? null : id)}
          />
        )}
        {!can(user, 'integration.read') && (
          <p className="muted">Integration read permission is required to view supplier catalog data.</p>
        )}
      </div>
      {expanded && history.data && (
        <PriceHistoryCard data={history.data} onClose={() => setExpanded(null)} />
      )}
    </>
  )
}



function CatalogTable({
  items,
  expanded,
  onToggle,
}: {
  items: SupplierCatalogItem[]
  expanded: string | null
  onToggle: (id: string) => void
}) {
  return (
    <div className="table-scroll" tabIndex={0}>
      <table>
        <thead>
          <tr>
            <th>Supplier SKU</th>
            <th>Internal SKU</th>
            <th>Description</th>
            <th>Unit price</th>
            <th>Currency</th>
            <th>Lead time</th>
            <th>MOQ</th>
            <th>Status</th>
            <th>Actions</th>
          </tr>
        </thead>
        <tbody>
          {items.map(item => (
            <tr key={item.supplier_product_id}>
              <td>{item.supplier_sku}</td>
              <td>{item.internal_sku}</td>
              <td>{item.description}</td>
              <td>{item.amount ?? '—'}</td>
              <td>{item.currency_code ?? '—'}</td>
              <td>{item.lead_days === null ? '—' : `${item.lead_days} days`}</td>
              <td>{item.minimum_order_quantity ?? '—'}</td>
              <td>
                <span className={item.active ? 'badge success' : 'badge muted'}>
                  {item.active ? 'Active' : 'Inactive'}
                </span>
              </td>
              <td>
                <button
                  className="button secondary"
                  onClick={() => onToggle(item.supplier_product_id)}
                  aria-expanded={expanded === item.supplier_product_id}
                >
                  <History size={14} /> History
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function PriceHistoryCard({
  data,
  onClose,
}: {
  data: {
    supplier_sku: string
    revisions: Array<{
      amount: string
      currency_code: string
      minimum_order_quantity: string
      lead_days: number
      valid_from: string
      valid_to: string | null
      recorded_at: string
    }>
  }
  onClose: () => void
}) {
  return (
    <div className="card">
      <div className="card-header">
        <h2>
          <Cable size={16} /> Price history · {data.supplier_sku}
        </h2>
        <button className="button secondary" onClick={onClose}>
          Close
        </button>
      </div>
      <div className="table-scroll" tabIndex={0}>
        <table>
          <thead>
            <tr>
              <th>Valid from</th>
              <th>Valid to</th>
              <th>Unit price</th>
              <th>Currency</th>
              <th>Lead time</th>
              <th>MOQ</th>
              <th>Recorded</th>
            </tr>
          </thead>
          <tbody>
            {data.revisions.map(revision => (
              <tr key={`${revision.valid_from}-${revision.amount}`}>
                <td>{revision.valid_from}</td>
                <td>{revision.valid_to ?? 'open'}</td>
                <td>{revision.amount}</td>
                <td>{revision.currency_code}</td>
                <td>{revision.lead_days} days</td>
                <td>{revision.minimum_order_quantity}</td>
                <td>{timestamp(revision.recorded_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

