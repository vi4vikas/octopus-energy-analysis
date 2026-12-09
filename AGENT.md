# AGENT.md

Guidance for AI coding agents working in `octopus-energy-analysis`.

## Core Design Principles

1. **Preserve Incremental Data Retention**:
   - Never break the incremental sync guarantees in `src/octopus_analysis/sync.py` or `src/octopus_analysis/db.py`.
   - Tariff rate syncs must never re-download intervals already in `data/octopus.db` (respect `history_exhausted` and only fetch `[latest_valid_to, target_end]` forward).
   - Account syncs (`sync_account_data`) paginate newest-first and stop as soon as all IDs on a GraphQL page are already cached locally (unless `force_full=True`).

2. **Protect Secrets & Clean `.env` Format**:
   - `.env` uses standard `KEY=VALUE` format (`OCTOPUS_API_KEY`, `OCTOPUS_MPAN`, `OCTOPUS_SERIAL_NUMBER`) and is gitignored.
   - Never commit `.env`, `data/*.db`, or embed real credentials or account PII in code, tests, or docs.

3. **Timezone Accuracy**:
   - Store and index all half-hourly timestamps in `unit_rates`, `consumption`, and `meter_readings` as normalized UTC ISO-8601 (`YYYY-MM-DDTHH:MM:SSZ`).
   - Perform all calendar aggregations (diurnal 48-slot profile, daily, weekly, monthly, day-of-week) in `Europe/London` (`ZoneInfo("Europe/London")`).

4. **Offline-First Web Assets**:
   - Keep `web/vendor/echarts.min.js` local so both **See Trend** and **My Data** render from retained SQLite data without internet access.

5. **Documentation Discipline**:
   - Keep `README.md`, `AGENT.md`, and `CONTEXT.md` in sync whenever new actions, API routes, CLI flags, or schema tables are added.

## Architecture Map

- `src/octopus_analysis/config.py`: Standard `KEY=VALUE` `.env` parsing, tariff presets, `Settings`.
- `src/octopus_analysis/db.py`: SQLite persistence (`unit_rates`, `sync_state`, `account_profiles`, `account_transactions`, `account_bills`, `meter_readings`, `consumption`).
- `src/octopus_analysis/client.py`: `OctopusClient` wrapping `httpx.Client` for Kraken REST & GraphQL (JWT auth via `obtainKrakenToken`).
- `src/octopus_analysis/sync.py`: `sync_tariff_rates`, `sync_account_data`, and `sync_meter_consumption`.
- `src/octopus_analysis/analytics.py`: `build_analytics` (tariffs) and `build_my_data_analytics` (account/billing/readings).
- `src/octopus_analysis/server.py`: `create_app` FastAPI factory serving `/api/*` and `web/`.
- `src/octopus_analysis/cli.py`: `octopus-analysis` CLI (`sync`, `stats`, `serve` with auto-browser launch).

## Verification Workflow

After making changes:
1. Run `make test` and ensure all tests pass with zero skipped or relaxed assertions.
2. Verify idempotency on consecutive sync runs (`api_calls == 0` for up-to-date rates; `new_* == 0` for up-to-date account data).
