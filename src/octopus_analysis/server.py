"""FastAPI backend serving cached Octopus Energy analytics, My Data, and incremental sync API."""

from __future__ import annotations

import base64
import binascii
import secrets
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .analytics import build_analytics, build_my_data_analytics
from .client import OctopusAPIError, OctopusClient
from .config import KNOWN_AGILE_PRODUCTS, Settings, build_tariff_code, load_settings
from .db import OctopusDatabase, format_iso_utc, parse_iso_utc
from .sync import sync_account_data, sync_tariff_rates


class SyncRequest(BaseModel):
    product_code: str | None = None
    tariff_code: str | None = None
    lookback_years: int = 3
    force_refresh: bool = False


class AccountSyncRequest(BaseModel):
    force_full: bool = False


def _resolve_range_start(
    range_key: str,
    latest_iso: str | None,
) -> str | None:
    if range_key in ("max", "all", ""):
        return None
    anchor = parse_iso_utc(latest_iso) if latest_iso else datetime.now(timezone.utc)
    deltas = {
        "7d": timedelta(days=7),
        "30d": timedelta(days=30),
        "90d": timedelta(days=90),
        "3m": timedelta(days=92),
        "6m": timedelta(days=183),
        "1y": timedelta(days=365),
        "2y": timedelta(days=730),
        "3y": timedelta(days=1096),
    }
    delta = deltas.get(range_key)
    if delta is None:
        return None
    return format_iso_utc(anchor - delta)


def _resolve_date_range(range_key: str, start: str | None, end: str | None) -> tuple[str | None, str | None]:
    if start or end:
        return start, end
    if range_key in ("all", "max", ""):
        return None, None
    days_map = {
        "3m": 92,
        "6m": 183,
        "1y": 365,
        "2y": 730,
        "3y": 1096,
    }
    days = days_map.get(range_key)
    if not days:
        return None, None
    start_d = (date.today() - timedelta(days=days)).isoformat()
    return start_d, None


def create_app(
    settings: Settings | None = None,
    db: OctopusDatabase | None = None,
    client: OctopusClient | None = None,
    auto_sync: bool = True,
) -> FastAPI:
    """Create configured FastAPI application instance."""
    cfg = settings or load_settings()
    database = db or OctopusDatabase(cfg.db_path)
    owns_db = db is None
    api_client = client or OctopusClient(base_url=cfg.base_url, api_key=cfg.api_key)
    owns_client = client is None

    web_dir = cfg.project_root / "web"
    if not web_dir.exists():
        web_dir = Path(__file__).resolve().parents[2] / "web"

    startup_sync_status: dict = {"status": "skipped" if not auto_sync else "pending"}

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if auto_sync:
            try:
                report = sync_tariff_rates(
                    db=database,
                    client=api_client,
                    product_code=cfg.product_code,
                    tariff_code=cfg.tariff_code,
                    lookback_years=cfg.lookback_years,
                )
                acct_report = None
                if cfg.api_key:
                    try:
                        acct_report = sync_account_data(db=database, client=api_client).to_dict()
                    except Exception:
                        acct_report = None
                startup_sync_status.update(
                    {
                        "status": "ok",
                        "report": report.to_dict(),
                        "account_report": acct_report,
                    }
                )
            except Exception as exc:  # pragma: no cover - defensive offline fallback
                startup_sync_status.update({"status": "offline_or_error", "error": str(exc)})
        yield
        if owns_client:
            api_client.close()
        if owns_db:
            database.close()

    app = FastAPI(
        title="Octopus Energy Agile Analysis",
        version="0.2.0",
        lifespan=lifespan,
    )

    if cfg.auth_password:

        @app.middleware("http")
        async def basic_auth_middleware(request: Request, call_next):
            if request.url.path == "/healthz":
                return await call_next(request)

            auth_header = request.headers.get("Authorization", "")
            authorized = False
            if auth_header.startswith("Basic "):
                try:
                    decoded = base64.b64decode(auth_header[6:].strip()).decode("utf-8")
                    if ":" in decoded:
                        user, pwd = decoded.split(":", 1)
                        authorized = secrets.compare_digest(
                            user, cfg.auth_username
                        ) and secrets.compare_digest(pwd, cfg.auth_password)
                except (binascii.Error, UnicodeDecodeError):
                    authorized = False

            if not authorized:
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Authentication required"},
                    headers={"WWW-Authenticate": 'Basic realm="Octopus Energy Analytics"'},
                )
            return await call_next(request)

    if web_dir.exists():
        app.mount("/static", StaticFiles(directory=str(web_dir)), name="static")

    @app.get("/healthz", include_in_schema=False)
    def healthz():
        return {"status": "ok"}

    @app.get("/", include_in_schema=False)
    def index():
        index_file = web_dir / "index.html"
        if not index_file.exists():
            raise HTTPException(status_code=404, detail="Frontend assets not found")
        return FileResponse(index_file)

    @app.get("/api/status")
    def get_status():
        cached = [asdict(s) for s in database.list_cached_tariffs()]
        accounts = database.list_account_profiles()
        return {
            "default_product_code": cfg.product_code,
            "default_tariff_code": cfg.tariff_code,
            "region": cfg.region,
            "lookback_years": cfg.lookback_years,
            "db_path": str(cfg.db_path),
            "api_key_configured": bool(cfg.api_key),
            "mpan_configured": bool(cfg.mpan),
            "presets": KNOWN_AGILE_PRODUCTS,
            "cached_tariffs": cached,
            "cached_accounts": [a["account_number"] for a in accounts],
            "startup_sync": startup_sync_status,
        }

    @app.post("/api/sync")
    def trigger_sync(req: SyncRequest):
        product = (req.product_code or cfg.product_code).strip()
        tariff = (req.tariff_code or build_tariff_code(product, cfg.region)).strip()
        try:
            report = sync_tariff_rates(
                db=database,
                client=api_client,
                product_code=product,
                tariff_code=tariff,
                lookback_years=max(1, min(5, req.lookback_years)),
                force_refresh=req.force_refresh,
            )
            return report.to_dict()
        except OctopusAPIError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.get("/api/analytics")
    def get_analytics(
        product_code: str | None = Query(default=None),
        tariff_code: str | None = Query(default=None),
        range: str = Query(default="max"),
        start: str | None = Query(default=None),
        end: str | None = Query(default=None),
        granularity: str = Query(default="auto"),
        vat: bool = Query(default=True),
        auto_fetch_if_empty: bool = Query(default=True),
    ):
        product = (product_code or cfg.product_code).strip()
        tariff = (tariff_code or build_tariff_code(product, cfg.region)).strip()

        sync_state = database.get_sync_state(tariff)
        _, latest_from, _, row_count = database.get_rate_bounds(tariff)

        last_sync_report = None
        if row_count == 0 and auto_fetch_if_empty:
            try:
                report = sync_tariff_rates(
                    db=database,
                    client=api_client,
                    product_code=product,
                    tariff_code=tariff,
                    lookback_years=cfg.lookback_years,
                )
                last_sync_report = report.to_dict()
                sync_state = database.get_sync_state(tariff)
                _, latest_from, _, row_count = database.get_rate_bounds(tariff)
            except OctopusAPIError as exc:
                raise HTTPException(status_code=502, detail=str(exc)) from exc

        effective_start = start or _resolve_range_start(range, latest_from)
        rows = database.query_unit_rates(tariff, start=effective_start, end=end)
        analytics = build_analytics(rows, granularity=granularity, vat=vat)

        return {
            "product_code": product,
            "tariff_code": tariff,
            "range": range,
            "sync_state": asdict(sync_state) if sync_state else None,
            "last_sync": last_sync_report,
            "analytics": analytics,
        }

    @app.get("/api/rates")
    def get_rates(
        tariff_code: str | None = Query(default=None),
        start: str | None = Query(default=None),
        end: str | None = Query(default=None),
        limit: int = Query(default=500, ge=1, le=5000),
    ):
        tariff = (tariff_code or cfg.tariff_code).strip()
        rows = database.query_unit_rates(tariff, start=start, end=end)
        return {
            "tariff_code": tariff,
            "total_matching": len(rows),
            "results": rows[-limit:],
        }

    @app.post("/api/my-data/sync")
    def sync_my_data(req: AccountSyncRequest):
        if not cfg.api_key:
            raise HTTPException(
                status_code=400,
                detail="OCTOPUS_API_KEY is not configured in .env",
            )
        try:
            report = sync_account_data(
                db=database,
                client=api_client,
                force_full=req.force_full,
            )
            return report.to_dict()
        except OctopusAPIError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.get("/api/my-data")
    def get_my_data(
        account_number: str | None = Query(default=None),
        range: str = Query(default="all"),
        start: str | None = Query(default=None),
        end: str | None = Query(default=None),
        auto_fetch_if_empty: bool = Query(default=True),
    ):
        profiles = database.list_account_profiles()
        last_sync = None
        if not profiles and auto_fetch_if_empty and cfg.api_key:
            try:
                last_sync = sync_account_data(db=database, client=api_client).to_dict()
                profiles = database.list_account_profiles()
            except OctopusAPIError as exc:
                raise HTTPException(status_code=502, detail=str(exc)) from exc

        if not profiles:
            return {
                "accounts": [],
                "account_number": None,
                "range": range,
                "last_sync": last_sync,
                "data": build_my_data_analytics(None, [], [], []),
            }

        selected = next(
            (p for p in profiles if p["account_number"] == account_number),
            profiles[0],
        )
        acct_num = selected["account_number"]
        start_d, end_d = _resolve_date_range(range, start, end)
        start_iso = f"{start_d}T00:00:00Z" if start_d else None
        end_iso = f"{end_d}T23:59:59Z" if end_d else None

        transactions = database.query_transactions(acct_num, start_date=start_d, end_date=end_d)
        bills = database.query_bills(acct_num, start_date=start_d, end_date=end_d)
        readings = database.query_meter_readings(acct_num, start_iso=start_iso, end_iso=end_iso)

        return {
            "accounts": [p["account_number"] for p in profiles],
            "account_number": acct_num,
            "range": range,
            "start": start_d,
            "end": end_d,
            "last_sync": last_sync,
            "data": build_my_data_analytics(selected, transactions, bills, readings),
        }

    return app
