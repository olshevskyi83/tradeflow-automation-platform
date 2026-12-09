# Frontend authentication and authorization flow

```mermaid
sequenceDiagram
  participant U as User
  participant W as Browser
  participant V as Proxy
  participant A as API
  participant D as Database
  W->>V: GET /auth/me
  V->>A: Forward request
  A->>D: Validate session
  A-->>W: User and permissions or 401
  U->>W: Enter sign-in credentials
  W->>A: POST /auth/login
  A->>D: Verify and create session
  A-->>W: Session and CSRF cookies
  W->>A: Write with CSRF header
  A->>D: Validate access and write
  A-->>W: Result or error with ID
```

The browser sends `credentials: include` on every request. It reads only the CSRF cookie and mirrors its value in `X-CSRF-Token` for non-GET requests. The opaque session cookie is HttpOnly. Origin validation remains on the backend; the frontend proxy makes browser requests same-origin in local development. No token is stored in localStorage or exposed through the UI.

`SessionProvider` initializes from `/auth/me`. Anonymous users are redirected to `/login`; authenticated users enter the shell. Navigation filters on the 24 effective permission codes returned by the backend. A direct route without the required read permission renders Access restricted. Mutating controls require the matching write permission. On logout, the backend revokes the session and the frontend clears cached data. A protected request returning 401 clears the session and cache. Password change revokes all sessions and redirects to login. A backend 403 is displayed as an error while the page remains guarded.

Six existing role policies are read from `/roles` and shown in the matrix. The frontend does not override them. The real browser suite verifies an Administrator and Management Viewer, restricted direct routing, two-organization isolation, and expired cookie redirection. Backend regression tests verify the remaining role and tenant boundaries. The frontend permission checks are a usability measure; backend permission dependencies and tenant filters are mandatory enforcement.
