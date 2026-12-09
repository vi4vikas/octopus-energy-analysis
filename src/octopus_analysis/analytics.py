"""Analytics engine over cached half-hourly unit rates and personal Octopus account data."""

from __future__ import annotations

import math
import statistics
from collections import defaultdict
from datetime import date, datetime
from zoneinfo import ZoneInfo

from .db import parse_iso_utc

UK_TZ = ZoneInfo("Europe/London")

HISTOGRAM_BINS = [
    ("< 0p (Free/Paid)", None, 0.0),
    ("0–5p", 0.0, 5.0),
    ("5–10p", 5.0, 10.0),
    ("10–15p", 10.0, 15.0),
    ("15–20p", 15.0, 20.0),
    ("20–25p", 20.0, 25.0),
    ("25–30p", 25.0, 30.0),
    ("30–40p", 30.0, 40.0),
    ("40–60p", 40.0, 60.0),
    ("60p+", 60.0, None),
]

DOW_LABELS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _percentile(sorted_vals: list[float], pct: float) -> float:
    """Compute linear-interpolated percentile on an already sorted list."""
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    k = (len(sorted_vals) - 1) * (pct / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return sorted_vals[int(k)]
    return sorted_vals[f] + (sorted_vals[c] - sorted_vals[f]) * (k - f)


def _choose_granularity(row_count: int, requested: str) -> str:
    if requested in ("30min", "daily", "weekly", "monthly"):
        return requested
    if row_count <= 48 * 14:
        return "30min"
    if row_count <= 48 * 365 * 4:
        return "daily"
    return "weekly"


def _bucket_key(dt_local: datetime, granularity: str) -> str:
    if granularity == "daily":
        return dt_local.strftime("%Y-%m-%d")
    if granularity == "weekly":
        iso = dt_local.isocalendar()
        return f"{iso.year}-W{iso.week:02d}"
    if granularity == "monthly":
        return dt_local.strftime("%Y-%m")
    return dt_local.strftime("%Y-%m-%d %H:%M")


def _find_cheapest_window(
    items: list[tuple[str, float]],
    slots: int,
) -> dict | None:
    """Find contiguous window of `slots` half-hour periods with lowest mean price."""
    if len(items) < slots:
        return None
    window_sum = sum(v for _, v in items[:slots])
    best_sum = window_sum
    best_idx = 0
    for i in range(1, len(items) - slots + 1):
        window_sum += items[i + slots - 1][1] - items[i - 1][1]
        if window_sum < best_sum:
            best_sum = window_sum
            best_idx = i
    start_label = items[best_idx][0]
    end_label = items[best_idx + slots - 1][0]
    return {
        "hours": slots / 2,
        "start": start_label,
        "last_slot_start": end_label,
        "mean_p_kwh": round(best_sum / slots, 2),
    }


def build_analytics(
    rows: list[dict],
    granularity: str = "auto",
    vat: bool = True,
) -> dict:
    """Compute summary statistics, resampled time series, diurnal profile, and breakdowns."""
    if not rows:
        return {
            "count": 0,
            "days": 0.0,
            "earliest": None,
            "latest": None,
            "granularity": "daily",
            "vat_included": vat,
            "summary": None,
            "series": {"mode": "empty", "labels": []},
            "diurnal": [],
            "monthly": [],
            "day_of_week": [],
            "histogram": [],
            "cheapest_windows": {"average_day": [], "recent_48h": []},
            "lowest_slots": [],
            "highest_slots": [],
        }

    price_key = "value_inc_vat" if vat else "value_exc_vat"
    parsed: list[tuple[datetime, datetime, str, float]] = []
    for row in rows:
        dt_utc = parse_iso_utc(row["valid_from"])
        dt_local = dt_utc.astimezone(UK_TZ)
        val = float(row[price_key])
        parsed.append((dt_utc, dt_local, row["valid_from"], val))

    values = [p[3] for p in parsed]
    sorted_vals = sorted(values)
    count = len(values)
    actual_granularity = _choose_granularity(count, granularity)

    min_entry = min(parsed, key=lambda x: x[3])
    max_entry = max(parsed, key=lambda x: x[3])
    negative_slots = sum(1 for v in values if v <= 0.0)
    cheap_slots = sum(1 for v in values if v < 10.0)
    peak_slots = sum(1 for v in values if v >= 35.0)

    summary = {
        "mean": round(statistics.fmean(values), 2),
        "median": round(statistics.median(sorted_vals), 2),
        "std": round(statistics.pstdev(values), 2) if count > 1 else 0.0,
        "min": round(min_entry[3], 2),
        "min_at": min_entry[2],
        "max": round(max_entry[3], 2),
        "max_at": max_entry[2],
        "p10": round(_percentile(sorted_vals, 10), 2),
        "p25": round(_percentile(sorted_vals, 25), 2),
        "p75": round(_percentile(sorted_vals, 75), 2),
        "p90": round(_percentile(sorted_vals, 90), 2),
        "p95": round(_percentile(sorted_vals, 95), 2),
        "negative_slots": negative_slots,
        "negative_hours": round(negative_slots * 0.5, 1),
        "cheap_pct": round((cheap_slots / count) * 100.0, 1),
        "peak_pct": round((peak_slots / count) * 100.0, 1),
        "latest_rate": round(parsed[-1][3], 2),
        "latest_at": parsed[-1][2],
    }

    if actual_granularity == "30min":
        series = {
            "mode": "raw",
            "labels": [p[1].strftime("%Y-%m-%d %H:%M") for p in parsed],
            "utc_timestamps": [p[2] for p in parsed],
            "values": [round(p[3], 2) for p in parsed],
        }
    else:
        buckets: dict[str, list[float]] = defaultdict(list)
        for _, dt_local, _, val in parsed:
            buckets[_bucket_key(dt_local, actual_granularity)].append(val)

        labels = list(buckets.keys())
        means, mins, maxs, p25s, p75s, counts = [], [], [], [], [], []
        for lbl in labels:
            bvals = sorted(buckets[lbl])
            means.append(round(statistics.fmean(bvals), 2))
            mins.append(round(bvals[0], 2))
            maxs.append(round(bvals[-1], 2))
            p25s.append(round(_percentile(bvals, 25), 2))
            p75s.append(round(_percentile(bvals, 75), 2))
            counts.append(len(bvals))

        series = {
            "mode": "aggregated",
            "labels": labels,
            "mean": means,
            "min": mins,
            "max": maxs,
            "p25": p25s,
            "p75": p75s,
            "counts": counts,
        }

    slot_buckets: dict[str, list[float]] = defaultdict(list)
    for _, dt_local, _, val in parsed:
        slot_buckets[dt_local.strftime("%H:%M")].append(val)

    all_slots = [f"{h:02d}:{m:02d}" for h in range(24) for m in (0, 30)]
    diurnal = []
    for slot in all_slots:
        svals = sorted(slot_buckets.get(slot, []))
        if not svals:
            continue
        diurnal.append(
            {
                "slot": slot,
                "mean": round(statistics.fmean(svals), 2),
                "median": round(statistics.median(svals), 2),
                "p10": round(_percentile(svals, 10), 2),
                "p90": round(_percentile(svals, 90), 2),
                "min": round(svals[0], 2),
                "max": round(svals[-1], 2),
            }
        )

    month_buckets: dict[str, list[float]] = defaultdict(list)
    for _, dt_local, _, val in parsed:
        month_buckets[dt_local.strftime("%Y-%m")].append(val)

    monthly = []
    for month in sorted(month_buckets.keys()):
        mvals = sorted(month_buckets[month])
        neg_cnt = sum(1 for v in mvals if v <= 0.0)
        monthly.append(
            {
                "month": month,
                "mean": round(statistics.fmean(mvals), 2),
                "median": round(statistics.median(mvals), 2),
                "min": round(mvals[0], 2),
                "max": round(mvals[-1], 2),
                "negative_hours": round(neg_cnt * 0.5, 1),
                "slots": len(mvals),
            }
        )

    dow_buckets: dict[int, list[float]] = defaultdict(list)
    for _, dt_local, _, val in parsed:
        dow_buckets[dt_local.weekday()].append(val)

    day_of_week = []
    for idx in range(7):
        dvals = sorted(dow_buckets.get(idx, []))
        if not dvals:
            continue
        day_of_week.append(
            {
                "day": DOW_LABELS[idx],
                "mean": round(statistics.fmean(dvals), 2),
                "median": round(statistics.median(dvals), 2),
                "min": round(dvals[0], 2),
                "max": round(dvals[-1], 2),
            }
        )

    histogram = []
    for label, low, high in HISTOGRAM_BINS:
        bin_count = sum(
            1
            for v in values
            if (low is None or v >= low) and (high is None or v < high)
        )
        histogram.append(
            {
                "label": label,
                "count": bin_count,
                "pct": round((bin_count / count) * 100.0, 2),
            }
        )

    avg_items = [(d["slot"], d["mean"]) for d in diurnal]
    recent_items = [(p[1].strftime("%Y-%m-%d %H:%M"), p[3]) for p in parsed[-96:]]
    cheapest_windows = {
        "average_day": [
            w for w in (_find_cheapest_window(avg_items, s) for s in (4, 6, 8)) if w
        ],
        "recent_48h": [
            w for w in (_find_cheapest_window(recent_items, s) for s in (4, 6, 8)) if w
        ],
    }

    sorted_by_price = sorted(parsed, key=lambda x: x[3])
    lowest_slots = [
        {
            "valid_from": p[2],
            "local_time": p[1].strftime("%Y-%m-%d %H:%M"),
            "value": round(p[3], 2),
        }
        for p in sorted_by_price[:12]
    ]
    highest_slots = [
        {
            "valid_from": p[2],
            "local_time": p[1].strftime("%Y-%m-%d %H:%M"),
            "value": round(p[3], 2),
        }
        for p in reversed(sorted_by_price[-12:])
    ]

    return {
        "count": count,
        "days": round(count / 48.0, 1),
        "earliest": rows[0]["valid_from"],
        "latest": rows[-1]["valid_to"],
        "granularity": actual_granularity,
        "vat_included": vat,
        "summary": summary,
        "series": series,
        "diurnal": diurnal,
        "monthly": monthly,
        "day_of_week": day_of_week,
        "histogram": histogram,
        "cheapest_windows": cheapest_windows,
        "lowest_slots": lowest_slots,
        "highest_slots": highest_slots,
    }


def _pence_to_gbp(pence: int | float | None) -> float:
    return round((pence or 0) / 100.0, 2)


def _days_between_dates(start_str: str | None, end_str: str | None) -> int:
    if not start_str or not end_str:
        return 0
    try:
        d1 = date.fromisoformat(start_str[:10])
        d2 = date.fromisoformat(end_str[:10])
        return max(1, (d2 - d1).days + 1)
    except ValueError:
        return 0


def build_my_data_analytics(
    profile: dict | None,
    transactions: list[dict],
    bills: list[dict],
    readings: list[dict],
) -> dict:
    """Compute personal financial, billing, and meter reading analytics for My Data."""
    if not profile:
        return {
            "has_data": False,
            "profile": None,
            "summary": None,
            "monthly_financials": [],
            "statements": [],
            "usage_intervals": [],
            "readings": [],
            "transactions": [],
        }

    active_tx = [t for t in transactions if not t.get("is_reversed")]
    total_paid_p = sum(t["gross_pence"] for t in active_tx if t["tx_type"] == "Payment")
    total_charged_p = sum(t["gross_pence"] for t in active_tx if t["tx_type"] == "Charge")
    total_credit_p = sum(t["gross_pence"] for t in active_tx if t["tx_type"] == "Credit")
    total_refund_p = sum(t["gross_pence"] for t in active_tx if t["tx_type"] == "Refund")

    # Monthly cashflow (charges vs payments vs credits)
    month_map: dict[str, dict[str, int]] = defaultdict(
        lambda: {"charges_p": 0, "payments_p": 0, "credits_p": 0, "refunds_p": 0}
    )
    for t in active_tx:
        month = t["posted_date"][:7]
        if t["tx_type"] == "Charge":
            month_map[month]["charges_p"] += t["gross_pence"]
        elif t["tx_type"] == "Payment":
            month_map[month]["payments_p"] += t["gross_pence"]
        elif t["tx_type"] == "Credit":
            month_map[month]["credits_p"] += t["gross_pence"]
        elif t["tx_type"] == "Refund":
            month_map[month]["refunds_p"] += t["gross_pence"]

    monthly_financials = []
    for month in sorted(month_map.keys()):
        m = month_map[month]
        monthly_financials.append(
            {
                "month": month,
                "charges_gbp": _pence_to_gbp(m["charges_p"]),
                "payments_gbp": _pence_to_gbp(m["payments_p"]),
                "credits_gbp": _pence_to_gbp(m["credits_p"]),
                "refunds_gbp": _pence_to_gbp(m["refunds_p"]),
            }
        )

    # Statements breakdown
    statements = []
    total_bill_days = 0
    total_bill_charges_p = 0
    for b in bills:
        days = _days_between_dates(b.get("from_date"), b.get("to_date"))
        gross_p = b.get("charges_gross_pence") or 0
        total_bill_days += days
        total_bill_charges_p += gross_p
        statements.append(
            {
                "bill_id": b["bill_id"],
                "bill_type": b["bill_type"],
                "from_date": b.get("from_date"),
                "to_date": b.get("to_date"),
                "issued_date": b.get("issued_date"),
                "days": days,
                "gross_gbp": _pence_to_gbp(gross_p),
                "net_gbp": _pence_to_gbp(b.get("charges_net_pence")),
                "tax_gbp": _pence_to_gbp(b.get("charges_tax_pence")),
                "credits_gbp": _pence_to_gbp(b.get("credits_gross_pence")),
                "daily_cost_gbp": round((gross_p / 100.0) / days, 2) if days else 0.0,
                "opening_gbp": _pence_to_gbp(b.get("opening_balance_pence")),
                "closing_gbp": _pence_to_gbp(b.get("closing_balance_pence")),
            }
        )

    # Meter reading deltas (grouped per meter so multi-meter accounts don't mix)
    readings_by_meter: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for r in readings:
        readings_by_meter[(r["mpan_or_mprn"], r["serial_number"])].append(r)

    usage_intervals = []
    total_kwh_used = 0.0
    for (mp_id, serial), m_reads in readings_by_meter.items():
        m_reads_sorted = sorted(m_reads, key=lambda x: x["read_at"])
        for prev, curr in zip(m_reads_sorted, m_reads_sorted[1:]):
            dt1 = parse_iso_utc(prev["read_at"])
            dt2 = parse_iso_utc(curr["read_at"])
            days = max((dt2 - dt1).total_seconds() / 86400.0, 0.01)
            reg_deltas = [
                round(c_val - p_val, 2)
                for p_val, c_val in zip(prev["registers"], curr["registers"])
            ]
            delta_total = round(curr["total_register"] - prev["total_register"], 2)
            if delta_total < 0:
                continue
            total_kwh_used += delta_total
            usage_intervals.append(
                {
                    "mpan_or_mprn": mp_id,
                    "serial_number": serial,
                    "fuel_type": curr["fuel_type"],
                    "from_at": prev["read_at"],
                    "to_at": curr["read_at"],
                    "label": f"{prev['read_at'][:10]} → {curr['read_at'][:10]}",
                    "days": round(days, 1),
                    "total_kwh": delta_total,
                    "kwh_per_day": round(delta_total / days, 2),
                    "register_deltas": reg_deltas,
                    "source": curr.get("source"),
                }
            )

    customer_readings = sum(1 for r in readings if (r.get("source") or "").upper() == "CUSTOMER")
    estimated_readings = sum(1 for r in readings if (r.get("source") or "").upper() == "ESTIMATE")

    avg_daily_cost = (
        round((total_bill_charges_p / 100.0) / total_bill_days, 2)
        if total_bill_days > 0
        else 0.0
    )
    avg_monthly_cost = (
        round(
            statistics.fmean([m["charges_gbp"] for m in monthly_financials if m["charges_gbp"] > 0]),
            2,
        )
        if any(m["charges_gbp"] > 0 for m in monthly_financials)
        else 0.0
    )

    formatted_tx = [
        {
            "tx_id": t["tx_id"],
            "tx_type": t["tx_type"],
            "posted_date": t["posted_date"],
            "title": t["title"],
            "net_gbp": _pence_to_gbp(t["net_pence"]),
            "tax_gbp": _pence_to_gbp(t["tax_pence"]),
            "gross_gbp": _pence_to_gbp(t["gross_pence"]),
            "is_reversed": bool(t["is_reversed"]),
        }
        for t in reversed(transactions)
    ]

    formatted_readings = [
        {
            "read_at": r["read_at"],
            "mpan_or_mprn": r["mpan_or_mprn"],
            "serial_number": r["serial_number"],
            "fuel_type": r["fuel_type"],
            "source": r.get("source") or "UNKNOWN",
            "reading_type": r.get("reading_type") or "",
            "registers": [round(v, 2) for v in r["registers"]],
            "total_register": round(r["total_register"], 2),
        }
        for r in reversed(readings)
    ]

    return {
        "has_data": True,
        "profile": {
            "account_number": profile["account_number"],
            "status": profile["status"],
            "brand": profile["brand"],
            "account_type": profile["account_type"],
            "balance_gbp": _pence_to_gbp(profile["balance_pence"]),
            "created_at": profile["created_at"],
            "postcode": profile["postcode"],
            "agreements": profile["agreements"],
            "payment_schedules": profile["payment_schedules"],
            "meters": profile["meters"],
            "last_sync_at": profile["last_sync_at"],
        },
        "summary": {
            "balance_gbp": _pence_to_gbp(profile["balance_pence"]),
            "total_paid_gbp": _pence_to_gbp(total_paid_p),
            "total_charged_gbp": _pence_to_gbp(total_charged_p),
            "total_credited_gbp": _pence_to_gbp(total_credit_p),
            "total_refunded_gbp": _pence_to_gbp(total_refund_p),
            "avg_monthly_cost_gbp": avg_monthly_cost,
            "avg_daily_cost_gbp": avg_daily_cost,
            "total_kwh_used": round(total_kwh_used, 1),
            "readings_count": len(readings),
            "customer_readings": customer_readings,
            "estimated_readings": estimated_readings,
            "bills_count": len(bills),
            "transactions_count": len(transactions),
        },
        "monthly_financials": monthly_financials,
        "statements": list(reversed(statements)),
        "usage_intervals": usage_intervals,
        "readings": formatted_readings,
        "transactions": formatted_tx,
    }
