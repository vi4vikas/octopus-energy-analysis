from octopus_analysis.analytics import build_analytics, build_my_data_analytics


def test_build_analytics_empty():
    result = build_analytics([])
    assert result["count"] == 0
    assert result["summary"] is None


def test_build_analytics_summary_and_breakdowns():
    rows = [
        {
            "valid_from": "2026-07-01T00:00:00Z",  # 01:00 BST
            "valid_to": "2026-07-01T00:30:00Z",
            "value_exc_vat": -2.0,
            "value_inc_vat": -2.1,
        },
        {
            "valid_from": "2026-07-01T00:30:00Z",  # 01:30 BST
            "valid_to": "2026-07-01T01:00:00Z",
            "value_exc_vat": 5.0,
            "value_inc_vat": 5.25,
        },
        {
            "valid_from": "2026-07-01T01:00:00Z",  # 02:00 BST
            "valid_to": "2026-07-01T01:30:00Z",
            "value_exc_vat": 10.0,
            "value_inc_vat": 10.5,
        },
        {
            "valid_from": "2026-07-01T16:00:00Z",  # 17:00 BST
            "valid_to": "2026-07-01T16:30:00Z",
            "value_exc_vat": 40.0,
            "value_inc_vat": 42.0,
        },
    ]

    result = build_analytics(rows, granularity="30min", vat=True)
    s = result["summary"]
    assert result["count"] == 4
    assert s["min"] == -2.1
    assert s["max"] == 42.0
    assert s["negative_slots"] == 1
    assert s["negative_hours"] == 0.5
    assert result["series"]["mode"] == "raw"
    assert sum(b["count"] for b in result["histogram"]) == 4
    assert len(result["monthly"]) == 1
    assert result["monthly"][0]["month"] == "2026-07"
    assert any(d["slot"] == "17:00" and d["mean"] == 42.0 for d in result["diurnal"])


def test_build_my_data_analytics():
    profile = {
        "account_number": "A-TEST0001",
        "status": "ACTIVE",
        "brand": "OCTOPUS_ENERGY",
        "account_type": "DOMESTIC",
        "balance_pence": 0,
        "created_at": "2025-02-01T00:00:00Z",
        "postcode": "SW1A 1AA",
        "agreements": [],
        "payment_schedules": [],
        "meters": [],
        "last_sync_at": "2026-12-09T00:00:00Z",
    }
    transactions = [
        {
            "tx_id": "1",
            "tx_type": "Charge",
            "posted_date": "2026-11-01",
            "title": "Electricity",
            "net_pence": 10000,
            "tax_pence": 500,
            "gross_pence": 10500,
            "is_reversed": 0,
        },
        {
            "tx_id": "2",
            "tx_type": "Payment",
            "posted_date": "2026-11-05",
            "title": "Debit Card",
            "net_pence": 10500,
            "tax_pence": 0,
            "gross_pence": 10500,
            "is_reversed": 0,
        },
    ]
    bills = [
        {
            "bill_id": "b1",
            "bill_type": "STATEMENT",
            "from_date": "2026-10-01",
            "to_date": "2026-10-30",
            "issued_date": "2026-11-01",
            "opening_balance_pence": 0,
            "closing_balance_pence": -10500,
            "charges_net_pence": 10000,
            "charges_tax_pence": 500,
            "charges_gross_pence": 10500,
            "credits_gross_pence": 0,
        }
    ]
    readings = [
        {
            "mpan_or_mprn": "1200000000000",
            "serial_number": "M1",
            "fuel_type": "electricity",
            "reading_id": "r1",
            "read_at": "2026-10-01T00:00:00Z",
            "source": "CUSTOMER",
            "reading_type": "ACTUAL",
            "registers": [1000.0, 500.0],
            "total_register": 1500.0,
        },
        {
            "mpan_or_mprn": "1200000000000",
            "serial_number": "M1",
            "fuel_type": "electricity",
            "reading_id": "r2",
            "read_at": "2026-10-31T00:00:00Z",
            "source": "ESTIMATE",
            "reading_type": "ESTIMATE",
            "registers": [1200.0, 600.0],
            "total_register": 1800.0,
        },
    ]

    my = build_my_data_analytics(profile, transactions, bills, readings)
    assert my["has_data"] is True
    assert my["summary"]["total_paid_gbp"] == 105.0
    assert my["summary"]["total_charged_gbp"] == 105.0
    assert my["summary"]["avg_daily_cost_gbp"] == 3.5
    assert my["summary"]["total_kwh_used"] == 300.0
    assert my["summary"]["customer_readings"] == 1
    assert my["summary"]["estimated_readings"] == 1
    assert len(my["usage_intervals"]) == 1
    assert my["usage_intervals"][0]["kwh_per_day"] == 10.0
