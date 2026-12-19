# Octopus Energy Analysis

A clean, self-contained analytics and visualization application for **Octopus Energy** tariffs and personal account data (`api.oegb-kraken.energy`).

It retains all downloaded tariff rates and personal account records locally in a **SQLite** database (`data/octopus.db`) and performs **incremental synchronization**—fetching only missing historical intervals, newly published unit rates, or new transactions, bills, and meter readings.

---

## Available Actions

When you run the application, your browser opens automatically to the dashboard (`http://127.0.0.1:8000`) with an **Available Actions** switcher:

1. **See Trend** (Tariff Analytics):
   - Graphs up to **3 years** (or the maximum history available for a tariff, e.g., ~2.23 years / 39,168 slots for `AGILE-24-10-01`, or full 3+ years / 53,470+ slots for `AGILE-23-12-06`).
   - Range filters (`7D`, `30D`, `90D`, `1Y`, `2Y`, `3Y`, `MAX`), `30-min` / `Daily` / `Weekly` / `Monthly` resolutions, VAT toggle, and range-slider zoom.
   - **Time-of-Day Profile** (48 half-hour slots in `Europe/London` GMT/BST time), **Monthly Trend & Negative-Price Hours**, **Price Distribution Histogram**, **Day-of-Week Breakdown**, **Cheapest Contiguous 2h/3h/4h Windows**, and **Extreme Price Events**.
   - Supports switching Agile products and UK GSP regions (`A`–`P`).

2. **My Data** (Personal Octopus Account Analytics via Kraken GraphQL):
   - **Account & Meter Overview**: Account status, current balance, postcode, active tariff agreements, standing charges, meter details, and payment schedules.
   - **Monthly Charges vs Payments**: Grouped bar chart of electricity charges, card/BACS/DD payments, and credits over any timeframe (`3M`, `6M`, `1Y`, `2Y`, `ALL`, or custom `From` / `To` dates).
   - **Billing Statements**: Gross cost, VAT, daily burn (`£/day`), and closing balances per statement period.
   - **Meter Readings & Usage**: Customer-submitted and estimated meter readings (including multi-register meters) with derived `kWh` and `kWh/day` consumption between readings.
   - **Payment & Charge Ledger**: Filterable transaction table (`All`, `Payments`, `Charges`, `Credits`) retained locally in SQLite.

---

## Quick Start

```bash
# 1. Create virtual environment & install dependencies
make setup

# 2. Incrementally sync Agile rates + your personal account data into data/octopus.db
make sync

# 3. Print summary analytics in the terminal
make stats

# 4. Start the dashboard (incrementally syncs & opens http://127.0.0.1:8000 in your browser)
make run
```

Additional commands:

```bash
make sync-3y      # Also cache full 3+ year Agile history via AGILE-23-12-06
make run-offline  # Launch dashboard strictly from local SQLite cache (0 API calls)
.venv/bin/octopus-analysis serve --no-browser  # Start server without opening a browser tab
make test         # Run pytest suite
```

---

## Project Structure

```text
octopus-energy-analysis/
├── .env.example                 # Template for API credentials & settings (KEY=VALUE)
├── .gitignore                   # Excludes .env, data/*.db, .venv, caches
├── AGENT.md                     # Conventions & instructions for AI agents
├── CONTEXT.md                   # Domain context, REST & GraphQL API & schema details
├── Makefile                     # Common dev, sync, run, and test commands
├── pyproject.toml               # Package metadata & CLI entry point
├── requirements.txt             # Python dependencies
├── src/octopus_analysis/
│   ├── config.py                # Standard KEY=VALUE .env & environment configuration loader
│   ├── db.py                    # SQLite persistence (rates, account profile, tx, bills, readings)
│   ├── client.py                # Resilient Kraken REST & GraphQL client (JWT auth)
│   ├── sync.py                  # Incremental synchronization engine for rates & My Data
│   ├── analytics.py             # Tariff & My Data analytics calculations
│   ├── server.py                # FastAPI endpoints & static dashboard server
│   └── cli.py                   # CLI (`sync`, `stats`, `serve` with auto-browser open)
├── web/
│   ├── index.html               # Dashboard with Available Actions (See Trend & My Data)
│   ├── styles.css               # Responsive dark-theme styling
│   ├── app.js                   # Interactive ECharts visualizations
│   └── vendor/echarts.min.js    # Bundled offline charting library
└── tests/                       # Pytest suite (mocked HTTP/GraphQL + SQLite)
```

---

## Configuration

Copy `.env.example` to `.env` using standard `KEY=VALUE` lines:

| Variable | Description | Default |
|---|---|---|
| `OCTOPUS_API_KEY` | Octopus API key (`sk_live_...`) | `""` |
| `OCTOPUS_MPAN` | Electricity Meter Point Administration Number | `""` |
| `OCTOPUS_SERIAL_NUMBER` | Electricity meter serial number | `""` |
| `OCTOPUS_BASE_URL` | Kraken API base URL | `https://api.oegb-kraken.energy/v1` |
| `OCTOPUS_PRODUCT_CODE` | Default product code | `AGILE-24-10-01` |
| `OCTOPUS_TARIFF_CODE` | Default tariff code | `E-1R-AGILE-24-10-01-C` |
| `OCTOPUS_DB_PATH` | Path to SQLite cache database | `data/octopus.db` |
| `OCTOPUS_LOOKBACK_YEARS` | Historical window target (years) | `3` |
| `OCTOPUS_HOST` | Web server bind host | `127.0.0.1` |
| `OCTOPUS_PORT` | Web server bind port | `8000` |
| `OCTOPUS_AUTH_USER` | Basic Auth username (used when password is set) | `octopus` |
| `OCTOPUS_AUTH_PASS` | Optional Basic Auth password for hosted/shared access | `""` |

---

## Hosting on Fly.io (Free Allowance + Persistent SQLite)

The repository includes [`Dockerfile`](Dockerfile), [`.dockerignore`](.dockerignore), and [`fly.toml`](fly.toml) preconfigured for London (`lhr`) with auto-stop (`min_machines_running = 0`) and a 1 GB persistent volume at `/app/data` so `octopus.db` is retained across restarts:

```bash
# 1. Install Fly CLI & log in
brew install flyctl
fly auth login

# 2. Launch/register app without overwriting fly.toml (or pick a unique app name in fly.toml)
fly apps create octopus-energy-analysis-vikas

# 3. Provision 1 GB persistent volume for SQLite
fly volumes create octopus_data --size 1 --region lhr

# 4. Set secrets (protect My Data with Basic Auth!)
fly secrets set \
  OCTOPUS_API_KEY="sk_live_..." \
  OCTOPUS_MPAN="your_mpan" \
  OCTOPUS_SERIAL_NUMBER="your_serial" \
  OCTOPUS_AUTH_USER="octopus" \
  OCTOPUS_AUTH_PASS="choose-a-strong-password"

# 5. Deploy single machine (keeps usage well inside $5/mo allowance)
fly deploy --ha=false
```
