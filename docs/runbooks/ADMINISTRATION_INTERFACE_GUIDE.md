# TradeFlow administration interface guide

## Access and navigation

Sign in with the organization key, email and password provided by an administrator. The sidebar groups Dashboard, Master Data, Trade Operations, Automation and Administration. A **Soon** badge means the module has no operational workflow in this phase. The top bar shows organization, current user, role, theme and logout. On narrow screens use the menu button to open navigation; close the drawer with its own close button, by tapping the shaded area beside it, or by selecting a destination. Account settings contain the password change form; a successful password change signs out active sessions.

## Master data

**Suppliers:** Search by name, filter active state, sort by name/country/external ID, page through results, and open details. Users with supplier write permission can add/edit/deactivate suppliers and manage contacts. Deactivation retains history. Country and currency codes must match backend rules.

**Product Catalog:** Search SKU or description, filter active state, sort by SKU or description, and page results. Product writers can create, edit and deactivate. The HS code is a reference field and does not provide authoritative customs classification.

**Supplier Products:** Choose an existing supplier and product, provide the supplier SKU, and save the relationship. Deactivation is available to product writers. The selection list currently loads up to 1,000 options, so very large catalogs need a searchable picker.

**Prices:** Choose a supplier-product mapping; enter amount, currency, minimum quantity, lead days and validity dates. Decimal values are sent as strings without browser arithmetic. Existing price history remains visible. Currency reference lists USD, HKD and CNY; displayed rates are explicitly synthetic fixtures, not live market data.

## Administration

**Users:** Search by email, create/edit users, enable/disable accounts, assign roles, and reset passwords according to permissions. The API prevents removal of the final active administrator; the UI presents that server error. Never share temporary passwords in screenshots or evidence. **Roles & Permissions** is a read-only matrix of the current six-role policy. **Audit Logs** lists tenant-scoped events; action and actor filters match supported API parameters, with a details dialog. **System Health** shows live and ready probes, not invented infrastructure metrics.

If a request fails, read the displayed message and correlation reference; retry only after resolving the cause. An expired session redirects to sign-in. Navigation and buttons reflect permissions, while the API enforces access. The synthetic demonstration dataset is labeled; it is not client production data.
