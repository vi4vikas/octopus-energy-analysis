"""SQLite persistence layer for retaining unit rates, account billing, readings, and sync state."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable


def normalize_iso_utc(ts: str) -> str:
    """Normalize any ISO-8601 timestamp string to UTC 'YYYY-MM-DDTHH:MM:SSZ'."""
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso_utc(ts: str) -> datetime:
    """Parse an ISO-8601 timestamp string into an aware UTC datetime."""
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def format_iso_utc(dt: datetime) -> str:
    """Format a datetime as UTC ISO-8601 with trailing Z."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class SyncState:
    """Persisted incremental sync state for a single tariff."""

    tariff_code: str
    product_code: str
    earliest_valid_from: str | None
    latest_valid_from: str | None
    latest_valid_to: str | None
    history_exhausted: bool
    target_lookback_years: int
    last_sync_at: str | None
    total_rows: int


@dataclass(frozen=True)
class ConsumptionSyncState:
    """Persisted incremental sync state for a meter point + serial."""

    mpan: str
    serial_number: str
    earliest_interval: str | None
    latest_interval: str | None
    history_exhausted: bool
    last_sync_at: str | None
    total_rows: int


class OctopusDatabase:
    """SQLite database wrapper managing cached tariff rates, account data, and sync metadata."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._conn:
            if str(self.db_path) != ":memory:":
                self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA foreign_keys=ON;")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS unit_rates (
                    tariff_code TEXT NOT NULL,
                    valid_from TEXT NOT NULL,
                    valid_to TEXT NOT NULL,
                    value_exc_vat REAL NOT NULL,
                    value_inc_vat REAL NOT NULL,
                    payment_method TEXT,
                    PRIMARY KEY (tariff_code, valid_from)
                );

                CREATE INDEX IF NOT EXISTS idx_unit_rates_valid_from
                    ON unit_rates (valid_from);

                CREATE TABLE IF NOT EXISTS sync_state (
                    tariff_code TEXT PRIMARY KEY,
                    product_code TEXT NOT NULL,
                    earliest_valid_from TEXT,
                    latest_valid_from TEXT,
                    latest_valid_to TEXT,
                    history_exhausted INTEGER NOT NULL DEFAULT 0,
                    target_lookback_years INTEGER NOT NULL DEFAULT 3,
                    last_sync_at TEXT,
                    total_rows INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS consumption (
                    mpan TEXT NOT NULL,
                    serial_number TEXT NOT NULL,
                    interval_start TEXT NOT NULL,
                    interval_end TEXT NOT NULL,
                    consumption_kwh REAL NOT NULL,
                    PRIMARY KEY (mpan, serial_number, interval_start)
                );

                CREATE TABLE IF NOT EXISTS consumption_sync_state (
                    mpan TEXT NOT NULL,
                    serial_number TEXT NOT NULL,
                    earliest_interval TEXT,
                    latest_interval TEXT,
                    history_exhausted INTEGER NOT NULL DEFAULT 0,
                    last_sync_at TEXT,
                    total_rows INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (mpan, serial_number)
                );

                CREATE TABLE IF NOT EXISTS account_profiles (
                    account_number TEXT PRIMARY KEY,
                    status TEXT,
                    brand TEXT,
                    account_type TEXT,
                    balance_pence INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT,
                    postcode TEXT,
                    agreements_json TEXT NOT NULL DEFAULT '[]',
                    payment_schedules_json TEXT NOT NULL DEFAULT '[]',
                    meters_json TEXT NOT NULL DEFAULT '[]',
                    last_sync_at TEXT
                );

                CREATE TABLE IF NOT EXISTS account_transactions (
                    account_number TEXT NOT NULL,
                    tx_id TEXT NOT NULL,
                    tx_type TEXT NOT NULL,
                    posted_date TEXT NOT NULL,
                    title TEXT NOT NULL,
                    net_pence INTEGER NOT NULL,
                    tax_pence INTEGER NOT NULL,
                    gross_pence INTEGER NOT NULL,
                    is_reversed INTEGER NOT NULL DEFAULT 0,
                    reason_code TEXT,
                    PRIMARY KEY (account_number, tx_id)
                );

                CREATE INDEX IF NOT EXISTS idx_account_tx_date
                    ON account_transactions (account_number, posted_date);

                CREATE TABLE IF NOT EXISTS account_bills (
                    account_number TEXT NOT NULL,
                    bill_id TEXT NOT NULL,
                    bill_type TEXT NOT NULL,
                    from_date TEXT,
                    to_date TEXT,
                    issued_date TEXT,
                    opening_balance_pence INTEGER,
                    closing_balance_pence INTEGER,
                    charges_net_pence INTEGER,
                    charges_tax_pence INTEGER,
                    charges_gross_pence INTEGER,
                    credits_gross_pence INTEGER,
                    PRIMARY KEY (account_number, bill_id)
                );

                CREATE TABLE IF NOT EXISTS meter_readings (
                    account_number TEXT NOT NULL,
                    mpan_or_mprn TEXT NOT NULL,
                    serial_number TEXT NOT NULL,
                    fuel_type TEXT NOT NULL,
                    reading_id TEXT NOT NULL,
                    read_at TEXT NOT NULL,
                    source TEXT,
                    reading_type TEXT,
                    registers_json TEXT NOT NULL,
                    total_register REAL NOT NULL,
                    PRIMARY KEY (account_number, mpan_or_mprn, serial_number, reading_id)
                );

                CREATE INDEX IF NOT EXISTS idx_meter_readings_read_at
                    ON meter_readings (account_number, read_at);
                """
            )

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        self._conn.close()

    # ------------------------------------------------------------------
    # Unit Rates
    # ------------------------------------------------------------------

    def upsert_unit_rates(self, tariff_code: str, rows: Iterable[dict]) -> int:
        """Insert or update half-hourly unit rate rows and return count of newly inserted rows."""
        normalized = [
            (
                tariff_code,
                normalize_iso_utc(row["valid_from"]),
                normalize_iso_utc(row["valid_to"]),
                float(row["value_exc_vat"]),
                float(row["value_inc_vat"]),
                row.get("payment_method"),
            )
            for row in rows
        ]
        if not normalized:
            return 0

        with self._conn:
            before = self._conn.execute(
                "SELECT COUNT(*) FROM unit_rates WHERE tariff_code = ?",
                (tariff_code,),
            ).fetchone()[0]
            self._conn.executemany(
                """
                INSERT INTO unit_rates (
                    tariff_code, valid_from, valid_to, value_exc_vat, value_inc_vat, payment_method
                )
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(tariff_code, valid_from) DO UPDATE SET
                    valid_to = excluded.valid_to,
                    value_exc_vat = excluded.value_exc_vat,
                    value_inc_vat = excluded.value_inc_vat,
                    payment_method = excluded.payment_method
                """,
                normalized,
            )
            after = self._conn.execute(
                "SELECT COUNT(*) FROM unit_rates WHERE tariff_code = ?",
                (tariff_code,),
            ).fetchone()[0]
        return int(after - before)

    def get_rate_bounds(self, tariff_code: str) -> tuple[str | None, str | None, str | None, int]:
        """Return (earliest_valid_from, latest_valid_from, latest_valid_to, count) for tariff."""
        row = self._conn.execute(
            """
            SELECT
                MIN(valid_from) AS min_from,
                MAX(valid_from) AS max_from,
                MAX(valid_to) AS max_to,
                COUNT(*) AS cnt
            FROM unit_rates
            WHERE tariff_code = ?
            """,
            (tariff_code,),
        ).fetchone()
        return row["min_from"], row["max_from"], row["max_to"], int(row["cnt"] or 0)

    def get_sync_state(self, tariff_code: str) -> SyncState | None:
        """Fetch saved sync state for a tariff."""
        row = self._conn.execute(
            "SELECT * FROM sync_state WHERE tariff_code = ?",
            (tariff_code,),
        ).fetchone()
        if not row:
            return None
        return SyncState(
            tariff_code=row["tariff_code"],
            product_code=row["product_code"],
            earliest_valid_from=row["earliest_valid_from"],
            latest_valid_from=row["latest_valid_from"],
            latest_valid_to=row["latest_valid_to"],
            history_exhausted=bool(row["history_exhausted"]),
            target_lookback_years=int(row["target_lookback_years"]),
            last_sync_at=row["last_sync_at"],
            total_rows=int(row["total_rows"]),
        )

    def save_sync_state(
        self,
        tariff_code: str,
        product_code: str,
        history_exhausted: bool,
        target_lookback_years: int,
        last_sync_at: str,
    ) -> SyncState:
        """Recompute rate bounds from unit_rates and persist sync_state."""
        earliest, latest_from, latest_to, total_rows = self.get_rate_bounds(tariff_code)
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO sync_state (
                    tariff_code, product_code, earliest_valid_from, latest_valid_from,
                    latest_valid_to, history_exhausted, target_lookback_years, last_sync_at, total_rows
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(tariff_code) DO UPDATE SET
                    product_code = excluded.product_code,
                    earliest_valid_from = excluded.earliest_valid_from,
                    latest_valid_from = excluded.latest_valid_from,
                    latest_valid_to = excluded.latest_valid_to,
                    history_exhausted = excluded.history_exhausted,
                    target_lookback_years = excluded.target_lookback_years,
                    last_sync_at = excluded.last_sync_at,
                    total_rows = excluded.total_rows
                """,
                (
                    tariff_code,
                    product_code,
                    earliest,
                    latest_from,
                    latest_to,
                    1 if history_exhausted else 0,
                    target_lookback_years,
                    last_sync_at,
                    total_rows,
                ),
            )
        state = self.get_sync_state(tariff_code)
        assert state is not None
        return state

    def list_cached_tariffs(self) -> list[SyncState]:
        """Return all tariffs tracked in sync_state."""
        rows = self._conn.execute(
            "SELECT * FROM sync_state ORDER BY last_sync_at DESC"
        ).fetchall()
        return [
            SyncState(
                tariff_code=r["tariff_code"],
                product_code=r["product_code"],
                earliest_valid_from=r["earliest_valid_from"],
                latest_valid_from=r["latest_valid_from"],
                latest_valid_to=r["latest_valid_to"],
                history_exhausted=bool(r["history_exhausted"]),
                target_lookback_years=int(r["target_lookback_years"]),
                last_sync_at=r["last_sync_at"],
                total_rows=int(r["total_rows"]),
            )
            for r in rows
        ]

    def query_unit_rates(
        self,
        tariff_code: str,
        start: str | None = None,
        end: str | None = None,
    ) -> list[dict]:
        """Query unit rates ordered chronologically by valid_from."""
        clauses = ["tariff_code = ?"]
        params: list[str] = [tariff_code]
        if start:
            clauses.append("valid_from >= ?")
            params.append(normalize_iso_utc(start))
        if end:
            clauses.append("valid_from <= ?")
            params.append(normalize_iso_utc(end))

        sql = f"""
            SELECT valid_from, valid_to, value_exc_vat, value_inc_vat, payment_method
            FROM unit_rates
            WHERE {' AND '.join(clauses)}
            ORDER BY valid_from ASC
        """
        rows = self._conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Half-hourly Consumption (REST)
    # ------------------------------------------------------------------

    def upsert_consumption(
        self, mpan: str, serial_number: str, rows: Iterable[dict]
    ) -> int:
        """Insert or update half-hourly meter consumption rows."""
        normalized = [
            (
                mpan,
                serial_number,
                normalize_iso_utc(row["interval_start"]),
                normalize_iso_utc(row["interval_end"]),
                float(row["consumption"]),
            )
            for row in rows
        ]
        if not normalized:
            return 0

        with self._conn:
            before = self._conn.execute(
                "SELECT COUNT(*) FROM consumption WHERE mpan = ? AND serial_number = ?",
                (mpan, serial_number),
            ).fetchone()[0]
            self._conn.executemany(
                """
                INSERT INTO consumption (
                    mpan, serial_number, interval_start, interval_end, consumption_kwh
                )
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(mpan, serial_number, interval_start) DO UPDATE SET
                    interval_end = excluded.interval_end,
                    consumption_kwh = excluded.consumption_kwh
                """,
                normalized,
            )
            after = self._conn.execute(
                "SELECT COUNT(*) FROM consumption WHERE mpan = ? AND serial_number = ?",
                (mpan, serial_number),
            ).fetchone()[0]
        return int(after - before)

    def get_consumption_sync_state(
        self, mpan: str, serial_number: str
    ) -> ConsumptionSyncState | None:
        """Return saved sync metadata for a meter's consumption."""
        row = self._conn.execute(
            "SELECT * FROM consumption_sync_state WHERE mpan = ? AND serial_number = ?",
            (mpan, serial_number),
        ).fetchone()
        if not row:
            return None
        return ConsumptionSyncState(
            mpan=row["mpan"],
            serial_number=row["serial_number"],
            earliest_interval=row["earliest_interval"],
            latest_interval=row["latest_interval"],
            history_exhausted=bool(row["history_exhausted"]),
            last_sync_at=row["last_sync_at"],
            total_rows=int(row["total_rows"]),
        )

    def save_consumption_sync_state(
        self,
        mpan: str,
        serial_number: str,
        history_exhausted: bool,
        last_sync_at: str,
    ) -> ConsumptionSyncState:
        """Update consumption_sync_state from stored consumption rows."""
        row = self._conn.execute(
            """
            SELECT MIN(interval_start) AS min_ts, MAX(interval_start) AS max_ts, COUNT(*) AS cnt
            FROM consumption WHERE mpan = ? AND serial_number = ?
            """,
            (mpan, serial_number),
        ).fetchone()
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO consumption_sync_state (
                    mpan, serial_number, earliest_interval, latest_interval,
                    history_exhausted, last_sync_at, total_rows
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(mpan, serial_number) DO UPDATE SET
                    earliest_interval = excluded.earliest_interval,
                    latest_interval = excluded.latest_interval,
                    history_exhausted = excluded.history_exhausted,
                    last_sync_at = excluded.last_sync_at,
                    total_rows = excluded.total_rows
                """,
                (
                    mpan,
                    serial_number,
                    row["min_ts"],
                    row["max_ts"],
                    1 if history_exhausted else 0,
                    last_sync_at,
                    int(row["cnt"] or 0),
                ),
            )
        state = self.get_consumption_sync_state(mpan, serial_number)
        assert state is not None
        return state

    def query_consumption(
        self,
        mpan: str,
        serial_number: str,
        start: str | None = None,
        end: str | None = None,
    ) -> list[dict]:
        """Query stored meter consumption ordered chronologically."""
        clauses = ["mpan = ?", "serial_number = ?"]
        params: list[str] = [mpan, serial_number]
        if start:
            clauses.append("interval_start >= ?")
            params.append(normalize_iso_utc(start))
        if end:
            clauses.append("interval_start <= ?")
            params.append(normalize_iso_utc(end))

        sql = f"""
            SELECT interval_start, interval_end, consumption_kwh
            FROM consumption
            WHERE {' AND '.join(clauses)}
            ORDER BY interval_start ASC
        """
        rows = self._conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # My Data: Account Profiles, Transactions, Bills, Meter Readings
    # ------------------------------------------------------------------

    def upsert_account_profile(self, profile: dict) -> None:
        """Persist or update account profile snapshot."""
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO account_profiles (
                    account_number, status, brand, account_type, balance_pence,
                    created_at, postcode, agreements_json, payment_schedules_json,
                    meters_json, last_sync_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(account_number) DO UPDATE SET
                    status = excluded.status,
                    brand = excluded.brand,
                    account_type = excluded.account_type,
                    balance_pence = excluded.balance_pence,
                    created_at = excluded.created_at,
                    postcode = excluded.postcode,
                    agreements_json = excluded.agreements_json,
                    payment_schedules_json = excluded.payment_schedules_json,
                    meters_json = excluded.meters_json,
                    last_sync_at = excluded.last_sync_at
                """,
                (
                    profile["account_number"],
                    profile.get("status"),
                    profile.get("brand"),
                    profile.get("account_type"),
                    int(profile.get("balance_pence") or 0),
                    profile.get("created_at"),
                    profile.get("postcode"),
                    json.dumps(profile.get("agreements") or []),
                    json.dumps(profile.get("payment_schedules") or []),
                    json.dumps(profile.get("meters") or []),
                    profile.get("last_sync_at"),
                ),
            )

    def list_account_profiles(self) -> list[dict]:
        """Return all cached account profiles."""
        rows = self._conn.execute(
            "SELECT * FROM account_profiles ORDER BY account_number ASC"
        ).fetchall()
        result = []
        for r in rows:
            result.append(
                {
                    "account_number": r["account_number"],
                    "status": r["status"],
                    "brand": r["brand"],
                    "account_type": r["account_type"],
                    "balance_pence": r["balance_pence"],
                    "created_at": r["created_at"],
                    "postcode": r["postcode"],
                    "agreements": json.loads(r["agreements_json"]),
                    "payment_schedules": json.loads(r["payment_schedules_json"]),
                    "meters": json.loads(r["meters_json"]),
                    "last_sync_at": r["last_sync_at"],
                }
            )
        return result

    def get_known_transaction_ids(self, account_number: str) -> set[str]:
        rows = self._conn.execute(
            "SELECT tx_id FROM account_transactions WHERE account_number = ?",
            (account_number,),
        ).fetchall()
        return {r["tx_id"] for r in rows}

    def upsert_transactions(self, account_number: str, rows: Iterable[dict]) -> int:
        """Upsert account ledger transactions (Payment, Charge, Credit, Refund)."""
        items = [
            (
                account_number,
                str(r["tx_id"]),
                str(r["tx_type"]),
                str(r["posted_date"]),
                str(r["title"]),
                int(r["net_pence"]),
                int(r["tax_pence"]),
                int(r["gross_pence"]),
                1 if r.get("is_reversed") else 0,
                r.get("reason_code"),
            )
            for r in rows
        ]
        if not items:
            return 0
        with self._conn:
            before = self._conn.execute(
                "SELECT COUNT(*) FROM account_transactions WHERE account_number = ?",
                (account_number,),
            ).fetchone()[0]
            self._conn.executemany(
                """
                INSERT INTO account_transactions (
                    account_number, tx_id, tx_type, posted_date, title,
                    net_pence, tax_pence, gross_pence, is_reversed, reason_code
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(account_number, tx_id) DO UPDATE SET
                    tx_type = excluded.tx_type,
                    posted_date = excluded.posted_date,
                    title = excluded.title,
                    net_pence = excluded.net_pence,
                    tax_pence = excluded.tax_pence,
                    gross_pence = excluded.gross_pence,
                    is_reversed = excluded.is_reversed,
                    reason_code = excluded.reason_code
                """,
                items,
            )
            after = self._conn.execute(
                "SELECT COUNT(*) FROM account_transactions WHERE account_number = ?",
                (account_number,),
            ).fetchone()[0]
        return int(after - before)

    def query_transactions(
        self,
        account_number: str,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> list[dict]:
        clauses = ["account_number = ?"]
        params: list[str] = [account_number]
        if start_date:
            clauses.append("posted_date >= ?")
            params.append(start_date[:10])
        if end_date:
            clauses.append("posted_date <= ?")
            params.append(end_date[:10])
        rows = self._conn.execute(
            f"""
            SELECT tx_id, tx_type, posted_date, title, net_pence, tax_pence, gross_pence,
                   is_reversed, reason_code
            FROM account_transactions
            WHERE {' AND '.join(clauses)}
            ORDER BY posted_date ASC, tx_id ASC
            """,
            params,
        ).fetchall()
        return [dict(r) for r in rows]

    def get_known_bill_ids(self, account_number: str) -> set[str]:
        rows = self._conn.execute(
            "SELECT bill_id FROM account_bills WHERE account_number = ?",
            (account_number,),
        ).fetchall()
        return {r["bill_id"] for r in rows}

    def upsert_bills(self, account_number: str, rows: Iterable[dict]) -> int:
        items = [
            (
                account_number,
                str(r["bill_id"]),
                str(r["bill_type"]),
                r.get("from_date"),
                r.get("to_date"),
                r.get("issued_date"),
                r.get("opening_balance_pence"),
                r.get("closing_balance_pence"),
                r.get("charges_net_pence"),
                r.get("charges_tax_pence"),
                r.get("charges_gross_pence"),
                r.get("credits_gross_pence"),
            )
            for r in rows
        ]
        if not items:
            return 0
        with self._conn:
            before = self._conn.execute(
                "SELECT COUNT(*) FROM account_bills WHERE account_number = ?",
                (account_number,),
            ).fetchone()[0]
            self._conn.executemany(
                """
                INSERT INTO account_bills (
                    account_number, bill_id, bill_type, from_date, to_date, issued_date,
                    opening_balance_pence, closing_balance_pence,
                    charges_net_pence, charges_tax_pence, charges_gross_pence, credits_gross_pence
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(account_number, bill_id) DO UPDATE SET
                    bill_type = excluded.bill_type,
                    from_date = excluded.from_date,
                    to_date = excluded.to_date,
                    issued_date = excluded.issued_date,
                    opening_balance_pence = excluded.opening_balance_pence,
                    closing_balance_pence = excluded.closing_balance_pence,
                    charges_net_pence = excluded.charges_net_pence,
                    charges_tax_pence = excluded.charges_tax_pence,
                    charges_gross_pence = excluded.charges_gross_pence,
                    credits_gross_pence = excluded.credits_gross_pence
                """,
                items,
            )
            after = self._conn.execute(
                "SELECT COUNT(*) FROM account_bills WHERE account_number = ?",
                (account_number,),
            ).fetchone()[0]
        return int(after - before)

    def query_bills(
        self,
        account_number: str,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> list[dict]:
        clauses = ["account_number = ?"]
        params: list[str] = [account_number]
        if start_date:
            clauses.append("(to_date >= ? OR issued_date >= ?)")
            params.extend([start_date[:10], start_date[:10]])
        if end_date:
            clauses.append("(from_date <= ? OR issued_date <= ?)")
            params.extend([end_date[:10], end_date[:10]])
        rows = self._conn.execute(
            f"""
            SELECT bill_id, bill_type, from_date, to_date, issued_date,
                   opening_balance_pence, closing_balance_pence,
                   charges_net_pence, charges_tax_pence, charges_gross_pence, credits_gross_pence
            FROM account_bills
            WHERE {' AND '.join(clauses)}
            ORDER BY COALESCE(from_date, issued_date) ASC
            """,
            params,
        ).fetchall()
        return [dict(r) for r in rows]

    def get_known_reading_ids(
        self, account_number: str, mpan_or_mprn: str, serial_number: str
    ) -> set[str]:
        rows = self._conn.execute(
            """
            SELECT reading_id FROM meter_readings
            WHERE account_number = ? AND mpan_or_mprn = ? AND serial_number = ?
            """,
            (account_number, mpan_or_mprn, serial_number),
        ).fetchall()
        return {r["reading_id"] for r in rows}

    def upsert_meter_readings(
        self,
        account_number: str,
        mpan_or_mprn: str,
        serial_number: str,
        fuel_type: str,
        rows: Iterable[dict],
    ) -> int:
        items = []
        for r in rows:
            regs = [float(x) for x in (r.get("registers") or [])]
            items.append(
                (
                    account_number,
                    mpan_or_mprn,
                    serial_number,
                    fuel_type,
                    str(r["reading_id"]),
                    normalize_iso_utc(r["read_at"]),
                    r.get("source"),
                    r.get("reading_type"),
                    json.dumps(regs),
                    sum(regs),
                )
            )
        if not items:
            return 0
        with self._conn:
            before = self._conn.execute(
                """
                SELECT COUNT(*) FROM meter_readings
                WHERE account_number = ? AND mpan_or_mprn = ? AND serial_number = ?
                """,
                (account_number, mpan_or_mprn, serial_number),
            ).fetchone()[0]
            self._conn.executemany(
                """
                INSERT INTO meter_readings (
                    account_number, mpan_or_mprn, serial_number, fuel_type,
                    reading_id, read_at, source, reading_type, registers_json, total_register
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(account_number, mpan_or_mprn, serial_number, reading_id) DO UPDATE SET
                    read_at = excluded.read_at,
                    source = excluded.source,
                    reading_type = excluded.reading_type,
                    registers_json = excluded.registers_json,
                    total_register = excluded.total_register
                """,
                items,
            )
            after = self._conn.execute(
                """
                SELECT COUNT(*) FROM meter_readings
                WHERE account_number = ? AND mpan_or_mprn = ? AND serial_number = ?
                """,
                (account_number, mpan_or_mprn, serial_number),
            ).fetchone()[0]
        return int(after - before)

    def query_meter_readings(
        self,
        account_number: str,
        start_iso: str | None = None,
        end_iso: str | None = None,
    ) -> list[dict]:
        clauses = ["account_number = ?"]
        params: list[str] = [account_number]
        if start_iso:
            clauses.append("read_at >= ?")
            params.append(normalize_iso_utc(start_iso))
        if end_iso:
            clauses.append("read_at <= ?")
            params.append(normalize_iso_utc(end_iso))
        rows = self._conn.execute(
            f"""
            SELECT mpan_or_mprn, serial_number, fuel_type, reading_id, read_at,
                   source, reading_type, registers_json, total_register
            FROM meter_readings
            WHERE {' AND '.join(clauses)}
            ORDER BY read_at ASC
            """,
            params,
        ).fetchall()
        result = []
        for r in rows:
            item = dict(r)
            item["registers"] = json.loads(item.pop("registers_json"))
            result.append(item)
        return result
