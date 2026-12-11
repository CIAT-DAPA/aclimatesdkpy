from __future__ import annotations

import asyncio
import atexit
import logging
import time
from typing import Any, Iterable
from datetime import date

import httpx
from pydantic import TypeAdapter
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from aclimatesdkpy.aclimate_api_error import AClimateAPIError
from aclimatesdkpy.aclimate_auth_error import AClimateAuthError
from aclimatesdkpy.aclimate_models import (
    Admin1,
    Admin2,
    AdminAreaLayer,
    ClimateHistoricalDateRecord,
    ClimateHistoricalIndicatorRecord,
    ClimateHistoricalMonthRecord,
    ClimateMeasure,
    Country,
    CountryClimateMeasure,
    Indicator,
    IndicatorCategory,
    IndicatorFeature,
    IndicatorWithFeatures,
    LayerStylesResponse,
    Location,
    LocationWithData,
    MinMaxDateRecord,
    MinMaxMonthRecord,
    PeriodResponse,
    PointDataRequest,
    PointDataResponse,
    PolygonDataRequest,
    RasterExportRequest,
    TokenResponse,
)
from aclimatesdkpy.utils import csv, date_str, ensure_list

logger = logging.getLogger(__name__)


class AClimateClient:
    """Async client for the AClimate v3 API.

    Use as an async context manager::

        async with AClimateClient(client_id="...", client_secret="...") as client:
            countries = await client.get_countries()
    """

    def __init__(
        self,
        client_id: str | None = None,
        client_secret: str | None = None,
        *,
        base_url: str = "https://api.aclimate.org",
        access_token: str | None = None,
        timeout: float = 30.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._client_id = client_id
        self._client_secret = client_secret
        self._timeout = timeout
        self._token = access_token
        self._token_expires_at = 0.0 if access_token is None else time.monotonic() + 86400
        self._http: httpx.AsyncClient | None = None

    async def __aenter__(self) -> "AClimateClient":
        self._http = httpx.AsyncClient(timeout=self._timeout, headers={"Content-Type": "application/json"})
        return self

    async def __aexit__(self, *_: Any) -> None:
        if self._http is not None:
            await self._http.aclose()
            self._http = None

    # Se comenta el siguiten metodo por que se asume que es un cliente el que
    # debe usar el sdk y no un usuario final, por lo que el login se hace a través de la obtención del token de cliente
    #async def login(self, username: str, password: str) -> dict[str, Any]:
    #    data = await self._post_public("/auth/login", {"username": username, "password": password})
    #    self._set_token_from_response(data)
    #    return data

    async def get_client_token(self,) -> TokenResponse:
        data = await self._post_public(
            "/auth/get-client-token",
            {"client_id": self._client_id, "client_secret": self._client_secret},
        )
        self._set_token_from_response(data)
        return TokenResponse.model_validate(data)

    async def validate_token(self) -> dict[str, Any]:
        return await self.get("/auth/token/validate")

    async def _fetch_token(self) -> None:
        if not self._client_id or not self._client_secret:
            raise AClimateAuthError("client_id/client_secret are required to fetch a token")
        await self.get_client_token()

    def _set_token_from_response(self, data: dict[str, Any]) -> None:
        token = data.get("access_token") or data.get("token")
        if not token:
            raise AClimateAuthError(f"No access token found in response: {data}")
        self._token = token
        expires_in = int(data.get("expires_in") or 300)
        self._token_expires_at = time.monotonic() + max(expires_in - 60, 1)

    async def _ensure_token(self) -> str:
        if not self._token or time.monotonic() >= self._token_expires_at:
            await self._fetch_token()
        assert self._token
        return self._token

    async def _post_public(self, path: str, json_body: dict[str, Any]) -> dict[str, Any]:
        assert self._http, "Client not initialized; use 'async with AClimateClient(...)'"
        response = await self._http.post(f"{self.base_url}{path}", json={k: v for k, v in json_body.items() if v is not None})
        if response.status_code >= 400:
            raise AClimateAuthError(f"Auth request failed ({response.status_code}): {response.text[:500]}")
        return response.json()

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=8), retry=retry_if_exception_type(httpx.TransportError), reraise=True)
    async def get(self, path: str, **params: Any) -> Any:
        assert self._http, "Client not initialized; use 'async with AClimateClient(...)'"
        token = await self._ensure_token()
        clean_params = {k: v for k, v in params.items() if v is not None}
        response = await self._http.get(f"{self.base_url}{path}", params=clean_params, headers={"Authorization": f"Bearer {token}"})
        if response.status_code == 401:
            self._token = None
            token = await self._ensure_token()
            response = await self._http.get(f"{self.base_url}{path}", params=clean_params, headers={"Authorization": f"Bearer {token}"})
        if response.status_code >= 400:
            raise AClimateAPIError(response.status_code, response.text[:500])
        return response.json()

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=8), retry=retry_if_exception_type(httpx.TransportError), reraise=True)
    async def post(self, path: str, json_body: dict[str, Any]) -> Any:
        assert self._http, "Client not initialized; use 'async with AClimateClient(...)'"
        token = await self._ensure_token()
        response = await self._http.post(f"{self.base_url}{path}", json=json_body, headers={"Authorization": f"Bearer {token}"})
        if response.status_code == 401:
            self._token = None
            token = await self._ensure_token()
            response = await self._http.post(f"{self.base_url}{path}", json=json_body, headers={"Authorization": f"Bearer {token}"})
        if response.status_code >= 400:
            raise AClimateAPIError(response.status_code, response.text[:500])
        return response.json()

    # Admin levels
    async def get_countries(self) -> list[Country]:
        return TypeAdapter(list[Country]).validate_python(await self.get("/countries"))

    async def get_countries_by_name(self, name: str = "Colombia") -> list[Country]:
        return TypeAdapter(list[Country]).validate_python(await self.get("/countries/by-name", name=name))

    async def get_admin1_by_country_ids(self, country_ids: str | int | Iterable[int]) -> list[Admin1]:
        return TypeAdapter(list[Admin1]).validate_python(await self.get("/admin1/by-country-ids", country_ids=csv(country_ids)))
    
    async def get_admin1_by_name(self, name: str) -> list[Admin1]:
        """Return the first-level administrative units matching a name.

        Args:
            name: Full or partial admin1 name to search for.

        Returns:
            List of matching ``Admin1`` records.
        """
        return TypeAdapter(list[Admin1]).validate_python(await self.get("/admin1/by-name", name=name))

    async def get_admin2_by_country_ids(self, country_ids: str | int | Iterable[int]) -> list[Admin2]:
        """Return the second-level administrative units of one or more countries.

        Args:
            country_ids: A single country ID, an iterable of IDs, or an
                already comma-separated string (e.g. ``"1,2"``).

        Returns:
            List of ``Admin2`` records belonging to the given countries.
        """
        return TypeAdapter(list[Admin2]).validate_python(await self.get("/admin2/by-country-ids", country_ids=csv(country_ids)))

    async def get_admin2_by_name(self, name: str) -> list[Admin2]:
        """Return the second-level administrative units matching a name.

        Args:
            name: Full or partial admin2 name to search for.

        Returns:
            List of matching ``Admin2`` records.
        """
        return TypeAdapter(list[Admin2]).validate_python(await self.get("/admin2/by-name", name=name))

    # Locations
    async def get_locations_by_machine_name(self, machine_name: str) -> list[Location]:
        return TypeAdapter(list[Location]).validate_python(await self.get("/locations/by-machine-name", machine_name=machine_name))

    async def get_locations_by_name(self, name: str) -> list[Location]:
        return TypeAdapter(list[Location]).validate_python(await self.get("/locations/by-name", name=name))

    async def get_locations_by_search(self, q: str) -> list[Location]:
        return TypeAdapter(list[Location]).validate_python(await self.get("/locations/search", q=q))

    async def get_locations_by_id(self, id: int) -> list[Location]:
        return TypeAdapter(list[Location]).validate_python(ensure_list(await self.get("/locations/by-id", id=id)))

    async def get_locations_by_country_ids_with_data(self, country_ids: str | int | Iterable[int], days: int = 0) -> list[LocationWithData]:
        return TypeAdapter(list[LocationWithData]).validate_python(await self.get("/locations/by-country-ids-with-data", country_ids=csv(country_ids), days=days))

    # Climate Measures
    async def get_climate_measures_by_country(self, country_id: int) -> list[ClimateMeasure]:
        return TypeAdapter(list[ClimateMeasure]).validate_python(
            await self.get(f"/countries/{country_id}/climate-measures")
        )

    async def get_climate_measures_configuration_by_country(self, country_id: int) -> list[CountryClimateMeasure]:
        return TypeAdapter(list[CountryClimateMeasure]).validate_python(
            await self.get(f"/countries/{country_id}/climate-measures/configuration")
        )

    # Historical daily/monthly
    async def get_historical_daily_minmax_by_location(self, location_id: int) -> list[MinMaxDateRecord]:
        return TypeAdapter(list[MinMaxDateRecord]).validate_python(await self.get("/historical-daily/minmax-by-location", location_id=location_id))

    async def get_historical_daily_by_date_range_all_measures(self, location_ids: str | int | Iterable[int], start_date: str | date | None = None, end_date: str | date | None = None) -> list[ClimateHistoricalDateRecord]:
        return TypeAdapter(list[ClimateHistoricalDateRecord]).validate_python(await self.get("/historical-daily/by-date-range-all-measures", location_ids=csv(location_ids), start_date=date_str(start_date), end_date=date_str(end_date)))

    async def get_historical_monthly_by_date_range_all_measures(self, location_ids: str | int | Iterable[int], start_date: str | date | None = None, end_date: str | date | None = None) -> list[ClimateHistoricalDateRecord]:
        return TypeAdapter(list[ClimateHistoricalDateRecord]).validate_python(await self.get("/historical-monthly/by-date-range-all-measures", location_ids=csv(location_ids), start_date=date_str(start_date), end_date=date_str(end_date)))

    async def get_historical_monthly_minmax_by_location(self, location_id: int) -> list[MinMaxDateRecord]:
        return TypeAdapter(list[MinMaxDateRecord]).validate_python(await self.get("/historical-monthly/minmax-by-location", location_id=location_id))

    # Climatology
    async def get_climatology_minmax_by_location(self, location_id: int) -> list[MinMaxMonthRecord]:
        return TypeAdapter(list[MinMaxMonthRecord]).validate_python(await self.get("/climatology/minmax-by-location", location_id=location_id))

    async def get_climatology_by_month_range_location_ids_all_measures(self, location_ids: str | int | Iterable[int], start_month: int, end_month: int) -> list[ClimateHistoricalMonthRecord]:
        return TypeAdapter(list[ClimateHistoricalMonthRecord]).validate_python(await self.get("/climatology/by-month-range-location-ids-all-measures", location_ids=csv(location_ids), start_month=start_month, end_month=end_month))

    # Indicators
    async def get_indicator_by_location_id(self, location_id: int) -> list[ClimateHistoricalIndicatorRecord]:
        return TypeAdapter(list[ClimateHistoricalIndicatorRecord]).validate_python(ensure_list(await self.get("/indicator/by-location-id", location_id=location_id)))

    async def get_indicator_by_location_date_period(self, location_id: int, start_date: str | date, end_date: str | date, period: str) -> list[ClimateHistoricalIndicatorRecord]:
        return TypeAdapter(list[ClimateHistoricalIndicatorRecord]).validate_python(ensure_list(await self.get("/indicator/by-location-date-period", location_id=location_id, start_date=date_str(start_date), end_date=date_str(end_date), period=period)))

    async def get_indicator_minmax_by_location(self, location_id: int) -> list[MinMaxDateRecord]:
        return TypeAdapter(list[MinMaxDateRecord]).validate_python(await self.get("/indicator/minmax-by-location", location_id=location_id))

    async def get_indicators_all_categories(self) -> list[IndicatorCategory]:
        return TypeAdapter(list[IndicatorCategory]).validate_python(ensure_list(await self.get("/indicator-mng/all-categories")))

    async def get_indicators_by_category_id(self, category_id: int) -> list[Indicator]:
        return TypeAdapter(list[Indicator]).validate_python(await self.get("/indicator-mng/by-category-id", category_id=category_id))

    async def get_indicators_by_country(self, country_id: int, temporality: str | None = None, category_id: int | None = None, type: str = "CLIMATE") -> list[IndicatorWithFeatures]:
        return TypeAdapter(list[IndicatorWithFeatures]).validate_python(await self.get("/indicator-mng/by-country", country_id=country_id, temporality=temporality, category_id=category_id, type=type))

    async def get_indicator_categories_by_category(self, category_id: int) -> IndicatorCategory:
        return IndicatorCategory.model_validate(await self.get("/indicator-category-mng/by-category", category_id=category_id))

    async def get_indicator_categories_by_country(self, country_id: int) -> list[IndicatorCategory]:
        return TypeAdapter(list[IndicatorCategory]).validate_python(await self.get("/indicator-category-mng/by-country", country_id=country_id))

    async def get_all_indicator_categories(self) -> list[IndicatorCategory]:
        return TypeAdapter(list[IndicatorCategory]).validate_python(await self.get("/indicator-mng/all-categories"))

    async def get_indicator_features_by_indicator_and_country(self, indicator_id: int, country_id: int, type: str | None = None) -> list[IndicatorFeature]:
        return TypeAdapter(list[IndicatorFeature]).validate_python(await self.get("/indicator-features/by-indicator-and-country", indicator_id=indicator_id, country_id=country_id, type=type))

    # Geoserver and periods
    async def post_geoserver_point_data(self, request: PointDataRequest) -> PointDataResponse:
        data = await self.post("/geoserver/point-data", request.model_dump(mode="json"))
        return PointDataResponse.model_validate(data)

    async def post_geoserver_raster_export(self, request: RasterExportRequest) -> bytes:
        """Export rasters from GeoServer.

        Makes a POST to /geoserver/raster-export and returns the raw binary
        content (GeoTIFF or ZIP bytes).
        """
        assert self._http, "Client not initialized; use 'async with AClimateClient(...)'"
        token = await self._ensure_token()
        json_body = request.model_dump(mode="json")
        response = await self._http.post(
            f"{self.base_url}/geoserver/raster-export",
            json=json_body,
            headers={"Authorization": f"Bearer {token}"},
        )
        if response.status_code == 401:
            self._token = None
            token = await self._ensure_token()
            response = await self._http.post(
                f"{self.base_url}/geoserver/raster-export",
                json=json_body,
                headers={"Authorization": f"Bearer {token}"},
            )
        if response.status_code >= 400:
            raise AClimateAPIError(response.status_code, response.text[:500])
        return response.content

    async def post_geoserver_polygon_data(self, request: PolygonDataRequest) -> bytes:
        """Get the rasters of a date range clipped by a polygon.

        Makes a POST to /geoserver/polygon-data and returns the raw binary
        content of a ZIP file with one clipped GeoTIFF per date (``{date}.tif``).

        Args:
            request: Polygon (GeoJSON), date range, workspace, store and temporality.

        Returns:
            Bytes of the ZIP file returned by the API.

        Raises:
            AClimateAPIError: If the API answers with an error status (e.g. 400
                for an invalid polygon or 404 when there is no data).
        """
        assert self._http, "Client not initialized; use 'async with AClimateClient(...)'"
        token = await self._ensure_token()
        json_body = request.model_dump(mode="json")
        response = await self._http.post(
            f"{self.base_url}/geoserver/polygon-data",
            json=json_body,
            headers={"Authorization": f"Bearer {token}"},
        )
        # An expired or rejected token is refreshed once and the request is retried
        if response.status_code == 401:
            self._token = None
            token = await self._ensure_token()
            response = await self._http.post(
                f"{self.base_url}/geoserver/polygon-data",
                json=json_body,
                headers={"Authorization": f"Bearer {token}"},
            )
        # Any remaining error status is reported to the caller
        if response.status_code >= 400:
            raise AClimateAPIError(response.status_code, response.text[:500])
        return response.content

    async def get_geoserver_admin_layers(self) -> list[AdminAreaLayer]:
        """Return the layers with administrative areas available in GeoServer.

        Makes a GET to /geoserver/admin-areas/layers.

        Returns:
            List of ``AdminAreaLayer`` (layer name, prefix and administrative level).
        """
        return TypeAdapter(list[AdminAreaLayer]).validate_python(await self.get("/geoserver/admin-areas/layers"))

    async def get_geoserver_admin_area_polygon(self, layer: str, description: str) -> dict[str, Any]:
        """Get the polygons of an administrative area as GeoJSON.

        Makes a GET to /geoserver/admin-areas/polygon. The description is searched
        (partial match, case-insensitive) in every text attribute of the layer.

        Args:
            layer: Layer name, as returned by ``get_geoserver_admin_layers``
                (e.g. ``"colombia_adm1"``).
            description: Text to search in the attributes of the layer
                (e.g. ``"Valle del Cauca"``).

        Returns:
            GeoJSON FeatureCollection (EPSG:4326) with every polygon that matches.
            It can be used as ``polygon`` of ``PolygonDataRequest``.

        Raises:
            AClimateAPIError: If the API answers with an error status (e.g. 404
                when the layer does not exist or no polygon matches).
        """
        return await self.get("/geoserver/admin-areas/polygon", layer=layer, description=description)

    async def get_geoserver_layer_styles(self, workspace: str, store: str) -> LayerStylesResponse:
        """Get the styles that a GeoServer layer has, with their color maps.

        Makes a GET to /geoserver/styles-layers. It uses the same workspace and
        store as ``post_geoserver_point_data`` and ``post_geoserver_polygon_data``.

        Args:
            workspace: GeoServer workspace (e.g. ``"climate_historical_monthly"``).
            store: GeoServer store/mosaic (e.g. ``"climate_historical_monthly_ni_prec"``).

        Returns:
            ``LayerStylesResponse`` with the styles of the layer, the default one first.

        Raises:
            AClimateAPIError: If the API answers with an error status (e.g. 404
                when the workspace or the layer does not exist).
        """
        return LayerStylesResponse.model_validate(
            await self.get("/geoserver/styles-layers", workspace=workspace, store=store)
        )

    async def get_available_periods(self, location_id: int) -> list[PeriodResponse]:
        return TypeAdapter(list[PeriodResponse]).validate_python(await self.get("/periods/available", location_id=location_id))


_client: AClimateClient | None = None
_client_lock = asyncio.Lock()
_client_started = False


async def get_client(base_url: str = "https://api.aclimate.org", client_id: str | None = None, client_secret: str | None = None, timeout: float = 30.0) -> AClimateClient:
    global _client, _client_started
    if _client is not None and _client_started:
        return _client
    async with _client_lock:
        if _client is not None and _client_started:
            return _client
        client = AClimateClient(client_id=client_id, client_secret=client_secret, base_url=base_url, timeout=timeout)
        await client.__aenter__()
        _client = client
        _client_started = True
        return _client


async def close_client() -> None:
    global _client, _client_started
    if _client is not None and _client_started:
        await _client.__aexit__(None, None, None)
        _client = None
        _client_started = False


def _close_client_at_exit() -> None:
    try:
        loop = asyncio.get_event_loop()
        if not loop.is_running():
            loop.run_until_complete(close_client())
    except Exception:
        pass


atexit.register(_close_client_at_exit)
