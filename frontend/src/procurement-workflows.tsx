import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, CheckCircle2, Send } from 'lucide-react'
import { api, ApiError, type CurrentUser } from './api'

export const can = (user: CurrentUser | null, permission: string) =>
  Boolean(user?.permissions.includes(permission))

type LookupKind = 'suppliers' | 'products' | 'supplier-products'

function useLookup(kind: LookupKind, term: string) {
  return useQuery({
    queryKey: ['lookup', kind, term],
    queryFn: () =>
      api<{ items: Array<Record<string, string>> }>(
        `/api/v1/procurement/lookups/${kind}?limit=25${term ? `&search=${encodeURIComponent(term)}` : ''}`,
      ),
    select: data =>
      data.items.map(item =>
        kind === 'suppliers'
          ? { id: item.id, label: `${item.name} (${item.external_id})` }
          : kind === 'products'
            ? { id: item.id, label: `${item.sku} · ${item.description}`, sku: item.sku }
            : {
                id: item.id,
                label: `${item.supplier_name} · ${item.supplier_sku} · ${item.product_sku}`,
                sku: item.supplier_sku,
              },
      ),
  })
}

export function SearchSelect({
  label,
  kind,
  value,
  onChange,
  required,
}: {
  label: string
  kind: LookupKind
  value: string
  onChange: (value: string, label?: string) => void
  required?: boolean
}) {
  const [term, setTerm] = useState('')
  const [debounced, setDebounced] = useState('')
  useEffect(() => {
    const handle = setTimeout(() => setDebounced(term), 250)
    return () => clearTimeout(handle)
  }, [term])
  const options = useLookup(kind, debounced)
  return (
    <div className="lookup">
      <label>
        <span>{label} search</span>
        <input
          value={term}
          onChange={event => setTerm(event.target.value)}
          aria-label={`${label} search`}
          placeholder="Search the server"
        />
      </label>
      <label>
        <span>{label} *</span>
        <select
          value={value}
          required={required}
          onChange={event => {
            const option = (options.data ?? []).find(item => item.id === event.target.value)
            onChange(event.target.value, option?.label)
          }}
          aria-label={label}
        >
          <option value="">{options.isLoading ? 'Loading…' : 'Select…'}</option>
          {(options.data ?? []).map(option => (
            <option key={option.id} value={option.id}>{option.label}</option>
          ))}
        </select>
      </label>
    </div>
  )
}

export function LookupField({
  label,
  kind,
  name,
  initialValue = '',
  required,
}: {
  label: string
  kind: LookupKind
  name: string
  initialValue?: string
  required?: boolean
}) {
  const [value, setValue] = useState(initialValue)
  return (
    <>
      <input type="hidden" name={name} value={value} />
      <SearchSelect
        label={label}
        kind={kind}
        value={value}
        onChange={next => setValue(next)}
        required={required}
      />
    </>
  )
}

export interface LineDraft {
  product_id: string
  supplier_sku: string
  description: string
  quantity: string
  uom: string
  unit_price: string
  discount_percent: string
}

export const emptyLine = (): LineDraft => ({
  product_id: '',
  supplier_sku: '',
  description: 'Requested item',
  quantity: '1',
  uom: 'PCS',
  unit_price: '0.00',
  discount_percent: '0',
})

export function estimatedTotal(lines: LineDraft[]) {
  return lines
    .reduce((total, line) => {
      const quantity = Number(line.quantity || '0')
      const price = Number(line.unit_price || '0')
      const discount = Number(line.discount_percent || '0')
      return total + quantity * price * (1 - discount / 100)
    }, 0)
    .toFixed(4)
}

export function LineEditor({
  lines,
  setLines,
  withDiscount,
}: {
  lines: LineDraft[]
  setLines: (value: LineDraft[]) => void
  withDiscount: boolean
}) {
  const [pick, setPick] = useState('')
  const update = (index: number, patch: Partial<LineDraft>) =>
    setLines(lines.map((line, position) => (position === index ? { ...line, ...patch } : line)))
  return (
    <div className="line-editor">
      <table className="data-table">
        <caption>Line items ({lines.length})</caption>
        <thead>
          <tr>
            <th scope="col">Description</th>
            <th scope="col">Supplier SKU</th>
            <th scope="col">Quantity</th>
            <th scope="col">UoM</th>
            <th scope="col">Unit price</th>
            {withDiscount && <th scope="col">Discount %</th>}
            <th scope="col">Actions</th>
          </tr>
        </thead>
        <tbody>
          {lines.map((line, index) => (
            <tr key={index}>
              <td><input aria-label={`Line ${index + 1} description`} value={line.description} onChange={event => update(index, { description: event.target.value })} required /></td>
              <td><input aria-label={`Line ${index + 1} supplier sku`} value={line.supplier_sku} onChange={event => update(index, { supplier_sku: event.target.value })} /></td>
              <td><input aria-label={`Line ${index + 1} quantity`} inputMode="decimal" value={line.quantity} onChange={event => update(index, { quantity: event.target.value })} /></td>
              <td><input aria-label={`Line ${index + 1} unit`} value={line.uom} onChange={event => update(index, { uom: event.target.value })} /></td>
              <td><input aria-label={`Line ${index + 1} unit price`} inputMode="decimal" value={line.unit_price} onChange={event => update(index, { unit_price: event.target.value })} /></td>
              {withDiscount && <td><input aria-label={`Line ${index + 1} discount`} inputMode="decimal" value={line.discount_percent} onChange={event => update(index, { discount_percent: event.target.value })} /></td>}
              <td><button type="button" className="link-button danger" onClick={() => setLines(lines.filter((_line, position) => position !== index))}>Remove</button></td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="filters">
        <SearchSelect
          label="Add product"
          kind="products"
          value={pick}
          onChange={value => {
            setPick('')
            if (!value) return
            setLines([...lines, { ...emptyLine(), product_id: value }])
          }}
        />
        <button type="button" className="button" onClick={() => setLines([...lines, emptyLine()])}>Add blank line</button>
      </div>
    </div>
  )
}

type RequestRow = { id: string; request_number: string; status: string; priority: string; currency_code: string; estimated_total: string }

export function RequestsPanel({ user, onConvert }: { user: CurrentUser | null; onConvert: (requestId: string) => void }) {
  const queryClient = useQueryClient()
  const requests = useQuery({
    queryKey: ['procurement-requests'],
    queryFn: () => api<{ items: RequestRow[]; total: number }>('/api/v1/procurement/purchase-requests?limit=25'),
  })
  const [currency, setCurrency] = useState('USD')
  const [priority, setPriority] = useState('normal')
  const [supplierId, setSupplierId] = useState('')
  const [justification, setJustification] = useState('')
  const [lines, setLines] = useState<LineDraft[]>([emptyLine()])
  const [message, setMessage] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const transition = useMutation({
    mutationFn: ({ id, action }: { id: string; action: 'submit' | 'cancel' }) =>
      api(`/api/v1/procurement/purchase-requests/${id}/${action}`, { method: 'POST' }),
    onSuccess: async () => {
      setMessage('Request status updated.')
      await queryClient.invalidateQueries({ queryKey: ['procurement-requests'] })
    },
    onError: (err: ApiError) => setError(err.message),
  })
  async function submit(event: React.FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const created = await api<{ request_number: string }>('/api/v1/procurement/purchase-requests', {
        method: 'POST',
        body: JSON.stringify({
          currency_code: currency,
          priority,
          justification: justification || null,
          preferred_supplier_id: supplierId || null,
          lines: lines.map((line, index) => ({
            line_number: index + 1,
            product_id: line.product_id || null,
            description: line.description,
            quantity: line.quantity,
            uom: line.uom,
            estimated_unit_price: line.unit_price,
          })),
        }),
      })
      setMessage(`Created ${created.request_number}.`)
      await queryClient.invalidateQueries({ queryKey: ['procurement-requests'] })
      await queryClient.invalidateQueries({ queryKey: ['procurement-overview'] })
    } catch (err) {
      setError((err as ApiError).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <>
      <div className="card">
        <h2>Purchase request registry</h2>
        {requests.isLoading && <p role="status">Loading purchase requests…</p>}
        <table className="data-table">
          <caption>Purchase requests ({requests.data?.total ?? 0})</caption>
          <thead><tr><th scope="col">Request</th><th scope="col">Status</th><th scope="col">Priority</th><th scope="col">Currency</th><th scope="col">Estimated total</th><th scope="col">Actions</th></tr></thead>
          <tbody>
            {(requests.data?.items ?? []).map(row => (
              <tr key={row.id}>
                <td>{row.request_number}</td>
                <td><span className="badge">{row.status}</span></td>
                <td>{row.priority}</td>
                <td>{row.currency_code}</td>
                <td className="numeric">{row.estimated_total}</td>
                <td>
                  {can(user, 'purchase_order.write') ? (
                    <span className="inline-actions">
                      {row.status === 'draft' && <button className="link-button" onClick={() => transition.mutate({ id: row.id, action: 'submit' })}>Submit</button>}
                      {row.status === 'draft' && <button className="link-button danger" onClick={() => transition.mutate({ id: row.id, action: 'cancel' })}>Cancel</button>}
                      <button className="link-button" onClick={() => onConvert(row.id)}>Convert to order</button>
                    </span>
                  ) : <span className="muted">Read-only</span>}
                </td>
              </tr>
            ))}
            {(requests.data?.items ?? []).length === 0 && !requests.isLoading && (
              <tr><td colSpan={6}>No purchase requests recorded yet.</td></tr>
            )}
          </tbody>
        </table>
      </div>
      {can(user, 'purchase_order.write') && (
        <form className="card" onSubmit={submit}>
          <h2>Create purchase request</h2>
          <div className="filters">
            <label><span>Currency *</span>
              <select value={currency} onChange={event => setCurrency(event.target.value)} aria-label="Request currency">
                {['USD', 'HKD', 'CNY'].map(code => <option key={code} value={code}>{code}</option>)}
              </select>
            </label>
            <label><span>Priority *</span>
              <select value={priority} onChange={event => setPriority(event.target.value)} aria-label="Request priority">
                {['low', 'normal', 'high', 'urgent'].map(value => <option key={value} value={value}>{value}</option>)}
              </select>
            </label>
          </div>
          <SearchSelect label="Preferred supplier" kind="suppliers" value={supplierId} onChange={setSupplierId} />
          <label className="stacked">
            <span>Business justification</span>
            <textarea value={justification} onChange={event => setJustification(event.target.value)} aria-label="Business justification" rows={2} />
          </label>
          <LineEditor lines={lines} setLines={setLines} withDiscount={false} />
          <button className="button primary" type="submit" disabled={busy}>
            <Send size={16} /> {busy ? 'Creating…' : 'Create request'}
          </button>
          {message && <p role="status" className="notice"><CheckCircle2 size={16} /> {message}</p>}
          {error && <p role="alert" className="notice danger"><AlertTriangle size={16} /> {error}</p>}
        </form>
      )}
    </>
  )
}



export function OrderActionsPanel({ user, orderId }: { user: CurrentUser | null; orderId: string }) {
  const queryClient = useQueryClient()
  const [connectionId, setConnectionId] = useState('')
  const [reason, setReason] = useState('Supplier terms changed')
  const [charges, setCharges] = useState('')
  const [message, setMessage] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [pending, setPending] = useState(false)
  const connections = useQuery({
    queryKey: ['connections'],
    queryFn: () => api<{ items: Array<{ id: string; name: string; connector_type: string }> }>('/api/v1/integrations/connections?limit=100'),
  })
  async function act(path: string, body?: unknown, success = 'Action completed.') {
    setPending(true)
    setError(null)
    try {
      await api(path, { method: 'POST', body: body ? JSON.stringify(body) : undefined })
      setMessage(success)
      await queryClient.invalidateQueries({ queryKey: ['procurement-order', orderId] })
      await queryClient.invalidateQueries({ queryKey: ['confirmations', orderId] })
      await queryClient.invalidateQueries({ queryKey: ['erp-history', orderId] })
      await queryClient.invalidateQueries({ queryKey: ['documents', orderId] })
      await queryClient.invalidateQueries({ queryKey: ['procurement-orders'] })
    } catch (err) {
      setError((err as ApiError).message)
    } finally {
      setPending(false)
    }
  }
  const base = `/api/v1/procurement/purchase-orders/${orderId}`
  return (
    <div className="card">
      <h2>Operational workflow</h2>
      <div className="filters">
        <label><span>Supplier or ERP connection</span>
          <select value={connectionId} onChange={event => setConnectionId(event.target.value)} aria-label="Connector">
            <option value="">Select a connector…</option>
            {(connections.data?.items ?? []).map(item => <option key={item.id} value={item.id}>{item.name} · {item.connector_type}</option>)}
          </select>
        </label>
        <label><span>Amendment reason</span>
          <input value={reason} onChange={event => setReason(event.target.value)} aria-label="Amendment reason" />
        </label>
        <label><span>Revised charges</span>
          <input value={charges} onChange={event => setCharges(event.target.value)} aria-label="Revised charges" inputMode="decimal" placeholder="0.00" />
        </label>
      </div>
      <div className="actions">
        {can(user, 'purchase_order.route') && (
          <button className="button" disabled={!connectionId || pending} onClick={() => act(`${base}/route?connection_id=${connectionId}`, undefined, 'Order routed to the supplier.')}>Route to supplier</button>
        )}
        {can(user, 'procurement.confirmation.process') && (
          <button className="button" disabled={pending} onClick={() => act(`${base}/confirmations/retrieve`, undefined, 'Supplier confirmation processed.')}>Retrieve confirmation</button>
        )}
        {can(user, 'purchase_order.route') && (
          <button className="button" disabled={pending} onClick={() => act(`${base}/route/resolve`, undefined, 'Routing reconciled with the supplier.')}>Resolve ambiguous routing</button>
        )}
        {can(user, 'purchase_order.write') && (
          <button className="button" disabled={pending || !charges} onClick={() => act(`${base}/revise`, { reason, charges }, 'Revision created; reapproval is required.')}>Amend and require reapproval</button>
        )}
        {can(user, 'erp.execute') && connectionId && (
          <>
            <button className="button" disabled={pending} onClick={() => act(`/api/v1/procurement/connections/${connectionId}/erp/test`, undefined, 'ERP connectivity verified.')}>Test ERP connectivity</button>
            <button className="button" disabled={pending} onClick={() => act(`${base}/erp-sync?connection_id=${connectionId}`, undefined, 'Order synchronized to the reference ERP.')}>Synchronize to ERP</button>
            <button className="button" disabled={pending} onClick={() => act(`${base}/erp-sync?connection_id=${connectionId}&recover=true`, undefined, 'Failed synchronization recovered.')}>Retry failed synchronization</button>
            <button className="button" disabled={pending} onClick={() => act(`${base}/erp-status`, undefined, 'ERP status retrieved.')}>Refresh ERP status</button>
          </>
        )}
        <a className="button" href={`${base}/document?format=pdf&download=true`}>Download PDF</a>
        <a className="button" href={`${base}/document?format=json&download=true`}>Export JSON</a>
        <a className="button" href={`${base}/document?format=csv&download=true`}>Export CSV</a>
      </div>
      {message && <p role="status" className="notice"><CheckCircle2 size={16} /> {message}</p>}
      {error && <p role="alert" className="notice danger"><AlertTriangle size={16} /> {error}</p>}
    </div>
  )
}

type ConfirmationView = {
  id: string
  external_confirmation_id: string
  status: string
  version: number
  currency_code: string | null
  total_amount: string | null
  lines: Array<{ supplier_sku: string | null; quantity: string; unit_price: string }>
}

export function OrderEvidencePanel({ orderId, orderLines }: { orderId: string; orderLines: Array<{ supplier_sku: string | null; quantity: string; unit_price: string }> }) {
  const [documentId, setDocumentId] = useState('')
  const [message, setMessage] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const queryClient = useQueryClient()
  const confirmations = useQuery({
    queryKey: ['confirmations', orderId],
    queryFn: () => api<{ items: ConfirmationView[] }>(`/api/v1/procurement/purchase-orders/${orderId}/confirmations`),
  })
  const erpHistory = useQuery({
    queryKey: ['erp-history', orderId],
    queryFn: () => api<{ mapping: Record<string, string> | null; items: Array<Record<string, string | boolean | null>> }>(`/api/v1/procurement/purchase-orders/${orderId}/erp-history`),
  })
  const links = useQuery({
    queryKey: ['documents', orderId],
    queryFn: () => api<{ items: Array<Record<string, unknown>> }>(`/api/v1/procurement/purchase-orders/${orderId}/documents`),
  })
  const documents = useQuery({
    queryKey: ['document-options'],
    queryFn: () => api<{ items: Array<{ id: string; filename: string; document_type: string }> }>('/api/v1/documents?limit=25'),
  })
  async function associate() {
    setError(null)
    try {
      await api(`/api/v1/procurement/purchase-orders/${orderId}/documents`, {
        method: 'POST',
        body: JSON.stringify({ document_id: documentId, link_type: 'commercial_invoice' }),
      })
      setMessage('Document associated and compared.')
      await queryClient.invalidateQueries({ queryKey: ['documents', orderId] })
    } catch (err) {
      setError((err as ApiError).message)
    }
  }
  return (
    <div className="card">
      <h3>Supplier confirmations</h3>
      {confirmations.isLoading && <p role="status">Loading confirmations…</p>}
      {(confirmations.data?.items ?? []).length === 0 && <p>No supplier confirmation processed yet.</p>}
      {(confirmations.data?.items ?? []).map(confirmation => (
        <div key={confirmation.id}>
          <p><strong>{confirmation.external_confirmation_id}</strong> · {confirmation.status} · version {confirmation.version} · {confirmation.currency_code} {confirmation.total_amount}</p>
          <table className="data-table">
            <thead><tr><th scope="col">SKU</th><th scope="col">Approved quantity</th><th scope="col">Confirmed quantity</th><th scope="col">Approved price</th><th scope="col">Confirmed price</th></tr></thead>
            <tbody>
              {confirmation.lines.map(line => {
                const approved = orderLines.find(item => item.supplier_sku === line.supplier_sku)
                return (
                  <tr key={`${confirmation.id}-${line.supplier_sku}`}>
                    <td>{line.supplier_sku}</td>
                    <td className="numeric">{approved?.quantity ?? '—'}</td>
                    <td className="numeric">{line.quantity}</td>
                    <td className="numeric">{approved?.unit_price ?? '—'}</td>
                    <td className="numeric">{line.unit_price}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      ))}
      <h3>ERP synchronization</h3>
      {erpHistory.data?.mapping ? (
        <p>External identifier <strong>{String(erpHistory.data.mapping.external_id)}</strong> · revision {String(erpHistory.data.mapping.erp_revision)} · {String(erpHistory.data.mapping.sync_status)} · {String(erpHistory.data.mapping.erp_status)}</p>
      ) : <p>No ERP mapping for this order yet.</p>}
      <table className="data-table">
        <caption>ERP synchronization history</caption>
        <thead><tr><th scope="col">Direction</th><th scope="col">Status</th><th scope="col">Error</th></tr></thead>
        <tbody>
          {(erpHistory.data?.items ?? []).map((item, index) => (
            <tr key={String(item.id ?? index)}>
              <td>{String(item.direction)}</td><td>{String(item.status)}</td><td>{String(item.error_code ?? '—')}</td>
            </tr>
          ))}
          {(erpHistory.data?.items ?? []).length === 0 && <tr><td colSpan={3}>No synchronization attempts recorded.</td></tr>}
        </tbody>
      </table>
      <h3>Associated trade documents</h3>
      <div className="filters">
        <label><span>Document</span>
          <select value={documentId} onChange={event => setDocumentId(event.target.value)} aria-label="Trade document">
            <option value="">Select a document…</option>
            {(documents.data?.items ?? []).map(item => <option key={item.id} value={item.id}>{item.filename} · {item.document_type}</option>)}
          </select>
        </label>
        <button className="button" disabled={!documentId} onClick={associate}>Associate and compare</button>
      </div>
      <table className="data-table">
        <caption>Document comparison results</caption>
        <thead><tr><th scope="col">File</th><th scope="col">Link type</th><th scope="col">Status</th><th scope="col">Checksum</th></tr></thead>
        <tbody>
          {(links.data?.items ?? []).map((item, index) => (
            <tr key={String(item.id ?? index)}>
              <td>{String(item.filename ?? '')}</td><td>{String(item.link_type)}</td><td>{String(item.status)}</td>
              <td>{item.document_checksum ? `${String(item.document_checksum).slice(0, 12)}…` : '—'}</td>
            </tr>
          ))}
          {(links.data?.items ?? []).length === 0 && <tr><td colSpan={4}>No trade document linked yet.</td></tr>}
        </tbody>
      </table>
      {message && <p role="status">{message}</p>}
      {error && <p role="alert">{error}</p>}
    </div>
  )
}


export function NewOrderPanel({ requestId, onCreated }: { requestId: string | null; onCreated: (orderId: string) => void }) {
  const queryClient = useQueryClient()
  const [supplierId, setSupplierId] = useState('')
  const [currency, setCurrency] = useState('USD')
  const [delivery, setDelivery] = useState('')
  const [paymentTerms, setPaymentTerms] = useState('Net 30')
  const [incoterms, setIncoterms] = useState('FOB')
  const [destination, setDestination] = useState('Hong Kong')
  const [charges, setCharges] = useState('0')
  const [lines, setLines] = useState<LineDraft[]>([emptyLine()])
  const [message, setMessage] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  async function submit(event: React.FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const created = await api<{ id: string; order_number: string; total_amount: string }>('/api/v1/procurement/purchase-orders', {
        method: 'POST',
        body: JSON.stringify({
          supplier_id: supplierId,
          currency_code: currency,
          purchase_request_id: requestId || null,
          requested_delivery_date: delivery || null,
          payment_terms: paymentTerms,
          incoterms,
          shipping_destination: destination,
          charges,
          lines: lines.map((line, index) => ({
            line_number: index + 1,
            product_id: line.product_id || null,
            supplier_sku: line.supplier_sku || null,
            description: line.description,
            quantity: line.quantity,
            uom: line.uom,
            unit_price: line.unit_price,
            discount_percent: line.discount_percent,
          })),
        }),
      })
      setMessage(`Created ${created.order_number} with an authoritative total of ${currency} ${created.total_amount}.`)
      await queryClient.invalidateQueries({ queryKey: ['procurement-orders'] })
      await queryClient.invalidateQueries({ queryKey: ['procurement-overview'] })
      onCreated(created.id)
    } catch (err) {
      setError((err as ApiError).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <form className="card" onSubmit={submit}>
      <h2>Create purchase order{requestId ? ' from request' : ''}</h2>
      <SearchSelect label="Supplier" kind="suppliers" value={supplierId} onChange={setSupplierId} required />
      <div className="filters">
        <label><span>Currency *</span>
          <select value={currency} onChange={event => setCurrency(event.target.value)} aria-label="Order currency">
            {['USD', 'HKD', 'CNY'].map(code => <option key={code} value={code}>{code}</option>)}
          </select>
        </label>
        <label><span>Requested delivery</span>
          <input type="date" value={delivery} onChange={event => setDelivery(event.target.value)} aria-label="Requested delivery date" />
        </label>
        <label><span>Payment terms</span>
          <input value={paymentTerms} onChange={event => setPaymentTerms(event.target.value)} aria-label="Payment terms" />
        </label>
        <label><span>Incoterms</span>
          <input value={incoterms} onChange={event => setIncoterms(event.target.value)} aria-label="Incoterms" />
        </label>
        <label><span>Destination</span>
          <input value={destination} onChange={event => setDestination(event.target.value)} aria-label="Shipping destination" />
        </label>
        <label><span>Additional charges</span>
          <input value={charges} onChange={event => setCharges(event.target.value)} aria-label="Additional charges" inputMode="decimal" />
        </label>
      </div>
      <LineEditor lines={lines} setLines={setLines} withDiscount />
      <button className="button primary" type="submit" disabled={busy || !supplierId}>
        <Send size={16} /> {busy ? 'Creating…' : 'Create purchase order'}
      </button>
      {message && <p role="status" className="notice"><CheckCircle2 size={16} /> {message}</p>}
      {error && <p role="alert" className="notice danger"><AlertTriangle size={16} /> {error}</p>}
    </form>
  )
}


export function ReconciliationPanel({ user }: { user: CurrentUser | null }) {
  const queryClient = useQueryClient()
  const orders = useQuery({
    queryKey: ['procurement-orders', 'recon'],
    queryFn: () => api<{ items: Array<{ id: string; order_number: string; currency_code: string; status: string }> }>('/api/v1/procurement/purchase-orders?limit=25&status=confirmed'),
  })
  const history = useQuery({
    queryKey: ['reconciliations'],
    queryFn: () => api<{ items: Array<Record<string, string>> }>('/api/v1/procurement/reconciliations?limit=25'),
  })
  const [orderId, setOrderId] = useState('')
  const [reportCurrency, setReportCurrency] = useState('USD')
  const [rateDate, setRateDate] = useState('')
  const [message, setMessage] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  async function create() {
    setError(null)
    try {
      const result = await api<Record<string, unknown>>(`/api/v1/procurement/purchase-orders/${orderId}/reconciliations`, {
        method: 'POST',
        body: JSON.stringify({ report_currency: reportCurrency, rate_date: rateDate || null }),
      })
      const snapshot = (result.rate_snapshot ?? {}) as Record<string, string>
      setMessage(`Reconciliation ${String(result.reconciliation_number)}: ${String(result.status)} · difference ${String(result.difference ?? '0')} · rate ${snapshot.rate ?? 'n/a'} (${snapshot.path ?? 'n/a'})`)
      await queryClient.invalidateQueries({ queryKey: ['reconciliations'] })
    } catch (err) {
      setError((err as ApiError).message)
    }
  }
  return (
    <div className="card">
      <h2>Currency reconciliation</h2>
      <div className="filters">
        <label><span>Confirmed order</span>
          <select value={orderId} onChange={event => setOrderId(event.target.value)} aria-label="Order to reconcile">
            <option value="">Select an order…</option>
            {(orders.data?.items ?? []).map(item => <option key={item.id} value={item.id}>{item.order_number} · {item.currency_code}</option>)}
          </select>
        </label>
        <label><span>Reporting currency</span>
          <select value={reportCurrency} onChange={event => setReportCurrency(event.target.value)} aria-label="Reporting currency">
            {['USD', 'HKD', 'CNY'].map(code => <option key={code} value={code}>{code}</option>)}
          </select>
        </label>
        <label><span>Rate date</span>
          <input type="date" value={rateDate} onChange={event => setRateDate(event.target.value)} aria-label="Rate date" />
        </label>
        <button className="button primary" disabled={!orderId || !can(user, 'reconciliation.write')} onClick={create}>Create reconciliation</button>
      </div>
      {message && <p role="status" className="notice"><CheckCircle2 size={16} /> {message}</p>}
      {error && <p role="alert" className="notice danger"><AlertTriangle size={16} /> {error}</p>}
      <table className="data-table">
        <caption>Reconciliation history ({history.data?.items?.length ?? 0})</caption>
        <thead><tr><th scope="col">Number</th><th scope="col">Status</th><th scope="col">Base</th><th scope="col">Report</th><th scope="col">Order total</th><th scope="col">Difference</th><th scope="col">Rate date</th></tr></thead>
        <tbody>
          {(history.data?.items ?? []).map(item => (
            <tr key={item.id}>
              <td>{item.reconciliation_number}</td><td>{item.status}</td><td>{item.base_currency}</td>
              <td>{item.report_currency}</td><td className="numeric">{item.order_total}</td>
              <td className="numeric">{item.difference ?? '—'}</td><td>{item.rate_date}</td>
            </tr>
          ))}
          {(history.data?.items ?? []).length === 0 && <tr><td colSpan={7}>No reconciliation recorded yet.</td></tr>}
        </tbody>
      </table>
    </div>
  )
}

