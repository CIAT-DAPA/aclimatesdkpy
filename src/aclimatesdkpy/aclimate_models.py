from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal, Optional, Union
from pydantic import BaseModel, Field


# ─── Auth ────────────────────────────────────────────────────────────────────

class TokenResponse(BaseModel):
    access_token: str
    refresh_token: Optional[str] = None
    token_type: str = "bearer"
    expires_in: Optional[int] = None


# ─── Admin Levels ─────────────────────────────────────────────────────────────

class CountryClimateConf(BaseModel):
    """Climate measure configured for a country.

    Flat object returned inside ``Country.conf_climate``. It merges the country
    configuration with the measure catalog data and does not expose IDs.
    """
    # Measure catalog data
    name: str
    short_name: str
    unit: str
    description: Optional[str] = None
    # Country specific configuration
    country_description: Optional[str] = None
    spatial_forecast: bool
    spatial_climate: bool
    location_forecast: bool
    location_climate: bool
    spatial_climate_conf: Optional[list[SpatialClimateConf]] = None
    location_climate_conf: Optional[list[str]] = None


class CountryIndicatorConf(BaseModel):
    """Indicator configured for a country.

    Flat object returned inside ``Country.conf_indicator``. It merges the country
    configuration with the indicator and its category data and does not expose IDs.
    """
    # Indicator catalog data
    type: str            # "climate" | "agroclimatic" | "hydrological" | "scenario"
    name: str
    short_name: str
    unit: str
    temporality: str     # "daily" | "monthly" | "annual" | ...
    description: Optional[str] = None
    # Indicator category data
    category_name: Optional[str] = None
    category_description: Optional[str] = None
    # Country specific configuration
    country_description: Optional[str] = None
    spatial_forecast: bool
    spatial_climate: bool
    location_forecast: bool
    location_climate: bool
    criteria: Optional[dict[str, Any]] = None
    store: Optional[str] = None
    workspace: Optional[str] = None


class Country(BaseModel):
    """Country with the climate measures and indicators configured for it.

    ``conf_climate`` and ``conf_indicator`` are filled by ``/countries`` and
    default to empty lists for endpoints that do not return them.
    """
    id: int
    name: str
    iso2: str
    conf_climate: list[CountryClimateConf] = Field(default_factory=list)
    conf_indicator: list[CountryIndicatorConf] = Field(default_factory=list)

    model_config = {"json_schema_extra": {"example": {"id": 1, "name": "Colombia", "iso2": "CO"}}}


class Admin1(BaseModel):
    id: int
    name: str
    ext_id: str
    country_id: int
    country_name: str
    country_iso2: str


class Admin2(BaseModel):
    """Second administrative level (e.g. municipality).

    Parent fields (admin1 and country) are optional because the API returns
    null when the hierarchy is not registered for the record.
    """
    id: int
    name: str
    ext_id: Optional[str] = None
    admin1_id: Optional[int] = None
    admin1_name: Optional[str] = None
    admin1_ext_id: Optional[str] = None
    country_id: Optional[int] = None
    country_name: Optional[str] = None
    country_iso2: Optional[str] = None


# ─── Locations ───────────────────────────────────────────────────────────────

class Location(BaseModel):
    id: int
    name: str
    ext_id: Optional[str] = None
    machine_name: Optional[str] = None
    enable: Optional[bool] = None
    altitude: Optional[float] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    visible: Optional[bool] = True
    admin2_id: Optional[int] = None
    admin2_name: Optional[str] = None
    admin2_ext_id: Optional[str] = None
    admin1_id: Optional[int] = None
    admin1_name: Optional[str] = None
    admin1_ext_id: Optional[str] = None
    country_id: int
    country_name: Optional[str] = None
    country_iso2: Optional[str] = None
    source: Optional[str] = None


class MeasureData(BaseModel):
    """Última medición de una variable climática en una ubicación."""
    measure_id: int
    measure_name: str
    measure_short_name: str
    measure_unit: Optional[str] = None
    value: Optional[float] = None


class LatestData(BaseModel):
    """Último dato de monitoreo registrado en una ubicación."""
    date: Optional[str] = None
    measures: list[MeasureData] = Field(default_factory=list)


class LocationWithData(BaseModel):
    """Ubicación con su último dato de monitoreo."""
    id: int
    name: str
    ext_id: Optional[str] = None
    machine_name: Optional[str] = None
    enable: Optional[bool] = None
    altitude: Optional[float] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    visible: Optional[bool] = True
    source_id: Optional[int] = None
    source_name: Optional[str] = None
    source_type: Optional[str] = None
    admin2_id: Optional[int] = None
    admin2_name: Optional[str] = None
    admin2_ext_id: Optional[str] = None
    admin1_id: Optional[int] = None
    admin1_name: Optional[str] = None
    admin1_ext_id: Optional[str] = None
    country_id: int
    country_name: Optional[str] = None
    country_iso2: Optional[str] = None
    latest_data: Optional[LatestData] = None


# ─── Climate Historical ───────────────────────────────────────────────────────

class ClimateHistoricalDateRecord(BaseModel):
    id: int
    location_id: int
    location_name: Optional[str] = None
    measure_id: Optional[int] = None
    measure_name: Optional[str] = None
    measure_short_name: Optional[str] = None
    measure_unit: Optional[str] = None
    date: date
    value: float


class ClimateHistoricalMonthRecord(BaseModel):
    id: int
    location_id: int
    location_name: Optional[str] = None
    measure_id: Optional[int] = None
    measure_name: Optional[str] = None
    measure_short_name: Optional[str] = None
    measure_unit: Optional[str] = None
    month: int
    value: float


class MinMaxDateRecord(BaseModel):
    id: int
    name: Optional[str] = None
    location_id: int
    location_name: Optional[str] = None
    min_value: float
    min_date: Optional[datetime] = None
    max_value: float
    max_date: Optional[datetime] = None


class MinMaxMonthRecord(BaseModel):
    id: int
    name: Optional[str] = None
    location_id: int
    location_name: Optional[str] = None
    min_value: float
    min_month: Optional[int] = None
    max_value: float
    max_month: Optional[int] = None


# ─── Climate Measures ─────────────────────────────────────────────────────────

class ClimateMeasure(BaseModel):
    """
    Variable climática.
    Ejemplos: precipitation (prec), temperature (tmax, tmin), solar_radiation (srad)
    """
    id: int
    name: str
    short_name: str
    unit: str
    description: Optional[str] = None
    enable: bool


class SpatialClimateConf(BaseModel):
    """Configuración de clima espacial por temporalidad (store/workspace)."""
    temporality: str
    store: Optional[str] = None
    workspace: Optional[str] = None


class CountryClimateMeasure(BaseModel):
    """Configuración de una variable climática por país."""
    id: int
    country_id: int
    measure_id: int
    spatial_forecast: bool
    spatial_climate: bool
    location_forecast: bool
    location_climate: bool
    spatial_climate_conf: Optional[list[SpatialClimateConf]] = None
    location_climate_conf: Optional[list[str]] = None
    description: Optional[str] = None


# ─── Indicators ──────────────────────────────────────────────────────────────

class IndicatorCategory(BaseModel):
    id: int
    name: str
    description: Optional[str] = None
    enable: bool


class Indicator(BaseModel):
    """
    Indicador agro-climático.
    Ejemplos: consecutive_rainy_days (crd), heat_stress, dry_days, frost_days
    """
    id: int
    name: str            # "consecutive_rainy_days"
    short_name: str      # "crd"
    unit: str            # "days"
    type: str            # "CLIMATE" | "AGROCLIMATIC"
    temporality: str     # "DAILY" | "MONTHLY" | "ANNUAL"
    indicator_category_id: int
    description: Optional[str] = None
    enable: bool


class IndicatorFeature(BaseModel):
    """Recomendación o característica asociada a un indicador en un país."""
    id: int
    country_indicator_id: Optional[int] = None
    title: str
    description: Optional[str] = None
    type: str            # "recommendation" | "feature"


class IndicatorWithFeatures(Indicator):
    features: list[IndicatorFeature] = Field(default_factory=list)


class ClimateHistoricalIndicatorRecord(BaseModel):
    """Valor histórico de un indicador agro-climático para una ubicación."""
    id: int
    indicator_id: int
    indicator_name: Optional[str] = None
    indicator_short_name: Optional[str] = None
    indicator_unit: Optional[str] = None
    location_id: int
    location_name: Optional[str] = None
    value: float
    period: Optional[str] = None       # "monthly" | "yearly"
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None


# ─── Periods ──────────────────────────────────────────────────────────────────

class PeriodResponse(BaseModel):
    """Periodo disponible en el indicador histórico para una ubicación."""
    value: str    # "daily" | "monthly" | "climatology" | "annual" | "multiyear_monthly" | "seasonal" | "decadal" | "other"
    label: str
    has_data: bool


# ─── Geoserver ────────────────────────────────────────────────────────────────

class PointDataRequest(BaseModel):
    """Cuerpo del request para /geoserver/point-data.

    ``start_date`` and ``end_date`` depend on the temporality: dates (YYYY-MM-DD or
    ``datetime.date``) for "daily", "monthly" and "annual"; months in MM format
    ("01" to "12") for "climatology". ``end_date`` defaults to ``start_date``.
    """
    coordinates: list[list[float]]
    # left_to_right: a value is read as a date when possible and kept as text (a month) otherwise
    start_date: Union[date, str] = Field(union_mode="left_to_right")
    end_date: Optional[Union[date, str]] = Field(default=None, union_mode="left_to_right")
    workspace: str
    store: str
    temporality: Literal["daily", "monthly", "annual", "climatology"] = "daily"


class PointDataResult(BaseModel):
    """Registro individual devuelto por /geoserver/point-data."""
    coordinate: list[float]   # [lon, lat]
    date: str
    value: float


class PointDataResponse(BaseModel):
    """Respuesta completa de /geoserver/point-data."""
    total_results: int
    data: list[PointDataResult]


class PolygonDataRequest(BaseModel):
    """Request body for /geoserver/polygon-data.

    ``polygon`` is a GeoJSON object in EPSG:4326 (Polygon, MultiPolygon,
    Feature or FeatureCollection) used to clip the rasters. When ``end_date``
    is omitted the API uses ``start_date`` (single date).

    ``start_date`` and ``end_date`` depend on the temporality: dates (YYYY-MM-DD or
    ``datetime.date``) for "daily", "monthly" and "annual"; months in MM format
    ("01" to "12") for "climatology".
    """
    polygon: dict[str, Any]
    # left_to_right: a value is read as a date when possible and kept as text (a month) otherwise
    start_date: Union[date, str] = Field(union_mode="left_to_right")
    end_date: Optional[Union[date, str]] = Field(default=None, union_mode="left_to_right")
    workspace: str
    store: str
    temporality: Literal["daily", "monthly", "annual", "climatology"] = "daily"


class AdminAreaLayer(BaseModel):
    """Layer with administrative areas returned by /geoserver/admin-areas/layers.

    ``prefix`` (country name, ISO2 or region) and ``level`` (0 = country,
    1 = admin 1, 2 = admin 2, ...) are None when the layer name does not follow
    the ``{prefix}_adm{level}`` convention.
    """
    layer: str
    prefix: Optional[str] = None
    level: Optional[int] = None


class ColorMapEntry(BaseModel):
    """Break of the color map of a style.

    ``quantity`` is the raster value where the color applies (None when the
    style defines an expression instead of a number) and ``opacity`` goes from
    0 (transparent) to 1 (opaque).
    """
    color: str           # hexadecimal color, e.g. "#41b6c4"
    quantity: Optional[float] = None
    label: Optional[str] = None
    opacity: Optional[float] = None


class LayerStyle(BaseModel):
    """Style associated with a GeoServer layer.

    ``name`` is the value to send as STYLES in WMS requests. ``color_map_type``
    says how to apply the color map: "ramp" (gradient between breaks),
    "intervals" (one flat color per range) or "values" (exact values); it is
    None, and ``color_map`` is empty, for styles without a color map.
    """
    name: str
    title: Optional[str] = None
    is_default: bool = False
    color_map_type: Optional[str] = None
    color_map: list[ColorMapEntry] = Field(default_factory=list)


class LayerStylesResponse(BaseModel):
    """Response of /geoserver/styles-layers: the styles of a layer, the default one first."""
    workspace: str
    store: str
    styles: list[LayerStyle] = Field(default_factory=list)


class ClipGeoserverSource(BaseModel):
    """Fuente vectorial GeoServer para recorte (clip) de rasters."""
    workspace: str
    layer: str
    cql_filter: Optional[str] = None


class ClipConfig(BaseModel):
    """Configuración de recorte (clip) de rasters contra un layer de GeoServer."""
    enabled: bool = False
    geoserver: Optional[ClipGeoserverSource] = None


class RasterExportRequest(BaseModel):
    """Cuerpo del request para /geoserver/raster-export."""
    workspace: str
    store: str
    start_date: date
    end_date: date
    temporality: Literal["daily", "monthly", "annual"] = "daily"
    clip: ClipConfig = ClipConfig()
    output_format: Literal["single_tiff", "zip"] = "zip"