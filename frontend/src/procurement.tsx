import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, CheckCircle2, Coins, RefreshCw, Send, ShieldCheck } from 'lucide-react'
import { api, ApiError, type CurrentUser } from './api'
import { NewOrderPanel, OrderActionsPanel, OrderEvidencePanel, ReconciliationPanel, RequestsPanel } from './procurement-workflows'

interface Overview {
  purchase_requests: number
  submitted_requests: number
  draft_orders: number
  pending_approvals: number
  approved_orders: number
  awaiting_confirmation: number
  confirmed_orders: number
  partially_confirmed_orders: number
  open_discrepancies: number
  failed_synchronizations: number
  totals_by_currency: Array<{ currency: string; total: string }>
  base_currency: string
}

interface OrderRow {
  id: string
  order_number: string
  status: string
  revision: number
  supplier_id: string
  currency_code: string
  total_amount: string
  order_date: string
}

interface OrderDetail extends OrderRow {
  subtotal: string
  discount_total: string
  charges_total: string
  base_currency: string | null
  normalized_total: string | null
  fx_rate_to_base: string | null
  payment_terms: string | null
  incoterms: string | null
  shipping_destination: string | null
  lines: Array<{ id: string; line_number: number; internal_sku: string | null; supplier_sku: string | null; description: string; quantity: string; uom: string; unit_price: string; discount_amount: string; line_amount: string }>
}

interface ApprovalRow {
  id: string
  order_id: string
  order_number: string | null
  currency_code: string | null
  total_amount: string | null
  normalized_total: string | null
  base_currency: string | null
  policy: string | null
  required_role: string | null
  required_approvals: number
  approvals_count: number
}

interface DiscrepancyRow {
  id: string
  order_id: string
  category: string
  severity: string
  status: string
  supplier_sku: string | null
  original_value: Record<string, unknown>
  confirmed_value: Record<string, unknown>
  difference_amount: string | null
  currency_code: string | null
  requires_reapproval: boolean
}

interface RatesResponse {
  rates: Array<{ base: string; quote: string; rate: string; effective_date: string; source: string }>
  imports: Array<{ provider: string; effective_date: string; status: string; rate_count: number; retrieval_mode: string; retrieved_at: string; metadata: Record<string, unknown> }>
  providers: Array<{ name: string; kind: string; description: string; production_use: boolean | string }>
}

const tabs = ['Overview', 'Requests', 'Orders', 'Approvals', 'Discrepancies', 'Reconciliation', 'Currency'] as const
type Tab = (typeof tabs)[number]

const can = (user: CurrentUser | null, permission: string) => Boolean(user?.permissions.includes(permission))

function Header({ title, subtitle }: { title: string; subtitle: string }) {
  return (
    <div className="page-head">
      <div>
        <h1>{title}</h1>
        <p>{subtitle}</p>
      </div>
    </div>
  )
}

export function ProcurementPage({ user }: { user: CurrentUser | null }) {
  const [tab, setTab] = useState<Tab>('Overview')
  const [selected, setSelected] = useState<string | null>(null)
  const [convertRequest, setConvertRequest] = useState<string | null>(null)
  return (
    <>
      <Header title="Procurement" subtitle="Purchase requests, approvals, supplier routing, ERP synchronisation and currency reconciliation" />
      <div className="card">
        <div role="tablist" aria-label="Procurement sections" className="tab-row">
          {tabs.map(value => (
            <button
              key={value}
              role="tab"
              aria-selected={tab === value}
              aria-controls={`procurement-panel-${value}`}
              id={`procurement-tab-${value}`}
              className={tab === value ? 'tab active' : 'tab'}
              onClick={() => setTab(value)}
            >
              {value}
            </button>
          ))}
        </div>
      </div>
      <div id={`procurement-panel-${tab}`} role="tabpanel" aria-labelledby={`procurement-tab-${tab}`}>
        {tab === 'Overview' && <OverviewPanel />}
        {tab === 'Requests' && <RequestsPanel user={user} onConvert={requestId => { setConvertRequest(requestId); setTab('Orders') }} />}
        {tab === 'Orders' && <OrdersPanel user={user} selected={selected} setSelected={setSelected} convertRequest={convertRequest} />}
        {tab === 'Approvals' && <ApprovalsPanel user={user} />}
        {tab === 'Discrepancies' && <DiscrepanciesPanel user={user} />}
        {tab === 'Reconciliation' && <ReconciliationPanel user={user} />}
        {tab === 'Currency' && <CurrencyPanel user={user} />}
      </div>
    </>
  )
}

function OverviewPanel() {
  const overview = useQuery({ queryKey: ['procurement-overview'], queryFn: () => api<Overview>('/api/v1/procurement/overview') })
  if (overview.isLoading) return <div className="card state-page" role="status">Loading procurement metrics…</div>
  if (overview.error) return <div className="card state-page" role="alert">Procurement metrics could not be loaded.</div>
  const data = overview.data as Overview
  const metrics: Array<[string, number, string]> = [
    ['Purchase requests', data.purchase_requests, 'Requests recorded'],
    ['Draft orders', data.draft_orders, 'Editable drafts'],
    ['Pending approvals', data.pending_approvals, 'Awaiting a decision'],
    ['Approved orders', data.approved_orders, 'Ready for routing'],
    ['Awaiting confirmation', data.awaiting_confirmation, 'Routed to suppliers'],
    ['Confirmed orders', data.confirmed_orders, 'Supplier confirmed'],
    ['Open discrepancies', data.open_discrepancies, 'Require review'],
    ['Failed synchronizations', data.failed_synchronizations, 'ERP export failures'],
  ]
  return (
    <>
      <div className="metric-grid">
        {metrics.map(([label, value, hint]) => (
          <div className="card metric" key={label}>
            <span>{label}</span>
            <strong>{value}</strong>
            <small>{hint}</small>
          </div>
        ))}
      </div>
      <div className="card">
        <h2>Procurement totals by currency</h2>
        <p className="muted">Currencies are reported separately; normalised values use {data.base_currency} and the rate recorded at approval.</p>
        <div className="table-scroll" tabIndex={0}>
          <table className="data-table">
            <caption>Totals by order currency</caption>
            <thead>
              <tr><th scope="col">Currency</th><th scope="col">Committed total</th></tr>
            </thead>
            <tbody>
              {data.totals_by_currency.length === 0 && <tr><td colSpan={2}>No purchase orders recorded yet.</td></tr>}
              {data.totals_by_currency.map(row => (
                <tr key={row.currency}><td>{row.currency}</td><td className="numeric">{row.total}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </>
  )
}

function OrdersPanel({ user, selected, setSelected, convertRequest }: { user: CurrentUser | null; selected: string | null; setSelected: (value: string | null) => void; convertRequest?: string | null }) {
  const [status, setStatus] = useState('')
  const [currency, setCurrency] = useState('')
  const [search, setSearch] = useState('')
  const orders = useQuery({
    queryKey: ['procurement-orders', status, currency, search],
    queryFn: () => api<{ items: OrderRow[]; total: number }>(`/api/v1/procurement/purchase-orders?limit=25${status ? `&status=${status}` : ''}${currency ? `&currency=${currency}` : ''}${search ? `&search=${encodeURIComponent(search)}` : ''}`),
  })
  return (
    <>
      <div className="card">
        <div className="filters">
          <label>
            <span>Search order number</span>
            <input value={search} onChange={event => setSearch(event.target.value)} aria-label="Search order number" />
          </label>
          <label>
            <span>Status</span>
            <select value={status} onChange={event => setStatus(event.target.value)} aria-label="Filter by status">
              <option value="">All statuses</option>
              {['draft', 'pending_approval', 'approved', 'sent', 'confirmed', 'partially_confirmed', 'discrepancy_detected', 'cancelled'].map(value => (
                <option key={value} value={value}>{value.replaceAll('_', ' ')}</option>
              ))}
            </select>
          </label>
          <label>
            <span>Currency</span>
            <select value={currency} onChange={event => setCurrency(event.target.value)} aria-label="Filter by currency">
              <option value="">All currencies</option>
              {['USD', 'HKD', 'CNY'].map(value => <option key={value} value={value}>{value}</option>)}
            </select>
          </label>
        </div>
        {orders.isLoading && <p role="status">Loading purchase orders…</p>}
        {orders.error && <p role="alert">Purchase orders could not be loaded.</p>}
        <div className="table-scroll" tabIndex={0}>
          <table className="data-table">
            <caption>Purchase orders ({orders.data?.total ?? 0})</caption>
            <thead>
              <tr><th scope="col">Order</th><th scope="col">Status</th><th scope="col">Revision</th><th scope="col">Currency</th><th scope="col">Total</th><th scope="col">Actions</th></tr>
            </thead>
            <tbody>
              {(orders.data?.items ?? []).map(row => (
                <tr key={row.id}>
                  <td>{row.order_number}</td>
                  <td><span className="badge">{row.status.replaceAll('_', ' ')}</span></td>
                  <td>{row.revision}</td>
                  <td>{row.currency_code}</td>
                  <td className="numeric">{row.total_amount}</td>
                  <td><button className="link-button" onClick={() => setSelected(row.id)}>View {row.order_number}</button></td>
                </tr>
              ))}
              {(orders.data?.items ?? []).length === 0 && !orders.isLoading && (
                <tr><td colSpan={6}>No purchase orders match the selected filters.</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
      {selected && <OrderDetailPanel user={user} orderId={selected} />}
      {can(user, 'purchase_order.write') && (
        <NewOrderPanel requestId={convertRequest ?? null} onCreated={orderId => setSelected(orderId)} />
      )}
    </>
  )
}

function OrderDetailPanel({ user, orderId }: { user: CurrentUser | null; orderId: string }) {
  const queryClient = useQueryClient()
  const order = useQuery({ queryKey: ['procurement-order', orderId], queryFn: () => api<OrderDetail>(`/api/v1/procurement/purchase-orders/${orderId}`) })
  const [message, setMessage] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const validation = useMutation({
    mutationFn: () => api<{ valid: boolean; issues: Array<{ code: string }>; totals: Record<string, string> }>(`/api/v1/procurement/purchase-orders/${orderId}/validate`, { method: 'POST' }),
    onSuccess: data => setMessage(data.valid ? 'Financial validation passed.' : `Validation issues: ${data.issues.map(x => x.code).join(', ')}`),
    onError: (err: ApiError) => setError(err.message),
  })
  const submit = useMutation({
    mutationFn: () => api(`/api/v1/procurement/purchase-orders/${orderId}/submit-approval`, { method: 'POST' }),
    onSuccess: async () => {
      setMessage('Submitted for approval.')
      await queryClient.invalidateQueries({ queryKey: ['procurement-order', orderId] })
      await queryClient.invalidateQueries({ queryKey: ['procurement-orders'] })
    },
    onError: (err: ApiError) => setError(err.message),
  })
  if (order.isLoading) return <div className="card" role="status">Loading order detail…</div>
  if (order.error || !order.data) return <div className="card" role="alert">Order detail could not be loaded.</div>
  const data = order.data
  return (
    <div className="card">
      <h2>{data.order_number}</h2>
      <dl className="detail-grid">
        <div><dt>Status</dt><dd>{data.status.replaceAll('_', ' ')}</dd></div>
        <div><dt>Revision</dt><dd>{data.revision}</dd></div>
        <div><dt>Currency</dt><dd>{data.currency_code}</dd></div>
        <div><dt>Payment terms</dt><dd>{data.payment_terms || '—'}</dd></div>
        <div><dt>Incoterms</dt><dd>{data.incoterms || '—'}</dd></div>
        <div><dt>Destination</dt><dd>{data.shipping_destination || '—'}</dd></div>
      </dl>
      <div className="table-scroll" tabIndex={0}>
        <table className="data-table">
          <caption>Order lines</caption>
          <thead>
            <tr><th scope="col">#</th><th scope="col">Internal SKU</th><th scope="col">Supplier SKU</th><th scope="col">Quantity</th><th scope="col">Unit price</th><th scope="col">Discount</th><th scope="col">Line amount</th></tr>
          </thead>
          <tbody>
            {data.lines.map(line => (
              <tr key={line.id}>
                <td>{line.line_number}</td>
                <td>{line.internal_sku || '—'}</td>
                <td>{line.supplier_sku || '—'}</td>
                <td className="numeric">{line.quantity} {line.uom}</td>
                <td className="numeric">{line.unit_price}</td>
                <td className="numeric">{line.discount_amount}</td>
                <td className="numeric">{line.line_amount}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <dl className="totals">
        <div><dt>Subtotal</dt><dd>{data.subtotal}</dd></div>
        <div><dt>Discounts</dt><dd>{data.discount_total}</dd></div>
        <div><dt>Charges</dt><dd>{data.charges_total}</dd></div>
        <div><dt>Total</dt><dd>{data.currency_code} {data.total_amount}</dd></div>
        {data.normalized_total && <div><dt>Normalised total</dt><dd>{data.base_currency} {data.normalized_total} @ {data.fx_rate_to_base}</dd></div>}
      </dl>
      <div className="actions">
        <button className="button" onClick={() => validation.mutate()} disabled={validation.isPending}>
          <ShieldCheck size={16}/> Validate financials
        </button>
        {can(user, 'purchase_order.write') && (data.status === 'draft' || data.status === 'rejected' || data.status === 'discrepancy_detected') && (
          <button className="button primary" onClick={() => submit.mutate()} disabled={submit.isPending}>
            <Send size={16}/> Submit for approval
          </button>
        )}
        <a className="button" href={`/api/v1/procurement/purchase-orders/${orderId}/document?format=pdf&download=true`}>
          Download purchase order PDF
        </a>
      </div>
      {message && <p role="status" className="notice"><CheckCircle2 size={16}/> {message}</p>}
      {error && <p role="alert" className="notice danger"><AlertTriangle size={16}/> {error}</p>}
      <OrderActionsPanel user={user} orderId={orderId} />
      <OrderEvidencePanel orderId={orderId} orderLines={data.lines} />
    </div>
  )
}


function ApprovalsPanel({ user }: { user: CurrentUser | null }) {
  const queryClient = useQueryClient()
  const queue = useQuery({ queryKey: ['procurement-approvals'], queryFn: () => api<{ items: ApprovalRow[]; total: number }>('/api/v1/procurement/approvals') })
  const [comment, setComment] = useState('')
  const [message, setMessage] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const decide = useMutation({
    mutationFn: ({ id, decision }: { id: string; decision: 'approve' | 'reject' }) =>
      api(`/api/v1/procurement/approvals/${id}/decision`, { method: 'POST', body: JSON.stringify({ decision, comment: comment || null }) }),
    onSuccess: async () => {
      setMessage('Decision recorded.')
      setComment('')
      await queryClient.invalidateQueries({ queryKey: ['procurement-approvals'] })
      await queryClient.invalidateQueries({ queryKey: ['procurement-overview'] })
    },
    onError: (err: ApiError) => setError(err.message),
  })
  return (
    <div className="card">
      <h2>Pending approvals</h2>
      {queue.isLoading && <p role="status">Loading approval queue…</p>}
      {queue.error && <p role="alert">The approval queue could not be loaded.</p>}
      <div className="table-scroll" tabIndex={0}>
        <table className="data-table">
          <caption>Approval queue ({queue.data?.total ?? 0})</caption>
          <thead>
            <tr><th scope="col">Order</th><th scope="col">Policy</th><th scope="col">Required role</th><th scope="col">Approvals</th><th scope="col">Currency total</th><th scope="col">Normalised</th><th scope="col">Actions</th></tr>
          </thead>
          <tbody>
            {(queue.data?.items ?? []).map(row => (
              <tr key={row.id}>
                <td>{row.order_number}</td>
                <td>{row.policy}</td>
                <td>{row.required_role}</td>
                <td>{row.approvals_count} / {row.required_approvals}</td>
                <td className="numeric">{row.currency_code} {row.total_amount}</td>
                <td className="numeric">{row.base_currency} {row.normalized_total}</td>
                <td>
                  {can(user, 'purchase_order.approve') ? (
                    <span className="inline-actions">
                      <button className="link-button" onClick={() => decide.mutate({ id: row.id, decision: 'approve' })}>Approve</button>
                      <button className="link-button danger" onClick={() => decide.mutate({ id: row.id, decision: 'reject' })}>Reject</button>
                    </span>
                  ) : (
                    <span className="muted">Approval permission required</span>
                  )}
                </td>
              </tr>
            ))}
            {(queue.data?.items ?? []).length === 0 && !queue.isLoading && (
              <tr><td colSpan={7}>No purchase orders are awaiting approval.</td></tr>
            )}
          </tbody>
        </table>
      </div>
      <label className="stacked">
        <span>Decision comment (required to reject)</span>
        <textarea value={comment} onChange={event => setComment(event.target.value)} aria-label="Decision comment" rows={2} />
      </label>
      {message && <p role="status" className="notice"><CheckCircle2 size={16}/> {message}</p>}
      {error && <p role="alert" className="notice danger"><AlertTriangle size={16}/> {error}</p>}
    </div>
  )
}


function DiscrepanciesPanel({ user }: { user: CurrentUser | null }) {
  const queryClient = useQueryClient()
  const list = useQuery({ queryKey: ['procurement-discrepancies'], queryFn: () => api<{ items: DiscrepancyRow[]; total: number }>('/api/v1/procurement/discrepancies') })
  const [comment, setComment] = useState('')
  const [message, setMessage] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const resolve = useMutation({
    mutationFn: ({ id, action }: { id: string; action: string }) =>
      api(`/api/v1/procurement/discrepancies/${id}/resolve`, { method: 'POST', body: JSON.stringify({ action, comment: comment || null }) }),
    onSuccess: async () => {
      setMessage('Discrepancy resolved.')
      await queryClient.invalidateQueries({ queryKey: ['procurement-discrepancies'] })
      await queryClient.invalidateQueries({ queryKey: ['procurement-overview'] })
    },
    onError: (err: ApiError) => setError(err.message),
  })
  const actions: Array<[string, string]> = [
    ['accept_supplier_change', 'Accept supplier change'],
    ['reject_supplier_change', 'Reject supplier change'],
    ['request_clarification', 'Request clarification'],
    ['escalate', 'Escalate'],
  ]
  return (
    <div className="card">
      <h2>Open procurement discrepancies</h2>
      {list.isLoading && <p role="status">Loading discrepancies…</p>}
      {list.error && <p role="alert">Discrepancies could not be loaded.</p>}
      <div className="table-scroll" tabIndex={0}>
        <table className="data-table">
          <caption>Supplier comparison ({list.data?.total ?? 0})</caption>
          <thead>
            <tr><th scope="col">Category</th><th scope="col">Severity</th><th scope="col">SKU</th><th scope="col">Approved</th><th scope="col">Supplier</th><th scope="col">Difference</th><th scope="col">Actions</th></tr>
          </thead>
          <tbody>
            {(list.data?.items ?? []).map(row => (
              <tr key={row.id}>
                <td>{row.category.replaceAll('_', ' ')}{row.requires_reapproval && <span className="badge warn"> reapproval</span>}</td>
                <td><span className={`badge ${row.severity === 'blocking' ? 'danger' : ''}`}>{row.severity}</span></td>
                <td>{row.supplier_sku || '—'}</td>
                <td>{JSON.stringify(row.original_value)}</td>
                <td>{JSON.stringify(row.confirmed_value)}</td>
                <td className="numeric">{row.difference_amount ? `${row.currency_code} ${row.difference_amount}` : '—'}</td>
                <td>
                  {can(user, 'procurement.discrepancy.resolve') ? (
                    <select aria-label={`Resolution for ${row.category}`} defaultValue="" onChange={event => event.target.value && resolve.mutate({ id: row.id, action: event.target.value })}>
                      <option value="">Select action…</option>
                      {actions.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                    </select>
                  ) : (
                    <span className="muted">Resolution permission required</span>
                  )}
                </td>
              </tr>
            ))}
            {(list.data?.items ?? []).length === 0 && !list.isLoading && (
              <tr><td colSpan={7}>No open procurement discrepancies.</td></tr>
            )}
          </tbody>
        </table>
      </div>
      <label className="stacked">
        <span>Resolution comment</span>
        <textarea value={comment} onChange={event => setComment(event.target.value)} aria-label="Resolution comment" rows={2} />
      </label>
      {message && <p role="status" className="notice"><CheckCircle2 size={16}/> {message}</p>}
      {error && <p role="alert" className="notice danger"><AlertTriangle size={16}/> {error}</p>}
    </div>
  )
}


function CurrencyPanel({ user }: { user: CurrentUser | null }) {
  const queryClient = useQueryClient()
  const rates = useQuery({ queryKey: ['procurement-rates'], queryFn: () => api<RatesResponse>('/api/v1/procurement/exchange-rates?limit=40') })
  const [message, setMessage] = useState<string | null>(null)
  const ingest = useMutation({
    mutationFn: () => api('/api/v1/procurement/exchange-rates/ingest', { method: 'POST', body: JSON.stringify({ provider: 'reference' }) }),
    onSuccess: async () => {
      setMessage('Rates ingested from the configured provider.')
      await queryClient.invalidateQueries({ queryKey: ['procurement-rates'] })
    },
    onError: (err: ApiError) => setMessage(`Ingestion failed: ${err.message}`),
  })
  if (rates.isLoading) return <div className="card state-page" role="status">Loading exchange rates…</div>
  if (rates.error || !rates.data) return <div className="card state-page" role="alert">Exchange rates could not be loaded.</div>
  return (
    <>
      <div className="card">
        <h2>Exchange-rate providers</h2>
        <ul className="plain-list">
          {rates.data.providers.map(provider => (
            <li key={provider.name}>
              <strong>{provider.name}</strong> · {provider.kind} — {provider.description}
            </li>
          ))}
        </ul>
        {can(user, 'reconciliation.write') && (
          <button className="button primary" onClick={() => ingest.mutate()} disabled={ingest.isPending}>
            <Coins size={16}/> {ingest.isPending ? 'Retrieving…' : 'Retrieve daily reference rates'}
          </button>
        )}
        {message && <p role="status" className="notice"><RefreshCw size={16}/> {message}</p>}
      </div>
      <div className="card">
        <h2>Retrieved rates</h2>
        <div className="table-scroll" tabIndex={0}>
          <table className="data-table">
            <caption>Exchange rates by effective date</caption>
            <thead>
              <tr><th scope="col">Base</th><th scope="col">Quote</th><th scope="col">Rate</th><th scope="col">Effective date</th><th scope="col">Source</th></tr>
            </thead>
            <tbody>
              {rates.data.rates.map(row => (
                <tr key={`${row.base}-${row.quote}-${row.effective_date}`}>
                  <td>{row.base}</td><td>{row.quote}</td>
                  <td className="numeric">{row.rate}</td><td>{row.effective_date}</td><td>{row.source}</td>
                </tr>
              ))}
              {rates.data.rates.length === 0 && <tr><td colSpan={5}>No rates have been ingested yet.</td></tr>}
            </tbody>
          </table>
        </div>
      </div>
    </>
  )
}

