import json
from datetime import datetime, timezone

import httpx

from octopus_analysis.client import OctopusClient
from octopus_analysis.db import OctopusDatabase
from octopus_analysis.sync import sync_account_data, sync_tariff_rates


def _slot(valid_from: str, valid_to: str, price: float) -> dict:
    return {
        "value_exc_vat": price,
        "value_inc_vat": price,
        "valid_from": valid_from,
        "valid_to": valid_to,
        "payment_method": None,
    }


def test_incremental_sync_only_fetches_missing_windows(tmp_path):
    db = OctopusDatabase(tmp_path / "test.db")
    recorded_queries: list[dict] = []

    all_slots = [
        _slot("2026-12-10T22:30:00Z", "2026-12-10T23:00:00Z", 24.5),
        _slot("2026-12-10T22:00:00Z", "2026-12-10T22:30:00Z", 25.0),
        _slot("2026-12-09T23:30:00Z", "2026-12-10T00:00:00Z", 12.0),
        _slot("2024-10-01T00:00:00Z", "2024-10-01T00:30:00Z", 18.0),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        recorded_queries.append(params)
        p_from = params.get("period_from")
        p_to = params.get("period_to")

        filtered = []
        for s in all_slots:
            if p_from and s["valid_to"] <= p_from:
                continue
            if p_to and s["valid_from"] >= p_to:
                continue
            filtered.append(s)

        return httpx.Response(
            200,
            json={"count": len(filtered), "next": None, "previous": None, "results": filtered},
        )

    http = httpx.Client(base_url="https://example.test/v1", transport=httpx.MockTransport(handler))
    client = OctopusClient("https://example.test/v1", http_client=http)

    now1 = datetime(2026, 12, 9, 18, 0, tzinfo=timezone.utc)

    r1 = sync_tariff_rates(
        db,
        client,
        product_code="AGILE-24-10-01",
        tariff_code="E-1R-AGILE-24-10-01-C",
        lookback_years=3,
        now=now1,
    )
    assert r1.api_calls == 1
    assert r1.inserted_rows == 4
    assert r1.total_cached_rows == 4
    assert r1.history_exhausted is True

    recorded_queries.clear()
    r2 = sync_tariff_rates(
        db,
        client,
        product_code="AGILE-24-10-01",
        tariff_code="E-1R-AGILE-24-10-01-C",
        lookback_years=3,
        now=now1,
    )
    assert r2.api_calls == 0
    assert r2.skipped_api is True
    assert r2.reason == "cache_up_to_date"
    assert recorded_queries == []

    all_slots.insert(0, _slot("2026-12-11T00:00:00Z", "2026-12-11T00:30:00Z", -2.5))
    now2 = datetime(2026, 12, 10, 17, 0, tzinfo=timezone.utc)
    r3 = sync_tariff_rates(
        db,
        client,
        product_code="AGILE-24-10-01",
        tariff_code="E-1R-AGILE-24-10-01-C",
        lookback_years=3,
        now=now2,
    )
    assert r3.api_calls == 1
    assert r3.fetched_rows == 1
    assert r3.inserted_rows == 1
    assert r3.total_cached_rows == 5
    assert recorded_queries[0]["period_from"] == "2026-12-10T23:00:00Z"

    client.close()
    http.close()
    db.close()


def test_account_graphql_incremental_sync(tmp_path):
    db = OctopusDatabase(tmp_path / "acct.db")
    cursors_seen: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        q = body["query"]
        vars_dict = body.get("variables") or {}

        if "obtainKrakenToken" in q:
            return httpx.Response(200, json={"data": {"obtainKrakenToken": {"token": "jwt-123"}}})

        if "viewer" in q:
            return httpx.Response(
                200,
                json={
                    "data": {
                        "viewer": {
                            "accounts": [
                                {
                                    "number": "A-TEST0001",
                                    "status": "ACTIVE",
                                    "brand": "OCTOPUS_ENERGY",
                                    "accountType": "DOMESTIC",
                                    "balance": 0,
                                    "createdAt": "2025-02-01T00:00:00Z",
                                    "balanceDetails": {"amountAsMinorUnits": 0},
                                    "paymentSchedules": {"edges": []},
                                    "electricityAgreements": [],
                                    "gasAgreements": [],
                                    "properties": [
                                        {
                                            "postcode": "SW1A 1AA",
                                            "electricityMeterPoints": [
                                                {
                                                    "mpan": "1200000000000",
                                                    "meters": [
                                                        {
                                                            "serialNumber": "METER1",
                                                            "makeAndType": "Ampy",
                                                            "meterType": "N",
                                                            "installationDate": "2020-01-01",
                                                        }
                                                    ],
                                                }
                                            ],
                                            "gasMeterPoints": [],
                                        }
                                    ],
                                }
                            ]
                        }
                    }
                },
            )

        if "AccountTransactions" in q:
            after = vars_dict.get("after")
            cursors_seen.append(after)
            if after is None:
                return httpx.Response(
                    200,
                    json={
                        "data": {
                            "account": {
                                "transactions": {
                                    "pageInfo": {"hasNextPage": True, "endCursor": "c1"},
                                    "edges": [
                                        {
                                            "node": {
                                                "__typename": "Payment",
                                                "id": "tx-2",
                                                "postedDate": "2026-12-09",
                                                "title": "Card Payment",
                                                "amounts": {"net": 5000, "tax": 0, "gross": 5000},
                                                "isReversed": False,
                                                "reasonCode": None,
                                            }
                                        }
                                    ],
                                }
                            }
                        }
                    },
                )
            return httpx.Response(
                200,
                json={
                    "data": {
                        "account": {
                            "transactions": {
                                "pageInfo": {"hasNextPage": False, "endCursor": None},
                                "edges": [
                                    {
                                        "node": {
                                            "__typename": "Charge",
                                            "id": "tx-1",
                                            "postedDate": "2026-12-01",
                                            "title": "Electricity",
                                            "amounts": {"net": 5000, "tax": 0, "gross": 5000},
                                            "isReversed": False,
                                            "reasonCode": None,
                                        }
                                    }
                                ],
                            }
                        }
                    }
                },
            )

        if "AccountBills" in q:
            return httpx.Response(
                200,
                json={
                    "data": {
                        "account": {
                            "bills": {
                                "pageInfo": {"hasNextPage": False, "endCursor": None},
                                "edges": [
                                    {
                                        "node": {
                                            "__typename": "StatementType",
                                            "id": "bill-1",
                                            "billType": "STATEMENT",
                                            "fromDate": "2026-11-01",
                                            "toDate": "2026-11-30",
                                            "issuedDate": "2026-12-01",
                                            "openingBalance": 0,
                                            "closingBalance": -5000,
                                            "totalCharges": {"netTotal": 5000, "taxTotal": 0, "grossTotal": 5000},
                                            "totalCredits": {"grossTotal": 0},
                                        }
                                    }
                                ],
                            }
                        }
                    }
                },
            )

        return httpx.Response(
            200,
            json={
                "data": {
                    "account": {
                        "properties": [
                            {
                                "electricityMeterPoints": [
                                    {
                                        "mpan": "1200000000000",
                                        "meters": [
                                            {
                                                "serialNumber": "METER1",
                                                "readings": {
                                                    "pageInfo": {"hasNextPage": False, "endCursor": None},
                                                    "edges": [
                                                        {
                                                            "node": {
                                                                "id": "r-1",
                                                                "readAt": "2026-12-01T00:00:00Z",
                                                                "source": "CUSTOMER",
                                                                "readingType": "ACTUAL",
                                                                "registers": [{"value": "1000"}],
                                                            }
                                                        }
                                                    ],
                                                },
                                            }
                                        ],
                                    }
                                ]
                            }
                        ]
                    }
                }
            },
        )

    http = httpx.Client(base_url="https://example.test/v1", transport=httpx.MockTransport(handler))
    client = OctopusClient("https://example.test/v1", api_key="sk_test", http_client=http)

    # First sync paginates through cursor "c1"
    r1 = sync_account_data(db, client)
    assert r1.accounts_synced == 1
    assert r1.new_transactions == 2
    assert r1.new_bills == 1
    assert r1.new_readings == 1
    assert cursors_seen == [None, "c1"]

    # Second sync stops on page 1 without fetching cursor "c1" because tx-2 is already known!
    cursors_seen.clear()
    r2 = sync_account_data(db, client)
    assert r2.new_transactions == 0
    assert r2.new_bills == 0
    assert r2.new_readings == 0
    assert cursors_seen == [None]

    client.close()
    http.close()
    db.close()
