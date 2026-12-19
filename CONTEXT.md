# CONTEXT.md

Domain, API, and schema context for `octopus-energy-analysis`.

## Octopus Energy / Kraken API Semantics

- **Base URL**: `https://api.oegb-kraken.energy/v1`
- **REST Authentication**: HTTP Basic Auth (`OCTOPUS_API_KEY` as username, empty password).
  - Unit rates endpoint: `GET /products/{product_code}/electricity-tariffs/{tariff_code}/standard-unit-rates/` (`[period_from, period_to)` half-open intervals, `page_size <= 1500`).
- **GraphQL Endpoint**: `POST /graphql/`
  - Auth: `mutation { obtainKrakenToken(input: { APIKey: "..." }) { token } }` returns a short-lived JWT passed in `Authorization: <token>`.
  - Account overview: `viewer { accounts { number status balance ... on AccountType { brand accountType createdAt balanceDetails { amountAsMinorUnits } paymentSchedules electricityAgreements gasAgreements properties { postcode electricityMeterPoints { mpan meters { ... } } gasMeterPoints { mprn meters { ... } } } } } }`
  - Monetary values in GraphQL (`amounts.net/tax/gross`, `totalCharges.netTotal/taxTotal/grossTotal`, `openingBalance`, `closingBalance`, `balanceDetails.amountAsMinorUnits`) are in **pence (minor units)**.
  - Transactions (`Payment`, `Charge`, `Credit`, `Refund`), Bills (`StatementType`), and Meter Readings (`readings` with single/multi-register values) are ordered newest-first via Relay connections (`pageInfo { hasNextPage endCursor }`).

## SQLite Schema (`data/octopus.db`)

- `unit_rates (tariff_code, valid_from PK, valid_to, value_exc_vat, value_inc_vat, payment_method)`
- `sync_state (tariff_code PK, product_code, earliest_valid_from, latest_valid_from, latest_valid_to, history_exhausted, target_lookback_years, last_sync_at, total_rows)`
- `account_profiles (account_number PK, status, brand, account_type, balance_pence, created_at, postcode, agreements_json, payment_schedules_json, meters_json, last_sync_at)`
- `account_transactions (account_number, tx_id PK, tx_type, posted_date, title, net_pence, tax_pence, gross_pence, is_reversed, reason_code)`
- `account_bills (account_number, bill_id PK, bill_type, from_date, to_date, issued_date, opening_balance_pence, closing_balance_pence, charges_net_pence, charges_tax_pence, charges_gross_pence, credits_gross_pence)`
- `meter_readings (account_number, mpan_or_mprn, serial_number, fuel_type, reading_id PK, read_at, source, reading_type, registers_json, total_register)`
- `consumption` & `consumption_sync_state` (for smart meters reporting half-hourly REST consumption).

## API Routes (`server.py`)

- `GET /healthz` — Unauthenticated health probe (`{"status": "ok"}`).
- `GET /` — Interactive dashboard UI (`web/index.html`) with **Available Actions** (`See Trend` & `My Data`).
- `GET /api/status` — Default configuration, tariff presets, cached tariffs, and cached accounts.
- `GET /api/analytics` — Tariff trend analytics (`product_code`, `tariff_code`, `range`, `granularity`, `vat`).
- `POST /api/sync` — Incremental tariff unit-rate sync.
- `GET /api/rates` — Raw cached tariff intervals from SQLite.
- `GET /api/my-data` — Personal account summary, monthly charges vs payments, statements, usage intervals, meter readings, and ledger (`account_number`, `range`, `start`, `end`).
- `POST /api/my-data/sync` — Incremental GraphQL sync for personal account data.
