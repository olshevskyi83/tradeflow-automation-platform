# Physical PostgreSQL schema reference

Generated from the migrated local PostgreSQL catalog, not the conceptual model.

| Table | Columns | Foreign keys | Unique constraints | Indexes |
|---|---:|---:|---:|---:|
| `app_user` | 10 | 1 | 2 | 2 |
| `audit_event` | 11 | 1 | 0 | 1 |
| `authentication_session` | 8 | 2 | 1 | 2 |
| `currency` | 4 | 0 | 0 | 0 |
| `exchange_rate` | 7 | 2 | 1 | 1 |
| `integration_connection` | 8 | 1 | 1 | 1 |
| `integration_execution` | 8 | 2 | 1 | 1 |
| `notification` | 8 | 1 | 1 | 1 |
| `organization` | 6 | 0 | 1 | 1 |
| `permission` | 3 | 0 | 1 | 1 |
| `product` | 9 | 1 | 2 | 2 |
| `product_price` | 11 | 3 | 1 | 1 |
| `role` | 5 | 1 | 2 | 2 |
| `role_permission` | 2 | 2 | 0 | 0 |
| `supplier` | 9 | 2 | 2 | 3 |
| `supplier_contact` | 8 | 2 | 0 | 0 |
| `supplier_product` | 8 | 3 | 3 | 3 |
| `user_role` | 3 | 2 | 0 | 0 |
| `workflow_execution` | 8 | 1 | 0 | 0 |

Phase 2 snapshot above is preserved as historical evidence. Later revisions add `0003` document
processing, `0004` catalogue and integration expansion, `0005_purchase_order_document` and
`0006_logistics` (ten logistics tables). The live local catalog contains 70 application tables and
71 tables in `public` including `alembic_version`; see the Phase 7 data-dictionary note for the
logistics conventions.

