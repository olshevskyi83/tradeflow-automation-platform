import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useRef, useState, type ChangeEvent, type DragEvent } from 'react'
import { Download, FileText, RefreshCw, Upload } from 'lucide-react'
import { api, ApiError, url, type CurrentUser, type Page } from './api'

type DocumentStatus =
  | 'uploaded'
  | 'queued'
  | 'processing'
  | 'extracted'
  | 'validation_failed'
  | 'ready_for_review'
  | 'approved'
  | 'rejected'
  | 'failed'
  | 'archived'

export interface DocumentSummary {
  id: string
  filename: string
  document_type: string
  status: DocumentStatus
  page_count: number
  size_bytes: number
  supplier_id: string | null
  text_engine: string | null
  ocr_engine: string | null
  created_at: string
  processed_at: string | null
  classification_confidence: number | null
  sha256: string
  duplicate_of_id: string | null
  warnings: string[]
}

export interface ExtractedFieldView {
  id: string
  field_name: string
  raw_value: string | null
  normalized_value: string | null
  confidence: number | null
  page_number: number | null
  corrected: boolean
}

export interface LineItemView {
  id: string
  line_number: number
  internal_sku: string | null
  supplier_sku: string | null
  description: string | null
  hs_code: string | null
  quantity: number | null
  uom: string | null
  unit_price: number | null
  line_amount: number | null
  package_quantity: number | null
  gross_weight: number | null
  net_weight: number | null
  country_of_origin: string | null
  corrected: boolean
}

export interface ValidationIssueView {
  id: string
  rule_id: string
  category: string
  severity: 'error' | 'warning' | 'info'
  field_name: string | null
  line_number: number | null
  actual_value: string | null
  expected_value: string | null
  message: string
  resolution_status: string
}

export interface JobView {
  id: string
  status: string
  stage: string
  progress: number
  attempts: number
  max_attempts: number
  error_code: string | null
  error_message: string | null
  created_at: string
  completed_at: string | null
  metrics: Record<string, unknown>
}

function pageWindow(current: number, total: number, size = 9): number[] {
  const half = Math.floor(size / 2)
  const start = Math.max(1, Math.min(current - half, total - size + 1))
  return Array.from({ length: Math.min(size, total) }, (_, offset) => start + offset)
}

export interface DocumentDetail extends DocumentSummary {
  content_type: string
  extension: string
  profile_name: string | null
  profile_version: string | null
  pages: Array<{
    page_number: number
    text_source: string
    char_count: number
    ocr_confidence: number | null
    image_available: boolean
  }>
  extraction: {
    id: string
    revision: number
    text_engine: string
    engine_version: string | null
    ocr_languages: string | null
    profile_name: string
    profile_version: string
    duration_ms: number | null
    completed_at: string | null
    warnings: string[]
    header: Record<string, string | null>
  } | null
  fields: ExtractedFieldView[]
  lines: LineItemView[]
  issues: ValidationIssueView[]
  jobs: JobView[]
  reviews: Array<{
    id: string
    decision: string
    comments: string | null
    override_used: boolean
    override_justification: string | null
    decided_at: string
  }>
}

export interface GeneratedInvoice {
  id: string
  invoice_number: string
  issue_date: string
  currency: string
  total: number
  status: string
  generated_at: string | null
  download_path: string
  export_path: string
}

export interface GeneratedPackingList {
  id: string
  packing_list_number: string
  issue_date: string
  total_packages: number
  total_gross_weight: number
  total_net_weight: number
  status: string
  generated_at: string | null
  download_path: string
  export_path: string
}

interface SummaryResponse {
  by_status: Record<string, number>
  by_type: Record<string, number>
  total: number
  open_blocking_issues: number
  active_jobs: number
}

const STATUS_LABELS: Record<DocumentStatus, string> = {
  uploaded: 'Uploaded',
  queued: 'Queued',
  processing: 'Processing',
  extracted: 'Extracted',
  validation_failed: 'Blocking issues',
  ready_for_review: 'Ready for review',
  approved: 'Approved',
  rejected: 'Rejected',
  failed: 'Failed',
  archived: 'Archived',
}

const TYPE_LABELS: Record<string, string> = {
  commercial_invoice: 'Commercial Invoice',
  proforma_invoice: 'Proforma Invoice',
  packing_list: 'Packing List',
  purchase_order: 'Purchase Order',
  supplier_quotation: 'Supplier Quotation',
  supplier_price_list: 'Supplier Price List',
  bill_of_lading: 'Bill of Lading',
  air_waybill: 'Air Waybill',
  unknown: 'Unknown',
}

export const formatBytes = (bytes: number): string =>
  bytes > 1024 * 1024
    ? `${(bytes / 1024 / 1024).toFixed(1)} MB`
    : `${Math.max(1, Math.round(bytes / 1024))} KB`

export const formatDateTime = (value: string | null): string =>
  value ? new Date(value).toLocaleString() : '—'

const statusTone = (status: DocumentStatus): string =>
  status === 'approved'
    ? 'badge success'
    : ['validation_failed', 'failed', 'rejected'].includes(status)
      ? 'badge danger'
      : 'badge muted'


export function DocumentsPage() {
  const queryClient = useQueryClient()
  const me = useQuery({
    queryKey: ['documents-me'],
    queryFn: () => api<CurrentUser>('/api/v1/auth/me'),
  })
  const [selected, setSelected] = useState<string | null>(null)
  const [status, setStatus] = useState('')
  const [documentType, setDocumentType] = useState('')
  const [search, setSearch] = useState('')
  const [offset, setOffset] = useState(0)
  const [uploadMessage, setUploadMessage] = useState<string | null>(null)
  const [uploadError, setUploadError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const fileInput = useRef<HTMLInputElement>(null)
  const permissions = new Set(me.data?.permissions ?? [])

  const summary = useQuery({
    queryKey: ['documents-summary'],
    queryFn: () => api<SummaryResponse>('/api/v1/documents/summary'),
    refetchInterval: 15000,
  })
  const list = useQuery({
    queryKey: ['documents', status, documentType, search, offset],
    queryFn: () =>
      api<Page<DocumentSummary> & { total: number }>(
        url('/api/v1/documents', {
          status,
          document_type: documentType,
          search,
          limit: 25,
          offset,
        }),
      ),
    refetchInterval: 10000,
  })

  async function uploadFiles(files: FileList | null) {
    if (!files || files.length === 0) return
    setUploadError(null)
    setUploadMessage(null)
    setBusy(true)
    try {
      for (const file of Array.from(files)) {
        const form = new FormData()
        form.append('file', file)
        form.append('auto_process', 'true')
        const created = await api<{ document: DocumentSummary }>('/api/v1/documents', {
          method: 'POST',
          body: form,
        })
        setUploadMessage(`${created.document.filename} queued for processing.`)
        setSelected(created.document.id)
      }
      await queryClient.invalidateQueries({ queryKey: ['documents'] })
      await queryClient.invalidateQueries({ queryKey: ['documents-summary'] })
    } catch (error) {
      const apiError = error as ApiError
      setUploadError(
        apiError.code === 'duplicate_document'
          ? 'This file matches a document already uploaded (same SHA-256 checksum).'
          : apiError.message,
      )
    } finally {
      setBusy(false)
      if (fileInput.current) fileInput.current.value = ''
    }
  }

  function onDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault()
    void uploadFiles(event.dataTransfer.files)
  }

  function onSelect(event: ChangeEvent<HTMLInputElement>) {
    void uploadFiles(event.target.files)
  }

  return (
    <>
      <div className="page-header">
        <div>
          <h1>Documents</h1>
          <p>Ingest supplier documents, review extracted data and issue trade documents.</p>
        </div>
        {permissions.has('document.ingest') && (
          <button
            className="button primary"
            onClick={() => fileInput.current?.click()}
            disabled={busy}
          >
            <Upload size={16}/> {busy ? 'Uploading…' : 'Upload document'}
          </button>
        )}
      </div>

      <div className="metrics">
        <div className="metric card">
          <span>Documents</span>
          <strong>{summary.data?.total ?? 0}</strong>
          <small>All statuses</small>
        </div>
        <div className="metric card">
          <span>Awaiting review</span>
          <strong>
            {(summary.data?.by_status.ready_for_review ?? 0) +
              (summary.data?.by_status.validation_failed ?? 0)}
          </strong>
          <small>Ready or blocked</small>
        </div>
        <div className="metric card">
          <span>Approved</span>
          <strong>{summary.data?.by_status.approved ?? 0}</strong>
          <small>Generation enabled</small>
        </div>
        <div className="metric card">
          <span>Active jobs</span>
          <strong>{summary.data?.active_jobs ?? 0}</strong>
          <small>{summary.data?.open_blocking_issues ?? 0} open blocking issues</small>
        </div>
      </div>

      {permissions.has('document.ingest') && (
        <div
          className="card dropzone"
          onDragOver={event => event.preventDefault()}
          onDrop={onDrop}
          data-testid="document-dropzone"
        >
          <FileText size={26}/>
          <div>
            <strong>Drag files here or choose files</strong>
            <p>
              PDF, PNG, JPEG, TIFF, XLSX or CSV. Files are checksummed and processed by the local
              OCR worker.
            </p>
          </div>
          <label className="button">
            Choose files
            <input
              ref={fileInput}
              type="file"
              className="visually-hidden"
              multiple
              accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.xlsx,.csv"
              onChange={onSelect}
            />
          </label>
        </div>
      )}
      {uploadMessage && <p className="notice" role="status">{uploadMessage}</p>}
      {uploadError && <p className="notice danger" role="alert">{uploadError}</p>}


      <section className="card">
        <div className="toolbar">
          <div className="search-box">
            <FileText size={16}/>
            <input
              aria-label="Search documents"
              placeholder="Search by filename"
              value={search}
              onChange={event => {
                setSearch(event.target.value)
                setOffset(0)
              }}
            />
          </div>
          <label className="inline-field">
            Status
            <select
              aria-label="Filter by status"
              value={status}
              onChange={event => {
                setStatus(event.target.value)
                setOffset(0)
              }}
            >
              <option value="">All</option>
              {Object.entries(STATUS_LABELS).map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
          </label>
          <label className="inline-field">
            Type
            <select
              aria-label="Filter by document type"
              value={documentType}
              onChange={event => {
                setDocumentType(event.target.value)
                setOffset(0)
              }}
            >
              <option value="">All</option>
              {Object.entries(TYPE_LABELS).map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
          </label>
          <button className="button" onClick={() => void list.refetch()}>
            <RefreshCw size={15}/> Refresh
          </button>
        </div>
        {list.isError && (
          <p className="notice danger" role="alert">{(list.error as ApiError).message}</p>
        )}
        <div className="table-scroll" tabIndex={0}>
          <table>
            <caption className="visually-hidden">Document registry</caption>
            <thead>
              <tr>
                <th scope="col">File</th>
                <th scope="col">Type</th>
                <th scope="col">Status</th>
                <th scope="col">Pages</th>
                <th scope="col">Engine</th>
                <th scope="col">Uploaded</th>
                <th scope="col">Actions</th>
              </tr>
            </thead>
            <tbody>
              {(list.data?.items ?? []).map(document => (
                <tr key={document.id}>
                  <td>
                    <strong>{document.filename}</strong>
                    <span className="block">
                      {formatBytes(document.size_bytes)} · {document.sha256.slice(0, 12)}…
                    </span>
                  </td>
                  <td>{TYPE_LABELS[document.document_type] ?? document.document_type}</td>
                  <td>
                    <span className={statusTone(document.status)}>
                      {STATUS_LABELS[document.status]}
                    </span>
                  </td>
                  <td>{document.page_count}</td>
                  <td>{document.text_engine ?? '—'}</td>
                  <td>{formatDateTime(document.created_at)}</td>
                  <td>
                    <button className="button" onClick={() => setSelected(document.id)}>
                      Review
                    </button>
                  </td>
                </tr>
              ))}
              {list.data && list.data.items.length === 0 && (
                <tr><td colSpan={7}>No documents match the current filters.</td></tr>
              )}
            </tbody>
          </table>
        </div>
        <div className="pagination">
          <span>
            {list.data
              ? `${Math.min(offset + 1, list.data.total)}–${Math.min(offset + 25, list.data.total)} of ${list.data.total}`
              : 'Loading…'}
          </span>
          <span>
            <button
              className="button"
              disabled={offset === 0}
              onClick={() => setOffset(Math.max(0, offset - 25))}
            >
              Previous
            </button>
            <button
              className="button"
              disabled={!list.data || offset + 25 >= list.data.total}
              onClick={() => setOffset(offset + 25)}
            >
              Next
            </button>
          </span>
        </div>
      </section>

      {selected && (
        <DocumentWorkspace
          documentId={selected}
          permissions={permissions}
          onClose={() => setSelected(null)}
        />
      )}
    </>
  )
}



type WorkspaceTab = 'overview' | 'data' | 'validation' | 'review' | 'generated'

const TABS: Array<{ id: WorkspaceTab; label: string }> = [
  { id: 'overview', label: 'Overview' },
  { id: 'data', label: 'Extracted data' },
  { id: 'validation', label: 'Validation' },
  { id: 'review', label: 'Review' },
  { id: 'generated', label: 'Generated documents' },
]

function DocumentWorkspace({
  documentId,
  permissions,
  onClose,
}: {
  documentId: string
  permissions: Set<string>
  onClose: () => void
}) {
  const queryClient = useQueryClient()
  const [tab, setTab] = useState<WorkspaceTab>('overview')
  const [page, setPage] = useState(1)
  const [comments, setComments] = useState('')
  const [justification, setJustification] = useState('')
  const [actionError, setActionError] = useState<string | null>(null)
  const [actionMessage, setActionMessage] = useState<string | null>(null)
  const [fieldDrafts, setFieldDrafts] = useState<Record<string, string>>({})
  const [lineDrafts, setLineDrafts] = useState<Record<string, { quantity: string; unit_price: string }>>({})

  const detail = useQuery({
    queryKey: ['document', documentId],
    queryFn: () => api<DocumentDetail>(`/api/v1/documents/${documentId}`),
    refetchInterval: query =>
      ['queued', 'processing', 'uploaded'].includes(
        (query.state.data as DocumentDetail | undefined)?.status ?? '',
      )
        ? 2500
        : false,
  })
  const generated = useQuery({
    queryKey: ['document-generated', documentId],
    queryFn: () =>
      api<{ invoices: GeneratedInvoice[]; packing_lists: GeneratedPackingList[] }>(
        `/api/v1/documents/${documentId}/generated`,
      ),
  })

  function refresh() {
    void queryClient.invalidateQueries({ queryKey: ['document', documentId] })
    void queryClient.invalidateQueries({ queryKey: ['document-generated', documentId] })
    void queryClient.invalidateQueries({ queryKey: ['documents'] })
    void queryClient.invalidateQueries({ queryKey: ['documents-summary'] })
  }

  function handleError(error: unknown) {
    const apiError = error as ApiError
    setActionError(apiError.message)
    setActionMessage(null)
  }

  const process = useMutation({
    mutationFn: () =>
      api(`/api/v1/documents/${documentId}/process?run_inline=true`, { method: 'POST' }),
    onSuccess: () => {
      setActionError(null)
      setActionMessage('Document reprocessed.')
      refresh()
    },
    onError: handleError,
  })

  const correctField = useMutation({
    mutationFn: (payload: { field: string; value: string }) =>
      api(`/api/v1/documents/${documentId}/fields/${payload.field}`, {
        method: 'PATCH',
        body: JSON.stringify({ normalized_value: payload.value, reason: 'manual correction' }),
      }),
    onSuccess: () => {
      setActionError(null)
      setActionMessage('Field corrected and stored with revision history.')
      refresh()
    },
    onError: handleError,
  })

  const correctLine = useMutation({
    mutationFn: (payload: { id: string; quantity: string; unit_price: string }) =>
      api(`/api/v1/documents/${documentId}/lines/${payload.id}`, {
        method: 'PATCH',
        body: JSON.stringify({ quantity: payload.quantity, unit_price: payload.unit_price }),
      }),
    onSuccess: () => {
      setActionError(null)
      setActionMessage('Line item corrected.')
      refresh()
    },
    onError: handleError,
  })

  const revalidate = useMutation({
    mutationFn: () => api(`/api/v1/documents/${documentId}/validate`, { method: 'POST' }),
    onSuccess: () => {
      setActionError(null)
      setActionMessage('Validation re-run against the current data.')
      refresh()
    },
    onError: handleError,
  })

  const review = useMutation({
    mutationFn: (payload: { decision: 'approve' | 'reject' }) =>
      api(`/api/v1/documents/${documentId}/review`, {
        method: 'POST',
        body: JSON.stringify({
          decision: payload.decision,
          comments: comments || null,
          override_justification: justification || null,
        }),
      }),
    onSuccess: (_data, variables) => {
      setActionError(null)
      setActionMessage(variables.decision === 'approve' ? 'Document approved.' : 'Document rejected.')
      refresh()
    },
    onError: handleError,
  })

  const generateInvoice = useMutation({
    mutationFn: () => api(`/api/v1/documents/${documentId}/invoices`, { method: 'POST', body: JSON.stringify({}) }),
    onSuccess: () => {
      setActionError(null)
      setActionMessage('Commercial invoice generated.')
      refresh()
    },
    onError: handleError,
  })

  const generatePacking = useMutation({
    mutationFn: () =>
      api(`/api/v1/documents/${documentId}/packing-lists`, { method: 'POST', body: JSON.stringify({}) }),
    onSuccess: () => {
      setActionError(null)
      setActionMessage('Packing list generated.')
      refresh()
    },
    onError: handleError,
  })


  if (detail.isLoading) {
    return <section className="card"><p role="status">Loading document…</p></section>
  }
  if (detail.isError || !detail.data) {
    return (
      <section className="card">
        <p className="notice danger" role="alert">
          {(detail.error as ApiError | null)?.message ?? 'Document not available.'}
        </p>
        <button className="button" onClick={onClose}>Close</button>
      </section>
    )
  }
  const document = detail.data
  const canIngest = permissions.has('document.ingest')
  const canReview = permissions.has('document.review')
  const canGenerate = permissions.has('document.generate')
  const reviewable = ['extracted', 'validation_failed', 'ready_for_review'].includes(
    document.status,
  )
  const pages = Math.max(1, document.pages.length)
  const currentPage = Math.min(Math.max(1, page), pages)
  const visiblePages = pageWindow(currentPage, pages)
  function prefetchNeighbours() {
    for (const offset of [-1, 1]) {
      const neighbour = currentPage + offset
      if (neighbour < 1 || neighbour > pages) continue
      if (!document.pages[neighbour - 1]?.image_available) continue
      const image = new Image()
      image.src = `/api/v1/documents/${document.id}/pages/${neighbour}/image`
    }
  }
  function shiftPage(delta: number) {
    setPage(Math.min(Math.max(1, currentPage + delta), pages))
  }

  return (
    <section className="card workspace" aria-label={`Document workspace for ${document.filename}`}>
      <div className="card-head">
        <div>
          <h2>{document.filename}</h2>
          <p className="block">
            {TYPE_LABELS[document.document_type] ?? document.document_type} ·{' '}
            <span className={statusTone(document.status)}>{STATUS_LABELS[document.status]}</span> ·{' '}
            {document.text_engine ?? 'not extracted'}
            {document.extraction?.profile_name
              ? ` · profile ${document.extraction.profile_name}`
              : ''}
          </p>
        </div>
        <div className="workspace-actions">
          {canIngest && (
            <button
              className="button"
              onClick={() => process.mutate()}
              disabled={process.isPending}
            >
              <RefreshCw size={15}/> {process.isPending ? 'Reprocessing…' : 'Reprocess'}
            </button>
          )}
          <a className="button" href={`/api/v1/documents/${document.id}/file`}>
            <Download size={15}/> Original
          </a>
          <button className="button" onClick={onClose}>Close</button>
        </div>
      </div>

      {actionError && <p className="notice danger" role="alert">{actionError}</p>}
      {actionMessage && <p className="notice" role="status">{actionMessage}</p>}

      <div className="doc-tabs" role="tablist" aria-label="Document workspace sections">
        {TABS.map(entry => (
          <button
            key={entry.id}
            role="tab"
            aria-selected={tab === entry.id}
            className={tab === entry.id ? 'doc-tab active' : 'doc-tab'}
            onClick={() => setTab(entry.id)}
          >
            {entry.label}
            {entry.id === 'validation' && document.issues.length > 0 && (
              <span className="tab-count">{document.issues.length}</span>
            )}
          </button>
        ))}
      </div>


      {tab === 'overview' && (
        <div className="doc-panel">
          <div className="section-grid">
            <div>
              <div className="detail-grid">
                <div><small>Status</small><strong>{STATUS_LABELS[document.status]}</strong></div>
                <div>
                  <small>Document type</small>
                  <strong>{TYPE_LABELS[document.document_type] ?? document.document_type}</strong>
                </div>
                <div><small>Pages</small><strong>{document.page_count}</strong></div>
                <div><small>Text engine</small><strong>{document.text_engine ?? '—'}</strong></div>
                <div><small>OCR languages</small><strong>{document.extraction?.ocr_languages ?? '—'}</strong></div>
                <div>
                  <small>Processing duration</small>
                  <strong>
                    {document.extraction?.duration_ms ? `${document.extraction.duration_ms} ms` : '—'}
                  </strong>
                </div>
                <div>
                  <small>Classification confidence</small>
                  <strong>
                    {document.classification_confidence
                      ? `${Math.round(document.classification_confidence * 100)}%`
                      : '—'}
                  </strong>
                </div>
                <div><small>Checksum</small><strong>{document.sha256.slice(0, 16)}…</strong></div>
              </div>
              {document.warnings.length > 0 && (
                <ul className="warning-list">
                  {document.warnings.map(warning => <li key={warning}>{warning}</li>)}
                </ul>
              )}
              <h3>Recent processing jobs</h3>
              <div className="table-scroll" tabIndex={0}>
                <table>
                  <thead>
                    <tr>
                      <th scope="col">Status</th>
                      <th scope="col">Stage</th>
                      <th scope="col">Attempts</th>
                      <th scope="col">Started</th>
                    </tr>
                  </thead>
                  <tbody>
                    {document.jobs.map(job => (
                      <tr key={job.id}>
                        <td>{job.status}</td>
                        <td>{job.stage}</td>
                        <td>{job.attempts}/{job.max_attempts}</td>
                        <td>{formatDateTime(job.created_at)}</td>
                      </tr>
                    ))}
                    {document.jobs.length === 0 && <tr><td colSpan={4}>No jobs recorded.</td></tr>}
                  </tbody>
                </table>
              </div>
            </div>
            <div>
              <h3 id="source-preview-heading">Source preview</h3>
              <div
                className="preview"
                role="region"
                aria-labelledby="source-preview-heading"
                tabIndex={0}
                onKeyDown={event => {
                  if (event.key === 'ArrowLeft') {
                    event.preventDefault()
                    shiftPage(-1)
                  } else if (event.key === 'ArrowRight') {
                    event.preventDefault()
                    shiftPage(1)
                  }
                }}
              >
                {document.pages[currentPage - 1]?.image_available ? (
                  <img
                    src={`/api/v1/documents/${document.id}/pages/${currentPage}/image`}
                    alt={`Rendered page ${currentPage} of ${document.filename}`}
                    loading="lazy"
                    onLoad={prefetchNeighbours}
                  />
                ) : (
                  <p className="notice">
                    No page image stored. Native PDF text was used, so rasterisation was skipped.
                  </p>
                )}
              </div>
              {pages > 1 && (
                <div className="preview-strip" role="group" aria-label="Document pages">
                  {visiblePages.map(pageNumber => (
                    <button
                      key={pageNumber}
                      className={`preview-thumb ${pageNumber === currentPage ? 'active' : ''}`}
                      onClick={() => setPage(pageNumber)}
                      aria-label={`Show page ${pageNumber}`}
                      aria-current={pageNumber === currentPage ? 'page' : undefined}
                    >
                      Page {pageNumber}
                    </button>
                  ))}
                </div>
              )}
              <div className="preview-nav">
                <button
                  className="button"
                  onClick={() => shiftPage(-1)}
                  disabled={currentPage <= 1}
                >
                  Previous page
                </button>
                <label className="preview-jump">
                  Page
                  <input
                    type="number"
                    min={1}
                    max={pages}
                    value={currentPage}
                    aria-label="Go to page"
                    onChange={event => {
                      const next = Number(event.target.value)
                      if (!Number.isFinite(next)) return
                      setPage(Math.min(Math.max(1, Math.trunc(next)), pages))
                    }}
                  />
                  of {pages}
                </label>
                <button
                  className="button"
                  onClick={() => shiftPage(1)}
                  disabled={currentPage >= pages}
                >
                  Next page
                </button>
              </div>
            </div>
          </div>
        </div>
      )}


      {tab === 'data' && (
        <div className="doc-panel">
          <h3>Header fields</h3>
          {document.fields.length === 0 ? (
            <p className="notice">No header fields extracted yet.</p>
          ) : (
            <div className="table-scroll" tabIndex={0}>
              <table>
                <thead>
                  <tr>
                    <th scope="col">Field</th>
                    <th scope="col">Extracted value</th>
                    <th scope="col">Normalized value</th>
                    <th scope="col">Page</th>
                    <th scope="col">Correct</th>
                  </tr>
                </thead>
                <tbody>
                  {document.fields.map(field => (
                    <tr key={field.id}>
                      <td>{field.field_name.replaceAll('_', ' ')}</td>
                      <td>{field.raw_value ?? '—'}</td>
                      <td>
                        <input
                          aria-label={`Normalized value for ${field.field_name}`}
                          value={fieldDrafts[field.field_name] ?? field.normalized_value ?? ''}
                          onChange={event =>
                            setFieldDrafts({ ...fieldDrafts, [field.field_name]: event.target.value })
                          }
                        />
                        {field.corrected && <span className="block">corrected</span>}
                      </td>
                      <td>{field.page_number ?? '—'}</td>
                      <td>
                        <button
                          className="button"
                          disabled={!canIngest}
                          onClick={() =>
                            correctField.mutate({
                              field: field.field_name,
                              value: fieldDrafts[field.field_name] ?? field.normalized_value ?? '',
                            })
                          }
                        >
                          Save
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <h3>Line items</h3>
          {document.lines.length === 0 ? (
            <p className="notice">No line items extracted yet.</p>
          ) : (
            <div className="table-scroll" tabIndex={0}>
              <table>
                <thead>
                  <tr>
                    <th scope="col">#</th>
                    <th scope="col">SKU</th>
                    <th scope="col">Description</th>
                    <th scope="col">HS</th>
                    <th scope="col">Qty</th>
                    <th scope="col">Unit price</th>
                    <th scope="col">Amount</th>
                    <th scope="col">Correct</th>
                  </tr>
                </thead>
                <tbody>
                  {document.lines.map(line => {
                    const draft = lineDrafts[line.id] ?? {
                      quantity: line.quantity === null ? '' : String(line.quantity),
                      unit_price: line.unit_price === null ? '' : String(line.unit_price),
                    }
                    return (
                      <tr key={line.id}>
                        <td>{line.line_number}</td>
                        <td>{line.supplier_sku ?? '—'}</td>
                        <td>{line.description ?? '—'}</td>
                        <td>{line.hs_code ?? '—'}</td>
                        <td>
                          <input
                            aria-label={`Quantity for line ${line.line_number}`}
                            value={draft.quantity}
                            onChange={event =>
                              setLineDrafts({
                                ...lineDrafts,
                                [line.id]: { ...draft, quantity: event.target.value },
                              })
                            }
                          />
                        </td>
                        <td>
                          <input
                            aria-label={`Unit price for line ${line.line_number}`}
                            value={draft.unit_price}
                            onChange={event =>
                              setLineDrafts({
                                ...lineDrafts,
                                [line.id]: { ...draft, unit_price: event.target.value },
                              })
                            }
                          />
                        </td>
                        <td>{line.line_amount ?? '—'}</td>
                        <td>
                          <button
                            className="button"
                            disabled={!canIngest}
                            onClick={() =>
                              correctLine.mutate({
                                id: line.id,
                                quantity: draft.quantity,
                                unit_price: draft.unit_price,
                              })
                            }
                          >
                            Save
                          </button>
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}
          {canIngest && (
            <button className="button" onClick={() => revalidate.mutate()} disabled={revalidate.isPending}>
              Revalidate document
            </button>
          )}
        </div>
      )}


      {tab === 'validation' && (
        <div className="doc-panel">
          <h3>Validation results</h3>
          {document.issues.length === 0 ? (
            <p className="notice">No validation issues recorded for the current data.</p>
          ) : (
            <ul className="issue-list">
              {document.issues.map(issue => (
                <li key={issue.id} className={`issue ${issue.severity}`}>
                  <span className={`badge ${issue.severity === 'error' ? 'danger' : 'muted'}`}>
                    {issue.severity}
                  </span>
                  <div>
                    <strong>{issue.rule_id} · {issue.message}</strong>
                    <small>
                      {issue.field_name ? `field ${issue.field_name} · ` : ''}
                      {issue.line_number ? `line ${issue.line_number} · ` : ''}
                      actual {issue.actual_value ?? '—'} · expected {issue.expected_value ?? '—'}
                    </small>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {tab === 'review' && (
        <div className="doc-panel">
          <h3>Review decision</h3>
          {!canReview && (
            <p className="notice">Your role can read this document but not review it.</p>
          )}
          {canReview && !reviewable && (
            <p className="notice">
              This document is {STATUS_LABELS[document.status]} and cannot be reviewed again.
            </p>
          )}
          <label className="field">
            Review comments
            <textarea
              value={comments}
              onChange={event => setComments(event.target.value)}
              rows={3}
              placeholder="Notes for the audit trail"
            />
          </label>
          <label className="field">
            Override justification (required only when blocking issues remain)
            <textarea
              value={justification}
              onChange={event => setJustification(event.target.value)}
              rows={3}
              placeholder="Explain why the blocking issues are acceptable"
            />
          </label>
          <div className="form-footer">
            <button
              className="button primary"
              disabled={!canReview || !reviewable || review.isPending}
              onClick={() => review.mutate({ decision: 'approve' })}
            >
              Approve document
            </button>
            <button
              className="button"
              disabled={!canReview || !reviewable || review.isPending}
              onClick={() => review.mutate({ decision: 'reject' })}
            >
              Reject document
            </button>
          </div>
          <h3>Review history</h3>
          {document.reviews.length === 0 ? (
            <p className="notice">No review decisions recorded.</p>
          ) : (
            <ul className="issue-list">
              {document.reviews.map(entry => (
                <li key={entry.id} className="issue">
                  <span className={`badge ${entry.decision === 'approve' ? 'success' : 'danger'}`}>
                    {entry.decision}
                  </span>
                  <div>
                    <strong>{formatDateTime(entry.decided_at)}</strong>
                    <small>
                      {entry.comments ?? 'No comments'}
                      {entry.override_used
                        ? ` · override: ${entry.override_justification ?? ''}`
                        : ''}
                    </small>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}


      {tab === 'generated' && (
        <div className="doc-panel">
          <h3>Generated trade documents</h3>
          {!canGenerate && <p className="notice">Your role cannot generate trade documents.</p>}
          {canGenerate && (
            <div className="form-footer">
              <button
                className="button primary"
                disabled={document.status !== 'approved' || generateInvoice.isPending}
                onClick={() => generateInvoice.mutate()}
              >
                Generate commercial invoice
              </button>
              <button
                className="button"
                disabled={document.status !== 'approved' || generatePacking.isPending}
                onClick={() => generatePacking.mutate()}
              >
                Generate packing list
              </button>
            </div>
          )}
          {document.status !== 'approved' && (
            <p className="notice">
              Approve the document before generating invoices or packing lists.
            </p>
          )}
          <div className="table-scroll" tabIndex={0}>
            <table>
              <thead>
                <tr>
                  <th scope="col">Document</th>
                  <th scope="col">Issued</th>
                  <th scope="col">Totals</th>
                  <th scope="col">Files</th>
                </tr>
              </thead>
              <tbody>
                {(generated.data?.invoices ?? []).map(invoice => (
                  <tr key={invoice.id}>
                    <td>Invoice {invoice.invoice_number}</td>
                    <td>{invoice.issue_date}</td>
                    <td>{invoice.currency} {invoice.total}</td>
                    <td className="file-links">
                      <a href={invoice.download_path}>PDF</a>
                      <a href={`${invoice.export_path}?format=json`}>JSON</a>
                      <a href={`${invoice.export_path}?format=csv`}>CSV</a>
                      <a href={`${invoice.export_path}?format=xlsx`}>XLSX</a>
                    </td>
                  </tr>
                ))}
                {(generated.data?.packing_lists ?? []).map(packing => (
                  <tr key={packing.id}>
                    <td>Packing list {packing.packing_list_number}</td>
                    <td>{packing.issue_date}</td>
                    <td>
                      {packing.total_packages} packages · {packing.total_gross_weight} kg gross
                    </td>
                    <td className="file-links">
                      <a href={packing.download_path}>PDF</a>
                      <a href={`${packing.export_path}?format=json`}>JSON</a>
                      <a href={`${packing.export_path}?format=xlsx`}>XLSX</a>
                    </td>
                  </tr>
                ))}
                {generated.data &&
                  generated.data.invoices.length === 0 &&
                  generated.data.packing_lists.length === 0 && (
                    <tr><td colSpan={4}>No generated documents yet.</td></tr>
                  )}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </section>
  )
}

