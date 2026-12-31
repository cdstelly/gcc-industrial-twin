"""
Cheniere Sabine Pass LNG Terminal (Cameron Parish, LA) Geospatial Constants,
16 Satellite/OSM-Verified Process Units, 21 Cryogenic Process Edges, and Zone Classifiers.

All coordinates verified directly against OSM (`way 631994326` perimeter, 5× 79.9m
full-containment LNG tanks, 6 refrigerant/condensate tanks, 204 MW GT power plant,
Berths 1 & 2, and 3 north flare stacks) and conformal EPSG:3857 Esri satellite imagery.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Dict, List, Tuple

from core.geo_loader import (
    GeoSiteProjection,
    enrich_units_with_projection,
    fetch_site_satellite_tile,
    fetch_site_weather,
    load_osm_geospatial,
)

SABINE_SITE_ID = "sabine_pass_lng"
SABINE_FENCE_WAY_ID = 631994326
SABINE_CENTER_LAT = 29.7510
SABINE_CENTER_LON = -93.8725
SABINE_HALF_SPAN_M = 1600.0
SABINE_METERS_PER_UNIT = 20.0
SABINE_OVERPASS_BBOX = "29.736,-93.890,29.768,-93.854"

SABINE_PROJECTION = GeoSiteProjection(
    center_lat=SABINE_CENTER_LAT,
    center_lon=SABINE_CENTER_LON,
    half_span_m=SABINE_HALF_SPAN_M,
    meters_per_unit=SABINE_METERS_PER_UNIT,
    image_size=1536,
)

SABINE_FALLBACK_FENCE: List[Tuple[float, float]] = [
    (29.7645, -93.8790),
    (29.7625, -93.8660),
    (29.7415, -93.8655),
    (29.7405, -93.8745),
    (29.7500, -93.8835),
    (29.7615, -93.8825),
    (29.7645, -93.8790),
]


def classify_sabine_zone(lat: float, lon: float, diam_m: float) -> Tuple[str, str, str]:
    if diam_m >= 55.0:
        return "lng_storage", "Full-Containment LNG Tanks (-162°C)", "#22d3ee"
    return "refrigerant_condensate", "Refrigerant & Condensate Storage", "#a855f7"


def sabine_pipe_style(subst: str, name: str) -> Tuple[str, str]:
    s = f"{subst} {name}".lower()
    if "lng" in s or "cryo" in s:
        return "#22d3ee", "Cryogenic LNG (-162°C)"
    if "gas" in s or "creole" in s or "ngpl" in s:
        return "#f59e0b", "Feed Natural Gas"
    return "#38bdf8", "Terminal Utility / Gas"


def sabine_tank_height(diam_m: float) -> float:
    # 80 m full-containment LNG tanks are ~38 m tall (~160,000 m3 working volume); aux tanks ~14–18 m
    if diam_m >= 55.0:
        return 36.0
    return round(min(18.0, max(10.0, 8.0 + diam_m * 0.25)), 1)


# 16 Sabine Pass LNG Units (30 MTPA / ~4.6 Bcf/d feed gas, pinned to exact Esri/OSM steel pads)
SABINE_UNITS: List[Dict[str, Any]] = [
    {"id": "METERING-1", "name": "Creole Trail / NGPL Feed Metering", "category": "Feed Gas", "tank_zone": "lng_storage", "rated_bpcd": 4600, "design_temp_k": 298.0, "design_press_bar": 62.0, "thermal_mass_mj_k": 180.0, "electrical_mw": 2.2, "gps": (29.76056, -93.88259), "real_diam_m": 54.0, "real_height_m": 16.0, "color": "#f59e0b"},
    {"id": "AGRU-1", "name": "Acid Gas Removal & Dehydration", "category": "Gas Treating", "tank_zone": "refrigerant_condensate", "rated_bpcd": 4600, "design_temp_k": 318.0, "design_press_bar": 58.0, "thermal_mass_mj_k": 280.0, "electrical_mw": 14.5, "gps": (29.75654, -93.87638), "real_diam_m": 62.0, "real_height_m": 44.0, "color": "#eab308"},
    {"id": "TRAIN-1", "name": "Liquefaction Train 1 (5.0 MTPA C3MR)", "category": "Liquefaction", "tank_zone": "lng_storage", "rated_bpcd": 765, "design_temp_k": 111.5, "design_press_bar": 52.0, "thermal_mass_mj_k": 520.0, "electrical_mw": 34.0, "gps": (29.75516, -93.87975), "real_diam_m": 84.0, "real_height_m": 56.0, "color": "#06b6d4"},
    {"id": "TRAIN-2", "name": "Liquefaction Train 2 (5.0 MTPA C3MR)", "category": "Liquefaction", "tank_zone": "lng_storage", "rated_bpcd": 765, "design_temp_k": 111.5, "design_press_bar": 52.0, "thermal_mass_mj_k": 520.0, "electrical_mw": 34.0, "gps": (29.75516, -93.87775), "real_diam_m": 84.0, "real_height_m": 56.0, "color": "#06b6d4"},
    {"id": "TRAIN-3", "name": "Liquefaction Train 3 (5.0 MTPA C3MR)", "category": "Liquefaction", "tank_zone": "lng_storage", "rated_bpcd": 765, "design_temp_k": 111.5, "design_press_bar": 52.0, "thermal_mass_mj_k": 520.0, "electrical_mw": 34.0, "gps": (29.75888, -93.87975), "real_diam_m": 84.0, "real_height_m": 56.0, "color": "#22d3ee"},
    {"id": "TRAIN-4", "name": "Liquefaction Train 4 (5.0 MTPA C3MR)", "category": "Liquefaction", "tank_zone": "lng_storage", "rated_bpcd": 765, "design_temp_k": 111.5, "design_press_bar": 52.0, "thermal_mass_mj_k": 520.0, "electrical_mw": 34.0, "gps": (29.75888, -93.87775), "real_diam_m": 84.0, "real_height_m": 56.0, "color": "#22d3ee"},
    {"id": "TRAIN-5", "name": "Liquefaction Train 5 (5.0 MTPA Stage 3)", "category": "Liquefaction", "tank_zone": "lng_storage", "rated_bpcd": 765, "design_temp_k": 111.5, "design_press_bar": 52.0, "thermal_mass_mj_k": 520.0, "electrical_mw": 34.0, "gps": (29.75908, -93.87068), "real_diam_m": 84.0, "real_height_m": 56.0, "color": "#38bdf8"},
    {"id": "TRAIN-6", "name": "Liquefaction Train 6 (5.0 MTPA Stage 3)", "category": "Liquefaction", "tank_zone": "lng_storage", "rated_bpcd": 765, "design_temp_k": 111.5, "design_press_bar": 52.0, "thermal_mass_mj_k": 520.0, "electrical_mw": 34.0, "gps": (29.75908, -93.86881), "real_diam_m": 84.0, "real_height_m": 56.0, "color": "#38bdf8"},
    {"id": "BOG-1", "name": "Boil-Off Gas Compressors & Recondenser", "category": "Cryo Vapor", "tank_zone": "lng_storage", "rated_bpcd": 240, "design_temp_k": 124.0, "design_press_bar": 1.16, "thermal_mass_mj_k": 190.0, "electrical_mw": 11.8, "gps": (29.74951, -93.87224), "real_diam_m": 60.0, "real_height_m": 34.0, "color": "#8b5cf6"},
    {"id": "PUMP-MAN-1", "name": "LNG Loading Header & HP Sendout Pumps", "category": "Cryo Transfer", "tank_zone": "lng_storage", "rated_bpcd": 4200, "design_temp_k": 112.0, "design_press_bar": 9.5, "thermal_mass_mj_k": 210.0, "electrical_mw": 9.6, "gps": (29.74895, -93.87088), "real_diam_m": 56.0, "real_height_m": 24.0, "color": "#14b8a6"},
    {"id": "GT-GEN-1", "name": "Cheniere LNG 204 MW Power Plant", "category": "Utilities", "tank_zone": "refrigerant_condensate", "rated_bpcd": 204, "design_temp_k": 780.0, "design_press_bar": 38.0, "thermal_mass_mj_k": 410.0, "electrical_mw": -204.0, "gps": (29.74860, -93.86996), "real_diam_m": 82.0, "real_height_m": 34.0, "color": "#fbbf24"},
    {"id": "BERTH-1", "name": "Marine Loading Berth 1 (West Jetty)", "category": "Marine Export", "tank_zone": "lng_storage", "rated_bpcd": 2400, "design_temp_k": 112.2, "design_press_bar": 6.4, "thermal_mass_mj_k": 160.0, "electrical_mw": 3.2, "gps": (29.74341, -93.87229), "real_diam_m": 58.0, "real_height_m": 26.0, "color": "#10b981"},
    {"id": "BERTH-2", "name": "Marine Loading Berth 2 (East Jetty)", "category": "Marine Export", "tank_zone": "lng_storage", "rated_bpcd": 2400, "design_temp_k": 112.2, "design_press_bar": 6.4, "thermal_mass_mj_k": 160.0, "electrical_mw": 3.2, "gps": (29.74207, -93.86958), "real_diam_m": 58.0, "real_height_m": 26.0, "color": "#10b981"},
    {"id": "FL-WET", "name": "North Wet/Dry Cryogenic Flare", "category": "Safety & Relief", "tank_zone": "lng_storage", "rated_bpcd": 18, "design_temp_k": 490.0, "design_press_bar": 1.12, "thermal_mass_mj_k": 85.0, "electrical_mw": 0.4, "gps": (29.76100, -93.87526), "real_diam_m": 32.0, "real_height_m": 92.0, "color": "#f97316"},
    {"id": "FL-MARINE", "name": "Tank & Marine BOG Relief Flare", "category": "Safety & Relief", "tank_zone": "lng_storage", "rated_bpcd": 12, "design_temp_k": 460.0, "design_press_bar": 1.10, "thermal_mass_mj_k": 75.0, "electrical_mw": 0.3, "gps": (29.75933, -93.87452), "real_diam_m": 28.0, "real_height_m": 84.0, "color": "#fb923c"},
    {"id": "FL-AGRU", "name": "Acid Gas Thermal Oxidizer", "category": "Safety & Relief", "tank_zone": "refrigerant_condensate", "rated_bpcd": 10, "design_temp_k": 920.0, "design_press_bar": 1.08, "thermal_mass_mj_k": 90.0, "electrical_mw": 0.5, "gps": (29.76094, -93.87319), "real_diam_m": 30.0, "real_height_m": 68.0, "color": "#ef4444"},
]

SABINE_EDGES: List[Dict[str, str]] = [
    {"from": "METERING-1", "to": "AGRU-1", "stream": "4.6 Bcf/d Raw Feed Gas"},
    {"from": "AGRU-1", "to": "TRAIN-1", "stream": "Treated Dry Feed Gas"},
    {"from": "AGRU-1", "to": "TRAIN-2", "stream": "Treated Dry Feed Gas"},
    {"from": "AGRU-1", "to": "TRAIN-3", "stream": "Treated Dry Feed Gas"},
    {"from": "AGRU-1", "to": "TRAIN-4", "stream": "Treated Dry Feed Gas"},
    {"from": "AGRU-1", "to": "TRAIN-5", "stream": "Treated Dry Feed Gas"},
    {"from": "AGRU-1", "to": "TRAIN-6", "stream": "Treated Dry Feed Gas"},
    {"from": "TRAIN-1", "to": "PUMP-MAN-1", "stream": "-162°C LNG Rundown"},
    {"from": "TRAIN-2", "to": "PUMP-MAN-1", "stream": "-162°C LNG Rundown"},
    {"from": "TRAIN-3", "to": "PUMP-MAN-1", "stream": "-162°C LNG Rundown"},
    {"from": "TRAIN-4", "to": "PUMP-MAN-1", "stream": "-162°C LNG Rundown"},
    {"from": "TRAIN-5", "to": "PUMP-MAN-1", "stream": "-162°C LNG Rundown"},
    {"from": "TRAIN-6", "to": "PUMP-MAN-1", "stream": "-162°C LNG Rundown"},
    {"from": "PUMP-MAN-1", "to": "BERTH-1", "stream": "Cryogenic LNG Export"},
    {"from": "PUMP-MAN-1", "to": "BERTH-2", "stream": "Cryogenic LNG Export"},
    {"from": "BOG-1", "to": "PUMP-MAN-1", "stream": "Recondensed BOG"},
    {"from": "BERTH-1", "to": "BOG-1", "stream": "Ship Vapor Return"},
    {"from": "BERTH-2", "to": "BOG-1", "stream": "Ship Vapor Return"},
    {"from": "GT-GEN-1", "to": "TRAIN-1", "stream": "204 MW Power Bus"},
    {"from": "TRAIN-1", "to": "FL-WET", "stream": "Cryo Relief Header"},
    {"from": "BOG-1", "to": "FL-MARINE", "stream": "Tank BOG Flare"},
]


def enriched_sabine_units() -> List[Dict[str, Any]]:
    return enrich_units_with_projection(SABINE_UNITS, SABINE_PROJECTION)


def synthetic_sabine_fallback_tanks() -> List[Dict[str, Any]]:
    """Exact fallback coordinates of the 5× 80m full-containment LNG tanks + 6 aux tanks from OSM."""
    raw = [
        (1106099132, 29.75133, -93.87184, 79.9),
        (1106099133, 29.75375, -93.87351, 79.9),
        (1106099134, 29.75128, -93.87351, 79.9),
        (1106099135, 29.75377, -93.87190, 79.9),
        (1106099136, 29.75128, -93.87516, 79.9),
        (1196704283, 29.75219, -93.87651, 37.1),
        (1196704284, 29.75156, -93.87679, 37.1),
        (1196704285, 29.75575, -93.86881, 37.1),
        (1196704292, 29.75224, -93.87686, 23.9),
        (1196704293, 29.75196, -93.87687, 23.9),
        (1196704296, 29.75581, -93.86916, 23.9),
    ]
    tanks = []
    for osm_id, lat, lon, d in raw:
        sx, sz = SABINE_PROJECTION.latlon_to_scene(lat, lon)
        mx, mz = SABINE_PROJECTION.latlon_to_meters(lat, lon)
        h = sabine_tank_height(d)
        cap_m3 = math.pi * (d * 0.5) ** 2 * h
        zkey, zlbl, col = classify_sabine_zone(lat, lon, d)
        tanks.append(
            {
                "osm_id": osm_id,
                "lat": lat,
                "lon": lon,
                "scene_x": sx,
                "scene_z": sz,
                "x_m": mx,
                "z_m": mz,
                "diam_m": d,
                "height_m": h,
                "cap_m3": round(cap_m3, 0),
                "cap_bbl": round(cap_m3 * 6.28981, 0),
                "zone_key": zkey,
                "zone": zlbl,
                "color": col,
            }
        )
    return tanks


async def load_sabine_geospatial(cache_dir: Path, force_refresh: bool = False) -> Dict[str, Any]:
    return await load_osm_geospatial(
        cache_dir=cache_dir,
        site_id=SABINE_SITE_ID,
        proj=SABINE_PROJECTION,
        fence_way_id=SABINE_FENCE_WAY_ID,
        overpass_bbox=SABINE_OVERPASS_BBOX,
        fallback_fence=SABINE_FALLBACK_FENCE,
        classify_zone_fn=classify_sabine_zone,
        pipe_style_fn=sabine_pipe_style,
        fallback_tanks_fn=synthetic_sabine_fallback_tanks,
        cache_filename="sabine_pass_lng_osm_3857.json",
        min_cached_tanks=5,
        min_live_tanks=5,
        tank_height_fn=sabine_tank_height,
        force_refresh=force_refresh,
    )


async def fetch_sabine_weather() -> Dict[str, Any]:
    return await fetch_site_weather(
        lat=SABINE_CENTER_LAT,
        lon=SABINE_CENTER_LON,
        location_label="Sabine Pass, LA",
        fallback_wind_dir=165.0,
    )


async def fetch_sabine_satellite_tile(cache_dir: Path) -> Tuple[bytes, bool]:
    return await fetch_site_satellite_tile(
        cache_dir=cache_dir,
        site_id=SABINE_SITE_ID,
        proj=SABINE_PROJECTION,
        tile_filename="sabine_pass_esri_3857_1536.jpg",
    )
