# Supplier Connector Contracts (Engineering Phase 5)

Implementation reference for connector configuration, authentication, transport behaviour and
the API inventory. Simulated reference environments are used for verification; no live
supplier connection is claimed.

## 1. Connector configuration

| Field | Applies to | Rules |
|---|---|---|
| `name` | all | 1–120 characters, unique per organization |
| `connector_type` | all | `supplier_rest`, `supplier_sftp`, `manual_upload` |
| `supplier_id` | all | must belong to the organization (404 otherwise) |
| `enabled` | all | maps to `status` `enabled`/`disabled` |
| `base_url` | REST | absolute `http(s)` URL; no credentials in URL |
| `host`, `port` | SFTP | port 1–65535, default 22 |
| `auth_method` | all | REST: `none`, `bearer`, `api_key`, `basic`; SFTP: `password`, `private_key` |
| `remote_directory`, `file_patterns` | SFTP | absolute directory, up to 10 glob patterns |
| `parser_profile` | all | `supplier_catalog_v1`, `supplier_catalog_eu`, `supplier_catalog_us` |
| `page_size` | REST | 1–1000 |
| `request_timeout_seconds` | all | 1–300 |
| `max_retries` | REST | 0–10 |
| `schedule_interval_seconds` | all | 60–604800, requires the connector to be enabled |
| `known_hosts_path` | SFTP | required; must be readable at connect time |
| `allow_private_network` | all | explicit opt-in for local reference simulators only |

## 2. Authentication adapters

| Method | Transport | Header/credential | Storage purpose |
|---|---|---|---|
| `bearer` | REST | `Authorization: Bearer <token>` | `http_bearer` |
| `api_key` | REST | `X-API-Key` (configurable header name) | `http_api_key` |
| `basic` | REST | `Authorization: Basic base64(user:password)` | `http_basic` + `basic_username` metadata |
| `password` | SFTP | password authentication | `sftp_password` |
| `private_key` | SFTP | Ed25519/ECDSA/RSA key material | `sftp_private_key` |

Credentials are write-only through the API. Responses expose `has_stored_credential` only.

## 3. REST retrieval behaviour

- `GET {base_url}/reference/catalog?limit=&mode=&cursor=` implements the Phase 1
  `supplier_catalog` 1.0 contract (`schema_version`, `supplier_id`, `as_of_utc`, `items`,
  `next_cursor`).
- Pagination continues while `next_cursor` is present, bounded by 50 pages, the record limit and
  the execution deadline.
- Status mapping: 401 `http_401`, 403 `http_403`, 429 `http_429` (Retry-After honoured, capped at
  10 s), 5xx retried up to `max_retries` with capped exponential backoff.
- Responses larger than `integration_max_response_bytes` (8 MiB default) are rejected while
  streaming, so oversized payloads cannot exhaust memory.
- Schema errors on the first page abort with `invalid_response_schema`; on later pages they abort
  with `interrupted_pagination` so a partial run is never reported as complete.
- Connectivity testing calls `GET {base_url}/health` and records duration, endpoint and status.

## 4. SFTP retrieval behaviour

- `known_hosts` is mandatory and unknown keys are rejected (`known_hosts_missing`,
  `host_key_rejected`).
- Listing accepts only configured glob patterns and plain names; nested or traversal names are
  dropped or rejected with `invalid_remote_path`.
- Downloads stream with a size cap (`integration_max_file_bytes`, 32 MiB default) and compute
  SHA-256 while reading; an expected checksum mismatch raises `checksum_mismatch`.
- Files modified within the last two seconds carry a `file_recently_modified` warning to reduce
  partially uploaded artefacts.
- Remote files are never renamed, moved or deleted.

## 5. API inventory

| Method | Path | Permission |
|---|---|---|
| GET | `/api/v1/integrations/overview` | `integration.read` |
| GET | `/api/v1/integrations/profiles` | `integration.read` |
| GET/POST | `/api/v1/integrations/connections` | `integration.read` / `integration.write` |
| GET/PATCH | `/api/v1/integrations/connections/{id}` | `integration.read` / `integration.write` |
| POST | `/api/v1/integrations/connections/{id}/test` | `integration.execute` |
| POST | `/api/v1/integrations/connections/{id}/synchronizations` | `integration.execute` |
| GET | `/api/v1/integrations/executions` | `integration.read` |
| GET | `/api/v1/integrations/executions/{id}` | `integration.read` |
| POST | `/api/v1/integrations/executions/{id}/retry` | `integration.execute` |
| GET | `/api/v1/integrations/imports` | `integration.import.review` |
| GET | `/api/v1/integrations/imports/{id}` | `integration.import.review` |
| POST | `/api/v1/integrations/imports/{id}/apply` | `integration.import.approve` |
| POST | `/api/v1/integrations/imports/upload` | `integration.import.approve` |
| GET | `/api/v1/integrations/discrepancies` | `integration.read` |
| GET | `/api/v1/integrations/discrepancies/{id}` | `integration.read` |
| POST | `/api/v1/integrations/discrepancies/{id}/resolve` | `integration.discrepancy.resolve` |
| GET | `/api/v1/integrations/suppliers/{id}/catalog` | `integration.read` |
| GET | `/api/v1/integrations/price-history` | `integration.read` |

All endpoints are organization-scoped (cross-tenant reads return 404), paginated, filterable
where meaningful, CSRF-protected for writes, correlated by `X-Correlation-ID` and audited.

## 6. Reference simulator endpoints

| Endpoint | Purpose |
|---|---|
| `GET /health`, `GET /ready` | health and readiness |
| `GET /reference/catalog` | contract-compliant catalog with pagination |
| `GET /reference/prices` | price projection |
| `GET /reference/availability` | availability projection |
| `GET /reference/lead-times` | lead-time projection |
| `GET /_control/scenarios`, `POST /_control/scenario` | token-protected scenario control |

Scenarios: `ok`, `multipage`, `updated_prices`, `new_products`, `discontinued`, `invalid_sku`,
`duplicate_id`, `malformed_json`, `invalid_schema`, `supplier_mismatch`, `http_401`, `http_403`,
`http_429`, `http_500`, `http_503`, `slow`, `timeout`, `interrupted_pagination`, `oversized`.
