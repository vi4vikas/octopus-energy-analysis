"""Incremental synchronization engine that retains downloaded rates and account data locally."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone

from .client import OctopusClient
from .db import (
    ConsumptionSyncState,
    OctopusDatabase,
    SyncState,
    format_iso_utc,
    parse_iso_utc,
)


@dataclass(frozen=True)
class SyncReport:
    """Summary of work performed during an incremental tariff sync."""

    tariff_code: str
    product_code: str
    api_calls: int
    fetched_rows: int
    inserted_rows: int
    backfilled_rows: int
    forward_rows: int
    total_cached_rows: int
    earliest_valid_from: str | None
    latest_valid_to: str | None
    history_exhausted: bool
    skipped_api: bool
    reason: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class AccountSyncReport:
    """Summary of work performed during an incremental My Data account sync."""

    accounts_synced: int
    api_calls: int
    new_transactions: int
    new_bills: int
    new_readings: int
    total_transactions: int
    total_bills: int
    total_readings: int
    last_sync_at: str

    def to_dict(self) -> dict:
        return asdict(self)


def _target_lookback_start(now_utc: datetime, lookback_years: int) -> datetime:
    days = round(365.25 * max(1, lookback_years))
    return (now_utc - timedelta(days=days)).replace(minute=0, second=0, microsecond=0)


def _expected_agile_horizon(now_utc: datetime) -> datetime:
    """Agile publishes tomorrow's rates up to 23:00Z around 16:00 UK time."""
    today_23z = now_utc.replace(hour=23, minute=0, second=0, microsecond=0)
    if now_utc.hour >= 16:
        return today_23z + timedelta(days=1)
    return today_23z


def sync_tariff_rates(
    db: OctopusDatabase,
    client: OctopusClient,
    product_code: str,
    tariff_code: str,
    lookback_years: int = 3,
    force_refresh: bool = False,
    now: datetime | None = None,
) -> SyncReport:
    """Incrementally sync unit rates, fetching only time ranges missing from SQLite."""
    now_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    target_start = _target_lookback_start(now_utc, lookback_years)
    target_end = now_utc + timedelta(hours=48)

    existing_state: SyncState | None = db.get_sync_state(tariff_code)
    earliest_str, _, latest_to_str, existing_count = db.get_rate_bounds(tariff_code)

    history_exhausted = existing_state.history_exhausted if existing_state else False
    if existing_state and lookback_years > existing_state.target_lookback_years:
        history_exhausted = False

    api_calls = 0
    fetched_rows = 0
    inserted_rows = 0
    backfilled_rows = 0
    forward_rows = 0

    if existing_count == 0 or earliest_str is None or latest_to_str is None:
        for page in client.iter_unit_rates_pages(
            product_code=product_code,
            tariff_code=tariff_code,
            period_from=format_iso_utc(target_start),
            period_to=format_iso_utc(target_end),
        ):
            api_calls += 1
            fetched_rows += len(page)
            inserted = db.upsert_unit_rates(tariff_code, page)
            inserted_rows += inserted
            backfilled_rows += inserted

        history_exhausted = True
        reason = "initial_backfill"
    else:
        reasons: list[str] = []
        earliest_dt = parse_iso_utc(earliest_str)
        latest_to_dt = parse_iso_utc(latest_to_str)

        if not history_exhausted and earliest_dt > target_start + timedelta(minutes=30):
            for page in client.iter_unit_rates_pages(
                product_code=product_code,
                tariff_code=tariff_code,
                period_from=format_iso_utc(target_start),
                period_to=earliest_str,
            ):
                api_calls += 1
                fetched_rows += len(page)
                inserted = db.upsert_unit_rates(tariff_code, page)
                inserted_rows += inserted
                backfilled_rows += inserted
            history_exhausted = True
            reasons.append("historical_backfill")

        expected_horizon = _expected_agile_horizon(now_utc)
        need_forward = force_refresh or latest_to_dt < expected_horizon
        if need_forward:
            for page in client.iter_unit_rates_pages(
                product_code=product_code,
                tariff_code=tariff_code,
                period_from=latest_to_str,
                period_to=format_iso_utc(target_end),
            ):
                api_calls += 1
                fetched_rows += len(page)
                inserted = db.upsert_unit_rates(tariff_code, page)
                inserted_rows += inserted
                forward_rows += inserted
            reasons.append("forward_delta")

        if not reasons:
            reasons.append("cache_up_to_date")
        reason = "+".join(reasons)

    state = db.save_sync_state(
        tariff_code=tariff_code,
        product_code=product_code,
        history_exhausted=history_exhausted,
        target_lookback_years=lookback_years,
        last_sync_at=format_iso_utc(now_utc),
    )

    return SyncReport(
        tariff_code=tariff_code,
        product_code=product_code,
        api_calls=api_calls,
        fetched_rows=fetched_rows,
        inserted_rows=inserted_rows,
        backfilled_rows=backfilled_rows,
        forward_rows=forward_rows,
        total_cached_rows=state.total_rows,
        earliest_valid_from=state.earliest_valid_from,
        latest_valid_to=state.latest_valid_to,
        history_exhausted=state.history_exhausted,
        skipped_api=(api_calls == 0),
        reason=reason,
    )


def sync_meter_consumption(
    db: OctopusDatabase,
    client: OctopusClient,
    mpan: str,
    serial_number: str,
    lookback_years: int = 3,
    now: datetime | None = None,
) -> ConsumptionSyncState | None:
    """Incrementally sync half-hourly consumption if MPAN and serial are configured."""
    if not mpan or not serial_number:
        return None

    now_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    target_start = _target_lookback_start(now_utc, lookback_years)
    state = db.get_consumption_sync_state(mpan, serial_number)

    if state is None or state.total_rows == 0 or state.latest_interval is None:
        for page in client.iter_consumption_pages(
            mpan=mpan,
            serial_number=serial_number,
            period_from=format_iso_utc(target_start),
            period_to=format_iso_utc(now_utc),
        ):
            db.upsert_consumption(mpan, serial_number, page)
        history_exhausted = True
    else:
        history_exhausted = state.history_exhausted
        if not history_exhausted and state.earliest_interval:
            earliest_dt = parse_iso_utc(state.earliest_interval)
            if earliest_dt > target_start + timedelta(minutes=30):
                for page in client.iter_consumption_pages(
                    mpan=mpan,
                    serial_number=serial_number,
                    period_from=format_iso_utc(target_start),
                    period_to=state.earliest_interval,
                ):
                    db.upsert_consumption(mpan, serial_number, page)
            history_exhausted = True

        for page in client.iter_consumption_pages(
            mpan=mpan,
            serial_number=serial_number,
            period_from=state.latest_interval,
            period_to=format_iso_utc(now_utc),
        ):
            db.upsert_consumption(mpan, serial_number, page)

    return db.save_consumption_sync_state(
        mpan=mpan,
        serial_number=serial_number,
        history_exhausted=history_exhausted,
        last_sync_at=format_iso_utc(now_utc),
    )


def _normalize_agreements(raw_acct: dict) -> list[dict]:
    items = []
    for fuel, key in (("electricity", "electricityAgreements"), ("gas", "gasAgreements")):
        for agr in raw_acct.get(key) or []:
            tariff = agr.get("tariff") or {}
            items.append(
                {
                    "fuel": fuel,
                    "tariff_code": tariff.get("tariffCode"),
                    "display_name": tariff.get("displayName"),
                    "full_name": tariff.get("fullName"),
                    "standing_charge": tariff.get("standingCharge"),
                    "valid_from": agr.get("validFrom"),
                    "valid_to": agr.get("validTo"),
                }
            )
    return items


def _normalize_schedules(raw_acct: dict) -> list[dict]:
    edges = ((raw_acct.get("paymentSchedules") or {}).get("edges")) or []
    return [e["node"] for e in edges if e.get("node")]


def _normalize_meters(raw_acct: dict) -> tuple[str | None, list[dict]]:
    postcode = None
    meters: list[dict] = []
    for prop in raw_acct.get("properties") or []:
        postcode = postcode or prop.get("postcode")
        for mp in prop.get("electricityMeterPoints") or []:
            mpan = mp.get("mpan")
            for m in mp.get("meters") or []:
                meters.append(
                    {
                        "fuel_type": "electricity",
                        "mpan_or_mprn": mpan,
                        "serial_number": m.get("serialNumber"),
                        "make_and_type": m.get("makeAndType"),
                        "meter_type": m.get("meterType"),
                        "installation_date": m.get("installationDate"),
                    }
                )
        for mp in prop.get("gasMeterPoints") or []:
            mprn = mp.get("mprn")
            for m in mp.get("meters") or []:
                meters.append(
                    {
                        "fuel_type": "gas",
                        "mpan_or_mprn": mprn,
                        "serial_number": m.get("serialNumber"),
                        "make_and_type": m.get("makeAndType"),
                        "meter_type": m.get("meterType"),
                        "installation_date": m.get("installationDate"),
                    }
                )
    return postcode, meters


def sync_account_data(
    db: OctopusDatabase,
    client: OctopusClient,
    force_full: bool = False,
    now: datetime | None = None,
) -> AccountSyncReport:
    """Incrementally sync Octopus Energy account details, bills, payments, and meter readings."""
    now_iso = format_iso_utc((now or datetime.now(timezone.utc)).astimezone(timezone.utc))
    raw_accounts = client.fetch_viewer_accounts()
    api_calls = 1
    new_transactions = 0
    new_bills = 0
    new_readings = 0
    total_transactions = 0
    total_bills = 0
    total_readings = 0

    for raw in raw_accounts:
        acct_num = raw["number"]
        balance_details = raw.get("balanceDetails") or {}
        balance_pence = balance_details.get("amountAsMinorUnits")
        if balance_pence is None:
            balance_pence = raw.get("balance") or 0

        postcode, meters = _normalize_meters(raw)
        db.upsert_account_profile(
            {
                "account_number": acct_num,
                "status": raw.get("status"),
                "brand": raw.get("brand"),
                "account_type": raw.get("accountType"),
                "balance_pence": int(balance_pence),
                "created_at": raw.get("createdAt"),
                "postcode": postcode,
                "agreements": _normalize_agreements(raw),
                "payment_schedules": _normalize_schedules(raw),
                "meters": meters,
                "last_sync_at": now_iso,
            }
        )

        # 1) Transactions (newest-first, stop once all IDs on page are cached)
        known_tx = db.get_known_transaction_ids(acct_num)
        for page in client.iter_account_transactions_pages(acct_num):
            api_calls += 1
            rows = []
            all_known = True
            for node in page:
                tx_id = str(node["id"])
                if tx_id not in known_tx:
                    all_known = False
                amounts = node.get("amounts") or {}
                rows.append(
                    {
                        "tx_id": tx_id,
                        "tx_type": node.get("__typename") or "Transaction",
                        "posted_date": node.get("postedDate") or "",
                        "title": node.get("title") or "",
                        "net_pence": int(amounts.get("net") or 0),
                        "tax_pence": int(amounts.get("tax") or 0),
                        "gross_pence": int(amounts.get("gross") or 0),
                        "is_reversed": bool(node.get("isReversed")),
                        "reason_code": node.get("reasonCode"),
                    }
                )
            new_transactions += db.upsert_transactions(acct_num, rows)
            if not force_full and all_known:
                break

        # 2) Bills / Statements
        known_bills = db.get_known_bill_ids(acct_num)
        for page in client.iter_account_bills_pages(acct_num):
            api_calls += 1
            rows = []
            all_known = True
            for node in page:
                bill_id = str(node["id"])
                if bill_id not in known_bills:
                    all_known = False
                tc = node.get("totalCharges") or {}
                tcr = node.get("totalCredits") or {}
                rows.append(
                    {
                        "bill_id": bill_id,
                        "bill_type": node.get("billType") or node.get("__typename") or "BILL",
                        "from_date": node.get("fromDate"),
                        "to_date": node.get("toDate"),
                        "issued_date": node.get("issuedDate"),
                        "opening_balance_pence": node.get("openingBalance"),
                        "closing_balance_pence": node.get("closingBalance"),
                        "charges_net_pence": tc.get("netTotal"),
                        "charges_tax_pence": tc.get("taxTotal"),
                        "charges_gross_pence": tc.get("grossTotal"),
                        "credits_gross_pence": tcr.get("grossTotal"),
                    }
                )
            new_bills += db.upsert_bills(acct_num, rows)
            if not force_full and all_known:
                break

        # 3) Meter readings for each electricity / gas meter
        for meter in meters:
            mp_id = meter.get("mpan_or_mprn")
            serial = meter.get("serial_number")
            fuel = meter.get("fuel_type") or "electricity"
            if not mp_id or not serial:
                continue
            known_readings = db.get_known_reading_ids(acct_num, mp_id, serial)
            for page in client.iter_meter_readings_pages(acct_num, mp_id, serial, fuel_type=fuel):
                api_calls += 1
                rows = []
                all_known = True
                for node in page:
                    r_id = str(node["id"])
                    if r_id not in known_readings:
                        all_known = False
                    regs = [
                        float(reg["value"])
                        for reg in (node.get("registers") or [])
                        if reg.get("value") is not None
                    ]
                    rows.append(
                        {
                            "reading_id": r_id,
                            "read_at": node["readAt"],
                            "source": node.get("source"),
                            "reading_type": node.get("readingType"),
                            "registers": regs,
                        }
                    )
                new_readings += db.upsert_meter_readings(acct_num, mp_id, serial, fuel, rows)
                if not force_full and all_known:
                    break

        total_transactions += len(db.query_transactions(acct_num))
        total_bills += len(db.query_bills(acct_num))
        total_readings += len(db.query_meter_readings(acct_num))

    return AccountSyncReport(
        accounts_synced=len(raw_accounts),
        api_calls=api_calls,
        new_transactions=new_transactions,
        new_bills=new_bills,
        new_readings=new_readings,
        total_transactions=total_transactions,
        total_bills=total_bills,
        total_readings=total_readings,
        last_sync_at=now_iso,
    )
