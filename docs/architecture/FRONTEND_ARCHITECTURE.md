# Frontend architecture - Engineering Phase 3

## Scope and runtime

TradeFlow is a React 19, TypeScript, Vite 8 single-page administration application. `frontend/src/App.tsx` owns the route tree, shell, pages, reusable controls, and session context. `frontend/src/api.ts` is the only HTTP request helper. `frontend/src/style.css` holds design tokens and responsive rules. The production build is verified with `tsc -b && vite build`; the local Compose image currently serves Vite on port 3020. It is a local development configuration, not a production deployment architecture.

```mermaid
flowchart TD
  B[Browser / React] --> R[React Router]
  R --> S[SessionProvider]
  S --> Q[TanStack Query]
  Q --> C[Typed api client]
  C --> V[Vite same-origin proxy]
  V --> F[FastAPI on port 3021]
  F --> P[(Persistent PostgreSQL)]
```

Routes are grouped as Overview, Master Data, Trade Operations, Automation, and Administration. The later-phase routes display an explicit planned state. Protected routes use `/auth/me`; `CurrentUser.permissions` from the backend determines navigation, direct-route access, and write controls. The backend remains the authorization authority. The dashboard reads catalog, currency, audit, and readiness APIs; it does not fabricate business KPIs. Count cards show `100+` when the limited first page reaches 100.

## State and data boundaries

TanStack Query caches server reads by resource, page/filter values, and organization ID. Successful writes invalidate the relevant resource query. `SessionProvider.setUser` clears the query cache at login/logout; a protected API 401 emits a session-expired event and clears it. Theme alone is stored in localStorage. Authentication credentials and sessions are never put there. Form submissions are disabled while pending. Money and rates travel as decimal strings; the browser performs no authoritative financial arithmetic.

The catalog pages share `Header`, `Table`, `Form`, `Input`, `Select`, `Modal`, `Badge`, and pagination controls. Supplier/product list search, active filter, and sort are server-side. Mapping and price forms fetch reference options in 100-record pages with a 1,000-record safety cap; larger catalogs need a server-side autocomplete endpoint before production-scale use. Other resource lists paginate at 25 records. API error text and correlation IDs come from the backend's stable envelope.

## Limits and decisions

Native HTML fields provide boundary validation, while FastAPI performs authoritative validation. The current UI does not use a form library or charting library because no client-side financial calculations or time-series business chart is justified by available data. Direct dependencies are pinned and locked; React Router, TanStack Query, Lucide, Playwright, Testing Library, and axe-core are MIT-licensed. Verify third-party notices at deployment packaging. Backend sorting was added for suppliers/products without a schema migration; the API still exposes `/api/v1`.
