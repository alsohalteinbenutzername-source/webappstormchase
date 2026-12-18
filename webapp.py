from __future__ import annotations

import asyncio
import base64
import html
import io
import json
import logging
import math
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode
from urllib.request import urlopen
from zoneinfo import ZoneInfo

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from nicegui import app, context, ui

from calculations import calculate_best_day_window, calculate_manual_storm, nearest_outlook_entry
from case_analysis import CaseAnalysisStore
from lightning import LightningStrike
from lightning_stream import stream_blitzortung_lightning
from radar import (
    GERMANY_EXTENT,
    RainCell,
    RainCellTracker,
    RadarFrame,
    detect_rain_cells,
    fetch_latest_mesocyclone_detections,
    fetch_latest_radar,
    fetch_latest_velocity_radar,
    nearest_velocity_radar_site,
    radar_playback,
)
from stormanalyzer import analyze_general_weather, summarize_daily_outlook_environment
from supabase_client import AuthUser, SupabaseClient, SupabaseConfig, SupabaseError
from tracking import StormCell, StormUpdate, fetch_latest_storm_cells
from warning_system import (
    WARNING_CATEGORY_LABELS,
    WARNING_COLORS,
    WARNING_LEVELS,
    point_in_warning_polygon,
    validate_warning_payload,
)

LOGGER = logging.getLogger("stormchase")


def _rss_mb() -> float:
    """Current resident memory in MB (Linux); -1 if unavailable."""
    try:
        with open("/proc/self/status", encoding="ascii") as status:
            for line in status:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024
    except (OSError, ValueError):
        pass
    return -1.0

BACKGROUND = "#0b1116"
PANEL = "#151f24"
MUTED = "#97a5aa"
ACCENT = "#66c5ad"
DWD_WARNING_WFS_URL = "https://maps.dwd.de/geoserver/dwd/ows"
OUTLOOK_EXTENT = (4.0, 16.0, 47.0, 56.0)
OUTLOOK_TZ = ZoneInfo("Europe/Berlin")
OUTLOOK_METRICS = (
    "Overall risk", "Tornado", "Hail", "Wind", "STP", "SCP",
    "Precip chance", "Total precip", "Rainfall", "High temp", "Low temp",
    "Wind max", "UV index",
)
WEATHER_METRICS = {
    "Precip chance": ("precipitation_probability_max_percent", 0.0, 100.0),
    "Total precip": ("precipitation_sum_mm", 0.0, 30.0),
    "Rainfall": ("rain_sum_mm", 0.0, 30.0),
    "High temp": ("temperature_max_c", -20.0, 40.0),
    "Low temp": ("temperature_min_c", -30.0, 30.0),
    "Wind max": ("wind_speed_max_kmh", 0.0, 100.0),
    "UV index": ("uv_index_max", 0.0, 12.0),
}
OUTLOOK_COLORS = ("#78c679", "#f4e842", "#f6a13a", "#e95d45", "#d43b9b", "#8c42bd")

try:
    SUPABASE = SupabaseClient(SupabaseConfig.from_environment())
    SUPABASE_ERROR = None
except SupabaseError as error:
    SUPABASE = None
    SUPABASE_ERROR = str(error)


STATE: dict[str, Any] = {
    "radar": None,
    "storm_update": StormUpdate(cells=(), timestamp=None),
    "rain_cells": (),
    "rain_tracker": RainCellTracker(),
    "status": "Starting StormChase data feeds...",
    "last_refresh": None,
    "error": None,
    "supabase": SUPABASE,
    "supabase_error": SUPABASE_ERROR,
    "auth_user": None,
    "is_admin": False,
    "reports": (),
    "warnings": (),
    "dwd_warning_features": (),
    "outlook": [],
    "general_weather": [],
    "outlook_issued_at": None,
    "outlook_error": None,
    "outlook_loading": False,
    "outlook_day": 0,
    "outlook_metric": "Overall risk",
    "selected_cell": None,
    "selected_location": None,
    "warning_polygon": [],
    "draft_polygon": None,
    "velocity_radar": None,
    "velocity_site": None,
    "rotations": (),
    "lightning": {},
    "lightning_status": "Blitzortung lightning: connecting",
    "case_analysis": CaseAnalysisStore(),
    "measurement_enabled": False,
    "measurement_points": [],
    "measurement_status": "Click two map points to measure distance.",
    "radar_replay_frames": (),
    "radar_replay_index": None,
    "refreshing": False,
}


_OVERLAY_CACHE: dict[tuple[int, str], tuple[RadarFrame, str]] = {}


def radar_overlay(frame: RadarFrame, product: str = "Reflectivity") -> str:
    """Render each frame/product once; the PNG is reused by every redraw and client."""
    key = (id(frame), product)
    cached = _OVERLAY_CACHE.get(key)
    if cached is not None:
        return cached[1]
    result = _render_radar_overlay(frame, product)
    _OVERLAY_CACHE[key] = (frame, result)  # keeps frame alive so id() stays unique
    while len(_OVERLAY_CACHE) > 4:
        _OVERLAY_CACHE.pop(next(iter(_OVERLAY_CACHE)))
    return result


def _render_radar_overlay(frame: RadarFrame, product: str = "Reflectivity") -> str:
    values = frame.geographic_values
    west, east, south, north = frame.extent
    figure, axis = plt.subplots(figsize=(10, 8), dpi=120)
    figure.patch.set_alpha(0)
    axis.set_position((0, 0, 1, 1))
    masked = np.ma.masked_where(~np.isfinite(values), values)
    axis.imshow(
        masked,
        extent=(west, east, south, north),
        origin="upper",
        cmap="coolwarm" if product == "Velocity" else "nipy_spectral",
        vmin=-40 if product == "Velocity" else -10,
        vmax=40 if product == "Velocity" else 70,
        alpha=0.72,
        aspect="auto",
        interpolation="bilinear",
    )
    axis.set_axis_off()
    buffer = io.BytesIO()
    figure.savefig(buffer, format="png", transparent=True, bbox_inches="tight", pad_inches=0)
    plt.close(figure)
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


async def refresh_data() -> None:
    if STATE["refreshing"]:
        return
    STATE["refreshing"] = True
    try:
        await _refresh_data_once()
    finally:
        STATE["refreshing"] = False


async def _refresh_data_once() -> None:
    STATE["status"] = "Refreshing radar and storm tracking..."
    if _refs():
        _refs()["status"].set_text(
            STATE["status"] + f"  ·  {STATE['lightning_status']}"
        )

    radar_result: RadarFrame | None = None
    storm_result: StormUpdate | None = None
    errors: list[str] = []

    try:
        radar_result = await asyncio.to_thread(fetch_latest_radar)
    except Exception as error:
        LOGGER.exception("DWD reflectivity fetch failed")
        errors.append(f"DWD reflectivity: {type(error).__name__}: {error}")

    try:
        supabase = STATE["supabase"]
        storm_result = None
        if supabase is not None and supabase.current_user is not None:
            storm_result = await asyncio.to_thread(supabase.latest_storm_update)
        if storm_result is None:
            storm_result = await asyncio.to_thread(fetch_latest_storm_cells)
    except Exception as error:
        LOGGER.exception("KONRAD3D fetch failed")
        errors.append(f"KONRAD3D: {type(error).__name__}: {error}")

    try:
        if STATE["supabase"] is not None:
            STATE["warnings"] = await asyncio.to_thread(
                STATE["supabase"].active_community_warnings
            )
    except Exception as error:
        LOGGER.exception("Community warnings fetch failed")
        errors.append(f"Community warnings: {type(error).__name__}: {error}")

    LOGGER.info("MEM after fetching radar + KONRAD3D: %.0f MB", _rss_mb())
    if radar_result is not None:
        STATE["radar"] = radar_result
        try:
            if os.environ.get("STORMCHASE_DISABLE_RAIN_ECHOES") == "1":
                LOGGER.info("Rain-echo detection disabled by STORMCHASE_DISABLE_RAIN_ECHOES")
            else:
                LOGGER.info("MEM before rain-echo detection: %.0f MB (grid %s)", _rss_mb(), radar_result.reflectivity.shape)
                detected = await asyncio.to_thread(detect_rain_cells, radar_result)
                LOGGER.info("MEM after rain-echo detection: %.0f MB", _rss_mb())
                STATE["rain_cells"] = STATE["rain_tracker"].update(
                    detected,
                    radar_result.timestamp,
                )
        except Exception as error:
            LOGGER.exception("Rain echo analysis failed")
            errors.append(f"Rain echo analysis: {type(error).__name__}: {error}")
    if storm_result is not None:
        STATE["storm_update"] = storm_result
        if storm_result.timestamp is not None:
            await asyncio.to_thread(
                STATE["case_analysis"].record_cells,
                storm_result.cells,
                storm_result.timestamp,
            )
    if _refs() and _refs()["mode"].value == "Live map" and _refs()["product"].value == "Velocity":
        try:
            await load_velocity_radar()
        except Exception as error:
            LOGGER.exception("DWD velocity fetch failed")
            errors.append(f"DWD velocity: {type(error).__name__}: {error}")

    STATE["last_refresh"] = datetime.now(timezone.utc)
    STATE["error"] = "; ".join(errors) if errors else None
    radar_time = (
        radar_result.timestamp.strftime("%H:%M UTC")
        if radar_result is not None and radar_result.timestamp is not None
        else "unavailable"
    )
    storm_count = len(STATE["storm_update"].cells)
    rain_count = len(STATE["rain_cells"])
    STATE["status"] = (
        f"Radar {radar_time}  ·  {storm_count} storm cells  ·  "
        f"{rain_count} rain echoes"
    )
    try:
        import resource  # Linux/macOS only
        peak_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    except Exception:
        peak_mb = -1.0
    LOGGER.info("Refresh done: %s | errors=%s | peak RSS %.0f MB", STATE["status"], errors or "none", peak_mb)
    LOGGER.info("MEM before drawing map: %.0f MB", _rss_mb())
    await update_web_ui()
    ui.notify(
        "Data refresh complete" if not errors else "Refresh completed with errors",
        type="warning" if errors else "positive",
    )


def format_timestamp(value: datetime | None) -> str:
    if value is None:
        return "Unknown"
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone().strftime("%d %b %Y · %H:%M %Z")


def _outlook_points() -> list[tuple[float, float]]:
    west, east, south, north = OUTLOOK_EXTENT

    def axis(start: float, end: float, spacing: float = 0.4) -> list[float]:
        values = [start + index * spacing for index in range(int((end - start) / spacing) + 1)]
        if values[-1] < end:
            values.append(end)
        return values

    return [
        (latitude, longitude)
        for latitude in axis(south, north)
        for longitude in axis(west, east)
    ]


def _load_outlook_grid(
    supabase: SupabaseClient | None,
    use_shared: bool,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], datetime]:
    from weather_api import (
        OPTIONAL_STORMANALYZER_HOURLY_FIELDS,
        STORMANALYZER_HOURLY_FIELDS,
        _validate_hourly,
        get_germany_grid_weather,
    )

    points = _outlook_points()
    now = datetime.now(OUTLOOK_TZ)
    cached = supabase.daily_outlook_grid(now.date()) if supabase and use_shared else None
    general_grid = None
    if supabase:
        try:
            general_grid = supabase.daily_general_weather_grid(now.date())
        except SupabaseError as error:
            print(f"[Web outlook] General-weather grid unavailable: {error}", flush=True)

    if cached is None:
        weather = get_germany_grid_weather(points)
        issued_at = now
        issue_time = now.replace(hour=0, minute=0, second=0, microsecond=0)
    else:
        weather = cached["grid"]
        issued_at = cached["issued_at"].astimezone(OUTLOOK_TZ)
        issue_time = issued_at

    required = [
        field for field in STORMANALYZER_HOURLY_FIELDS.split(",")
        if field not in OPTIONAL_STORMANALYZER_HOURLY_FIELDS
    ]
    try:
        if len(weather) != len(points):
            raise RuntimeError(
                f"Expected {len(points)} ICON-D2 profiles, received {len(weather)}."
            )
        for location in weather:
            hourly = location.get("icon_d2")
            if not isinstance(hourly, dict):
                raise RuntimeError("The daily outlook is missing ICON-D2 hourly data.")
            _validate_hourly(hourly, required)
            elevation = float(hourly["surface_elevation_m"])
            if not math.isfinite(elevation):
                raise RuntimeError("The daily outlook contains invalid surface elevation.")
    except (RuntimeError, KeyError, TypeError, ValueError):
        if cached is None:
            raise
        weather = get_germany_grid_weather(points)
        issued_at = now
        issue_time = now.replace(hour=0, minute=0, second=0, microsecond=0)

    entries: list[dict[str, Any]] = []
    general_entries: list[dict[str, Any]] = []
    for index, ((latitude, longitude), location) in enumerate(zip(points, weather)):
        hourly = location["icon_d2"]
        for day in range(2):
            target_date = now.date() + timedelta(days=day)
            result = calculate_best_day_window(hourly, target_date, issue_time)
            local_weather = None
            if general_grid is not None and index < len(general_grid):
                point_weather = general_grid[index]
                forecast = next(
                    (
                        item for item in point_weather.get("days", [])
                        if isinstance(item, dict) and item.get("date") == target_date.isoformat()
                    ),
                    None,
                )
                if forecast is not None:
                    local_weather = dict(forecast)
                    local_weather["analysis"] = analyze_general_weather(
                        summarize_daily_outlook_environment(hourly, target_date.isoformat()),
                        local_weather,
                    )
                    general_entries.append({
                        "day": day,
                        "latitude": latitude,
                        "longitude": longitude,
                        "general_weather": local_weather,
                    })
            if result is not None:
                entries.append({
                    **result,
                    "day": day,
                    "latitude": latitude,
                    "longitude": longitude,
                    **({"general_weather": local_weather} if local_weather else {}),
                })
    return entries, general_entries, issued_at


def fetch_dwd_warning_features(extent: tuple[float, float, float, float]) -> tuple[dict[str, Any], ...]:
    west, east, south, north = extent
    parameters = urlencode({
        "service": "WFS",
        "version": "2.0.0",
        "request": "GetFeature",
        "typeNames": "dwd:Warnungen_Gemeinden_vereinigt",
        "outputFormat": "application/json",
        "srsName": "CRS:84",
        "bbox": f"{west:.8f},{south:.8f},{east:.8f},{north:.8f},CRS:84",
        "count": "2000",
    })
    with urlopen(f"{DWD_WARNING_WFS_URL}?{parameters}", timeout=30) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if payload.get("error"):
        raise RuntimeError(payload.get("message", "DWD warning query failed"))
    features = payload.get("features")
    if not isinstance(features, list):
        raise RuntimeError("DWD warning query returned no feature collection.")
    validated = []
    for feature in features:
        if not isinstance(feature, dict):
            continue
        properties = feature.get("properties")
        geometry = feature.get("geometry")
        if not isinstance(properties, dict) or not isinstance(geometry, dict):
            raise RuntimeError("DWD warning feature is missing properties or geometry.")
        try:
            color_values = [int(value) for value in properties["EC_AREA_COLOR"].split()]
        except (KeyError, AttributeError, TypeError, ValueError) as error:
            raise RuntimeError("DWD warning has an invalid area color.") from error
        if len(color_values) != 3 or any(not 0 <= value <= 255 for value in color_values):
            raise RuntimeError("DWD warning has an invalid area color.")
        if geometry.get("type") not in {"Polygon", "MultiPolygon"}:
            raise RuntimeError(f"Unsupported DWD warning geometry: {geometry.get('type')!r}.")
        properties["_web_color"] = "#" + "".join(f"{value:02x}" for value in color_values)
        validated.append(feature)
    return tuple(validated)


def fetch_dwd_warning_at(latitude: float, longitude: float) -> list[dict[str, Any]]:
    delta = 0.00001
    parameters = urlencode({
        "service": "WFS",
        "version": "2.0.0",
        "request": "GetFeature",
        "typeNames": "dwd:Warnungen_Gemeinden",
        "outputFormat": "application/json",
        "srsName": "CRS:84",
        "bbox": (
            f"{longitude - delta:.6f},{latitude - delta:.6f},"
            f"{longitude + delta:.6f},{latitude + delta:.6f},CRS:84"
        ),
    })
    with urlopen(f"{DWD_WARNING_WFS_URL}?{parameters}", timeout=15) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if payload.get("error"):
        raise RuntimeError(payload.get("message", "DWD warning query failed"))
    return [
        feature.get("properties", {})
        for feature in payload.get("features", [])
        if isinstance(feature, dict)
    ]


@ui.page("/")
def page() -> None:
    ui.add_head_html(
        """
        <style>
        :root {
            --bg: #0b1116; --panel: #151f24; --panel2: #111a1f;
            --line: #26343a; --text: #f1f5f6; --muted: #97a5aa;
            --accent: #66c5ad;
        }
        body { margin: 0; background: var(--bg); color: var(--text);
               font-family: "Segoe UI", Arial, sans-serif; }
        .nicegui-content { padding: 0 !important; }
        .page-shell { min-height: 100vh; background: var(--bg); }
        .topbar { height: 72px; border-bottom: 1px solid var(--line);
                  display:flex; align-items:center; padding:0 24px;
                  background:rgba(11,17,22,.96); }
        .brand { font-size:22px; font-weight:800; letter-spacing:3px; }
        .brand-accent { color: var(--accent); }
        .status-pill { color:var(--muted); font-size:12px; }
        .content-grid { display:grid; grid-template-columns:250px minmax(0,1fr);
                        gap:14px; min-height:calc(100vh - 72px); padding:14px; box-sizing:border-box; }
        .sidebar, .map-panel { background:var(--panel); border:1px solid var(--line);
                                border-radius:14px; overflow:hidden; }
        .sidebar { padding:14px; overflow-y:auto; }
        .map-panel { display:flex; flex-direction:column; min-width:0; min-height:calc(100vh - 100px); }
        .toolbar { height:56px; display:flex; align-items:center; gap:8px;
                   padding:8px 12px; border-bottom:1px solid var(--line); }
        .leaflet-map { flex:1; min-height:520px; }
        .section-title { color:var(--accent); font-size:11px; font-weight:800;
                         letter-spacing:1.5px; margin:18px 0 8px; }
        .detail-card { background:var(--panel2); border:1px solid var(--line);
                       border-radius:9px; padding:10px; color:var(--muted); }
        .q-field__control { background:#10191e !important; color:white !important; }
        .q-field__native, .q-field__label { color:#dce5e7 !important; }
        .nicegui-button { text-transform:none; }
        .admin-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(210px,1fr)); gap:8px; }
        .warning-banner { background:#52251f; border:1px solid #e95d45; }
        @media (max-width: 820px) {
          .content-grid { grid-template-columns:1fr; height:auto; }
          .sidebar { max-height:none; }
          .map-panel { min-height:80vh; }
          .leaflet-map { min-height:55vh; }
        }
        </style>
        """
    )

    ui.colors(primary="#66c5ad", secondary="#97a5aa", accent="#66c5ad")

    with ui.element("div").classes("page-shell"):
        with ui.element("div").classes("topbar"):
            ui.label("STORM").classes("brand")
            ui.label("CHASE").classes("brand brand-accent").style("margin-left:5px")
            ui.space()
            status = ui.label().classes("status-pill")
            auth_label = ui.label("Set a report username").classes("status-pill")
            username_button = ui.button("Set username", icon="person").props('flat color="primary"')
            ui.button("Refresh data", icon="refresh", on_click=refresh_data).props(
                'flat color="primary"'
            )

        with ui.element("div").classes("content-grid"):
            with ui.element("aside").classes("sidebar"):
                ui.label("LOCATION").classes("section-title")
                ui.label("Use browser location or enter coordinates.").classes("text-sm").style(
                    "color:var(--muted)"
                )
                lat = ui.number("Latitude", value=51.5, format="%.4f")
                lon = ui.number("Longitude", value=10.2, format="%.4f")
                ui.button("Use browser location", icon="gps_fixed", on_click=use_browser_location).classes(
                    "w-full"
                ).props('flat color="primary"')

                def center_location() -> None:
                    if lat.value is not None and lon.value is not None:
                        if not -90 <= float(lat.value) <= 90 or not -180 <= float(lon.value) <= 180:
                            ui.notify("Enter valid latitude and longitude.", type="negative")
                            return
                        map_widget.set_center((float(lat.value), float(lon.value)))
                        map_widget.set_zoom(8)
                        STATE["selected_location"] = (float(lat.value), float(lon.value))
                        if map_mode.value == "StormAnalyzer outlook":
                            show_outlook_point(float(lat.value), float(lon.value))

                ui.button("Set map location", icon="my_location", on_click=center_location).classes(
                    "w-full"
                ).props('color="primary"')
                measurement_status = ui.label(STATE["measurement_status"]).classes("status-pill")
                measure_button = ui.button(
                    "Measure distance", icon="straighten", on_click=toggle_measurement
                ).classes("w-full").props("flat")

                ui.label("STORM CELLS").classes("section-title")
                storm_list = ui.column().classes("w-full gap-2")
                ui.label("RAIN ECHOES").classes("section-title")
                rain_list = ui.column().classes("w-full gap-2")
                selected_detail = ui.column().classes("detail-card w-full")
                report_button = ui.button(
                    "File report for selected cell", icon="campaign", on_click=file_report
                ).classes("w-full").props("disable")
                copy_button = ui.button(
                    "Copy cell summary", icon="content_copy", on_click=copy_cell_summary
                ).classes("w-full").props("disable")
                ui.label("DATA STATUS").classes("section-title")
                status_card = ui.column().classes("detail-card w-full")

            with ui.element("main").classes("map-panel"):
                with ui.element("div").classes("toolbar"):
                    map_mode = ui.select(
                        ["Live map", "DWD warning map", "StormAnalyzer outlook"],
                        value="Live map",
                        label="Map mode",
                    ).props("dense")
                    radar_product = ui.select(
                        ["Reflectivity", "Velocity"], value="Reflectivity", label="Radar product"
                    ).props("dense")
                    outlook_day = ui.select([                    "Day 1", "Day 2"], value="Day 1", label="Forecast day").props("dense")
                    outlook_metric = ui.select(
                        list(OUTLOOK_METRICS), value="Overall risk", label="Outlook layer"
                    ).props("dense")
                    outlook_load = ui.button("Load map", icon="cloud_download").props('color="primary"')
                    replay_button = ui.button("Replay last hour", icon="history", on_click=load_radar_replay).props(
                        "flat color=primary"
                    )
                    replay_slider = ui.slider(min=0, max=11, value=11, step=1).classes("w-32")
                    ui.space()
                    ui.button("Germany", icon="zoom_out_map", on_click=lambda: (
                        map_widget.set_center((51.1, 10.0)),
                        map_widget.set_zoom(6),
                    )).props('flat color="primary"')

                map_widget = ui.leaflet(
                    center=(51.1, 10.0),
                    zoom=6,
                    options={"zoomControl": True, "scrollWheelZoom": True},
                    draw_control={
                        "draw": {
                            "polygon": {"allowIntersection": False, "showArea": True},
                            "rectangle": False, "polyline": False, "circle": False,
                            "circlemarker": False, "marker": False,
                        },
                        "edit": False,
                    },
                ).classes("leaflet-map")
                map_widget.tile_layer(
                    url_template="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png",
                    options={"attribution": "© OpenStreetMap contributors", "maxZoom": 20},
                )

                with ui.tabs().classes("w-full") as tabs:
                    details_tab = ui.tab("Details")
                    community_tab = ui.tab("Community")
                    outlook_tab = ui.tab("Outlook analysis")
                    case_tab = ui.tab("Case analysis")
                    admin_tab = ui.tab("Admin")
                    diagnostics_tab = ui.tab("Data status")
                with ui.tab_panels(tabs, value=details_tab).classes("w-full"):
                    with ui.tab_panel(details_tab):
                        details_text = ui.label("Select a storm cell or map point.").classes(
                            "detail-card w-full whitespace-pre-wrap"
                        )
                    with ui.tab_panel(community_tab):
                        with ui.row().classes("items-center"):
                            ui.label("Community reports").classes("text-lg")
                            ui.button("Refresh reports", icon="refresh", on_click=refresh_reports).props(
                                "flat color=primary"
                            )
                        community_status = ui.label().classes("status-pill")
                        report_list = ui.column().classes("w-full gap-2")
                        ui.label(
                            "Reports are user-submitted and should be treated as unverified "
                            "until corroborated."
                        ).classes("status-pill")
                    with ui.tab_panel(outlook_tab):
                        outlook_location_status = ui.label(
                            "Choose a location on the map or enter coordinates."
                        ).classes("status-pill")
                        outlook_summary = ui.label(
                            "Load the two-day ICON-D2 outlook to calculate the nearest grid point."
                        ).classes("detail-card w-full whitespace-pre-wrap")
                        weather_summary = ui.label(
                            "General-weather guidance is shown when a published daily grid is available."
                        ).classes("detail-card w-full whitespace-pre-wrap")
                        with ui.expansion("Manual storm-risk calculation", icon="calculate").classes("w-full"):
                            manual_inputs: dict[str, Any] = {}
                            manual_fields = (
                                ("cape", "CAPE (J/kg)", "2000"), ("cin", "CIN (J/kg)", "-50"),
                                ("dcape", "DCAPE (J/kg)", "0"), ("temperature", "Temperature °C", "30"),
                                ("dewpoint", "Dewpoint °C", "18"), ("humidity", "Humidity %", "70"),
                                ("precipitation", "Precipitation mm/h", "0"),
                                ("wind_speed", "Surface wind km/h", "15"),
                                ("srh", "Full-profile SRH", "150"), ("high_shear", "Deep shear kt", "35"),
                                ("low_shear", "Low-level shear kt", "20"), ("lapse", "Lapse °C/km", "6.5"),
                                ("lcl", "LCL m", "1000"), ("srh_0_1km", "0–1 km SRH", "300"),
                                ("srh_0_3km", "0–3 km SRH", "400"),
                                ("srh_efficiency", "SRH efficiency", "1.0"),
                                ("shear_0_500m", "0–500 m shear m/s", "15"),
                                ("critical_angle", "Critical angle °", "90"),
                                ("low_level_lapse", "0–2 km lapse °C/km", "7.5"),
                                ("cape_0_3km", "0–3 km CAPE", "150"),
                                ("lfc", "LFC m (6000 if none)", "500"), ("mlcape", "Mixed-layer CAPE", "1500"),
                                ("mllcl", "Mixed-layer LCL m", "800"), ("mlcin", "Mixed-layer CIN", "-50"),
                                ("mucape", "Most-unstable CAPE", "1500"), ("effective_srh", "Effective SRH", "150"),
                                ("effective_bwd", "Effective wind difference m/s", "20"),
                                ("effective_base_height", "Effective inflow base m", "0"),
                            )
                            with ui.element("div").classes("admin-grid"):
                                for key, label, default in manual_fields:
                                    manual_inputs[key] = ui.number(label, value=float(default))
                            manual_result = ui.label().classes("detail-card w-full whitespace-pre-wrap")

                            def run_manual_analysis() -> None:
                                try:
                                    result = calculate_manual_storm({
                                        key: float(field.value) for key, field in manual_inputs.items()
                                    })
                                except (TypeError, ValueError) as error:
                                    manual_result.set_text(f"Calculation error: {error}")
                                    return
                                threats = ", ".join(result["threats"]) or "No specific severe-weather threats indicated"
                                manual_result.set_text(
                                    f"Manual result · {result['risk']}/100 · {result['category']} · {result['storm_type']}\n"
                                    f"Tornado {result['tornado']}/80 · Hail {result['hail']}/80 · "
                                    f"Wind {result['wind']}/80 · Supercell {result['supercell']}/20\n"
                                    f"STP {result['stp']:.2f} · SCP {result['scp']:.2f}\nThreats: {threats}\n"
                                    + "\n".join(result["criticism"])
                                )

                            ui.button("Calculate manual risk", icon="analytics", on_click=run_manual_analysis).props(
                                'color="primary"'
                            )
                    with ui.tab_panel(case_tab):
                        case_text = ui.label(
                            "Select a KONRAD3D cell to inspect local case evolution and forecast verification."
                        ).classes("detail-card w-full whitespace-pre-wrap")
                    with ui.tab_panel(admin_tab):
                        admin_status = ui.label("Administrator authorization required.").classes("status-pill")
                        with ui.card().classes("w-full"):
                            ui.label("Issue unofficial community warning").classes("text-lg")
                            ui.label(
                                "Draw a polygon with the map toolbar before publishing. This is not an official DWD/NWS warning."
                            ).classes("status-pill")
                            with ui.element("div").classes("admin-grid"):
                                warning_category = ui.select(
                                    WARNING_CATEGORY_LABELS,
                                    value="damaging_wind", label="Hazard"
                                )
                                warning_level = ui.select([1, 2, 3], value=1, label="Level")
                                warning_hours = ui.number("Valid for hours (max 72)", value=3, min=1, max=72)
                                warning_headline = ui.input("Headline").props("maxlength=120")
                                warning_description = ui.textarea("Details / evidence").props("maxlength=2000")
                                catastrophic_confirm = ui.checkbox(
                                    "Confirmed strong tornado impacting populated area"
                                )
                            warning_tier_info = ui.label().classes("status-pill")
                            warning_polygon_status = ui.label("Draw at least 3 ordered boundary points.").classes(
                                "status-pill"
                            )
                            with ui.row():
                                ui.button("Clear polygon", on_click=clear_warning_polygon).props("flat")
                                publish_warning_button = ui.button(
                                    "Publish warning", icon="campaign", on_click=publish_warning
                                ).props('color="negative"')
                        with ui.card().classes("w-full"):
                            ui.label("Active community warnings").classes("text-lg")
                            active_warning_select = ui.select({}, label="Active warning").classes("w-full")
                            cancel_warning_button = ui.button(
                                "Cancel selected warning", icon="cancel", on_click=cancel_warning
                            ).props(
                                'color="negative"'
                            )
                        with ui.card().classes("w-full"):
                            ui.label("Community report review").classes("text-lg")
                            admin_report_select = ui.select({}, label="Report to review").classes("w-full")
                            with ui.row().classes("w-full"):
                                review_status = ui.select(
                                    ["unverified", "under_review", "corroborated", "rejected"],
                                    value="unverified", label="Verification"
                                )
                                review_note = ui.input("Moderator note").props("maxlength=500").classes("grow")
                            moderate_report_button = ui.button(
                                "Save review", icon="save", on_click=moderate_report
                            ).props(
                                'color="primary"'
                            )
                    with ui.tab_panel(diagnostics_tab):
                        diagnostics_text = ui.label().classes("detail-card w-full whitespace-pre-wrap")

    refs = {
        "status": status, "auth_label": auth_label, "username_button": username_button,
        "map": map_widget, "mode": map_mode, "product": radar_product, "day": outlook_day,
        "metric": outlook_metric, "outlook_load": outlook_load, "storm_list": storm_list,
        "rain_list": rain_list, "status_card": status_card, "selected_detail": selected_detail,
        "details_text": details_text, "report_button": report_button, "community_status": community_status,
        "report_list": report_list, "outlook_status": outlook_location_status,
        "outlook_summary": outlook_summary, "weather_summary": weather_summary,
        "manual_inputs": manual_inputs, "manual_result": manual_result, "admin_status": admin_status,
        "warning_category": warning_category, "warning_level": warning_level,
        "warning_hours": warning_hours, "warning_headline": warning_headline,
        "warning_description": warning_description, "catastrophic_confirm": catastrophic_confirm,
        "warning_tier_info": warning_tier_info, "warning_polygon_status": warning_polygon_status,
        "publish_warning_button": publish_warning_button, "active_warning_select": active_warning_select,
        "admin_report_select": admin_report_select, "review_status": review_status,
        "review_note": review_note, "diagnostics_text": diagnostics_text, "latitude": lat, "longitude": lon,
        "cancel_warning_button": cancel_warning_button, "moderate_report_button": moderate_report_button,
        "measurement_status": measurement_status, "measure_button": measure_button,
        "copy_button": copy_button, "case_text": case_text,
        "replay_button": replay_button, "replay_slider": replay_slider,
        "overlays": [],
    }
    refs_by_client = globals().setdefault("_web_refs", {})
    client = context.client
    refs_by_client[client.id] = refs
    client_id = client.id
    client.on_disconnect(
        lambda: globals().get("_web_refs", {}).pop(client_id, None)
    )
    radar_product.bind_visibility_from(map_mode, target_name="value", value="Live map")
    outlook_day.bind_visibility_from(
        map_mode, target_name="value", value="StormAnalyzer outlook"
    )
    outlook_metric.bind_visibility_from(
        map_mode, target_name="value", value="StormAnalyzer outlook"
    )
    outlook_load.bind_visibility_from(
        map_mode, target_name="value", value="StormAnalyzer outlook"
    )
    map_mode.on_value_change(lambda _: change_map_mode())
    radar_product.on_value_change(lambda _: select_radar_product())
    replay_slider.on_value_change(lambda event: set_radar_replay_frame(event.value))
    outlook_day.on_value_change(lambda _: outlook_selection_changed())
    outlook_metric.on_value_change(lambda _: outlook_selection_changed())
    outlook_load.on_click(load_outlook)
    username_button.on_click(open_username_dialog)
    warning_category.on_value_change(lambda _: update_warning_tier_info())
    warning_level.on_value_change(lambda _: update_warning_tier_info())
    map_widget.on("map-click", handle_map_click, ["latlng"])
    map_widget.on("draw:created", handle_polygon_drawn)
    update_warning_tier_info()
    update_auth_ui()
    ui.timer(0.5, restore_auth_session, once=True)
    ui.timer(0.8, refresh_data, once=True)
    ui.timer(300.0, refresh_data)
    ui.timer(15.0, refresh_lightning)


async def update_web_ui() -> None:
    refs = _refs()
    if not refs:
        return

    refs["status"].set_text(
        STATE["status"]
        + f"  ·  {STATE['lightning_status']}"
        + (
            f"  ·  Error: {STATE['error']}"
            if STATE["error"]
            else ""
        )
    )

    refs["status_card"].clear()
    with refs["status_card"]:
        ui.label("Last refresh").classes("text-xs")
        ui.label(format_timestamp(STATE["last_refresh"])).classes("text-sm")
        ui.label("Radar").classes("text-xs").style("margin-top:8px")
        ui.label(format_timestamp(STATE["radar"].timestamp if STATE["radar"] else None)).classes(
            "text-sm"
        )
        ui.label("KONRAD3D").classes("text-xs").style("margin-top:8px")
        ui.label(format_timestamp(STATE["storm_update"].timestamp)).classes("text-sm")
        if STATE["error"]:
            ui.label(STATE["error"]).classes("text-xs text-red-300").style("margin-top:8px")

    refs["storm_list"].clear()
    for index, cell in enumerate(STATE["storm_update"].cells[:20], start=1):
        with refs["storm_list"]:
            with ui.button(
                on_click=lambda selected=cell: select_cell(selected)
            ).props("flat").classes("detail-card w-full text-left"):
                ui.label(f"{index:02d}  {cell.identifier}").classes("text-sm").style(
                    "color:#f1f5f6"
                )
                ui.label(
                    f"{cell.latitude:.3f}, {cell.longitude:.3f}"
                    + (f"  ·  {cell.reflectivity_dbz:.1f} dBZ" if cell.reflectivity_dbz is not None else "")
                ).classes("text-xs")
                ui.label(cell.severity or "Severity unavailable").classes("text-xs")

    refs["rain_list"].clear()
    for index, rain in enumerate(STATE["rain_cells"][:20], start=1):
        with refs["rain_list"]:
            with ui.button(
                on_click=lambda selected=rain: select_cell(selected)
            ).props("flat").classes("detail-card w-full text-left"):
                ui.label(f"{index:02d}  {rain.identifier}").classes("text-sm").style(
                    "color:#f1f5f6"
                )
                ui.label(
                    f"{rain.latitude:.3f}, {rain.longitude:.3f}"
                    f"  ·  {rain.max_reflectivity_dbz:.1f} dBZ"
                ).classes("text-xs")

    refs["details_text"].set_text(
        "Select a storm cell, rain echo, or map point to inspect it."
        if STATE["selected_cell"] is None
        else cell_summary(STATE["selected_cell"])
    )
    selected = STATE["selected_cell"]
    refs["report_button"].enable() if selected is not None and hasattr(selected, "severity") and STATE["auth_user"] else refs["report_button"].disable()
    render_reports()
    render_admin_lists()
    render_map()
    render_outlook_point()
    refs["diagnostics_text"].set_text(
        f"Last update: {format_timestamp(STATE['last_refresh'])}\n"
        f"Reflectivity: {format_timestamp(STATE['radar'].timestamp if STATE['radar'] else None)}\n"
        f"KONRAD3D: {format_timestamp(STATE['storm_update'].timestamp)}\n"
        f"Storm cells: {len(STATE['storm_update'].cells)}\n"
        f"Rain echoes: {len(STATE['rain_cells'])}\n"
        f"Active community warnings: {len(STATE['warnings'])}\n"
        f"ICON-D2 outlook: {format_timestamp(STATE['outlook_issued_at'])}\n"
        f"Supabase: {'configured' if STATE['supabase'] else STATE['supabase_error'] or 'unavailable'}"
    )

    update_auth_ui()
    update_warning_tier_info()
    refs["outlook_load"].set_text(
        "Loading..." if STATE["outlook_loading"] else
        "Retry load" if STATE["outlook_error"] else
        "Refresh map" if STATE["outlook_issued_at"] else "Load map"
    )
    refs["replay_button"].set_visibility(refs["mode"].value == "Live map")
    refs["replay_slider"].set_visibility(
        refs["mode"].value == "Live map" and bool(STATE["radar_replay_frames"])
    )
    if refs["mode"].value == "Live map":
        refs["replay_slider"].props(f"max={max(0, len(STATE['radar_replay_frames']) - 1)}")
        refs["replay_slider"].set_value(
            STATE["radar_replay_index"]
            if STATE["radar_replay_index"] is not None else 0
        )
    refs["measurement_status"].set_text(STATE["measurement_status"])
    refs["copy_button"].enable() if STATE["selected_cell"] is not None else refs["copy_button"].disable()
    render_case_analysis()


def _refs() -> dict[str, Any]:
    try:
        client_id = context.client.id
    except RuntimeError:
        return {}
    return globals().get("_web_refs", {}).get(client_id, {})


def _add_polygon(
    map_widget: Any,
    coordinates: list,
    color: str,
    fill: bool = True,
    tooltip: str | None = None,
) -> None:
    points = [[float(point[1]), float(point[0])] for point in coordinates if len(point) >= 2]
    if len(points) < 3:
        return
    layer = map_widget.generic_layer(
        name="polygon",
        args=[points, {
            "color": color,
            "weight": 2,
            "fillColor": color,
            "fillOpacity": 0.18 if fill else 0,
        }],
    )
    if tooltip:
        layer.run_method("bindTooltip", html.escape(tooltip))
    _refs()["overlays"].append(layer)


def _draw_geometry(
    map_widget: Any,
    geometry: dict[str, Any],
    color: str,
    tooltip: str | None = None,
) -> None:
    geometry_type = geometry.get("type")
    coordinates = geometry.get("coordinates")
    if geometry_type == "Polygon":
        if coordinates:
            _add_polygon(map_widget, coordinates[0], color, tooltip=tooltip)
    elif geometry_type == "MultiPolygon":
        for polygon in coordinates or []:
            if polygon:
                _add_polygon(map_widget, polygon[0], color, tooltip=tooltip)
    else:
        raise RuntimeError(f"Unsupported map polygon geometry: {geometry_type!r}.")


def render_map() -> None:
    refs = _refs()
    map_widget = refs.get("map")
    if map_widget is None:
        return
    for layer in refs["overlays"][:]:
        try:
            map_widget.remove_layer(layer)
        except ValueError:
            pass
    refs["overlays"].clear()
    mode = refs["mode"].value

    radar_frame = (
        STATE["velocity_radar"]
        if refs["product"].value == "Velocity"
        else (
            STATE["radar_replay_frames"][STATE["radar_replay_index"]]
            if STATE["radar_replay_index"] is not None
            and STATE["radar_replay_frames"]
            else STATE["radar"]
        )
    )
    if mode == "Live map" and radar_frame is not None:
        frame = radar_frame
        west, east, south, north = frame.extent
        refs["overlays"].append(
            map_widget.image_overlay(
                url=radar_overlay(frame, refs["product"].value),
                bounds=[[south, west], [north, east]],
                options={"opacity": 0.72},
            )
        )
        if refs["product"].value == "Velocity" and STATE["velocity_site"] is not None:
            site = STATE["velocity_site"]
            circle = map_widget.generic_layer(
                name="circle",
                args=[(site.latitude, site.longitude), {
                    "radius": site.max_range_km * 1000,
                    "color": "#ffffff",
                    "fill": False,
                    "weight": 1,
                    "dashArray": "5, 6",
                }],
            )
            circle.run_method("bindTooltip", f"{site.name} · {site.max_range_km:.0f} km range")
            refs["overlays"].append(circle)
            for detection in STATE["rotations"]:
                marker = map_widget.marker(
                    latlng=(detection.latitude, detection.longitude),
                    options={"title": "DWD mesocyclone detection"},
                )
                marker.run_method(
                    "bindTooltip",
                    f"DWD mesocyclone level {detection.level} · "
                    f"{detection.base_km or 0:.1f}–{detection.top_km or 0:.1f} km AGL",
                )
                refs["overlays"].append(marker)
    if mode in {"Live map", "DWD warning map"}:
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=15)
        STATE["lightning"] = {
            identifier: strike
            for identifier, strike in STATE["lightning"].items()
            if strike.timestamp >= cutoff
        }
        for strike in STATE["lightning"].values():
            marker = map_widget.marker(
                latlng=(strike.latitude, strike.longitude),
                options={
                    "icon": {
                        "iconUrl": (
                            "data:image/svg+xml;charset=UTF-8,"
                            "%3Csvg xmlns='http://www.w3.org/2000/svg' width='22' height='22' "
                            "viewBox='0 0 22 22'%3E%3Cpath d='M11 1v20M1 11h20' "
                            "stroke='%23ffe45c' stroke-width='3'/%3E%3C/svg%3E"
                        ),
                        "iconSize": [18, 18],
                        "iconAnchor": [9, 9],
                    }
                },
            )
            marker.run_method(
                "bindTooltip",
                f"Lightning strike · {format_timestamp(strike.timestamp)}",
            )
            refs["overlays"].append(marker)

    if mode == "StormAnalyzer outlook":
        render_outlook_layer(map_widget)
    else:
        for cell in STATE["storm_update"].cells:
            marker = map_widget.marker(
                latlng=(cell.latitude, cell.longitude),
                options={"title": cell.identifier, "alt": "KONRAD3D storm cell"},
            )
            marker.run_method(
                "bindTooltip",
                f"{html.escape(cell.identifier)} · {html.escape(cell.severity or 'Convective cell')}"
                + (
                    f" · {cell.reflectivity_dbz:.1f} dBZ"
                    if cell.reflectivity_dbz is not None else ""
                )
            )
            refs["overlays"].append(marker)
        for rain in STATE["rain_cells"]:
            marker = map_widget.marker(
                latlng=(rain.latitude, rain.longitude),
                options={"title": rain.identifier, "alt": "Rain echo"},
            )
            marker.run_method(
                "bindTooltip",
                f"{html.escape(rain.identifier)} · {rain.max_reflectivity_dbz:.1f} dBZ rain echo"
            )
            refs["overlays"].append(marker)
        for warning in STATE["warnings"]:
            category = warning.get("category")
            try:
                color = WARNING_COLORS[category][int(warning["level"]) - 1]
                _draw_geometry(
                    map_widget,
                    {"type": "Polygon", "coordinates": [warning["polygon"]]},
                    color,
                    f"UNOFFICIAL · {warning.get('headline', 'Community warning')}",
                )
            except (KeyError, TypeError, ValueError, IndexError):
                continue
        if mode == "DWD warning map":
            for feature in STATE["dwd_warning_features"]:
                properties = feature.get("properties", {})
                color = properties["_web_color"]
                geometry = feature.get("geometry")
                if isinstance(geometry, dict):
                    properties = feature.get("properties", {})
                    _draw_geometry(
                        map_widget,
                        geometry,
                        color,
                        str(properties.get("EC_WARNTYPE") or properties.get("NAME") or "DWD warning"),
                    )

    selected_location = STATE["selected_location"]
    if selected_location:
        latitude, longitude = selected_location
        marker = map_widget.marker(
            latlng=(latitude, longitude),
            options={"title": "Selected location"},
        )
        marker.run_method("bindTooltip", f"Selected location · {latitude:.4f}, {longitude:.4f}")
        refs["overlays"].append(marker)

    draft = STATE["draft_polygon"]
    if draft and len(draft) >= 3:
        _add_polygon(map_widget, [[longitude, latitude] for longitude, latitude in draft], "#ffffff", False)


def _metric_value(entry: dict[str, Any], metric: str) -> tuple[float | None, float, float]:
    if metric in WEATHER_METRICS:
        key, low, high = WEATHER_METRICS[metric]
        weather = entry.get("general_weather")
        source = weather if isinstance(weather, dict) else {}
    else:
        key = {
            "Overall risk": "risk", "Tornado": "tornado", "Hail": "hail",
            "Wind": "wind", "STP": "stp", "SCP": "scp",
        }.get(metric, "risk")
        source = entry.get("environment", {}) if metric in {"STP", "SCP"} else entry
        low, high = (0.0, 10.0) if metric == "STP" else ((0.0, 25.0) if metric == "SCP" else (0.0, 100.0))
    try:
        value = float(source[key])
    except (KeyError, TypeError, ValueError):
        return None, low, high
    if not math.isfinite(value):
        return None, low, high
    return value, low, high


def render_outlook_layer(map_widget: Any) -> None:
    refs = _refs()
    day = int(refs["day"].value[-1]) - 1
    metric = refs["metric"].value
    source = STATE["general_weather"] if metric in WEATHER_METRICS else STATE["outlook"]
    entries = [item for item in source if item.get("day") == day]
    if not entries:
        return
    for entry in entries:
        value, low, high = _metric_value(entry, metric)
        if value is None:
            continue
        if value < low + (high - low) * 0.2:
            color = OUTLOOK_COLORS[0]
        else:
            fraction = (value - low) / max(high - low, 1e-9)
            color = OUTLOOK_COLORS[min(int(fraction * len(OUTLOOK_COLORS)), len(OUTLOOK_COLORS) - 1)]
        layer = map_widget.generic_layer(
            name="circleMarker",
            args=[(entry["latitude"], entry["longitude"]), {
                "radius": 9,
                "color": color,
                "fillColor": color,
                "fillOpacity": 0.72,
                "weight": 1,
            }],
        )
        layer.run_method(
            "bindTooltip",
            f"{metric}: {value:.1f} · {entry['latitude']:.2f}, {entry['longitude']:.2f}",
        )
        _refs()["overlays"].append(layer)


def cell_summary(cell: StormCell | RainCell) -> str:
    lines = [
        f"{cell.identifier}",
        f"Position: {cell.latitude:.4f}° N, {cell.longitude:.4f}° E",
    ]
    if isinstance(cell, StormCell):
        lines.append("Type: KONRAD3D convective cell")
        if cell.reflectivity_dbz is not None:
            lines.append(f"Reflectivity: {cell.reflectivity_dbz:.1f} dBZ")
        lines.append(f"Severity: {cell.severity or 'unavailable'}")
        lines.append(f"Observed: {format_timestamp(STATE['storm_update'].timestamp)}")
    else:
        lines.extend((
            "Type: 20–30 dBZ rain echo",
            f"Maximum reflectivity: {cell.max_reflectivity_dbz:.1f} dBZ",
            f"Area: {cell.area_pixels} radar pixels",
            f"Track points: {len(cell.track)}",
            "A reflectivity grouping, not a precipitation-rate product.",
        ))
    return "\n".join(lines)


def select_cell(cell: StormCell | RainCell) -> None:
    STATE["selected_cell"] = cell
    refs = _refs()
    refs["details_text"].set_text(cell_summary(cell))
    refs["report_button"].enable() if isinstance(cell, StormCell) and STATE["auth_user"] else refs["report_button"].disable()


async def handle_map_click(event: Any) -> None:
    coordinates = event.args.get("latlng", {})
    try:
        latitude = float(coordinates["lat"])
        longitude = float(coordinates["lng"])
    except (KeyError, TypeError, ValueError):
        return
    if STATE["measurement_enabled"]:
        STATE["measurement_points"].append((latitude, longitude))
        points = STATE["measurement_points"]
        if len(points) == 1:
            STATE["measurement_status"] = (
                f"Start: {latitude:.4f}, {longitude:.4f}. Click the second point."
            )
        else:
            distance = _distance_km(points[0], points[1])
            STATE["measurement_status"] = f"Great-circle distance: {distance:.1f} km"
            STATE["measurement_enabled"] = False
            STATE["measurement_points"] = []
        refs["measurement_status"].set_text(STATE["measurement_status"])
        return
    STATE["selected_location"] = (latitude, longitude)
    refs = _refs()
    refs["latitude"].value = latitude
    refs["longitude"].value = longitude
    if refs["mode"].value == "StormAnalyzer outlook":
        show_outlook_point(latitude, longitude)
    elif refs["mode"].value == "DWD warning map":
        refs["details_text"].set_text(f"Looking up DWD warnings at {latitude:.4f}, {longitude:.4f}…")
        try:
            warnings = await asyncio.to_thread(fetch_dwd_warning_at, latitude, longitude)
        except Exception as error:
            refs["details_text"].set_text(f"DWD warning lookup failed: {type(error).__name__}: {error}")
        else:
            refs["details_text"].set_text(format_dwd_warning_details(warnings, latitude, longitude))
    else:
        nearest = None
        nearest_distance = float("inf")
        for cell in (*STATE["storm_update"].cells, *STATE["rain_cells"]):
            distance = math.hypot(
                (cell.latitude - latitude) * 111.0,
                (cell.longitude - longitude) * 111.0 * math.cos(math.radians(latitude)),
            )
            if distance < nearest_distance:
                nearest, nearest_distance = cell, distance
        if nearest is not None and nearest_distance <= 25.0:
            select_cell(nearest)
        else:
            refs["details_text"].set_text(
                f"Selected location: {latitude:.4f}, {longitude:.4f}\n"
                + format_community_warning_details(latitude, longitude)
            )
    render_map()


def toggle_measurement() -> None:
    STATE["measurement_enabled"] = not STATE["measurement_enabled"]
    STATE["measurement_points"] = []
    STATE["measurement_status"] = (
        "Click two points on the map to measure distance."
        if STATE["measurement_enabled"] else "Distance measurement cancelled."
    )
    refs = _refs()
    refs["measure_button"].set_text(
        "Cancel measurement" if STATE["measurement_enabled"] else "Measure distance"
    )
    refs["measurement_status"].set_text(STATE["measurement_status"])


def _distance_km(first: tuple[float, float], second: tuple[float, float]) -> float:
    latitude1, longitude1 = map(math.radians, first)
    latitude2, longitude2 = map(math.radians, second)
    delta_latitude = latitude2 - latitude1
    delta_longitude = longitude2 - longitude1
    value = (
        math.sin(delta_latitude / 2) ** 2
        + math.cos(latitude1) * math.cos(latitude2)
        * math.sin(delta_longitude / 2) ** 2
    )
    return 2 * 6371.0 * math.asin(min(1.0, math.sqrt(value)))


async def use_browser_location() -> None:
    try:
        location = await ui.run_javascript(
            "new Promise((resolve, reject) => navigator.geolocation.getCurrentPosition("
            "p => resolve({latitude:p.coords.latitude,longitude:p.coords.longitude}), "
            "e => reject(e.message)))"
        )
        latitude = float(location["latitude"])
        longitude = float(location["longitude"])
    except Exception as error:
        ui.notify(
            f"Browser location unavailable: {error}. You can still enter coordinates manually.",
            type="warning",
        )
        return
    _refs()["latitude"].value = latitude
    _refs()["longitude"].value = longitude
    _refs()["map"].set_center((latitude, longitude))
    _refs()["map"].set_zoom(8)
    STATE["selected_location"] = (latitude, longitude)
    ui.notify("Browser location enabled for this session.", type="positive")
    if _refs()["mode"].value == "StormAnalyzer outlook":
        show_outlook_point(latitude, longitude)
    render_map()


async def copy_cell_summary() -> None:
    cell = STATE["selected_cell"]
    if cell is None:
        ui.notify("Select a storm cell or rain echo first.", type="warning")
        return
    summary = cell_summary(cell)
    try:
        await ui.run_javascript(f"navigator.clipboard.writeText({json.dumps(summary)})")
    except Exception as error:
        ui.notify(f"Could not copy the summary: {error}", type="negative")
    else:
        ui.notify(f"Copied {cell.identifier} summary.", type="positive")


async def load_radar_replay() -> None:
    end = datetime.now(timezone.utc)
    start = end - timedelta(hours=1)
    try:
        frames = await asyncio.to_thread(radar_playback, start, end)
    except Exception as error:
        ui.notify(f"Radar replay unavailable: {type(error).__name__}: {error}", type="negative")
        return
    if not frames:
        ui.notify("No reflectivity scans are available for the last hour.", type="warning")
        return
    STATE["radar_replay_frames"] = frames
    STATE["radar_replay_index"] = len(frames) - 1
    _refs()["replay_slider"].props(f"max={len(frames) - 1}")
    _refs()["replay_slider"].set_value(len(frames) - 1)
    ui.notify(f"Loaded {len(frames)} scans for radar replay.", type="positive")
    render_map()


def set_radar_replay_frame(value: Any) -> None:
    frames = STATE["radar_replay_frames"]
    if not frames:
        return
    index = min(max(int(value), 0), len(frames) - 1)
    STATE["radar_replay_index"] = index
    render_map()


def render_case_analysis() -> None:
    refs = _refs()
    cell = STATE["selected_cell"]
    if not isinstance(cell, StormCell):
        refs["case_text"].set_text(
            "Select a KONRAD3D cell to inspect its local evolution and compare historical cases."
        )
        return
    store = STATE["case_analysis"]
    stats = store.case_statistics(cell.identifier)
    history = store.history(cell.identifier, limit=24)
    comparisons = store.compare_cases(cell.identifier)
    skill = store.forecast_skill()
    lines = [
        f"LOCAL CASE ANALYSIS · {cell.identifier}",
        "History and verification are stored locally; this panel does not add weather API requests.",
    ]
    if stats:
        lines.extend((
            f"Case age: {stats['duration_minutes']:.0f} min",
            f"Observations: {stats['observation_count']}",
            f"Maximum reflectivity: {stats['max_reflectivity_dbz']} dBZ",
            f"Accumulated path: {stats['path_length_km']:.1f} km",
        ))
    lines.append("EVOLUTION")
    lines.extend(
        f"{item['observed_at']} · {item['latitude']:.3f}, {item['longitude']:.3f} · "
        f"{item['reflectivity_dbz'] if item['reflectivity_dbz'] is not None else 'n/a'} dBZ"
        for item in history[-12:]
    )
    lines.append("SIMILAR LOCAL CASES (not a forecast)")
    lines.extend(
        f"{item['cell_id']} · score {item['similarity_score']:.2f} · "
        f"{item['max_reflectivity_dbz']:.1f} dBZ · {item['path_length_km']:.1f} km"
        for item in comparisons
    )
    lines.append("FORECAST VERIFICATION")
    if not skill:
        lines.append("No forecast/observation pairs have been verified yet.")
    else:
        lines.extend(
            f"{item['model']} +{item['lead_minutes']} min · n={item['samples']} · "
            f"position error {item['mean_position_error_km']:.1f} km"
            for item in skill
        )
    refs["case_text"].set_text("\n".join(lines))


def format_dwd_warning_details(warnings: list[dict[str, Any]], latitude: float, longitude: float) -> str:
    if not warnings:
        return f"No current DWD municipality warning returned for {latitude:.4f}, {longitude:.4f}."
    lines = [f"DWD warnings at {latitude:.4f}, {longitude:.4f}"]
    for warning in warnings:
        lines.append(
            "\n".join(str(warning.get(key)) for key in (
                "DESCRIPTION", "HEADLINE", "EVENT", "SEVERITY", "EC_II", "ONSET", "EXPIRES",
            ) if warning.get(key))
        )
    return "\n\n".join(lines)


def format_community_warning_details(latitude: float, longitude: float) -> str:
    matches = []
    now = datetime.now(timezone.utc)
    for warning in STATE["warnings"]:
        try:
            expiry = datetime.fromisoformat(str(warning["expires_at"]).replace("Z", "+00:00"))
            if expiry.tzinfo is None or expiry <= now:
                continue
            category = warning["category"]
            level = int(warning["level"])
            if warning.get("status") == "active" and point_in_warning_polygon(
                latitude, longitude, warning["polygon"]
            ):
                matches.append((level, category, warning))
        except (KeyError, TypeError, ValueError):
            continue
    if not matches:
        return "No active community warning covers this location."
    matches.sort(reverse=True, key=lambda match: match[0])
    return "\n\n".join(
        f"UNOFFICIAL · {WARNING_CATEGORY_LABELS.get(category, category)} L{level}\n"
        f"{warning.get('headline', 'Community warning')}\n"
        f"{warning.get('description', '')}\nExpires: {warning.get('expires_at', 'unknown')}"
        for level, category, warning in matches
    )


async def change_map_mode() -> None:
    mode = _refs()["mode"].value
    if mode == "DWD warning map":
        try:
            STATE["dwd_warning_features"] = await asyncio.to_thread(
                fetch_dwd_warning_features, GERMANY_EXTENT
            )
        except Exception as error:
            ui.notify(f"DWD warnings unavailable: {type(error).__name__}: {error}", type="negative")
    if mode == "StormAnalyzer outlook" and STATE["selected_location"]:
        show_outlook_point(*STATE["selected_location"])
    render_map()


async def select_radar_product() -> None:
    if _refs()["product"].value == "Velocity":
        try:
            await load_velocity_radar()
        except Exception as error:
            ui.notify(f"DWD velocity unavailable: {type(error).__name__}: {error}", type="negative")
    render_map()


async def load_velocity_radar() -> None:
    location = STATE["selected_location"] or (51.1, 10.0)
    site = await asyncio.to_thread(nearest_velocity_radar_site, *location)
    STATE["velocity_site"] = site
    frame = await asyncio.to_thread(fetch_latest_velocity_radar, site.site)
    if frame is None:
        STATE["velocity_radar"] = None
        STATE["rotations"] = ()
        raise RuntimeError(f"No latest velocity frame is available for {site.name}.")
    STATE["velocity_radar"] = frame
    try:
        STATE["rotations"] = await asyncio.to_thread(fetch_latest_mesocyclone_detections)
    except Exception as error:
        STATE["rotations"] = ()
        print(
            f"[DWD mesocyclone] Optional detection feed unavailable: "
            f"{type(error).__name__}: {error}",
            flush=True,
        )
    ui.notify(
        f"Velocity radar loaded from {site.name} · {format_timestamp(frame.timestamp)}.",
        type="positive",
    )


def redraw_map() -> None:
    render_map()


def outlook_selection_changed() -> None:
    STATE["outlook_day"] = int(_refs()["day"].value[-1]) - 1
    STATE["outlook_metric"] = _refs()["metric"].value
    render_map()
    render_outlook_point()


async def load_outlook() -> None:
    if STATE["outlook_loading"]:
        return
    STATE["outlook_loading"] = True
    STATE["outlook_error"] = None
    _refs()["outlook_load"].set_text("Loading…")
    _refs()["outlook_status"].set_text(
        "Loading the two-day ICON-D2 outlook. This may take several minutes."
    )
    try:
        entries, general, issued_at = await asyncio.to_thread(
            _load_outlook_grid, STATE["supabase"], True
        )
    except Exception as error:
        STATE["outlook_error"] = f"{type(error).__name__}: {error}"
        ui.notify(f"Outlook unavailable: {STATE['outlook_error']}", type="negative")
    else:
        STATE["outlook"] = entries
        STATE["general_weather"] = general
        STATE["outlook_issued_at"] = issued_at
        ui.notify(f"Outlook loaded, issued {format_timestamp(issued_at)}.", type="positive")
    finally:
        STATE["outlook_loading"] = False
    await update_web_ui()


def show_outlook_point(latitude: float, longitude: float) -> None:
    STATE["selected_location"] = (latitude, longitude)
    refs = _refs()
    refs["outlook_status"].set_text(f"Selected point: {latitude:.4f}, {longitude:.4f}")
    entry = nearest_outlook_entry(
        STATE["outlook"], int(refs["day"].value[-1]) - 1, latitude, longitude
    )
    if entry is None:
        refs["outlook_summary"].set_text(
            "No calculation available for this day/location. Load or refresh the outlook."
        )
        refs["weather_summary"].set_text("No general-weather forecast available.")
        return
    environment = entry["environment"]
    refs["outlook_summary"].set_text(
        f"Day {entry['day'] + 1} · nearest grid point {entry['latitude']:.2f}, {entry['longitude']:.2f} · "
        f"{entry['time']}\nSelected: {latitude:.2f}, {longitude:.2f}\n"
        f"Overall risk {entry['risk']}/100 · {entry['category']} · {entry['storm_type']}\n"
        f"CAPE {environment['cape']} J/kg · CIN {environment['cin']} J/kg · "
        f"LCL {environment['lcl']} m · Lapse {environment['lapse']} °C/km\n"
        f"Temperature {environment['temperature']} °C · Dewpoint {environment['dewpoint']} °C · "
        f"Humidity {environment['humidity']}%\n"
        f"Tornado {entry['tornado']}/80 · Hail {entry['hail']}/80 · Wind {entry['wind']}/80 · "
        f"Supercell {entry['supercell']}/20\n"
        f"Threats: {', '.join(entry['threats']) or 'none'}\n"
        f"Issued: {entry['issued']}\n"
        + "\n".join(entry["criticism"])
    )
    weather = entry.get("general_weather")
    if not isinstance(weather, dict):
        day = entry["day"]
        options = [item for item in STATE["general_weather"] if item.get("day") == day]
        weather_entry = min(
            options,
            key=lambda item: (
                (item["latitude"] - latitude) ** 2 + (
                    (item["longitude"] - longitude) * math.cos(math.radians(latitude))
                ) ** 2
            ),
            default=None,
        )
        weather = weather_entry.get("general_weather") if weather_entry else None
    analysis = weather.get("analysis") if isinstance(weather, dict) else None
    if isinstance(analysis, dict):
        refs["weather_summary"].set_text(
            f"{analysis.get('headline', analysis.get('condition', 'Weather'))}\n"
            f"Precipitation chance {analysis.get('precipitation_probability_percent', 'unavailable')}% · "
            f"{analysis.get('condition', '')}\n"
            f"High / low {weather.get('temperature_max_c', 'n/a')} / "
            f"{weather.get('temperature_min_c', 'n/a')} °C · "
            f"Rain {weather.get('rain_sum_mm', 'n/a')} mm · "
            f"Wind max {weather.get('wind_speed_max_kmh', 'n/a')} km/h"
        )
    else:
        refs["weather_summary"].set_text(
            "Published general-weather forecast is unavailable for this point and day."
        )


def render_outlook_point() -> None:
    location = STATE["selected_location"]
    if location is not None and _refs().get("mode") and _refs()["mode"].value == "StormAnalyzer outlook":
        show_outlook_point(*location)


def update_warning_tier_info() -> None:
    refs = _refs()
    if not refs:
        return
    category = refs["warning_category"].value
    level = int(refs["warning_level"].value)
    tier = WARNING_LEVELS[category][level - 1]
    threshold = f" · {tier.threshold}" if tier.threshold else ""
    confirmation = (
        "\nThe catastrophic tier requires the confirmation checkbox."
        if category == "tornado" and level == 3 else ""
    )
    refs["warning_tier_info"].set_text(
        f"{tier.tag} · {tier.title}{threshold}\n{tier.description}{confirmation}"
    )
    if category == "tornado" and level == 3:
        refs["catastrophic_confirm"].set_visibility(True)
    else:
        refs["catastrophic_confirm"].set_visibility(False)


def handle_polygon_drawn(event: Any) -> None:
    if not STATE["is_admin"]:
        ui.notify("Only a database-authorized administrator can draft a warning.", type="negative")
        return
    layer = event.args.get("layer", {})
    points: list[tuple[float, float]] = []

    def collect(value: Any) -> None:
        if isinstance(value, dict):
            if "lat" in value and "lng" in value:
                points.append((float(value["lng"]), float(value["lat"])))
            else:
                for child in value.values():
                    collect(child)
        elif isinstance(value, (list, tuple)):
            for child in value:
                collect(child)

    collect(layer.get("_latlngs", []))
    # Leaflet polygon objects can expose the same ring through nested event fields.
    unique_points: list[tuple[float, float]] = []
    for point in points:
        if not unique_points or point != unique_points[-1]:
            unique_points.append(point)
    if len(unique_points) > 1 and unique_points[-1] == unique_points[0]:
        unique_points.pop()
    STATE["draft_polygon"] = unique_points
    _refs()["warning_polygon_status"].set_text(
        f"Draft polygon has {len(unique_points)} vertices."
        if len(unique_points) >= 3 else "Draw a polygon with at least 3 vertices."
    )
    render_map()


def clear_warning_polygon() -> None:
    STATE["draft_polygon"] = None
    _refs()["warning_polygon_status"].set_text("Polygon draft cleared.")
    render_map()


async def publish_warning() -> None:
    if not STATE["is_admin"] or STATE["supabase"] is None:
        ui.notify("A database-authorized administrator account is required.", type="negative")
        return
    refs = _refs()
    polygon = STATE["draft_polygon"]
    category = refs["warning_category"].value
    level = int(refs["warning_level"].value)
    hours = int(refs["warning_hours"].value or 0)
    expires = datetime.now(timezone.utc) + timedelta(hours=hours)
    try:
        validate_warning_payload(
            category,
            level,
            polygon or [],
            refs["warning_headline"].value or "",
            refs["warning_description"].value or "",
            expires,
            catastrophic_confirmed=refs["catastrophic_confirm"].value,
        )
    except (TypeError, ValueError) as error:
        refs["warning_polygon_status"].set_text(f"Warning not published: {error}")
        ui.notify(str(error), type="negative")
        return
    with ui.dialog() as dialog, ui.card():
        ui.label("Publish unofficial community warning?").classes("text-lg")
        ui.label(
            "This is a community warning, not an official DWD/NWS product. Confirm publishing?"
        )
        with ui.row():
            ui.button("Cancel", on_click=lambda: dialog.submit(False))
            ui.button("Publish", on_click=lambda: dialog.submit(True)).props('color="negative"')
    if not await dialog:
        return
    refs["publish_warning_button"].disable()
    try:
        await asyncio.to_thread(
            STATE["supabase"].issue_community_warning,
            category,
            level,
            [[lon, lat] for lon, lat in polygon or []],
            refs["warning_headline"].value or "",
            refs["warning_description"].value or "",
            expires,
            catastrophic_confirmed=refs["catastrophic_confirm"].value,
        )
        await refresh_community_warnings()
    except Exception as error:
        ui.notify(f"Warning was not published: {type(error).__name__}: {error}", type="negative")
    else:
        STATE["draft_polygon"] = None
        refs["warning_headline"].value = ""
        refs["warning_description"].value = ""
        refs["catastrophic_confirm"].value = False
        refs["warning_polygon_status"].set_text("Warning published to the community feed.")
        ui.notify("Community warning published.", type="positive")
        render_map()
    finally:
        refs["publish_warning_button"].enable()


async def refresh_community_warnings() -> None:
    client = STATE["supabase"]
    if client is None:
        return
    STATE["warnings"] = await asyncio.to_thread(client.active_community_warnings)
    render_admin_lists()
    render_map()


async def cancel_warning() -> None:
    if not STATE["is_admin"] or STATE["supabase"] is None:
        ui.notify("Administrator authorization is required.", type="negative")
        return
    warning_id = _refs()["active_warning_select"].value
    if not warning_id:
        ui.notify("Select an active warning first.", type="warning")
        return
    try:
        await asyncio.to_thread(STATE["supabase"].cancel_community_warning, str(warning_id))
        await refresh_community_warnings()
    except Exception as error:
        ui.notify(f"Could not cancel warning: {type(error).__name__}: {error}", type="negative")
    else:
        ui.notify("Community warning cancelled.", type="positive")


async def moderate_report() -> None:
    if not STATE["is_admin"] or STATE["supabase"] is None:
        ui.notify("Administrator authorization is required.", type="negative")
        return
    report_id = _refs()["admin_report_select"].value
    if not report_id:
        ui.notify("Select a report first.", type="warning")
        return
    try:
        await asyncio.to_thread(
            STATE["supabase"].moderate_storm_report,
            str(report_id),
            _refs()["review_status"].value,
            _refs()["review_note"].value or "",
        )
        await refresh_reports()
    except Exception as error:
        ui.notify(f"Report review failed: {type(error).__name__}: {error}", type="negative")
    else:
        ui.notify("Report review saved.", type="positive")


def render_admin_lists() -> None:
    refs = _refs()
    if not refs:
        return
    warnings = {
        str(item.get("id")): (
            f"L{item.get('level')} {WARNING_CATEGORY_LABELS.get(item.get('category'), 'Warning')} · "
            f"{item.get('headline', 'Untitled')}"
        )
        for item in STATE["warnings"]
        if item.get("id")
    }
    refs["active_warning_select"].options = warnings
    refs["active_warning_select"].update()
    reports = {
        str(report.get("id")): (
            f"{str(report.get('verification_status', 'unverified')).upper()} · "
            f"{report.get('reporter_username', 'unknown')} · {report.get('cell_id', 'unknown cell')}"
        )
        for report in STATE["reports"] if report.get("id")
    }
    refs["admin_report_select"].options = reports
    refs["admin_report_select"].update()


def render_reports() -> None:
    refs = _refs()
    if not refs:
        return
    client = STATE["supabase"]
    user = STATE["auth_user"]
    if client is None:
        refs["community_status"].set_text(STATE["supabase_error"] or "Supabase is unavailable.")
        return
    if user is None or user.username is None:
        refs["community_status"].set_text("Set a username to view and file community reports.")
        return
    refs["community_status"].set_text(f"Signed in as {user.username}")
    refs["report_list"].clear()
    if not STATE["reports"]:
        with refs["report_list"]:
            ui.label("No community reports are currently available.")
        return
    for report in STATE["reports"]:
        with refs["report_list"]:
            with ui.card().classes("w-full"):
                ui.label(
                    f"{report.get('reporter_username', 'unknown')} · {report.get('cell_id', 'unknown cell')} · "
                    f"{report.get('verification_status', 'unverified').upper()}"
                ).classes("text-sm")
                ui.label(str(report.get("created_at", "time unavailable"))).classes("status-pill")
                ui.label(str(report.get("report", ""))).classes("whitespace-pre-wrap")
                if report.get("review_note"):
                    ui.label(f"Moderator note: {report['review_note']}").classes("status-pill")


async def refresh_reports() -> None:
    client = STATE["supabase"]
    if client is None or STATE["auth_user"] is None or STATE["auth_user"].username is None:
        render_reports()
        return
    try:
        STATE["reports"] = await asyncio.to_thread(client.recent_reports)
    except Exception as error:
        _refs()["community_status"].set_text(
            f"Could not load reports: {type(error).__name__}: {error}"
        )
        return
    render_reports()
    render_admin_lists()


def _on_lightning_strike(strike: LightningStrike) -> None:
    STATE["lightning"][strike.identifier] = strike


def _on_lightning_status(status: str) -> None:
    STATE["lightning_status"] = status


async def refresh_lightning() -> None:
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=15)
    STATE["lightning"] = {
        identifier: strike
        for identifier, strike in STATE["lightning"].items()
        if strike.timestamp >= cutoff
    }
    if _refs():
        render_map()
        _refs()["status"].set_text(
            STATE["status"] + f"  ·  {STATE['lightning_status']}"
        )


async def start_lightning_stream() -> None:
    await stream_blitzortung_lightning(_on_lightning_strike, _on_lightning_status)


async def restore_auth_session() -> None:
    client = STATE["supabase"]
    if client is None:
        update_auth_ui()
        return
    try:
        user = await asyncio.to_thread(client.restore_session)
        STATE["auth_user"] = user
    except Exception as error:
        STATE["auth_user"] = None
        STATE["is_admin"] = False
        ui.notify(f"Reporter identity restore failed: {type(error).__name__}: {error}", type="negative")
    else:
        if user is not None:
            try:
                STATE["is_admin"] = await asyncio.to_thread(client.is_stormchase_admin)
            except Exception as error:
                STATE["is_admin"] = False
                ui.notify(
                    f"Administrator authorization check failed: {type(error).__name__}: {error}",
                    type="negative",
                )
            if user.username:
                try:
                    STATE["reports"] = await asyncio.to_thread(client.recent_reports)
                except Exception as error:
                    ui.notify(f"Could not load reports: {type(error).__name__}: {error}", type="negative")
    update_auth_ui()
    render_reports()
    render_admin_lists()
    if _refs():
        if STATE["is_admin"]:
            _refs()["admin_status"].set_text(
                f"Administrator authorization active · {STATE['auth_user'].username or 'authenticated account'}"
            )
        else:
            _refs()["admin_status"].set_text(
                "Not an administrator. The project owner grants admin membership in Supabase."
            )
    await update_web_ui()


def update_auth_ui() -> None:
    refs = _refs()
    if not refs:
        return
    user = STATE["auth_user"]
    if STATE["supabase"] is None:
        refs["auth_label"].set_text("Supabase not configured")
        refs["username_button"].disable()
    elif user is not None and user.username:
        refs["auth_label"].set_text(f"Reporter: {user.username}")
        refs["username_button"].set_text("Reporter set")
        refs["username_button"].disable()
    else:
        refs["auth_label"].set_text("Set a report username")
        refs["username_button"].enable()
    admin = bool(STATE["is_admin"] and user is not None and STATE["supabase"] is not None)
    for key in (
        "warning_category", "warning_level", "warning_hours", "warning_headline",
        "warning_description", "catastrophic_confirm", "active_warning_select",
        "admin_report_select", "review_status", "review_note",
    ):
        (refs[key].enable() if admin else refs[key].disable())
    for key in ("publish_warning_button", "cancel_warning_button", "moderate_report_button"):
        (refs[key].enable() if admin else refs[key].disable())
    refs["admin_status"].set_text(
        f"Administrator authorization active · {user.username or 'authenticated account'}"
        if admin else (
            "Not an administrator. The project owner grants admin membership in Supabase."
            if user else "Set a reporter username, then have the project owner grant admin membership."
        )
    )


async def open_username_dialog() -> None:
    if STATE["supabase"] is None:
        ui.notify(STATE["supabase_error"] or "Supabase is unavailable.", type="negative")
        return
    with ui.dialog() as dialog, ui.card():
        ui.label("Choose a permanent reporter username").classes("text-lg")
        ui.label(
            "3–24 letters, numbers, or underscores. This name is tied to this saved identity."
        ).classes("status-pill")
        username = ui.input("Username").props("maxlength=24")
        with ui.row():
            ui.button("Cancel", on_click=lambda: dialog.submit(None))
            ui.button("Save username", on_click=lambda: dialog.submit(username.value)).props(
                'color="primary"'
            )
    value = await dialog
    if not value:
        return
    try:
        user = await asyncio.to_thread(STATE["supabase"].set_reporter_username, value)
        STATE["auth_user"] = user
    except Exception as error:
        ui.notify(f"Could not save reporter identity: {type(error).__name__}: {error}", type="negative")
    else:
        try:
            STATE["is_admin"] = await asyncio.to_thread(STATE["supabase"].is_stormchase_admin)
        except Exception as error:
            STATE["is_admin"] = False
            ui.notify(
                f"Username saved, but administrator status could not be checked: {error}",
                type="warning",
            )
        try:
            STATE["reports"] = await asyncio.to_thread(STATE["supabase"].recent_reports)
        except Exception as error:
            ui.notify(f"Username saved, but reports could not load: {error}", type="warning")
        ui.notify(f"Reports will be filed as {user.username}.", type="positive")
        update_auth_ui()
        render_reports()
        render_admin_lists()


async def file_report() -> None:
    cell = STATE["selected_cell"]
    if not isinstance(cell, StormCell):
        ui.notify("Select a KONRAD3D storm cell to file a report.", type="warning")
        return
    if STATE["supabase"] is None or STATE["auth_user"] is None or not STATE["auth_user"].username:
        await open_username_dialog()
        if STATE["auth_user"] is None or not STATE["auth_user"].username:
            return
    with ui.dialog() as dialog, ui.card():
        ui.label(f"Report for {cell.identifier}").classes("text-lg")
        ui.label(
            f"{cell.latitude:.4f}, {cell.longitude:.4f}. Reports are limited to 2000 characters."
        ).classes("status-pill")
        report_text = ui.textarea("What did you observe?").props("maxlength=2000").classes("w-full")
        with ui.row():
            ui.button("Cancel", on_click=lambda: dialog.submit(None))
            ui.button("Submit report", on_click=lambda: dialog.submit(report_text.value)).props(
                'color="primary"'
            )
    value = await dialog
    if not value or not value.strip():
        return
    try:
        await asyncio.to_thread(STATE["supabase"].submit_report, cell, value)
        STATE["reports"] = await asyncio.to_thread(STATE["supabase"].recent_reports)
    except Exception as error:
        ui.notify(f"Report was not submitted: {type(error).__name__}: {error}", type="negative")
    else:
        render_reports()
        render_admin_lists()
        ui.notify("Community report submitted.", type="positive")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    app.on_startup(lambda: asyncio.create_task(start_lightning_stream()))
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "8080"))
    storage_secret = (
        os.environ.get("STORMCHASE_WEB_STORAGE_SECRET")
        or secrets.token_urlsafe(32)
    )
    ui.run(
        title="StormChase",
        host=host,
        port=port,
        favicon="⚡",
        reload=False,
        show=False,
        storage_secret=storage_secret,
    )


if __name__ in {"__main__", "__mp_main__"}:
    main()
