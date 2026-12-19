"""Command-line interface for syncing, inspecting, and serving Octopus Energy analytics."""

from __future__ import annotations

import argparse
import sys
import threading
import webbrowser

import uvicorn

from .analytics import build_analytics, build_my_data_analytics
from .client import OctopusClient
from .config import build_tariff_code, load_settings
from .db import OctopusDatabase
from .server import create_app
from .sync import sync_account_data, sync_meter_consumption, sync_tariff_rates


def _cmd_sync(args: argparse.Namespace) -> int:
    cfg = load_settings()
    product = args.product or cfg.product_code
    tariff = args.tariff or build_tariff_code(product, cfg.region)
    years = args.years or cfg.lookback_years

    db = OctopusDatabase(cfg.db_path)
    try:
        with OctopusClient(base_url=cfg.base_url, api_key=cfg.api_key) as client:
            if not args.account_only:
                report = sync_tariff_rates(
                    db=db,
                    client=client,
                    product_code=product,
                    tariff_code=tariff,
                    lookback_years=years,
                    force_refresh=args.force,
                )
                print(f"Tariff:            {report.tariff_code} ({report.product_code})")
                print(f"Sync reason:       {report.reason}")
                print(f"API calls made:    {report.api_calls}")
                print(f"Rows fetched:      {report.fetched_rows}")
                print(f"New rows inserted: {report.inserted_rows}")
                print(f"Total cached rows: {report.total_cached_rows}")
                print(f"Cached range:      {report.earliest_valid_from} -> {report.latest_valid_to}")
                print(f"History exhausted: {report.history_exhausted}")

            if (not args.rates_only) and cfg.api_key:
                acct_report = sync_account_data(
                    db=db,
                    client=client,
                    force_full=args.force,
                )
                print(f"Account(s) synced: {acct_report.accounts_synced}")
                print(f"Account API calls: {acct_report.api_calls}")
                print(
                    f"Transactions:      +{acct_report.new_transactions} new "
                    f"({acct_report.total_transactions} total)"
                )
                print(
                    f"Statements/Bills:  +{acct_report.new_bills} new "
                    f"({acct_report.total_bills} total)"
                )
                print(
                    f"Meter readings:    +{acct_report.new_readings} new "
                    f"({acct_report.total_readings} total)"
                )

            if args.with_consumption and cfg.mpan and cfg.serial_number:
                c_state = sync_meter_consumption(
                    db=db,
                    client=client,
                    mpan=cfg.mpan,
                    serial_number=cfg.serial_number,
                    lookback_years=years,
                )
                if c_state:
                    print(f"Meter consumption: {c_state.total_rows} rows cached")
    finally:
        db.close()
    return 0


def _cmd_stats(args: argparse.Namespace) -> int:
    cfg = load_settings()
    product = args.product or cfg.product_code
    tariff = args.tariff or build_tariff_code(product, cfg.region)

    db = OctopusDatabase(cfg.db_path)
    try:
        rows = db.query_unit_rates(tariff)
        if not rows:
            print(f"No cached data found for {tariff}. Run `octopus-analysis sync` first.")
            return 1
        data = build_analytics(rows, granularity="daily", vat=not args.exc_vat)
        s = data["summary"]
        vat_label = "inc VAT" if data["vat_included"] else "exc VAT"
        print(f"Tariff:         {tariff} ({vat_label})")
        print(f"Slots cached:   {data['count']} ({data['days']} days)")
        print(f"Coverage:       {data['earliest']} -> {data['latest']}")
        print(f"Mean / Median:  {s['mean']}p / {s['median']}p per kWh")
        print(f"Min / Max:      {s['min']}p ({s['min_at']}) / {s['max']}p ({s['max_at']})")
        print(f"P10 / P90:      {s['p10']}p / {s['p90']}p")
        print(f"Negative slots: {s['negative_slots']} ({s['negative_hours']} hours)")

        profiles = db.list_account_profiles()
        if profiles:
            p = profiles[0]
            acct = p["account_number"]
            my = build_my_data_analytics(
                p,
                db.query_transactions(acct),
                db.query_bills(acct),
                db.query_meter_readings(acct),
            )
            ms = my["summary"]
            print(f"\nAccount:        {acct} ({p['status']})")
            print(f"Balance:        GBP {ms['balance_gbp']:.2f}")
            print(f"Total Paid:     GBP {ms['total_paid_gbp']:.2f}")
            print(f"Total Charged:  GBP {ms['total_charged_gbp']:.2f}")
            print(
                f"Avg Month/Day:  GBP {ms['avg_monthly_cost_gbp']:.2f} / "
                f"GBP {ms['avg_daily_cost_gbp']:.2f}"
            )
            print(f"Readings:       {ms['readings_count']} cached")
    finally:
        db.close()
    return 0


def _schedule_browser_open(url: str) -> None:
    timer = threading.Timer(1.0, lambda: webbrowser.open(url))
    timer.daemon = True
    timer.start()


def _cmd_serve(args: argparse.Namespace) -> int:
    cfg = load_settings()
    host = args.host or cfg.host
    port = args.port or cfg.port
    app = create_app(settings=cfg, auto_sync=not args.no_sync)
    browser_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    url = f"http://{browser_host}:{port}"
    if not args.no_browser:
        _schedule_browser_open(url)
    uvicorn.run(app, host=host, port=port, log_level="info")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="octopus-analysis",
        description="Incremental local-caching analytics app for Octopus Energy tariffs & account data",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_sync = sub.add_parser("sync", help="Incrementally download missing rate and account data into SQLite")
    p_sync.add_argument("--product", help="Octopus product code (e.g. AGILE-24-10-01, AGILE-23-12-06)")
    p_sync.add_argument("--tariff", help="Octopus tariff code (e.g. E-1R-AGILE-24-10-01-C)")
    p_sync.add_argument("--years", type=int, help="Lookback window in years (default: 3)")
    p_sync.add_argument("--force", action="store_true", help="Force checking forward delta")
    p_sync.add_argument("--rates-only", action="store_true", help="Only sync tariff unit rates")
    p_sync.add_argument("--account-only", action="store_true", help="Only sync personal account data")
    p_sync.add_argument(
        "--with-consumption",
        action="store_true",
        help="Also sync half-hourly REST meter consumption for MPAN/serial in .env",
    )
    p_sync.set_defaults(func=_cmd_sync)

    p_stats = sub.add_parser("stats", help="Print cached tariff and account analytics summary")
    p_stats.add_argument("--product", help="Octopus product code")
    p_stats.add_argument("--tariff", help="Octopus tariff code")
    p_stats.add_argument("--exc-vat", action="store_true", help="Show prices excluding VAT")
    p_stats.set_defaults(func=_cmd_stats)

    p_serve = sub.add_parser("serve", help="Run the interactive web analytics dashboard")
    p_serve.add_argument("--host", help="Bind host (default: 127.0.0.1)")
    p_serve.add_argument("--port", type=int, help="Bind port (default: 8000)")
    p_serve.add_argument(
        "--no-sync",
        action="store_true",
        help="Start immediately from local SQLite cache without contacting API",
    )
    p_serve.add_argument(
        "--no-browser",
        action="store_true",
        help="Do not automatically open the web browser on startup",
    )
    p_serve.set_defaults(func=_cmd_serve)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
