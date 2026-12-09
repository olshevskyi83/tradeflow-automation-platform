export interface ApiErrorBody { error?: { code: string; message: string; correlation_id?: string }; detail?: string | Array<{ loc: Array<string | number>; msg: string }> }

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public correlationId?: string) {
    super(message)
  }
}

export interface CurrentUser {
  id: string
  organization_id: string
  email: string
  display_name: string
  active: boolean
  roles: string[]
  permissions: string[]
}
export interface Page<T> { items: T[]; limit: number; offset: number }
export interface Supplier { id: string; organization_id: string; name: string; external_id: string; country: string; currency_code: string; active: boolean }
export interface Contact { id: string; supplier_id: string; name: string; email: string; active: boolean }
export interface Product { id: string; organization_id: string; sku: string; description: string; unit: string; hs_code: string | null; active: boolean }
export interface SupplierProduct { id: string; supplier_id: string; product_id: string; supplier_sku: string; active: boolean }
export interface Price { id: string; supplier_product_id: string; amount: string; currency_code: string; minimum_order_quantity: string; lead_days: number; valid_from: string; valid_to: string | null }
export interface Currency { code: string; name: string; minor_units: number; active: boolean }
export interface ExchangeRate { id: string; base_code: string; quote_code: string; rate: string; effective_date: string; source: string; imported_at: string }
export interface Role { id: string; name: string; permissions: string[] }
export interface Permission { code: string; description: string }
export interface AuditEvent { id: string; occurred_at: string; actor_id: string | null; action: string; entity_type: string; entity_id: string | null; outcome: string; correlation_id: string; metadata_safe: Record<string, unknown> }

export interface IntegrationConnection {
  id: string
  name: string | null
  connector_type: 'supplier_rest' | 'supplier_sftp' | 'manual_upload'
  supplier_id: string | null
  partner_id: string
  enabled: boolean
  base_url: string | null
  host: string | null
  port: number | null
  auth_method: string
  remote_directory: string | null
  file_patterns: string[]
  parser_profile: string
  page_size: number
  request_timeout_seconds: number
  max_retries: number
  schedule_interval_seconds: number | null
  known_hosts_path: string | null
  allow_private_network: boolean
  config_version: number
  health_status: 'unknown' | 'healthy' | 'degraded' | 'unreachable'
  health_checked_at: string | null
  last_success_at: string | null
  last_failure_at: string | null
  last_error_code: string | null
  last_error_message: string | null
  has_stored_credential: boolean
  created_at: string
  updated_at: string
}

export interface IntegrationExecution {
  id: string
  connection_id: string
  external_key: string
  trigger_type: string
  mode: string
  outcome: 'running' | 'succeeded' | 'failed' | 'partial' | 'cancelled'
  started_at: string | null
  completed_at: string | null
  duration_ms: number | null
  records_retrieved: number
  records_parsed: number
  records_valid: number
  records_invalid: number
  records_inserted: number
  records_updated: number
  records_unchanged: number
  records_skipped: number
  discrepancy_count: number
  page_count: number
  request_count: number
  retry_count: number
  error_code: string | null
  error_message: string | null
  source_reference: string | null
  cursor_before: string | null
  cursor_after: string | null
  metrics: Record<string, unknown>
  retry_of_id: string | null
  events?: Array<{ sequence: number; stage: string; level: string; message: string; detail: Record<string, unknown>; occurred_at: string }>
  import_batches?: ImportBatchView[]
}

export interface ImportBatchView {
  id: string
  connection_id: string | null
  supplier_id: string | null
  execution_id: string | null
  source_type: 'rest' | 'sftp' | 'manual_upload'
  status: string
  parser_profile: string
  mode: string
  total_records: number
  valid_records: number
  invalid_records: number
  records_inserted: number
  records_updated: number
  records_unchanged: number
  records_skipped: number
  discrepancy_count: number
  duplicate_of_id: string | null
  error_code: string | null
  error_message: string | null
  notes: string | null
  applied_at: string | null
  created_at: string
  preview?: {
    counts: Record<string, number>
    sample: Array<{ row_number: number; supplier_sku: string | null; outcome: string; changes: Array<{ field: string; from: unknown; to: unknown }>; applied: boolean }>
    issues: Array<{ rule_id: string; severity: string; field_name: string | null; message: string; raw_value: string | null; record_id: string | null }>
  }
  discrepancies?: Record<string, number>
}

export interface DiscrepancyView {
  id: string
  batch_id: string
  connection_id: string | null
  supplier_id: string
  product_id: string | null
  supplier_sku: string | null
  category: string
  severity: 'info' | 'low' | 'medium' | 'high'
  status: 'open' | 'resolved' | 'dismissed'
  original_value: Record<string, unknown>
  proposed_value: Record<string, unknown>
  resolution_action: string | null
  resolved_at: string | null
  resolved_by_id: string | null
  review_comment: string | null
  detected_at: string
}

export interface IntegrationOverview {
  connections: { total: number; enabled: number; healthy: number; unreachable: number }
  executions: Record<string, number>
  active_executions: number
  queued_jobs: number
  imports: Record<string, number>
  pending_imports: number
  open_discrepancies: Record<string, number>
  open_discrepancy_total: number
  last_successful_execution_at: string | null
  recent_executions: IntegrationExecution[]
}

export interface SupplierCatalogItem {
  supplier_product_id: string
  product_id: string
  supplier_sku: string
  internal_sku: string
  description: string
  unit: string
  hs_code: string | null
  active: boolean
  product_active: boolean
  amount: string | null
  currency_code: string | null
  minimum_order_quantity: string | null
  lead_days: number | null
  effective_from: string | null
  recorded_at: string | null
}

function cookie(name: string): string {
  return document.cookie.split('; ').find(part => part.startsWith(`${name}=`))?.split('=').slice(1).join('=') || ''
}

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const method = options.method?.toUpperCase() || 'GET'
  const headers = new Headers(options.headers)
  if (typeof options.body === 'string' && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  if (!['GET', 'HEAD', 'OPTIONS'].includes(method)) {
    const csrf = cookie('tradeflow_csrf')
    if (csrf) headers.set('X-CSRF-Token', decodeURIComponent(csrf))
  }
  let response: Response
  try {
    response = await fetch(path, { ...options, credentials: 'include', headers })
  } catch {
    throw new ApiError(0, 'network_error', 'Cannot reach TradeFlow. Check your connection.')
  }
  const body = await response.json().catch(() => ({})) as ApiErrorBody
  if (!response.ok) {
    const details = body.error
    const message = typeof body.detail === 'string' ? body.detail : Array.isArray(body.detail) ? body.detail.map(item => `${item.loc.join('.')}: ${item.msg}`).join('; ') : undefined
    if (response.status === 401 && !path.startsWith('/api/v1/auth/')) window.dispatchEvent(new Event('tradeflow:session-expired'))
    throw new ApiError(response.status, details?.code || 'request_error', details?.message || message || `Request failed (${response.status})`, details?.correlation_id)
  }
  return body as T
}

export const url = (path: string, params: Record<string, string | number | undefined>) => {
  const query = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) if (value !== undefined && value !== '') query.set(key, String(value))
  return `${path}?${query}`
}
