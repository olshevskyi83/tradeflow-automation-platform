# ADR-0009 — Interim application-level encryption for connector credentials

- Status: Accepted (Engineering Phase 5), superseded by OpenBao integration in Phase 9
- Date: 2026-12-08
- Deciders: Platform engineering, security review
- Related: ADR-0005 (cookie sessions), TD-014, TD-006

## Context

Supplier connectors need credentials: bearer tokens, API keys, basic-auth passwords, SFTP
passwords and SSH private keys. Storing them in plaintext is unacceptable. Centralised
secret management with OpenBao is planned for Phase 9, so Phase 5 needs a defensible interim
mechanism that does not block integration work and does not create a second secret store to
unwind later.

## Decision

- Credentials are encrypted with AES-256-GCM (`cryptography`), one nonce per write.
- The 32-byte key is supplied only through `TRADEFLOW_INTEGRATION_SECRET_KEY` (base64) from
  environment injection; production startup fails without it.
- Associated data binds each ciphertext to `organization_id`, `connection_id` and purpose, so
  ciphertext cannot be replayed across tenants or credential types.
- Only ciphertext and nonce are persisted (`integration_secret`). The `secret_ref` column keeps
  a short non-reversible tag so the read model can report "credential stored".
- No API response, log line, audit record or error message contains a credential value; the
  read model exposes only `has_stored_credential` and the rotation timestamp.
- Decryption happens only inside the connector immediately before use.

## Consequences

- Compromise of the database alone does not expose credentials, but compromise of the
  application plus environment does; this is documented as TD-014 with target Phase 9.
- Key rotation requires re-encrypting stored secrets; `key_version` records the format version.
- OpenBao will replace `integration_secret` contents with references; the connector interface
  (`registry.load_credentials`) stays the same.
