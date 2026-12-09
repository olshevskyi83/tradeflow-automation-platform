import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, ArrowLeft, FileDown, RefreshCw, Ship, Truck } from 'lucide-react'
import { api, ApiError, url, type CurrentUser } from './api'

interface Overview {
  total_shipments: number
  by_status: Record<string, number>
  in_transit: number
  delivered: number
  delayed: number
  open_discrepancies: number
  blocking_discrepancies: number
  pending_registrations: number
  tracking_stale: number
}
interface ShipmentRow {
  id: string
  shipment_number: string
  status: string
  mode: string
  supplier_name: string | null
  carrier_name: string | null
  carrier_reference: string | null
  tracking_number: string | null
  container_number: string | null
  order_numbers: string[]
  planned_arrival: string | null
  planned_departure: string | null
  estimated_delivery: string | null
  transport_cost: string
  currency_code: string | null
  delayed: boolean
  available_transitions: string[]
  carrier_connection_id: string | null
  tracking_synced_at: string | null
}
interface TimelineRow {
  sequence: number
  status: string
  previous_status: string | null
  source: string
  occurred_at: string
  recorded_at: string
  location: string | null
  note: string | null
}
interface TrackingRow {
  provider_event_id: string
  event_code: string
  normalized_status: string | null
  event_at_utc: string
  retrieved_at: string
  location: string | null
  eta_utc: string | null
  out_of_order: boolean
}
interface DiscrepancyRow {
  id: string
  shipment_id: string
  category: string
  severity: string
  status: string
  summary: string
  original_value: Record<string, unknown>
  observed_value: Record<string, unknown>
  difference_days: number | null
  difference_amount: string | null
  currency_code: string | null
  detected_at: string
  resolution_action: string | null
  review_comment: string | null
}
interface CostLine {
  id: string
  sequence: number
  cost_type: string
  amount: string
  currency_code: string
  exchange_rate: string | null
  rate_source: string | null
  rate_effective_date: string | null
  base_amount: string | null
  allocation_method: string
  reconciliation: { amount: string; allocated: string; difference: string; balanced: boolean }
}
interface CostSummary {
  lines: CostLine[]
  total: string
  by_currency: Record<string, string>
  per_order: Array<{ order_id: string; order_number: string | null; allocated: string }>
}
interface DocLink {
  id: string
  document_id: string
  link_type: string
  status: string
  filename: string | null
  comparison: { findings?: Array<{ code: string; severity: string; expected?: string; found?: string }> }
  verified_at: string | null
}
interface DetailData extends ShipmentRow {
  external_reference: string | null
  origin_location: string | null
  destination_location: string | null
  incoterms: string | null
  package_count: number | null
  total_weight_kg: string | null
  total_volume_m3: string | null
  bill_of_lading: string | null
  air_waybill: string | null
  allocated_quantity: string
  notes: string | null
  orders: Array<{ id: string; order_number: string; status: string }>
  items: Array<{ id: string; supplier_sku: string | null; description: string | null; uom: string | null; quantity_allocated: string; package_count: number | null }>
  timeline: TimelineRow[]
  tracking_events: TrackingRow[]
  documents: DocLink[]
  discrepancies: DiscrepancyRow[]
  costs: CostSummary
}

const STATUS_LABELS: Record<string, string> = {
  draft: 'Draft',
  booked: 'Booked',
  awaiting_pickup: 'Awaiting pickup',
  picked_up: 'Picked up',
  in_transit: 'In transit',
  customs_clearance: 'Customs clearance',
  out_for_delivery: 'Out for delivery',
  delivered: 'Delivered',
  cancelled: 'Cancelled',
  exception: 'Exception',
}
const label = (value: string) => STATUS_LABELS[value] || value.replace(/_/g, ' ')
const errorText = (error: unknown) => (error instanceof ApiError ? error.message : 'Request failed.')

export function LogisticsPage({ user }: { user: CurrentUser | null }) {
  const [selected, setSelected] = useState<string | null>(null)
  const [creating, setCreating] = useState(false)
  if (!user) return null
  const canWrite = user.permissions.includes('shipment.write')
  if (selected) {
    return <ShipmentDetailView id={selected} canWrite={canWrite} back={() => setSelected(null)} />
  }
  return (
    <>
      <div className="page-header">
        <div>
          <h1>Logistics &amp; shipments</h1>
          <p>Shipment lifecycle, carrier tracking, transport costs and document verification.</p>
        </div>
        {canWrite && (
          <button className="primary" onClick={() => setCreating(true)}>
            <Ship size={16} /> New shipment
          </button>
        )}
      </div>
      <OverviewCards />
      <ShipmentRegistry open={setSelected} />
      {creating && canWrite && (
        <CreateShipmentDialog
          close={() => setCreating(false)}
          created={id => {
            setCreating(false)
            setSelected(id)
          }}
        />
      )}
    </>
  )
}

function OverviewCards() {
  const { data, error, isLoading } = useQuery({
    queryKey: ['logistics', 'overview'],
    queryFn: () => api<Overview>('/api/v1/logistics/overview'),
  })
  if (error) return <div className="alert error" role="alert">{errorText(error)}</div>
  if (isLoading || !data) return <div className="loading" role="status">Loading logistics overview…</div>
  const cards: Array<[string, number, string]> = [
    ['Shipments', data.total_shipments, 'All tracked shipments'],
    ['In transit', data.in_transit, 'Moving or at customs'],
    ['Delivered', data.delivered, 'Completed deliveries'],
    ['Delayed', data.delayed, 'Past planned arrival'],
    ['Open discrepancies', data.open_discrepancies, `${data.blocking_discrepancies} blocking`],
    ['Pending registration', data.pending_registrations, 'Draft shipments'],
  ]
  return (
    <div className="metrics" aria-label="Logistics metrics">
      {cards.map(([title, value, hint]) => (
        <div className="card metric" key={title}>
          <span>{title}</span>
          <strong>{value}</strong>
          <small>{hint}</small>
        </div>
      ))}
    </div>
  )
}


export function ShipmentRegistry({ open }: { open: (id: string) => void }) {
  const [search, setSearch] = useState('')
  const [status, setStatus] = useState('')
  const [mode, setMode] = useState('')
  const [delayed, setDelayed] = useState(false)
  const { data, error, isLoading } = useQuery({
    queryKey: ['logistics', 'shipments', search, status, mode, delayed],
    queryFn: () =>
      api<{ items: ShipmentRow[]; total: number }>(
        url('/api/v1/logistics/shipments', {
          search: search || undefined,
          status: status || undefined,
          mode: mode || undefined,
          delayed: delayed ? 'true' : undefined,
          limit: 50,
        }),
      ),
  })
  return (
    <section className="card" aria-label="Shipment registry">
      <header className="card-header">
        <h2>Shipment registry</h2>
        <span className="badge muted">{data?.total ?? 0} shipments</span>
      </header>
      <div className="filters">
        <label className="field">
          <span>Search shipments</span>
          <input
            aria-label="Search shipments"
            value={search}
            onChange={event => setSearch(event.target.value)}
            placeholder="Shipment, tracking, container"
          />
        </label>
        <label className="field">
          <span>Status</span>
          <select aria-label="Filter by status" value={status} onChange={event => setStatus(event.target.value)}>
            <option value="">All statuses</option>
            {Object.keys(STATUS_LABELS).map(value => (
              <option key={value} value={value}>{label(value)}</option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>Mode</span>
          <select aria-label="Filter by mode" value={mode} onChange={event => setMode(event.target.value)}>
            <option value="">All modes</option>
            {['ocean', 'air', 'road', 'rail'].map(value => (
              <option key={value} value={value}>{value}</option>
            ))}
          </select>
        </label>
        <label className="checkbox">
          <input type="checkbox" checked={delayed} onChange={event => setDelayed(event.target.checked)} />
          <span>Delayed only</span>
        </label>
      </div>
      {error ? (
        <div className="alert error" role="alert">{errorText(error)}</div>
      ) : isLoading ? (
        <div className="loading" role="status">Loading shipments…</div>
      ) : !data || data.items.length === 0 ? (
        <p className="empty">No shipments match these filters.</p>
      ) : (
        <div className="table-scroll" tabIndex={0}>
          <table>
            <thead>
              <tr>
                <th>Shipment</th>
                <th>Status</th>
                <th>Orders</th>
                <th>Carrier / tracking</th>
                <th>Planned arrival</th>
                <th>Cost</th>
                <th><span className="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              {data.items.map(row => (
                <tr key={row.id}>
                  <td>
                    <strong>{row.shipment_number}</strong>
                    <small>{row.mode} · {row.supplier_name || 'unknown supplier'}</small>
                  </td>
                  <td>
                    <span className={`badge ${row.delayed ? 'danger' : row.status === 'delivered' ? 'success' : 'muted'}`}>
                      {label(row.status)}
                    </span>
                    {row.delayed && <small className="danger-text">Past planned arrival</small>}
                  </td>
                  <td>{row.order_numbers.join(', ') || '—'}</td>
                  <td>
                    {row.carrier_name || '—'}
                    <small>{row.tracking_number || 'no tracking number'}</small>
                  </td>
                  <td>{row.planned_arrival || '—'}</td>
                  <td>{row.transport_cost} {row.currency_code || ''}</td>
                  <td>
                    <button className="secondary" onClick={() => open(row.id)} aria-label={`Review ${row.shipment_number}`}>
                      Review
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}


interface OrderOption {
  id: string
  order_number: string
  supplier_name: string | null
  currency_code: string
  incoterms: string | null
}
interface OrderLineOption {
  id: string
  line_number: number
  supplier_sku: string | null
  description: string | null
  uom: string | null
  available_quantity: string
}

export function CreateShipmentDialog({ close, created }: { close: () => void; created: (id: string) => void }) {
  const cache = useQueryClient()
  const [orderSearch, setOrderSearch] = useState('')
  const [order, setOrder] = useState<OrderOption | null>(null)
  const [mode, setMode] = useState('ocean')
  const [quantities, setQuantities] = useState<Record<string, string>>({})
  const [connectionId, setConnectionId] = useState('')
  const [origin, setOrigin] = useState('')
  const [destination, setDestination] = useState('')
  const [container, setContainer] = useState('')
  const [packages, setPackages] = useState('')
  const [plannedArrival, setPlannedArrival] = useState('')
  const [error, setError] = useState('')
  const orders = useQuery({
    queryKey: ['logistics', 'order-options', orderSearch],
    queryFn: () =>
      api<{ items: OrderOption[]; total: number }>(
        url('/api/v1/logistics/selectors/orders', { search: orderSearch || undefined, limit: 20 }),
      ),
  })
  const connections = useQuery({
    queryKey: ['logistics', 'connection-options'],
    queryFn: () =>
      api<{ items: Array<{ id: string; partner_id: string; name: string | null }> }>(
        '/api/v1/logistics/selectors/connections',
      ),
  })
  const lines = useQuery({
    queryKey: ['logistics', 'order-lines', order?.id],
    queryFn: () =>
      api<{ order_number: string; items: OrderLineOption[] }>(
        `/api/v1/logistics/selectors/orders/${order?.id}/lines`,
      ),
    enabled: !!order,
  })
  const create = useMutation({
    mutationFn: () => {
      const allocations = Object.entries(quantities)
        .filter(([, value]) => Number(value) > 0)
        .map(([lineId, value]) => ({ order_id: order?.id, order_line_id: lineId, quantity: value }))
      if (!order || allocations.length === 0) {
        throw new ApiError(422, 'validation_error', 'Select an order and allocate at least one line.')
      }
      return api<{ id: string }>('/api/v1/logistics/shipments', {
        method: 'POST',
        body: JSON.stringify({
          mode,
          order_ids: [order.id],
          lines: allocations,
          carrier_connection_id: connectionId || null,
          origin_location: origin || null,
          destination_location: destination || null,
          container_number: container || null,
          package_count: packages ? Number(packages) : null,
          planned_arrival: plannedArrival || null,
        }),
      })
    },
    onSuccess: data => {
      cache.invalidateQueries({ queryKey: ['logistics'] })
      created(data.id)
    },
    onError: (issue: unknown) => setError(errorText(issue)),
  })
  return (
    <div className="modal-backdrop" role="presentation">
      <section className="modal" role="dialog" aria-modal="true" aria-label="Create shipment">
        <header>
          <h2>Create shipment</h2>
          <button className="icon-button" aria-label="Close dialog" onClick={close}>×</button>
        </header>
        <div className="modal-body">
          {error && <div className="alert error" role="alert">{error}</div>}
          <label className="field">
            <span>Transport mode *</span>
            <select aria-label="Transport mode" value={mode} onChange={event => setMode(event.target.value)}>
              {['ocean', 'air', 'road', 'rail'].map(value => (
                <option key={value} value={value}>{value}</option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>Find confirmed purchase order *</span>
            <input
              aria-label="Search confirmed purchase orders"
              value={orderSearch}
              onChange={event => setOrderSearch(event.target.value)}
              placeholder="Order number or supplier"
            />
          </label>
          {orders.isLoading && <div className="loading" role="status">Searching orders…</div>}
          <ul className="option-list" aria-label="Confirmed purchase orders">
            {(orders.data?.items || []).map(option => (
              <li key={option.id}>
                <button
                  type="button"
                  className={order?.id === option.id ? 'option selected' : 'option'}
                  onClick={() => {
                    setOrder(option)
                    setQuantities({})
                  }}
                >
                  {option.order_number} · {option.supplier_name || 'supplier'} · {option.currency_code}
                </button>
              </li>
            ))}
          </ul>

          {order && (
            <fieldset className="allocations">
              <legend>Quantity allocation</legend>
              {lines.isLoading && <div className="loading" role="status">Loading order lines…</div>}
              {(lines.data?.items || []).map(line => (
                <label className="field" key={line.id}>
                  <span>
                    {line.supplier_sku || `Line ${line.line_number}`} ·{' '}
                    {line.description || 'no description'} (available {line.available_quantity}{' '}
                    {line.uom || ''})
                  </span>
                  <input
                    aria-label={`Allocate quantity for ${line.supplier_sku || line.line_number}`}
                    inputMode="decimal"
                    value={quantities[line.id] ?? ''}
                    onChange={event => setQuantities({ ...quantities, [line.id]: event.target.value })}
                  />
                </label>
              ))}
            </fieldset>
          )}
          <label className="field">
            <span>Carrier connection</span>
            <select aria-label="Carrier connection" value={connectionId} onChange={event => setConnectionId(event.target.value)}>
              <option value="">No carrier connection</option>
              {(connections.data?.items || []).map(item => (
                <option key={item.id} value={item.id}>{item.name || item.partner_id}</option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>Origin</span>
            <input aria-label="Origin location" value={origin} onChange={event => setOrigin(event.target.value)} />
          </label>
          <label className="field">
            <span>Destination</span>
            <input aria-label="Destination location" value={destination} onChange={event => setDestination(event.target.value)} />
          </label>
          <label className="field">
            <span>Container number</span>
            <input aria-label="Container number" value={container} onChange={event => setContainer(event.target.value)} />
          </label>
          <label className="field">
            <span>Package count</span>
            <input aria-label="Package count" inputMode="numeric" value={packages} onChange={event => setPackages(event.target.value)} />
          </label>
          <label className="field">
            <span>Planned arrival</span>
            <input aria-label="Planned arrival" type="date" value={plannedArrival} onChange={event => setPlannedArrival(event.target.value)} />
          </label>
        </div>
        <footer>
          <button className="secondary" onClick={close}>Cancel</button>
          <button className="primary" onClick={() => create.mutate()} disabled={create.isPending}>
            {create.isPending ? 'Creating…' : 'Create shipment'}
          </button>
        </footer>
      </section>
    </div>
  )
}


type Tab = 'cargo' | 'tracking' | 'costs' | 'documents' | 'discrepancies'

export function ShipmentDetailView({ id, canWrite, back }: { id: string; canWrite: boolean; back: () => void }) {
  const cache = useQueryClient()
  const [tab, setTab] = useState<Tab>('cargo')
  const [transition, setTransition] = useState('')
  const [note, setNote] = useState('')
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const detail = useQuery({
    queryKey: ['logistics', 'shipment', id],
    queryFn: () => api<DetailData>(`/api/v1/logistics/shipments/${id}`),
  })
  const refresh = () => cache.invalidateQueries({ queryKey: ['logistics'] })
  const act = (path: string, body?: unknown) =>
    api(`/api/v1/logistics/shipments/${id}${path}`, {
      method: 'POST',
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  const run = useMutation({
    mutationFn: (action: () => Promise<unknown>) => action(),
    onSuccess: async () => {
      setError('')
      setMessage('Action completed.')
      await refresh()
    },
    onError: (issue: unknown) => {
      setMessage('')
      setError(errorText(issue))
    },
  })
  if (detail.error) return <div className="alert error" role="alert">{errorText(detail.error)}</div>
  if (detail.isLoading || !detail.data) return <div className="loading" role="status">Loading shipment…</div>
  const shipment = detail.data
  const tabs: Array<[Tab, string]> = [
    ['cargo', 'Cargo & milestones'],
    ['tracking', `Tracking (${shipment.tracking_events.length})`],
    ['costs', 'Transport costs'],
    ['documents', `Documents (${shipment.documents.length})`],
    ['discrepancies', `Discrepancies (${shipment.discrepancies.length})`],
  ]
  return (
    <>
      <div className="page-header">
        <div>
          <button className="link" onClick={back}><ArrowLeft size={14} /> Back to registry</button>
          <h1>{shipment.shipment_number}</h1>
          <p>
            {shipment.mode} · {shipment.supplier_name || 'supplier'} ·{' '}
            {shipment.order_numbers.join(', ')}
          </p>
        </div>
        <div className="header-actions">
          <a className="secondary" href={`/api/v1/logistics/shipments/${shipment.id}/export?format=csv`}>
            <FileDown size={16} /> CSV
          </a>
          <a className="secondary" href={`/api/v1/logistics/shipments/${shipment.id}/pdf`}>
            <FileDown size={16} /> Summary PDF
          </a>
        </div>
      </div>
      {error && <div className="alert error" role="alert">{error}</div>}
      {message && <div className="alert success" role="status">{message}</div>}
      <section className="card" aria-label="Shipment summary">
        <div className="summary-grid">
          <div><span>Status</span><strong>{label(shipment.status)}</strong></div>
          <div><span>Carrier</span><strong>{shipment.carrier_name || '—'}</strong></div>
          <div><span>Carrier reference</span><strong>{shipment.carrier_reference || '—'}</strong></div>
          <div><span>Tracking number</span><strong>{shipment.tracking_number || '—'}</strong></div>
          <div><span>Container</span><strong>{shipment.container_number || '—'}</strong></div>
          <div><span>Incoterms</span><strong>{shipment.incoterms || '—'}</strong></div>
          <div><span>Planned departure</span><strong>{shipment.planned_departure || '—'}</strong></div>
          <div><span>Planned arrival</span><strong>{shipment.planned_arrival || '—'}</strong></div>
          <div>
            <span>Estimated delivery</span>
            <strong>
              {shipment.estimated_delivery || '—'}{' '}
              {shipment.delayed && <span className="badge danger">Delayed</span>}
            </strong>
          </div>
          <div><span>Allocated quantity</span><strong>{shipment.allocated_quantity}</strong></div>
          <div><span>Packages</span><strong>{shipment.package_count ?? '—'}</strong></div>
          <div>
            <span>Last tracking sync</span>
            <strong>
              {shipment.tracking_synced_at
                ? new Date(shipment.tracking_synced_at).toLocaleString()
                : 'never'}
            </strong>
          </div>
        </div>

        {canWrite && (
          <div className="action-row">
            {shipment.status === 'draft' && shipment.carrier_connection_id && (
              <button className="primary" onClick={() => run.mutate(() => act('/register'))} disabled={run.isPending}>
                <Truck size={16} /> Register with carrier
              </button>
            )}
            {shipment.carrier_reference && shipment.status !== 'draft' && (
              <button className="secondary" onClick={() => run.mutate(() => act('/sync-tracking'))} disabled={run.isPending}>
                <RefreshCw size={16} /> Synchronize tracking
              </button>
            )}
            {shipment.carrier_connection_id && (
              <button className="secondary" onClick={() => run.mutate(() => act('/registration/resolve'))} disabled={run.isPending}>
                Resolve registration
              </button>
            )}
            <label className="field inline">
              <span>Transition</span>
              <select aria-label="Transition status" value={transition} onChange={event => setTransition(event.target.value)}>
                <option value="">Select status</option>
                {shipment.available_transitions.map(value => (
                  <option key={value} value={value}>{label(value)}</option>
                ))}
              </select>
            </label>
            <label className="field inline">
              <span>Note</span>
              <input aria-label="Transition note" value={note} onChange={event => setNote(event.target.value)} />
            </label>
            <button
              className="primary"
              disabled={!transition || run.isPending}
              onClick={() => run.mutate(() => act('/transition', { status: transition, note: note || null }))}
            >
              Apply transition
            </button>
          </div>
        )}
      </section>
      <div className="tabs" role="tablist" aria-label="Shipment sections">
        {tabs.map(([value, title]) => (
          <button
            key={value}
            role="tab"
            aria-selected={tab === value}
            className={tab === value ? 'tab active' : 'tab'}
            onClick={() => setTab(value)}
          >
            {title}
          </button>
        ))}
      </div>
      {tab === 'cargo' && <CargoPanel shipment={shipment} />}
      {tab === 'tracking' && <TrackingPanel shipment={shipment} />}
      {tab === 'costs' && <CostsPanel shipment={shipment} canWrite={canWrite} onChanged={refresh} />}
      {tab === 'documents' && (
        <DocumentsPanel shipment={shipment} canWrite={canWrite} onChanged={refresh} />
      )}
      {tab === 'discrepancies' && (
        <DiscrepanciesPanel
          discrepancies={shipment.discrepancies}
          canWrite={canWrite}
          onChanged={refresh}
        />
      )}
    </>
  )
}

function CargoPanel({ shipment }: { shipment: DetailData }) {
  return (
    <>
      <section className="card" aria-label="Cargo details">
        <header className="card-header"><h2>Cargo</h2></header>
        {shipment.items.length === 0 ? (
          <p className="empty">No allocation lines.</p>
        ) : (
          <div className="table-scroll" tabIndex={0}>
            <table>
              <thead>
                <tr><th>SKU</th><th>Description</th><th>Quantity</th><th>UOM</th><th>Packages</th></tr>
              </thead>
              <tbody>
                {shipment.items.map(item => (
                  <tr key={item.id}>
                    <td>{item.supplier_sku || '—'}</td>
                    <td>{item.description || '—'}</td>
                    <td>{item.quantity_allocated}</td>
                    <td>{item.uom || '—'}</td>
                    <td>{item.package_count ?? '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      <section className="card" aria-label="Shipment milestones">
        <header className="card-header"><h2>Milestones</h2></header>
        <ol className="timeline">
          {shipment.timeline.map(row => (
            <li key={row.sequence}>
              <span className="badge muted">{label(row.status)}</span>
              <strong>{new Date(row.occurred_at).toLocaleString()}</strong>
              <small>
                {row.source} · {row.location || 'no location'}
                {row.note ? ` · ${row.note}` : ''}
              </small>
            </li>
          ))}
        </ol>
      </section>
    </>
  )
}


function TrackingPanel({ shipment }: { shipment: DetailData }) {
  const changes: string[] = []
  for (const event of shipment.tracking_events) {
    if (event.eta_utc && !changes.includes(event.eta_utc)) changes.push(event.eta_utc)
  }
  return (
    <section className="card" aria-label="Carrier tracking events">
      <header className="card-header">
        <h2>Carrier tracking</h2>
        <span className="badge muted">{shipment.tracking_events.length} events</span>
      </header>
      {changes.length > 0 && (
        <p className="hint">Carrier-reported ETA values: {changes.join(', ')}</p>
      )}
      {shipment.tracking_events.length === 0 ? (
        <p className="empty">
          No provider tracking events yet. Register the shipment and synchronize tracking.
        </p>
      ) : (
        <div className="table-scroll" tabIndex={0}>
          <table>
            <thead>
              <tr>
                <th>Event</th>
                <th>Normalized</th>
                <th>Event time (UTC)</th>
                <th>Retrieved (UTC)</th>
                <th>Location</th>
                <th>Flag</th>
              </tr>
            </thead>
            <tbody>
              {shipment.tracking_events.map(event => (
                <tr key={event.provider_event_id}>
                  <td>{event.event_code}</td>
                  <td>{event.normalized_status ? label(event.normalized_status) : '—'}</td>
                  <td>{new Date(event.event_at_utc).toLocaleString()}</td>
                  <td>{new Date(event.retrieved_at).toLocaleString()}</td>
                  <td>{event.location || '—'}</td>
                  <td>{event.out_of_order ? <span className="badge danger">Out of order</span> : '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}


function CostsPanel({
  shipment,
  canWrite,
  onChanged,
}: {
  shipment: DetailData
  canWrite: boolean
  onChanged: () => Promise<unknown>
}) {
  const [costType, setCostType] = useState('freight')
  const [amount, setAmount] = useState('')
  const [currency, setCurrency] = useState(shipment.currency_code || 'USD')
  const [description, setDescription] = useState('')
  const [error, setError] = useState('')
  const add = useMutation({
    mutationFn: () =>
      api(`/api/v1/logistics/shipments/${shipment.id}/costs`, {
        method: 'POST',
        body: JSON.stringify({
          cost_type: costType,
          amount,
          currency_code: currency,
          description: description || null,
        }),
      }),
    onSuccess: async () => {
      setAmount('')
      setDescription('')
      setError('')
      await onChanged()
    },
    onError: (issue: unknown) => setError(errorText(issue)),
  })
  return (
    <section className="card" aria-label="Transport costs">
      <header className="card-header">
        <h2>Transport costs</h2>
        <span className="badge muted">
          Total {shipment.costs.total} {shipment.currency_code || ''}
        </span>
      </header>
      {error && <div className="alert error" role="alert">{error}</div>}
      {shipment.costs.lines.length === 0 ? (
        <p className="empty">No transport costs recorded.</p>
      ) : (
        <div className="table-scroll" tabIndex={0}>
          <table>
            <thead>
              <tr>
                <th>#</th>
                <th>Type</th>
                <th>Amount</th>
                <th>Rate</th>
                <th>Base amount</th>
                <th>Allocated</th>
                <th>Reconciled</th>
              </tr>
            </thead>
            <tbody>
              {shipment.costs.lines.map(line => (
                <tr key={line.id}>
                  <td>{line.sequence}</td>
                  <td>{line.cost_type}</td>
                  <td>{line.amount} {line.currency_code}</td>
                  <td>
                    {line.exchange_rate
                      ? `${line.exchange_rate} (${line.rate_source || 'n/a'})`
                      : 'base currency'}
                  </td>
                  <td>{line.base_amount || '—'}</td>
                  <td>{line.reconciliation.allocated}</td>
                  <td>
                    {line.reconciliation.balanced ? (
                      <span className="badge success">Balanced</span>
                    ) : (
                      <span className="badge danger">
                        Difference {line.reconciliation.difference}
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="table-scroll" tabIndex={0}>
        <table aria-label="Cost allocation per order">
          <thead><tr><th>Order</th><th>Allocated cost</th></tr></thead>
          <tbody>
            {shipment.costs.per_order.map(row => (
              <tr key={row.order_id}>
                <td>{row.order_number || row.order_id}</td>
                <td>{row.allocated} {shipment.currency_code || ''}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {canWrite && (
        <div className="action-row">
          <label className="field inline">
            <span>Cost type</span>
            <select aria-label="Cost type" value={costType} onChange={event => setCostType(event.target.value)}>
              {['freight', 'insurance', 'handling', 'customs', 'documentation', 'other'].map(value => (
                <option key={value} value={value}>{value}</option>
              ))}
            </select>
          </label>
          <label className="field inline">
            <span>Amount</span>
            <input aria-label="Cost amount" inputMode="decimal" value={amount} onChange={event => setAmount(event.target.value)} />
          </label>
          <label className="field inline">
            <span>Currency</span>
            <select aria-label="Cost currency" value={currency} onChange={event => setCurrency(event.target.value)}>
              {['USD', 'HKD', 'CNY'].map(value => (
                <option key={value} value={value}>{value}</option>
              ))}
            </select>
          </label>
          <label className="field inline">
            <span>Description</span>
            <input aria-label="Cost description" value={description} onChange={event => setDescription(event.target.value)} />
          </label>
          <button className="primary" onClick={() => add.mutate()} disabled={!amount || add.isPending}>
            Add cost line
          </button>
        </div>
      )}
    </section>
  )
}


function DocumentsPanel({
  shipment,
  canWrite,
  onChanged,
}: {
  shipment: DetailData
  canWrite: boolean
  onChanged: () => Promise<unknown>
}) {
  const [search, setSearch] = useState('')
  const [documentId, setDocumentId] = useState('')
  const [linkType, setLinkType] = useState('packing_list')
  const [error, setError] = useState('')
  const candidates = useQuery({
    queryKey: ['logistics', 'document-options', search],
    queryFn: () =>
      api<{ items: Array<{ id: string; filename: string; document_type: string; status: string }> }>(
        url('/api/v1/logistics/selectors/documents', { search: search || undefined, limit: 20 }),
      ),
    enabled: canWrite,
  })
  const link = useMutation({
    mutationFn: () =>
      api(`/api/v1/logistics/shipments/${shipment.id}/documents`, {
        method: 'POST',
        body: JSON.stringify({ document_id: documentId, link_type: linkType }),
      }),
    onSuccess: async () => {
      setDocumentId('')
      setError('')
      await onChanged()
    },
    onError: (issue: unknown) => setError(errorText(issue)),
  })
  return (
    <section className="card" aria-label="Shipment documents">
      <header className="card-header"><h2>Documents &amp; comparison</h2></header>
      {error && <div className="alert error" role="alert">{error}</div>}
      {shipment.documents.length === 0 ? (
        <p className="empty">No documents linked to this shipment.</p>
      ) : (
        <ul className="document-links">
          {shipment.documents.map(item => (
            <li key={item.id}>
              <strong>{item.filename || item.document_id}</strong>
              <span className={`badge ${item.status === 'verified' ? 'success' : 'danger'}`}>
                {item.link_type.replace(/_/g, ' ')} · {item.status}
              </span>
              {(item.comparison.findings || []).length > 0 && (
                <ul className="findings">
                  {(item.comparison.findings || []).map((finding, index) => (
                    <li key={`${finding.code}-${index}`} className={`severity-${finding.severity}`}>
                      {finding.code.replace(/_/g, ' ')}
                      {finding.expected ? ` (expected ${finding.expected})` : ''}
                      {finding.found ? ` (found ${finding.found})` : ''}
                    </li>
                  ))}
                </ul>
              )}
            </li>
          ))}
        </ul>
      )}
      {canWrite && (
        <div className="action-row">
          <label className="field inline">
            <span>Search documents</span>
            <input aria-label="Search documents" value={search} onChange={event => setSearch(event.target.value)} />
          </label>
          <label className="field inline">
            <span>Document</span>
            <select aria-label="Document to link" value={documentId} onChange={event => setDocumentId(event.target.value)}>
              <option value="">Select document</option>
              {(candidates.data?.items || []).map(item => (
                <option key={item.id} value={item.id}>{item.filename}</option>
              ))}
            </select>
          </label>
          <label className="field inline">
            <span>Link type</span>
            <select aria-label="Document link type" value={linkType} onChange={event => setLinkType(event.target.value)}>
              {['packing_list', 'commercial_invoice', 'bill_of_lading', 'air_waybill', 'transport_instruction', 'internal_reference', 'other'].map(value => (
                <option key={value} value={value}>{value.replace(/_/g, ' ')}</option>
              ))}
            </select>
          </label>
          <button className="primary" onClick={() => link.mutate()} disabled={!documentId || link.isPending}>
            Link document
          </button>
        </div>
      )}
    </section>
  )
}


function DiscrepanciesPanel({
  discrepancies,
  canWrite,
  onChanged,
}: {
  discrepancies: DiscrepancyRow[]
  canWrite: boolean
  onChanged: () => Promise<unknown>
}) {
  const [comment, setComment] = useState('')
  const [error, setError] = useState('')
  const resolve = useMutation({
    mutationFn: (input: { id: string; action: string }) =>
      api(`/api/v1/logistics/discrepancies/${input.id}/resolve`, {
        method: 'POST',
        body: JSON.stringify({ action: input.action, comment: comment || null }),
      }),
    onSuccess: async () => {
      setComment('')
      setError('')
      await onChanged()
    },
    onError: (issue: unknown) => setError(errorText(issue)),
  })
  return (
    <section className="card" aria-label="Logistics discrepancies">
      <header className="card-header">
        <h2>Logistics discrepancies</h2>
        <span className="badge muted">{discrepancies.length} records</span>
      </header>
      {error && <div className="alert error" role="alert">{error}</div>}
      {discrepancies.length === 0 ? (
        <p className="empty">No discrepancies detected for this shipment.</p>
      ) : (
        <ul className="discrepancy-list">
          {discrepancies.map(item => (
            <li key={item.id}>
              <div className="discrepancy-head">
                <span
                  className={`badge ${['blocking', 'high'].includes(item.severity) ? 'danger' : 'muted'}`}
                >
                  {item.severity}
                </span>
                <strong>{item.category.replace(/_/g, ' ')}</strong>
                <span className="badge muted">{item.status}</span>
              </div>
              <p>{item.summary}</p>
              {item.difference_days !== null && <small>{item.difference_days} day(s)</small>}
              {item.difference_amount && (
                <small>{item.difference_amount} {item.currency_code || ''}</small>
              )}
              {canWrite && !['accepted', 'rejected'].includes(item.status) && (
                <div className="action-row">
                  <label className="field inline">
                    <span>Review comment</span>
                    <input aria-label="Review comment" value={comment} onChange={event => setComment(event.target.value)} />
                  </label>
                  {(['accept', 'reject', 'investigate', 'escalate'] as const).map(action => (
                    <button
                      key={action}
                      className="secondary"
                      onClick={() => resolve.mutate({ id: item.id, action })}
                      disabled={resolve.isPending}
                    >
                      {action}
                    </button>
                  ))}
                </div>
              )}
              {item.review_comment && <small>Resolution: {item.review_comment}</small>}
            </li>
          ))}
        </ul>
      )}
      <p className="hint">
        <AlertTriangle size={14} /> External notification delivery is deferred to Phase 9; escalations
        are recorded locally only.
      </p>
    </section>
  )
}

