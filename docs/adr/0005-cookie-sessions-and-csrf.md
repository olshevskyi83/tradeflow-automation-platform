# ADR 0005 — Opaque cookie sessions

**Status:** Accepted for local Phase 2 implementation.

Use an opaque 48-byte random token stored as a SHA-256 digest in PostgreSQL and delivered through a Secure, HttpOnly, SameSite=Strict cookie. A separate random CSRF cookie and required header protect authenticated mutations. Session rows provide revocation and expiry without a JWT signing-key lifecycle or refresh-token storage. Argon2id hashes passwords. Login rotates the session; logout, password changes, resets, and disablement revoke it.

This choice fits a same-site React frontend and self-hosted backend. A cross-origin frontend requires an explicit allowlist with credentials, and production requires HTTPS. CSRF, origin checking, lockout, and trusted hosts are included. IP-level rate limiting, device/session management UI, and central identity federation are deferred pending client identity decisions.
