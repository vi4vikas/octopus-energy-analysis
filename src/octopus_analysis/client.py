"""HTTP and GraphQL client for the Octopus Energy / Kraken API."""

from __future__ import annotations

import time
from typing import Iterator

import httpx


class OctopusAPIError(RuntimeError):
    """Raised when the Octopus / Kraken API returns an unexpected error."""


class OctopusClient:
    """Thin resilient client for Kraken Energy REST and GraphQL endpoints."""

    def __init__(
        self,
        base_url: str,
        api_key: str = "",
        timeout: float = 20.0,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self._owns_client = http_client is None
        self._jwt_token: str | None = None
        auth = (api_key, "") if api_key else None
        self._client = http_client or httpx.Client(
            base_url=self.base_url,
            auth=auth,
            timeout=timeout,
            headers={"Accept": "application/json"},
        )

    def close(self) -> None:
        """Close the HTTP client if owned by this instance."""
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> OctopusClient:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def _get_json(self, url_or_path: str, params: dict | None = None) -> dict:
        """Perform GET with small exponential backoff for transient 429/5xx responses."""
        attempts = 3
        for attempt in range(attempts):
            try:
                response = self._client.get(url_or_path, params=params)
            except httpx.HTTPError as exc:
                if attempt == attempts - 1:
                    raise OctopusAPIError(f"Network error requesting {url_or_path}: {exc}") from exc
                time.sleep(0.5 * (2**attempt))
                continue

            if response.status_code in (429, 500, 502, 503, 504) and attempt < attempts - 1:
                time.sleep(0.5 * (2**attempt))
                continue

            if response.status_code >= 400:
                raise OctopusAPIError(
                    f"API error {response.status_code} for {url_or_path}: {response.text[:300]}"
                )
            return response.json()

        raise OctopusAPIError(f"Failed request after {attempts} attempts: {url_or_path}")

    def _post_graphql(self, query: str, variables: dict | None = None, auth_token: str | None = None) -> dict:
        headers = {"Content-Type": "application/json"}
        if auth_token:
            headers["Authorization"] = auth_token
        payload: dict = {"query": query}
        if variables:
            payload["variables"] = variables

        attempts = 3
        for attempt in range(attempts):
            try:
                response = self._client.post(
                    "/graphql/", json=payload, headers=headers, auth=None
                )
            except httpx.HTTPError as exc:
                if attempt == attempts - 1:
                    raise OctopusAPIError(f"Network error on GraphQL request: {exc}") from exc
                time.sleep(0.5 * (2**attempt))
                continue

            if response.status_code in (429, 500, 502, 503, 504) and attempt < attempts - 1:
                time.sleep(0.5 * (2**attempt))
                continue

            if response.status_code >= 400:
                raise OctopusAPIError(
                    f"GraphQL HTTP {response.status_code}: {response.text[:300]}"
                )
            return response.json()

        raise OctopusAPIError("Failed GraphQL request after retries")

    def obtain_kraken_token(self, force_refresh: bool = False) -> str:
        """Exchange API key for a Kraken GraphQL JWT token."""
        if self._jwt_token and not force_refresh:
            return self._jwt_token
        if not self.api_key:
            raise OctopusAPIError("OCTOPUS_API_KEY is required to query personal account data")

        mutation = """
        mutation ObtainToken($apiKey: String!) {
          obtainKrakenToken(input: { APIKey: $apiKey }) {
            token
          }
        }
        """
        data = self._post_graphql(mutation, variables={"apiKey": self.api_key})
        if data.get("errors"):
            raise OctopusAPIError(f"GraphQL auth error: {data['errors']}")
        token = (((data.get("data") or {}).get("obtainKrakenToken") or {}).get("token"))
        if not token:
            raise OctopusAPIError("Unable to obtain Kraken JWT token")
        self._jwt_token = token
        return token

    def graphql(self, query: str, variables: dict | None = None) -> dict:
        """Execute an authenticated Kraken GraphQL query, refreshing JWT once if needed."""
        token = self.obtain_kraken_token()
        result = self._post_graphql(query, variables=variables, auth_token=token)
        errors = result.get("errors") or []
        if errors and any("Signature has expired" in str(e) or "JWT" in str(e) for e in errors):
            token = self.obtain_kraken_token(force_refresh=True)
            result = self._post_graphql(query, variables=variables, auth_token=token)
            errors = result.get("errors") or []
        if errors:
            raise OctopusAPIError(f"GraphQL query error: {errors[0].get('message', errors[0])}")
        return result.get("data") or {}

    # ------------------------------------------------------------------
    # REST Tariff & Meter Endpoints
    # ------------------------------------------------------------------

    def get_product(self, product_code: str) -> dict:
        """Fetch product metadata including available_from and tariff links."""
        return self._get_json(f"/products/{product_code}/")

    def get_meter_point(self, mpan: str) -> dict:
        """Fetch meter point metadata including GSP region."""
        return self._get_json(f"/electricity-meter-points/{mpan}/")

    def iter_unit_rates_pages(
        self,
        product_code: str,
        tariff_code: str,
        period_from: str | None = None,
        period_to: str | None = None,
        page_size: int = 1500,
    ) -> Iterator[list[dict]]:
        """Yield pages of standard unit rates within [period_from, period_to]."""
        params: dict[str, str | int] = {"page_size": page_size}
        if period_from:
            params["period_from"] = period_from
        if period_to:
            params["period_to"] = period_to

        next_url: str | None = (
            f"/products/{product_code}/electricity-tariffs/{tariff_code}/standard-unit-rates/"
        )
        first_call = True

        while next_url:
            payload = self._get_json(next_url, params=params if first_call else None)
            first_call = False
            results = payload.get("results") or []
            if results:
                yield results
            next_url = payload.get("next")

    def iter_consumption_pages(
        self,
        mpan: str,
        serial_number: str,
        period_from: str | None = None,
        period_to: str | None = None,
        page_size: int = 1500,
    ) -> Iterator[list[dict]]:
        """Yield pages of half-hourly electricity consumption."""
        params: dict[str, str | int] = {"page_size": page_size}
        if period_from:
            params["period_from"] = period_from
        if period_to:
            params["period_to"] = period_to

        next_url: str | None = (
            f"/electricity-meter-points/{mpan}/meters/{serial_number}/consumption/"
        )
        first_call = True

        while next_url:
            payload = self._get_json(next_url, params=params if first_call else None)
            first_call = False
            results = payload.get("results") or []
            if results:
                yield results
            next_url = payload.get("next")

    # ------------------------------------------------------------------
    # GraphQL Account / My Data Endpoints
    # ------------------------------------------------------------------

    def fetch_viewer_accounts(self) -> list[dict]:
        """Fetch account profiles, agreements, payment schedules, and meters via GraphQL."""
        query = """
        {
          viewer {
            accounts {
              number
              status
              balance
              ... on AccountType {
                brand
                accountType
                createdAt
                balanceDetails {
                  amountAsMinorUnits
                }
                paymentSchedules(first: 20) {
                  edges {
                    node {
                      validFrom
                      validTo
                      paymentFrequency
                      paymentAmount
                      paymentDay
                      scheduleType
                    }
                  }
                }
                electricityAgreements(active: false) {
                  validFrom
                  validTo
                  tariff {
                    ... on TariffType {
                      tariffCode
                      displayName
                      fullName
                      standingCharge
                    }
                  }
                }
                gasAgreements(active: false) {
                  validFrom
                  validTo
                  tariff {
                    ... on TariffType {
                      tariffCode
                      displayName
                      fullName
                      standingCharge
                    }
                  }
                }
                properties {
                  postcode
                  electricityMeterPoints {
                    mpan
                    meters {
                      serialNumber
                      makeAndType
                      meterType
                      installationDate
                    }
                  }
                  gasMeterPoints {
                    mprn
                    meters {
                      serialNumber
                      meterType
                      installationDate
                    }
                  }
                }
              }
            }
          }
        }
        """
        data = self.graphql(query)
        return ((data.get("viewer") or {}).get("accounts")) or []

    def iter_account_transactions_pages(
        self, account_number: str, page_size: int = 50
    ) -> Iterator[list[dict]]:
        """Yield pages of account transactions (newest first)."""
        query = """
        query AccountTransactions($number: String!, $first: Int!, $after: String) {
          account(accountNumber: $number) {
            transactions(first: $first, after: $after) {
              pageInfo {
                hasNextPage
                endCursor
              }
              edges {
                node {
                  __typename
                  id
                  postedDate
                  title
                  amounts {
                    net
                    tax
                    gross
                  }
                  isReversed
                  reasonCode
                }
              }
            }
          }
        }
        """
        after: str | None = None
        while True:
            data = self.graphql(
                query, variables={"number": account_number, "first": page_size, "after": after}
            )
            conn = ((data.get("account") or {}).get("transactions")) or {}
            edges = conn.get("edges") or []
            nodes = [e["node"] for e in edges if e.get("node")]
            if nodes:
                yield nodes
            page_info = conn.get("pageInfo") or {}
            if not page_info.get("hasNextPage") or not page_info.get("endCursor"):
                break
            after = page_info["endCursor"]

    def iter_account_bills_pages(
        self, account_number: str, page_size: int = 50
    ) -> Iterator[list[dict]]:
        """Yield pages of statements/bills (newest first)."""
        query = """
        query AccountBills($number: String!, $first: Int!, $after: String) {
          account(accountNumber: $number) {
            bills(first: $first, after: $after) {
              pageInfo {
                hasNextPage
                endCursor
              }
              edges {
                node {
                  __typename
                  id
                  billType
                  fromDate
                  toDate
                  issuedDate
                  ... on StatementType {
                    openingBalance
                    closingBalance
                    totalCharges {
                      netTotal
                      taxTotal
                      grossTotal
                    }
                    totalCredits {
                      grossTotal
                    }
                  }
                }
              }
            }
          }
        }
        """
        after: str | None = None
        while True:
            data = self.graphql(
                query, variables={"number": account_number, "first": page_size, "after": after}
            )
            conn = ((data.get("account") or {}).get("bills")) or {}
            edges = conn.get("edges") or []
            nodes = [e["node"] for e in edges if e.get("node")]
            if nodes:
                yield nodes
            page_info = conn.get("pageInfo") or {}
            if not page_info.get("hasNextPage") or not page_info.get("endCursor"):
                break
            after = page_info["endCursor"]

    def iter_meter_readings_pages(
        self,
        account_number: str,
        mpan_or_mprn: str,
        serial_number: str,
        fuel_type: str = "electricity",
        page_size: int = 50,
    ) -> Iterator[list[dict]]:
        """Yield pages of meter readings (newest first) for a specific meter."""
        if fuel_type == "gas":
            query = """
            query GasReadings($number: String!, $first: Int!, $after: String) {
              account(accountNumber: $number) {
                properties {
                  gasMeterPoints {
                    mprn
                    meters {
                      serialNumber
                      readings(first: $first, after: $after) {
                        pageInfo { hasNextPage endCursor }
                        edges {
                          node {
                            id
                            readAt
                            source
                            readingType
                            registers { value }
                          }
                        }
                      }
                    }
                  }
                }
              }
            }
            """
            mp_key, id_key = "gasMeterPoints", "mprn"
        else:
            query = """
            query ElecReadings($number: String!, $first: Int!, $after: String) {
              account(accountNumber: $number) {
                properties {
                  electricityMeterPoints {
                    mpan
                    meters {
                      serialNumber
                      readings(first: $first, after: $after) {
                        pageInfo { hasNextPage endCursor }
                        edges {
                          node {
                            id
                            readAt
                            source
                            readingType
                            registers { value }
                          }
                        }
                      }
                    }
                  }
                }
              }
            }
            """
            mp_key, id_key = "electricityMeterPoints", "mpan"

        after: str | None = None
        while True:
            data = self.graphql(
                query, variables={"number": account_number, "first": page_size, "after": after}
            )
            props = ((data.get("account") or {}).get("properties")) or []
            target_conn = None
            for prop in props:
                for mp in prop.get(mp_key) or []:
                    if mp.get(id_key) != mpan_or_mprn:
                        continue
                    for meter in mp.get("meters") or []:
                        if meter.get("serialNumber") == serial_number:
                            target_conn = meter.get("readings")
                            break
            if not target_conn:
                break
            edges = target_conn.get("edges") or []
            nodes = [e["node"] for e in edges if e.get("node")]
            if nodes:
                yield nodes
            page_info = target_conn.get("pageInfo") or {}
            if not page_info.get("hasNextPage") or not page_info.get("endCursor"):
                break
            after = page_info["endCursor"]
