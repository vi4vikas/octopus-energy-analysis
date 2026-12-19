import base64
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from octopus_analysis.client import OctopusClient
from octopus_analysis.config import Settings
from octopus_analysis.db import OctopusDatabase
from octopus_analysis.server import create_app


def test_server_endpoints(tmp_path: Path):
    db = OctopusDatabase(tmp_path / "server.db")
    db.upsert_unit_rates(
        "E-1R-AGILE-24-10-01-C",
        [
            {
                "valid_from": "2026-12-10T00:00:00Z",
                "valid_to": "2026-12-10T00:30:00Z",
                "value_exc_vat": 8.0,
                "value_inc_vat": 8.4,
            },
            {
                "valid_from": "2026-12-10T00:30:00Z",
                "valid_to": "2026-12-10T01:00:00Z",
                "value_exc_vat": 12.0,
                "value_inc_vat": 12.6,
            },
        ],
    )
    db.save_sync_state(
        tariff_code="E-1R-AGILE-24-10-01-C",
        product_code="AGILE-24-10-01",
        history_exhausted=True,
        target_lookback_years=3,
        last_sync_at="2026-12-10T01:00:00Z",
    )
    db.upsert_account_profile(
        {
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
            "last_sync_at": "2026-12-10T01:00:00Z",
        }
    )
    db.upsert_transactions(
        "A-TEST0001",
        [
            {
                "tx_id": "t1",
                "tx_type": "Payment",
                "posted_date": "2026-12-09",
                "title": "Card Payment",
                "net_pence": 5000,
                "tax_pence": 0,
                "gross_pence": 5000,
                "is_reversed": False,
            }
        ],
    )

    mock_http = httpx.Client(
        base_url="https://example.test/v1",
        transport=httpx.MockTransport(
            lambda req: httpx.Response(200, json={"count": 0, "next": None, "results": []})
        ),
    )
    client = OctopusClient("https://example.test/v1", http_client=mock_http)
    settings = Settings(
        api_key="",
        mpan="",
        serial_number="",
        base_url="https://example.test/v1",
        product_code="AGILE-24-10-01",
        tariff_code="E-1R-AGILE-24-10-01-C",
        db_path=tmp_path / "server.db",
        lookback_years=3,
        host="127.0.0.1",
        port=8000,
        project_root=Path(__file__).resolve().parents[1],
    )

    app = create_app(settings=settings, db=db, client=client, auto_sync=False)
    with TestClient(app) as tc:
        res_health = tc.get("/healthz")
        assert res_health.status_code == 200
        assert res_health.json() == {"status": "ok"}

        res_root = tc.get("/")
        assert res_root.status_code == 200
        assert "Available Actions" in res_root.text
        assert "See Trend" in res_root.text
        assert "My Data" in res_root.text

        res_status = tc.get("/api/status")
        assert res_status.status_code == 200
        assert res_status.json()["default_tariff_code"] == "E-1R-AGILE-24-10-01-C"

        res_analytics = tc.get("/api/analytics?range=max")
        assert res_analytics.status_code == 200
        payload = res_analytics.json()
        assert payload["analytics"]["count"] == 2
        assert payload["analytics"]["summary"]["min"] == 8.4

        res_my_data = tc.get("/api/my-data?range=all")
        assert res_my_data.status_code == 200
        my_payload = res_my_data.json()
        assert my_payload["account_number"] == "A-TEST0001"
        assert my_payload["data"]["summary"]["total_paid_gbp"] == 50.0

        res_rates = tc.get("/api/rates?limit=1")
        assert res_rates.status_code == 200
        assert res_rates.json()["total_matching"] == 2

    client.close()
    mock_http.close()
    db.close()


def test_basic_auth_protection(tmp_path: Path):
    db = OctopusDatabase(tmp_path / "auth.db")
    mock_http = httpx.Client(
        base_url="https://example.test/v1",
        transport=httpx.MockTransport(
            lambda req: httpx.Response(200, json={"count": 0, "next": None, "results": []})
        ),
    )
    client = OctopusClient("https://example.test/v1", http_client=mock_http)
    settings = Settings(
        api_key="",
        mpan="",
        serial_number="",
        base_url="https://example.test/v1",
        product_code="AGILE-24-10-01",
        tariff_code="E-1R-AGILE-24-10-01-C",
        db_path=tmp_path / "auth.db",
        lookback_years=3,
        host="127.0.0.1",
        port=8000,
        project_root=Path(__file__).resolve().parents[1],
        auth_username="flatuser",
        auth_password="secret-pass",
    )

    app = create_app(settings=settings, db=db, client=client, auto_sync=False)
    with TestClient(app) as tc:
        # Healthcheck remains unauthenticated for Fly.io probes
        assert tc.get("/healthz").status_code == 200

        # Missing or wrong credentials are rejected
        unauth = tc.get("/api/status")
        assert unauth.status_code == 401
        assert "Basic" in unauth.headers["www-authenticate"]

        wrong_token = base64.b64encode(b"flatuser:wrong").decode("ascii")
        assert tc.get("/api/status", headers={"Authorization": f"Basic {wrong_token}"}).status_code == 401

        good_token = base64.b64encode(b"flatuser:secret-pass").decode("ascii")
        ok = tc.get("/api/status", headers={"Authorization": f"Basic {good_token}"})
        assert ok.status_code == 200

    client.close()
    mock_http.close()
    db.close()
