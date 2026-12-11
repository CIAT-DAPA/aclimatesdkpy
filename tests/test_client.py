# tests/test_aclimate_client.py
"""Unit tests for the AClimate async API client."""

from __future__ import annotations

import importlib
import os
import time
from typing import Any
from unittest.mock import AsyncMock

import pytest


@pytest.fixture()
def client_module():
    """Imports the client module from the package or local module path."""
    try:
        return importlib.import_module("aclimatesdkpy.aclimate_client")
    except ModuleNotFoundError:
        return importlib.import_module("aclimate_client")


class FakeResponse:
    """Minimal async HTTP response double."""

    def __init__(self, status_code: int, payload: dict[str, Any] | None = None, text: str = "", content: bytes = b"") -> None:
        self.status_code = status_code
        self._payload = payload or {}
        self.text = text or str(self._payload)
        self.content = content or str(self.text).encode()

    def json(self) -> dict[str, Any]:
        """Returns the configured JSON payload."""
        return self._payload


class FakeAsyncHTTPClient:
    """Minimal httpx.AsyncClient double with queued responses."""

    def __init__(self, *, get_responses=None, post_responses=None) -> None:
        self.get_responses = list(get_responses or [])
        self.post_responses = list(post_responses or [])
        self.get_calls: list[dict[str, Any]] = []
        self.post_calls: list[dict[str, Any]] = []
        self.closed = False

    async def get(self, url: str, **kwargs: Any) -> FakeResponse:
        """Records GET calls and returns the next queued response."""
        self.get_calls.append({"url": url, **kwargs})
        return self.get_responses.pop(0)

    async def post(self, url: str, **kwargs: Any) -> FakeResponse:
        """Records POST calls and returns the next queued response."""
        self.post_calls.append({"url": url, **kwargs})
        return self.post_responses.pop(0)

    async def aclose(self) -> None:
        """Marks the fake client as closed."""
        self.closed = True


@pytest.fixture()
def reset_global_client_state(client_module):
    """Resets singleton client state before and after each test."""
    client_module._client = None
    client_module._client_started = False
    yield
    client_module._client = None
    client_module._client_started = False

@pytest.mark.asyncio
async def test_get_client_token_uses_constructor_credentials_when_arguments_are_omitted(
    client_module, monkeypatch
):
    """Validates fallback to constructor credentials for client-token authentication."""

    class FakeTokenResponse:
        @classmethod
        def model_validate(cls, data: dict[str, Any]) -> dict[str, Any]:
            return data

    monkeypatch.setattr(client_module, "TokenResponse", FakeTokenResponse)

    fake_http = FakeAsyncHTTPClient(
        post_responses=[FakeResponse(200, {"access_token": "constructor-token"})]
    )

    client = client_module.AClimateClient(
        client_id="constructor-id",
        client_secret="constructor-secret",
        base_url="https://example.test",
    )
    client._http = fake_http

    result = await client.get_client_token()

    assert result == {"access_token": "constructor-token"}
    assert fake_http.post_calls[0]["json"] == {
        "client_id": "constructor-id",
        "client_secret": "constructor-secret",
    }


@pytest.mark.asyncio
async def test_fetch_token_raises_auth_error_when_credentials_are_missing(client_module):
    """Validates that token fetching requires client credentials."""
    client = client_module.AClimateClient()

    with pytest.raises(client_module.AClimateAuthError):
        await client._fetch_token()


def test_set_token_from_response_accepts_access_token_and_sets_expiration(client_module):
    """Validates token extraction and expiration calculation."""
    client = client_module.AClimateClient()
    before = time.monotonic()

    client._set_token_from_response({"access_token": "abc", "expires_in": 120})

    assert client._token == "abc"
    assert client._token_expires_at > before


def test_set_token_from_response_accepts_token_alias(client_module):
    """Validates token extraction from the legacy token key."""
    client = client_module.AClimateClient()

    client._set_token_from_response({"token": "legacy-token"})

    assert client._token == "legacy-token"


def test_set_token_from_response_raises_auth_error_without_token(client_module):
    """Validates auth failure when no token exists in the response."""
    client = client_module.AClimateClient()

    with pytest.raises(client_module.AClimateAuthError):
        client._set_token_from_response({"expires_in": 300})


@pytest.mark.asyncio
async def test_ensure_token_fetches_new_token_when_token_is_missing(client_module):
    """Validates lazy token fetching when no token is available."""
    client = client_module.AClimateClient()
    client._fetch_token = AsyncMock(side_effect=lambda: setattr(client, "_token", "fresh-token"))

    token = await client._ensure_token()

    assert token == "fresh-token"
    client._fetch_token.assert_awaited_once()


@pytest.mark.asyncio
async def test_post_public_filters_none_values(client_module):
    """Validates that public POST requests omit None values."""
    fake_http = FakeAsyncHTTPClient(
        post_responses=[FakeResponse(200, {"access_token": "public-token"})]
    )
    client = client_module.AClimateClient(base_url="https://example.test")
    client._http = fake_http

    await client._post_public("/auth/get-client-token", {"client_id": "id", "client_secret": None})

    assert fake_http.post_calls[0]["json"] == {"client_id": "id"}


@pytest.mark.asyncio
async def test_post_public_raises_auth_error_for_http_error(client_module):
    """Validates auth error handling for failed public auth requests."""
    fake_http = FakeAsyncHTTPClient(post_responses=[FakeResponse(401, text="Unauthorized")])
    client = client_module.AClimateClient(base_url="https://example.test")
    client._http = fake_http

    with pytest.raises(client_module.AClimateAuthError):
        await client._post_public("/auth/login", {"username": "bad", "password": "bad"})


@pytest.mark.asyncio
async def test_get_sends_bearer_token_and_filters_none_params(client_module):
    """Validates authenticated GET request behavior."""
    fake_http = FakeAsyncHTTPClient(get_responses=[FakeResponse(200, {"ok": True})])
    client = client_module.AClimateClient(base_url="https://example.test", access_token="ready-token")
    client._http = fake_http

    result = await client.get("/countries", name="Colombia", optional=None)

    assert result == {"ok": True}
    assert fake_http.get_calls[0]["url"] == "https://example.test/countries"
    assert fake_http.get_calls[0]["params"] == {"name": "Colombia"}
    assert fake_http.get_calls[0]["headers"] == {"Authorization": "Bearer ready-token"}


@pytest.mark.asyncio
async def test_get_refreshes_token_after_unauthorized_response(client_module):
    """Validates token refresh and retry after a 401 response."""
    fake_http = FakeAsyncHTTPClient(
        get_responses=[
            FakeResponse(401, text="Unauthorized"),
            FakeResponse(200, {"ok": True}),
        ]
    )
    client = client_module.AClimateClient(base_url="https://example.test", access_token="expired-token")
    client._http = fake_http

    async def fake_fetch_token() -> None:
        client._token = "refreshed-token"
        client._token_expires_at = time.monotonic() + 300

    client._fetch_token = AsyncMock(side_effect=fake_fetch_token)

    result = await client.get("/secure")

    assert result == {"ok": True}
    assert len(fake_http.get_calls) == 2
    assert fake_http.get_calls[0]["headers"] == {"Authorization": "Bearer expired-token"}
    assert fake_http.get_calls[1]["headers"] == {"Authorization": "Bearer refreshed-token"}


@pytest.mark.asyncio
async def test_get_raises_api_error_for_failed_response(client_module):
    """Validates API error handling for failed authenticated GET requests."""
    fake_http = FakeAsyncHTTPClient(get_responses=[FakeResponse(500, text="Server error")])
    client = client_module.AClimateClient(base_url="https://example.test", access_token="token")
    client._http = fake_http

    with pytest.raises(client_module.AClimateAPIError):
        await client.get("/broken")


@pytest.mark.asyncio
async def test_post_sends_bearer_token_and_payload(client_module):
    """Validates authenticated POST request behavior."""
    fake_http = FakeAsyncHTTPClient(post_responses=[FakeResponse(200, {"created": True})])
    client = client_module.AClimateClient(base_url="https://example.test", access_token="token")
    client._http = fake_http

    result = await client.post("/geoserver/point-data", {"latitude": 1.2, "longitude": -75.1})

    assert result == {"created": True}
    assert fake_http.post_calls[0]["url"] == "https://example.test/geoserver/point-data"
    assert fake_http.post_calls[0]["json"] == {"latitude": 1.2, "longitude": -75.1}
    assert fake_http.post_calls[0]["headers"] == {"Authorization": "Bearer token"}


@pytest.mark.asyncio
async def test_post_refreshes_token_after_unauthorized_response(client_module):
    """Validates token refresh and retry after a POST 401 response."""
    fake_http = FakeAsyncHTTPClient(
        post_responses=[
            FakeResponse(401, text="Unauthorized"),
            FakeResponse(200, {"ok": True}),
        ]
    )
    client = client_module.AClimateClient(base_url="https://example.test", access_token="expired-token")
    client._http = fake_http

    async def fake_fetch_token() -> None:
        client._token = "new-token"
        client._token_expires_at = time.monotonic() + 300

    client._fetch_token = AsyncMock(side_effect=fake_fetch_token)

    result = await client.post("/secure", {"value": 1})

    assert result == {"ok": True}
    assert fake_http.post_calls[1]["headers"] == {"Authorization": "Bearer new-token"}


@pytest.mark.asyncio
async def test_post_raises_api_error_for_failed_response(client_module):
    """Validates API error handling for failed authenticated POST requests."""
    fake_http = FakeAsyncHTTPClient(post_responses=[FakeResponse(400, text="Bad request")])
    client = client_module.AClimateClient(base_url="https://example.test", access_token="token")
    client._http = fake_http

    with pytest.raises(client_module.AClimateAPIError):
        await client.post("/invalid", {"bad": True})


@pytest.mark.asyncio
async def test_post_geoserver_point_data_delegates_to_authenticated_post(client_module):
    """Validates the geoserver point-data convenience method."""
    raw_response = {
        "total_results": 1,
        "data": [{"coordinate": [-74.08, 4.65], "date": "2024-01-01", "value": 12.5}],
    }
    client = client_module.AClimateClient()
    client.post = AsyncMock(return_value=raw_response)

    request = client_module.PointDataRequest(
        coordinates=[[-74.08, 4.65]],
        start_date="2024-01-01",
        end_date="2024-01-31",
        workspace="aclimate",
        store="precipitation",
        temporality="daily",
    )
    result = await client.post_geoserver_point_data(request)

    assert isinstance(result, client_module.PointDataResponse)
    assert result.total_results == 1
    assert len(result.data) == 1
    assert result.data[0].value == 12.5
    client.post.assert_awaited_once_with(
        "/geoserver/point-data",
        {
            "coordinates": [[-74.08, 4.65]],
            "start_date": "2024-01-01",
            "end_date": "2024-01-31",
            "workspace": "aclimate",
            "store": "precipitation",
            "temporality": "daily",
        },
    )


@pytest.mark.asyncio
async def test_get_available_periods_delegates_to_authenticated_get(monkeypatch, client_module):
    """Validates the available-periods convenience method."""

    class FakeTypeAdapter:
        def __init__(self, annotation):
            self.annotation = annotation

        def validate_python(self, value):
            return value

    monkeypatch.setattr(client_module, "TypeAdapter", FakeTypeAdapter)

    client = client_module.AClimateClient()
    client.get = AsyncMock(return_value=[{"value": "monthly", "label": "Monthly", "has_data": True}])

    result = await client.get_available_periods(location_id=10)

    assert result == [{"value": "monthly", "label": "Monthly", "has_data": True}]
    client.get.assert_awaited_once_with("/periods/available", location_id=10)


@pytest.mark.asyncio
async def test_context_manager_creates_and_closes_http_client(monkeypatch, client_module):
    """Validates async context manager lifecycle behavior."""
    fake_http = FakeAsyncHTTPClient()

    monkeypatch.setattr(client_module.httpx, "AsyncClient", lambda **_: fake_http)

    async with client_module.AClimateClient(timeout=5.0) as client:
        assert client._http is fake_http

    assert fake_http.closed is True
    assert client._http is None


@pytest.mark.asyncio
async def test_get_client_creates_singleton_using_environment_credentials(
    monkeypatch, client_module, reset_global_client_state
):
    """Validates singleton client creation with environment-provided credentials."""
    monkeypatch.setenv("ACLIMATE_CLIENT_ID", "singleton-client-id")
    monkeypatch.setenv("ACLIMATE_CLIENT_SECRET", "singleton-client-secret")

    fake_http = FakeAsyncHTTPClient()
    monkeypatch.setattr(client_module.httpx, "AsyncClient", lambda **_: fake_http)

    client = await client_module.get_client(
        base_url="https://example.test",
        client_id=os.environ["ACLIMATE_CLIENT_ID"],
        client_secret=os.environ["ACLIMATE_CLIENT_SECRET"],
        timeout=10.0,
    )

    same_client = await client_module.get_client()

    assert same_client is client
    assert client._client_id == "singleton-client-id"
    assert client._client_secret == "singleton-client-secret"
    assert client.base_url == "https://example.test"


@pytest.mark.asyncio
async def test_close_client_closes_and_resets_singleton(client_module, reset_global_client_state):
    """Validates singleton client cleanup."""
    fake_http = FakeAsyncHTTPClient()
    client = client_module.AClimateClient()
    client._http = fake_http

    client_module._client = client
    client_module._client_started = True

    await client_module.close_client()

    assert fake_http.closed is True
    assert client_module._client is None
    assert client_module._client_started is False

@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("method_name", "args", "expected_path", "expected_params"),
    [
        ("get_countries", (), "/countries", {}),
        ("get_countries_by_name", ("Colombia",), "/countries/by-name", {"name": "Colombia"}),
        ("get_admin1_by_country_ids", ([1, 2],), "/admin1/by-country-ids", {"country_ids": "1,2"}),
        ("get_admin1_by_name", ("Putumayo",), "/admin1/by-name", {"name": "Putumayo"}),
        ("get_admin2_by_country_ids", ([1, 2],), "/admin2/by-country-ids", {"country_ids": "1,2"}),
        ("get_admin2_by_name", ("Mocoa",), "/admin2/by-name", {"name": "Mocoa"}),
        ("get_locations_by_machine_name", ("colombia-cali",), "/locations/by-machine-name", {"machine_name": "colombia-cali"}),
        ("get_locations_by_name", ("Campucana",), "/locations/by-name", {"name": "Campucana"}),
        ("get_locations_by_search", ("putumayo",), "/locations/search", {"q": "putumayo"}),
        ("get_locations_by_id", (10,), "/locations/by-id", {"id": 10}),
        (
            "get_locations_by_country_ids_with_data",
            ([1, 2],),
            "/locations/by-country-ids-with-data",
            {"country_ids": "1,2", "days": 0},
        ),
        ("get_historical_daily_minmax_by_location", (10,), "/historical-daily/minmax-by-location", {"location_id": 10}),
        (
            "get_historical_daily_by_date_range_all_measures",
            ([10, 20], "2024-01-01", "2024-01-31"),
            "/historical-daily/by-date-range-all-measures",
            {"location_ids": "10,20", "start_date": "2024-01-01", "end_date": "2024-01-31"},
        ),
        (
            "get_historical_monthly_by_date_range_all_measures",
            ([10, 20], "2024-01-01", "2024-12-31"),
            "/historical-monthly/by-date-range-all-measures",
            {"location_ids": "10,20", "start_date": "2024-01-01", "end_date": "2024-12-31"},
        ),
        ("get_historical_monthly_minmax_by_location", (10,), "/historical-monthly/minmax-by-location", {"location_id": 10}),
        ("get_climatology_minmax_by_location", (10,), "/climatology/minmax-by-location", {"location_id": 10}),
        (
            "get_climatology_by_month_range_location_ids_all_measures",
            ([10, 20], 1, 12),
            "/climatology/by-month-range-location-ids-all-measures",
            {"location_ids": "10,20", "start_month": 1, "end_month": 12},
        ),
        ("get_indicator_by_location_id", (10,), "/indicator/by-location-id", {"location_id": 10}),
        (
            "get_indicator_by_location_date_period",
            (10, "2024-01-01", "2024-01-31", "daily"),
            "/indicator/by-location-date-period",
            {"location_id": 10, "start_date": "2024-01-01", "end_date": "2024-01-31", "period": "daily"},
        ),
        ("get_indicator_minmax_by_location", (10,), "/indicator/minmax-by-location", {"location_id": 10}),
        ("get_indicators_all_categories", (), "/indicator-mng/all-categories", {}),
        ("get_indicators_by_category_id", (5,), "/indicator-mng/by-category-id", {"category_id": 5}),
        (
            "get_indicators_by_country",
            (1,),
            "/indicator-mng/by-country",
            {"country_id": 1, "temporality": None, "category_id": None, "type": "CLIMATE"},
        ),
        (
            "get_indicator_categories_by_category",
            (5,),
            "/indicator-category-mng/by-category",
            {"category_id": 5},
        ),
        (
            "get_indicator_categories_by_country",
            (1,),
            "/indicator-category-mng/by-country",
            {"country_id": 1},
        ),
        ("get_all_indicator_categories", (), "/indicator-mng/all-categories", {}),
        (
            "get_indicator_features_by_indicator_and_country",
            (7, 1),
            "/indicator-features/by-indicator-and-country",
            {"indicator_id": 7, "country_id": 1, "type": None},
        ),
        ("get_climate_measures_by_country", (1,), "/countries/1/climate-measures", {}),
        (
            "get_climate_measures_configuration_by_country",
            (1,),
            "/countries/1/climate-measures/configuration",
            {},
        ),
        ("get_available_periods", (10,), "/periods/available", {"location_id": 10}),
    ],
)
async def test_endpoint_wrapper_methods_delegate_to_get_with_expected_parameters(
    monkeypatch,
    client_module,
    method_name,
    args,
    expected_path,
    expected_params,
):
    """Validates endpoint wrapper methods delegate to GET with the expected path and parameters."""

    class FakeTypeAdapter:
        def __init__(self, annotation):
            self.annotation = annotation

        def validate_python(self, value):
            return value

    class FakeModel:
        @classmethod
        def model_validate(cls, value):
            return value

    monkeypatch.setattr(client_module, "TypeAdapter", FakeTypeAdapter)
    monkeypatch.setattr(client_module, "IndicatorCategory", FakeModel)

    client = client_module.AClimateClient()
    client.get = AsyncMock(return_value=[])

    method = getattr(client, method_name)

    result = await method(*args)

    assert result == []
    client.get.assert_awaited_once_with(expected_path, **expected_params)


@pytest.mark.asyncio
async def test_get_climate_measures_configuration_by_country_parses_new_conf_fields(monkeypatch, client_module):
    """Validates the climate-measures configuration method parses spatial_climate_conf and location_climate_conf."""

    raw_response = [
        {
            "id": 11,
            "country_id": 1,
            "measure_id": 1,
            "spatial_forecast": True,
            "spatial_climate": True,
            "location_forecast": False,
            "location_climate": True,
            "spatial_climate_conf": [
                {
                    "temporality": "daily",
                    "store": "climate_historical_daily_ni_prec",
                    "workspace": "climate_historical_daily",
                },
                {
                    "temporality": "monthly",
                    "store": "climate_historical_monthly_ni_prec",
                    "workspace": "climate_historical_monthly",
                },
            ],
            "location_climate_conf": ["daily", "monthly", "climatology"],
            "description": "Config Precipitación",
        },
        {
            "id": 12,
            "country_id": 1,
            "measure_id": 2,
            "spatial_forecast": False,
            "spatial_climate": True,
            "location_forecast": False,
            "location_climate": False,
            "spatial_climate_conf": [
                {
                    "temporality": "climatology",
                    "store": "climate_historical_climatology_ni_prec",
                    "workspace": "climate_historical_climatology",
                },
            ],
            "location_climate_conf": None,
            "description": None,
        },
    ]

    client = client_module.AClimateClient()
    client.get = AsyncMock(return_value=raw_response)

    result = await client.get_climate_measures_configuration_by_country(country_id=1)

    assert isinstance(result, list)
    assert len(result) == 2
    assert isinstance(result[0], client_module.CountryClimateMeasure)

    # New nested config for spatial climate
    assert result[0].spatial_climate_conf is not None
    assert len(result[0].spatial_climate_conf) == 2
    daily_conf = result[0].spatial_climate_conf[0]
    assert daily_conf.temporality == "daily"
    assert daily_conf.store == "climate_historical_daily_ni_prec"
    assert daily_conf.workspace == "climate_historical_daily"
    assert result[0].spatial_climate_conf[1].temporality == "monthly"

    # New list of periods for location climate
    assert result[0].location_climate_conf == ["daily", "monthly", "climatology"]
    assert result[0].description == "Config Precipitación"

    # Old fields were removed from the response/model
    assert not hasattr(result[0], "temporality")
    assert not hasattr(result[0], "store")
    assert not hasattr(result[0], "workspace")

    # Config is null when the corresponding flag is off
    assert result[1].spatial_climate_conf is not None
    assert result[1].spatial_climate_conf[0].temporality == "climatology"
    assert result[1].location_climate_conf is None
    assert result[1].description is None

    client.get.assert_awaited_once_with("/countries/1/climate-measures/configuration")


@pytest.mark.asyncio
async def test_get_locations_by_country_ids_with_data_allows_custom_days(monkeypatch, client_module):
    """Validates custom days are forwarded when requesting locations with data."""

    class FakeTypeAdapter:
        def __init__(self, annotation):
            self.annotation = annotation

        def validate_python(self, value):
            return value

    monkeypatch.setattr(client_module, "TypeAdapter", FakeTypeAdapter)

    client = client_module.AClimateClient()
    client.get = AsyncMock(return_value=[])

    result = await client.get_locations_by_country_ids_with_data(country_ids=1, days=15)

    assert result == []
    client.get.assert_awaited_once_with(
        "/locations/by-country-ids-with-data",
        country_ids="1",
        days=15,
    )


@pytest.mark.asyncio
async def test_get_indicators_by_country_forwards_optional_filters(monkeypatch, client_module):
    """Validates optional indicator filters are forwarded correctly."""

    class FakeTypeAdapter:
        def __init__(self, annotation):
            self.annotation = annotation

        def validate_python(self, value):
            return value

    monkeypatch.setattr(client_module, "TypeAdapter", FakeTypeAdapter)

    client = client_module.AClimateClient()
    client.get = AsyncMock(return_value=[])

    result = await client.get_indicators_by_country(
        country_id=1,
        temporality="DAILY",
        category_id=3,
        type="AGROCLIMATIC",
    )

    assert result == []
    client.get.assert_awaited_once_with(
        "/indicator-mng/by-country",
        country_id=1,
        temporality="DAILY",
        category_id=3,
        type="AGROCLIMATIC",
    )


@pytest.mark.asyncio
async def test_post_geoserver_raster_export_sends_request_and_returns_bytes(client_module):
    """Validates the geoserver raster-export convenience method."""
    fake_http = FakeAsyncHTTPClient(
        post_responses=[FakeResponse(200, content=b"fake-tiff-binary-content")]
    )
    client = client_module.AClimateClient(base_url="https://example.test", access_token="test-token")
    client._http = fake_http

    request = client_module.RasterExportRequest(
        workspace="aclimate",
        store="precipitation",
        start_date="2024-01-01",
        end_date="2024-01-03",
        temporality="daily",
        output_format="zip",
    )

    result = await client.post_geoserver_raster_export(request)

    assert isinstance(result, bytes)
    assert len(fake_http.post_calls) == 1
    assert fake_http.post_calls[0]["url"] == "https://example.test/geoserver/raster-export"
    assert fake_http.post_calls[0]["headers"] == {"Authorization": "Bearer test-token"}
    assert fake_http.post_calls[0]["json"] == {
        "workspace": "aclimate",
        "store": "precipitation",
        "start_date": "2024-01-01",
        "end_date": "2024-01-03",
        "temporality": "daily",
        "clip": {"enabled": False, "geoserver": None},
        "output_format": "zip",
    }


@pytest.mark.asyncio
async def test_post_geoserver_raster_export_refreshes_token_on_401(client_module):
    """Validates token refresh and retry after a 401 on raster-export."""
    fake_http = FakeAsyncHTTPClient(
        post_responses=[
            FakeResponse(401, text="Unauthorized"),
            FakeResponse(200, content=b"refreshed-content"),
        ]
    )
    client = client_module.AClimateClient(base_url="https://example.test", access_token="expired-token")
    client._http = fake_http

    async def fake_fetch_token() -> None:
        client._token = "refreshed-token"
        client._token_expires_at = time.monotonic() + 300

    client._fetch_token = AsyncMock(side_effect=fake_fetch_token)

    request = client_module.RasterExportRequest(
        workspace="aclimate",
        store="precipitation",
        start_date="2024-01-01",
        end_date="2024-01-01",
    )

    result = await client.post_geoserver_raster_export(request)

    assert isinstance(result, bytes)
    assert len(fake_http.post_calls) == 2
    assert fake_http.post_calls[0]["headers"] == {"Authorization": "Bearer expired-token"}
    assert fake_http.post_calls[1]["headers"] == {"Authorization": "Bearer refreshed-token"}


@pytest.mark.asyncio
async def test_post_geoserver_raster_export_raises_api_error_on_failure(client_module):
    """Validates API error handling for failed raster-export requests."""
    fake_http = FakeAsyncHTTPClient(
        post_responses=[FakeResponse(500, text="Internal server error")]
    )
    client = client_module.AClimateClient(base_url="https://example.test", access_token="token")
    client._http = fake_http

    request = client_module.RasterExportRequest(
        workspace="aclimate",
        store="precipitation",
        start_date="2024-01-01",
        end_date="2024-01-01",
    )

    with pytest.raises(client_module.AClimateAPIError):
        await client.post_geoserver_raster_export(request)


@pytest.mark.asyncio
async def test_get_countries_returns_climate_and_indicator_configuration(client_module):
    """Validates that get_countries parses conf_climate and conf_indicator of each country."""
    raw_response = [
        {
            "id": 4,
            "name": "NICARAGUA",
            "iso2": "NI",
            "conf_climate": [
                {
                    "name": "Precipitation",
                    "short_name": "prec",
                    "unit": "mm",
                    "description": "Total precipitation",
                    "country_description": None,
                    "spatial_forecast": False,
                    "spatial_climate": True,
                    "location_forecast": False,
                    "location_climate": True,
                    "spatial_climate_conf": [
                        {
                            "temporality": "daily",
                            "store": "climate_historical_daily_ni_prec",
                            "workspace": "climate_historical_daily",
                        },
                    ],
                    "location_climate_conf": ["daily", "monthly", "climatology"],
                },
            ],
            "conf_indicator": [
                {
                    "type": "climate",
                    "name": "Cold days",
                    "short_name": "TX10p",
                    "unit": "% days/year",
                    "temporality": "annual",
                    "description": "Days below percentile 10",
                    "category_name": "Extreme temperatures",
                    "category_description": "Temperature extremes",
                    "country_description": None,
                    "spatial_forecast": False,
                    "spatial_climate": True,
                    "location_forecast": False,
                    "location_climate": True,
                    "criteria": {"admin_level": 2},
                    "store": "climate_index_annual_ni_tx10p",
                    "workspace": "climate_index",
                },
            ],
        },
        # Country returned without configuration keys (e.g. older API versions)
        {"id": 1, "name": "COLOMBIA", "iso2": "CO"},
    ]

    client = client_module.AClimateClient()
    client.get = AsyncMock(return_value=raw_response)

    result = await client.get_countries()

    client.get.assert_awaited_once_with("/countries")
    assert len(result) == 2

    # Country with configuration: nested lists are parsed into typed models
    nicaragua = result[0]
    assert nicaragua.id == 4
    assert len(nicaragua.conf_climate) == 1
    climate_conf = nicaragua.conf_climate[0]
    assert climate_conf.short_name == "prec"
    assert climate_conf.spatial_climate is True
    assert climate_conf.spatial_climate_conf is not None
    assert climate_conf.spatial_climate_conf[0].store == "climate_historical_daily_ni_prec"
    assert climate_conf.location_climate_conf == ["daily", "monthly", "climatology"]

    assert len(nicaragua.conf_indicator) == 1
    indicator_conf = nicaragua.conf_indicator[0]
    assert indicator_conf.short_name == "TX10p"
    assert indicator_conf.type == "climate"
    assert indicator_conf.temporality == "annual"
    assert indicator_conf.category_name == "Extreme temperatures"
    assert indicator_conf.criteria == {"admin_level": 2}
    assert indicator_conf.workspace == "climate_index"

    # No IDs are exposed inside the configuration items
    assert "id" not in climate_conf.model_dump()
    assert "id" not in indicator_conf.model_dump()

    # Country without configuration keys defaults to empty lists
    colombia = result[1]
    assert colombia.conf_climate == []
    assert colombia.conf_indicator == []


POLYGON_GEOJSON = {
    "type": "Polygon",
    "coordinates": [[[-86.6, 12.9], [-86.1, 12.9], [-86.1, 13.4], [-86.6, 13.4], [-86.6, 12.9]]],
}


@pytest.mark.asyncio
async def test_post_geoserver_polygon_data_sends_request_and_returns_bytes(client_module):
    """Validates the geoserver polygon-data convenience method."""
    fake_http = FakeAsyncHTTPClient(
        post_responses=[FakeResponse(200, content=b"fake-zip-binary-content")]
    )
    client = client_module.AClimateClient(base_url="https://example.test", access_token="test-token")
    client._http = fake_http

    request = client_module.PolygonDataRequest(
        polygon=POLYGON_GEOJSON,
        start_date="2024-01-01",
        end_date="2024-01-03",
        workspace="climate_historical_daily",
        store="climate_historical_daily_ni_prec",
    )

    result = await client.post_geoserver_polygon_data(request)

    assert result == b"fake-zip-binary-content"
    assert len(fake_http.post_calls) == 1
    assert fake_http.post_calls[0]["url"] == "https://example.test/geoserver/polygon-data"
    assert fake_http.post_calls[0]["headers"] == {"Authorization": "Bearer test-token"}
    assert fake_http.post_calls[0]["json"] == {
        "polygon": POLYGON_GEOJSON,
        "start_date": "2024-01-01",
        "end_date": "2024-01-03",
        "workspace": "climate_historical_daily",
        "store": "climate_historical_daily_ni_prec",
        "temporality": "daily",
    }


@pytest.mark.asyncio
async def test_post_geoserver_polygon_data_refreshes_token_on_401(client_module):
    """Validates token refresh and retry after a 401 on polygon-data."""
    fake_http = FakeAsyncHTTPClient(
        post_responses=[
            FakeResponse(401, text="Unauthorized"),
            FakeResponse(200, content=b"refreshed-content"),
        ]
    )
    client = client_module.AClimateClient(base_url="https://example.test", access_token="expired-token")
    client._http = fake_http

    async def fake_fetch_token() -> None:
        client._token = "refreshed-token"
        client._token_expires_at = time.monotonic() + 3600

    client._fetch_token = fake_fetch_token

    request = client_module.PolygonDataRequest(
        polygon=POLYGON_GEOJSON,
        start_date="2024-01-01",
        workspace="aclimate",
        store="precipitation",
    )

    result = await client.post_geoserver_polygon_data(request)

    assert result == b"refreshed-content"
    assert len(fake_http.post_calls) == 2
    assert fake_http.post_calls[0]["headers"] == {"Authorization": "Bearer expired-token"}
    assert fake_http.post_calls[1]["headers"] == {"Authorization": "Bearer refreshed-token"}
    # end_date is optional: it is sent as null and the API defaults it to start_date
    assert fake_http.post_calls[1]["json"]["end_date"] is None


@pytest.mark.asyncio
async def test_post_geoserver_polygon_data_raises_api_error_on_failure(client_module):
    """Validates API error handling for failed polygon-data requests."""
    fake_http = FakeAsyncHTTPClient(
        post_responses=[FakeResponse(400, text="Invalid polygon: polygon geometry is empty or not valid")]
    )
    client = client_module.AClimateClient(base_url="https://example.test", access_token="token")
    client._http = fake_http

    request = client_module.PolygonDataRequest(
        polygon={"type": "Point", "coordinates": [-86.5, 12.5]},
        start_date="2024-01-01",
        end_date="2024-01-01",
        workspace="aclimate",
        store="precipitation",
    )

    with pytest.raises(client_module.AClimateAPIError) as exc_info:
        await client.post_geoserver_polygon_data(request)

    assert exc_info.value.status_code == 400


@pytest.mark.asyncio
async def test_get_geoserver_admin_layers_returns_typed_layers(client_module):
    """Validates that get_geoserver_admin_layers parses the layers and their levels."""
    raw_response = [
        {"layer": "colombia_adm1", "prefix": "colombia", "level": 1},
        {"layer": "sat_amazonia_area_drenajes", "prefix": None, "level": None},
    ]

    client = client_module.AClimateClient()
    client.get = AsyncMock(return_value=raw_response)

    result = await client.get_geoserver_admin_layers()

    client.get.assert_awaited_once_with("/geoserver/admin-areas/layers")
    assert len(result) == 2
    assert isinstance(result[0], client_module.AdminAreaLayer)
    assert (result[0].layer, result[0].prefix, result[0].level) == ("colombia_adm1", "colombia", 1)
    # Layers outside the naming convention have no prefix and no level
    assert result[1].prefix is None
    assert result[1].level is None


@pytest.mark.asyncio
async def test_get_geoserver_admin_area_polygon_sends_params_and_returns_geojson(client_module):
    """Validates the request sent to /geoserver/admin-areas/polygon and the GeoJSON returned."""
    feature_collection = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": "colombia_adm1.31",
                "geometry": POLYGON_GEOJSON,
                "properties": {"ADM1_ES": "Valle del Cauca", "ADM1_PCODE": "CO76"},
            }
        ],
    }
    fake_http = FakeAsyncHTTPClient(get_responses=[FakeResponse(200, feature_collection)])
    client = client_module.AClimateClient(base_url="https://example.test", access_token="test-token")
    client._http = fake_http

    result = await client.get_geoserver_admin_area_polygon("colombia_adm1", "Valle del Cauca")

    assert result == feature_collection
    assert fake_http.get_calls[0]["url"] == "https://example.test/geoserver/admin-areas/polygon"
    assert fake_http.get_calls[0]["params"] == {"layer": "colombia_adm1", "description": "Valle del Cauca"}
    assert fake_http.get_calls[0]["headers"] == {"Authorization": "Bearer test-token"}

    # The GeoJSON returned is accepted as the polygon of a polygon-data request
    request = client_module.PolygonDataRequest(
        polygon=result,
        start_date="2024-01-01",
        workspace="climate_historical_daily",
        store="climate_historical_daily_co_prec",
    )
    assert request.polygon["type"] == "FeatureCollection"


@pytest.mark.asyncio
async def test_get_geoserver_admin_area_polygon_raises_api_error_when_not_found(client_module):
    """Validates API error handling when no polygon matches the description."""
    fake_http = FakeAsyncHTTPClient(
        get_responses=[FakeResponse(404, text="No polygon found in layer 'colombia_adm1' for description 'Atlantis'")]
    )
    client = client_module.AClimateClient(base_url="https://example.test", access_token="token")
    client._http = fake_http

    with pytest.raises(client_module.AClimateAPIError) as exc_info:
        await client.get_geoserver_admin_area_polygon("colombia_adm1", "Atlantis")

    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
async def test_post_geoserver_point_data_climatology_sends_months_in_mm_format(client_module):
    """Validates that climatology requests send months (MM) and parse results identified by month."""
    raw_response = {
        "total_results": 2,
        "data": [
            {"coordinate": [-86.25, 12.13], "date": "01", "value": 12.5},
            {"coordinate": [-86.25, 12.13], "date": "02", "value": 30.1},
        ],
    }
    client = client_module.AClimateClient()
    client.post = AsyncMock(return_value=raw_response)

    request = client_module.PointDataRequest(
        coordinates=[[-86.25, 12.13]],
        start_date="01",
        end_date="02",
        workspace="climate_historical_climatology",
        store="climate_historical_climatology_ni_prec",
        temporality="climatology",
    )
    result = await client.post_geoserver_point_data(request)

    # Months are sent as they were given, not converted to dates
    client.post.assert_awaited_once_with(
        "/geoserver/point-data",
        {
            "coordinates": [[-86.25, 12.13]],
            "start_date": "01",
            "end_date": "02",
            "workspace": "climate_historical_climatology",
            "store": "climate_historical_climatology_ni_prec",
            "temporality": "climatology",
        },
    )
    assert [item.date for item in result.data] == ["01", "02"]


def test_point_data_request_keeps_dates_for_other_temporalities(client_module):
    """Validates that date strings and date objects are still handled as dates."""
    from datetime import date

    request = client_module.PointDataRequest(
        coordinates=[[-74.08, 4.65]],
        start_date="2024-01-01",
        end_date=date(2024, 1, 31),
        workspace="aclimate",
        store="precipitation",
    )

    assert request.start_date == date(2024, 1, 1)
    assert request.model_dump(mode="json")["end_date"] == "2024-01-31"


@pytest.mark.asyncio
async def test_post_geoserver_polygon_data_climatology_sends_months_in_mm_format(client_module):
    """Validates that climatology polygon requests send months (MM) instead of dates."""
    fake_http = FakeAsyncHTTPClient(
        post_responses=[FakeResponse(200, content=b"fake-zip-binary-content")]
    )
    client = client_module.AClimateClient(base_url="https://example.test", access_token="test-token")
    client._http = fake_http

    request = client_module.PolygonDataRequest(
        polygon=POLYGON_GEOJSON,
        start_date="01",
        end_date="03",
        workspace="climate_historical_climatology",
        store="climate_historical_climatology_ni_prec",
        temporality="climatology",
    )

    result = await client.post_geoserver_polygon_data(request)

    assert result == b"fake-zip-binary-content"
    # Months are sent as they were given, not converted to dates
    assert fake_http.post_calls[0]["json"] == {
        "polygon": POLYGON_GEOJSON,
        "start_date": "01",
        "end_date": "03",
        "workspace": "climate_historical_climatology",
        "store": "climate_historical_climatology_ni_prec",
        "temporality": "climatology",
    }


@pytest.mark.asyncio
async def test_get_geoserver_layer_styles_sends_params_and_returns_typed_styles(client_module):
    """Validates the request sent to /geoserver/styles-layers and the parsing of styles and color maps."""
    raw_response = {
        "workspace": "climate_historical_monthly",
        "store": "climate_historical_monthly_ni_prec",
        "styles": [
            {
                "name": "prec_monthly",
                "title": "Monthly precipitation",
                "is_default": True,
                "color_map_type": "ramp",
                "color_map": [
                    {"color": "#ffffcc", "quantity": 0.0, "label": "0", "opacity": 0.0},
                    {"color": "#41b6c4", "quantity": 100.5, "label": "100", "opacity": 1.0},
                    # Break defined with an expression: no numeric quantity
                    {"color": "#253494", "quantity": None, "label": "max", "opacity": None},
                ],
            },
            # Style without color map (e.g. a vector style)
            {"name": "polygon", "title": None, "is_default": False, "color_map_type": None, "color_map": []},
        ],
    }
    fake_http = FakeAsyncHTTPClient(get_responses=[FakeResponse(200, raw_response)])
    client = client_module.AClimateClient(base_url="https://example.test", access_token="test-token")
    client._http = fake_http

    result = await client.get_geoserver_layer_styles(
        "climate_historical_monthly", "climate_historical_monthly_ni_prec"
    )

    assert fake_http.get_calls[0]["url"] == "https://example.test/geoserver/styles-layers"
    assert fake_http.get_calls[0]["params"] == {
        "workspace": "climate_historical_monthly",
        "store": "climate_historical_monthly_ni_prec",
    }
    assert fake_http.get_calls[0]["headers"] == {"Authorization": "Bearer test-token"}

    assert isinstance(result, client_module.LayerStylesResponse)
    assert result.workspace == "climate_historical_monthly"
    assert result.store == "climate_historical_monthly_ni_prec"
    assert len(result.styles) == 2

    # Default style with its color map parsed into typed entries
    default_style = result.styles[0]
    assert (default_style.name, default_style.is_default, default_style.color_map_type) == (
        "prec_monthly", True, "ramp",
    )
    assert len(default_style.color_map) == 3
    assert default_style.color_map[1].color == "#41b6c4"
    assert default_style.color_map[1].quantity == 100.5
    assert default_style.color_map[1].label == "100"
    assert default_style.color_map[2].quantity is None
    assert default_style.color_map[2].opacity is None

    # Style without color map
    assert result.styles[1].title is None
    assert result.styles[1].color_map_type is None
    assert result.styles[1].color_map == []


@pytest.mark.asyncio
async def test_get_geoserver_layer_styles_accepts_layer_without_styles(client_module):
    """Validates that a layer without styles and missing optional keys are handled."""
    client = client_module.AClimateClient()
    client.get = AsyncMock(return_value={"workspace": "aclimate", "store": "precipitation", "styles": []})

    result = await client.get_geoserver_layer_styles(workspace="aclimate", store="precipitation")

    client.get.assert_awaited_once_with("/geoserver/styles-layers", workspace="aclimate", store="precipitation")
    assert result.styles == []

    # Optional keys of a style default to "no color map"
    style = client_module.LayerStylesResponse.model_validate(
        {"workspace": "aclimate", "store": "precipitation", "styles": [{"name": "only_name"}]}
    ).styles[0]
    assert (style.is_default, style.color_map_type, style.color_map) == (False, None, [])


@pytest.mark.asyncio
async def test_get_geoserver_layer_styles_raises_api_error_when_layer_not_found(client_module):
    """Validates API error handling when the workspace or the layer does not exist."""
    fake_http = FakeAsyncHTTPClient(
        get_responses=[FakeResponse(404, text="Layer 'missing' not found in workspace 'aclimate'")]
    )
    client = client_module.AClimateClient(base_url="https://example.test", access_token="token")
    client._http = fake_http

    with pytest.raises(client_module.AClimateAPIError) as exc_info:
        await client.get_geoserver_layer_styles("aclimate", "missing")

    assert exc_info.value.status_code == 404
