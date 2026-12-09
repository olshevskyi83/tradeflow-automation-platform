# Organization isolation

TradeFlow is initially for one client, but all tenant data carries `organization_id`. The authenticated session binds a user to one organization. User, role, supplier, contact, product, mapping, price, and audit queries filter by that ID. Resource lookup returns 404 for a foreign ID, including updates and deactivation. Relationship creation first checks both referenced resources in the caller's organization. Composite foreign keys make cross-tenant references fail even if service validation is bypassed.

The application does **not** configure PostgreSQL row-level security. The app database role owns its database and could query all rows directly; credentials must be confined to the backend and operators. Global `Currency` and `ExchangeRate` are shared reference data, and currency management is an Administrator permission. Multi-tenant production operation would require a separate policy review and likely RLS plus a reduced-privilege app role.

The security suite creates two organizations and attempts foreign reads, updates, deactivation, mapping assignment, and user retrieval. A direct PostgreSQL composite-FK test attempts a cross-organization supplier/product mapping. These tests are evidence for the current API and schema boundary, not a proof of future modules.
