"""
Shell Geismar Chemical Complex (7594 Hwy 75, Geismar, LA — 1.3+ Mt/yr SHOP Alpha Olefins + EO/MEG + NEODOL).

Exact OSM `way 77692546` (37-point perimeter, 251 real OSM storage tanks up to 56.2 m Ø),
16 satellite-verified process units, and 22 integrated SHOP / EO / NEODOL streams.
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

SHELL_SITE_ID = "shell_geismar"
SHELL_FENCE_WAY_ID = 77692546
SHELL_CENTER_LAT = 30.1865
SHELL_CENTER_LON = -90.9915
SHELL_HALF_SPAN_M = 1750.0
SHELL_METERS_PER_UNIT = 20.0
SHELL_OVERPASS_BBOX = "30.177,-91.008,30.197,-90.975"

SHELL_PROJECTION = GeoSiteProjection(
    center_lat=SHELL_CENTER_LAT,
    center_lon=SHELL_CENTER_LON,
    half_span_m=SHELL_HALF_SPAN_M,
    meters_per_unit=SHELL_METERS_PER_UNIT,
    image_size=1536,
)

SHELL_FALLBACK_FENCE: List[Tuple[float, float]] = [
    (30.1948, -90.9850),
    (30.1900, -90.9780),
    (30.1815, -90.9855),
    (30.1786, -91.0058),
    (30.1858, -91.0058),
    (30.1948, -90.9850),
]


def classify_shell_zone(lat: float, lon: float, diam_m: float) -> Tuple[str, str, str]:
    if lon < -90.9960:
        return "river_rail_export", "River Barge & Rail Export Farm", "#22d3ee"
    if lon >= -90.9902:
        return "eo_glycols", "EO / MEG & Cogen Tank Farm", "#38bdf8"
    if lat < 30.1856:
        return "neodol_alcohols", "NEODOL Detergent Alcohols", "#a855f7"
    return "alpha_olefins", "SHOP Alpha Olefins (C4–C20)", "#f59e0b"


def shell_pipe_style(subst: str, name: str) -> Tuple[str, str]:
    s = f"{subst} {name}".lower()
    if "ethyl" in s or "olef" in s:
        return "#f59e0b", "Ethylene / Alpha Olefins Header"
    if "eo" in s or "glycol" in s:
        return "#38bdf8", "EO / MEG Transfer Line"
    if "gas" in s or "hydro" in s:
        return "#fde047", "Syngas / Fuel Gas Header"
    return "#22d3ee", "Shell Geismar Process Rack"


def shell_tank_height(diam_m: float) -> float:
    return round(min(22.0, max(10.0, 8.0 + diam_m * 0.34)), 1)


# 16 Satellite-Verified Shell Geismar Units positioned on real aerial pads inside way 77692546
SHELL_UNITS: List[Dict[str, Any]] = [
    {"id": "C2-FEED-SHELL", "name": "Norco / Deer Park Ethylene Pipeline Receipt", "category": "Feedstock", "tank_zone": "alpha_olefins", "rated_bpcd": 215.0, "design_temp_k": 298.0, "design_press_bar": 62.0, "thermal_mass_mj_k": 180.0, "electrical_mw": 3.5, "gps": (30.1835, -90.9980), "real_diam_m": 46.0, "real_height_m": 16.0, "color": "#38bdf8"},
    {"id": "SHOP-AO12", "name": "SHOP Alpha Olefins Units 1 & 2 (520 kt/yr)", "category": "Alpha Olefins", "tank_zone": "alpha_olefins", "rated_bpcd": 62.0, "design_temp_k": 368.0, "design_press_bar": 105.0, "thermal_mass_mj_k": 360.0, "electrical_mw": 15.2, "gps": (30.1862, -90.9925), "real_diam_m": 64.0, "real_height_m": 44.0, "color": "#f59e0b"},
    {"id": "SHOP-AO3", "name": "SHOP Alpha Olefins Unit 3 (385 kt/yr)", "category": "Alpha Olefins", "tank_zone": "alpha_olefins", "rated_bpcd": 46.0, "design_temp_k": 370.0, "design_press_bar": 108.0, "thermal_mass_mj_k": 320.0, "electrical_mw": 12.8, "gps": (30.1874, -90.9904), "real_diam_m": 62.0, "real_height_m": 46.0, "color": "#fb923c"},
    {"id": "SHOP-AO4", "name": "SHOP Alpha Olefins Unit 4 (425 kt/yr Expansion)", "category": "Alpha Olefins", "tank_zone": "alpha_olefins", "rated_bpcd": 52.0, "design_temp_k": 372.0, "design_press_bar": 112.0, "thermal_mass_mj_k": 380.0, "electrical_mw": 16.4, "gps": (30.1892, -90.9882), "real_diam_m": 72.0, "real_height_m": 52.0, "color": "#f97316"},
    {"id": "FRAC-C4C20", "name": "C4–C20 Linear Alpha Olefins Fractionation", "category": "Alpha Olefins", "tank_zone": "alpha_olefins", "rated_bpcd": 160.0, "design_temp_k": 438.0, "design_press_bar": 12.0, "thermal_mass_mj_k": 310.0, "electrical_mw": 9.5, "gps": (30.1880, -90.9918), "real_diam_m": 56.0, "real_height_m": 58.0, "color": "#eab308"},
    {"id": "EO-MEG-SHELL", "name": "Ethylene Oxide / MEG Silver-Catalyst Reactor (FMU)", "category": "EO / Glycols", "tank_zone": "eo_glycols", "rated_bpcd": 44.0, "design_temp_k": 514.0, "design_press_bar": 19.2, "thermal_mass_mj_k": 350.0, "electrical_mw": 12.6, "gps": (30.1860, -90.9870), "real_diam_m": 62.0, "real_height_m": 48.0, "color": "#38bdf8"},
    {"id": "MEG-PURIF", "name": "Monoethylene & Diethylene Glycol Refining", "category": "EO / Glycols", "tank_zone": "eo_glycols", "rated_bpcd": 48.0, "design_temp_k": 468.0, "design_press_bar": 2.4, "thermal_mass_mj_k": 240.0, "electrical_mw": 6.4, "gps": (30.1848, -90.9852), "real_diam_m": 52.0, "real_height_m": 42.0, "color": "#0ea5e9"},
    {"id": "NEODOL-1", "name": "NEODOL C12–C15 Higher Detergent Alcohols", "category": "Alcohols", "tank_zone": "neodol_alcohols", "rated_bpcd": 54.0, "design_temp_k": 448.0, "design_press_bar": 45.0, "thermal_mass_mj_k": 310.0, "electrical_mw": 11.4, "gps": (30.1842, -90.9935), "real_diam_m": 62.0, "real_height_m": 40.0, "color": "#a855f7"},
    {"id": "ETHOX-SHELL", "name": "NEODOL Alcohol Ethoxylates & Surfactants", "category": "Alcohols", "tank_zone": "neodol_alcohols", "rated_bpcd": 38.0, "design_temp_k": 412.0, "design_press_bar": 6.2, "thermal_mass_mj_k": 240.0, "electrical_mw": 6.8, "gps": (30.1830, -90.9912), "real_diam_m": 56.0, "real_height_m": 36.0, "color": "#c084fc"},
    {"id": "H2-SYNGAS-SH", "name": "Hydroformylation Syngas & Hydrogen Reformer", "category": "Utilities", "tank_zone": "neodol_alcohols", "rated_bpcd": 28.0, "design_temp_k": 680.0, "design_press_bar": 38.0, "thermal_mass_mj_k": 230.0, "electrical_mw": 7.2, "gps": (30.1852, -90.9952), "real_diam_m": 48.0, "real_height_m": 34.0, "color": "#facc15"},
    {"id": "SHELL-COGEN", "name": "Shell Geismar 112 MW Cogen & 42-Bar Steam (OSM)", "category": "Utilities", "tank_zone": "eo_glycols", "rated_bpcd": 112.0, "design_temp_k": 755.0, "design_press_bar": 42.0, "thermal_mass_mj_k": 380.0, "electrical_mw": -112.0, "gps": (30.1878, -90.9841), "real_diam_m": 66.0, "real_height_m": 34.0, "color": "#fde047"},
    {"id": "CW-SHELL", "name": "Geismar Cooling Water & Mississippi Intake", "category": "Utilities", "tank_zone": "alpha_olefins", "rated_bpcd": 980.0, "design_temp_k": 302.0, "design_press_bar": 5.2, "thermal_mass_mj_k": 350.0, "electrical_mw": 10.5, "gps": (30.1898, -90.9905), "real_diam_m": 64.0, "real_height_m": 20.0, "color": "#14b8a6"},
    {"id": "BIO-WWTP-SH", "name": "Circular Bio-Treater & Clarifier Complex", "category": "Environmental", "tank_zone": "alpha_olefins", "rated_bpcd": 55.0, "design_temp_k": 301.0, "design_press_bar": 1.6, "thermal_mass_mj_k": 190.0, "electrical_mw": 3.4, "gps": (30.1886, -90.9936), "real_diam_m": 74.0, "real_height_m": 12.0, "color": "#34d399"},
    {"id": "RAIL-SHELL", "name": "Hwy 75 Multi-Track Chemical Railcar Rack", "category": "Export", "tank_zone": "river_rail_export", "rated_bpcd": 95.0, "design_temp_k": 305.0, "design_press_bar": 3.2, "thermal_mass_mj_k": 170.0, "electrical_mw": 2.6, "gps": (30.1826, -90.9996), "real_diam_m": 70.0, "real_height_m": 16.0, "color": "#10b981"},
    {"id": "DOCK-SHELL", "name": "Mississippi River Chemical Barge & Tanker Dock", "category": "Marine Export", "tank_zone": "river_rail_export", "rated_bpcd": 125.0, "design_temp_k": 304.0, "design_press_bar": 5.5, "thermal_mass_mj_k": 190.0, "electrical_mw": 3.8, "gps": (30.1795, -91.0052), "real_diam_m": 54.0, "real_height_m": 18.0, "color": "#22d3ee"},
    {"id": "FL-SHELL-MAIN", "name": "Shell Geismar Elevated Olefins / EO Flare", "category": "Safety & Relief", "tank_zone": "eo_glycols", "rated_bpcd": 18.0, "design_temp_k": 610.0, "design_press_bar": 1.15, "thermal_mass_mj_k": 85.0, "electrical_mw": 0.4, "gps": (30.1912, -90.9852), "real_diam_m": 24.0, "real_height_m": 88.0, "color": "#ef4444"},
]

SHELL_EDGES: List[Dict[str, str]] = [
    {"from": "C2-FEED-SHELL", "to": "SHOP-AO12", "stream": "Ethylene Feed -> AO-1/2"},
    {"from": "C2-FEED-SHELL", "to": "SHOP-AO3", "stream": "Ethylene Feed -> AO-3"},
    {"from": "C2-FEED-SHELL", "to": "SHOP-AO4", "stream": "Ethylene Feed -> AO-4 (425 kt/yr)"},
    {"from": "C2-FEED-SHELL", "to": "EO-MEG-SHELL", "stream": "Ethylene -> EO Reactor"},
    {"from": "SHOP-AO12", "to": "FRAC-C4C20", "stream": "Crude Alpha Olefins"},
    {"from": "SHOP-AO3", "to": "FRAC-C4C20", "stream": "Crude Alpha Olefins"},
    {"from": "SHOP-AO4", "to": "FRAC-C4C20", "stream": "AO-4 Oligomer Effluent"},
    {"from": "FRAC-C4C20", "to": "NEODOL-1", "stream": "C11–C14 Internal Olefins"},
    {"from": "FRAC-C4C20", "to": "RAIL-SHELL", "stream": "LAO C4–C18 Rail Export"},
    {"from": "FRAC-C4C20", "to": "DOCK-SHELL", "stream": "LAO Barge / Tanker Export"},
    {"from": "H2-SYNGAS-SH", "to": "NEODOL-1", "stream": "Oxo Syngas (CO + H2)"},
    {"from": "NEODOL-1", "to": "ETHOX-SHELL", "stream": "NEODOL Alcohols"},
    {"from": "NEODOL-1", "to": "DOCK-SHELL", "stream": "Detergent Alcohol Export"},
    {"from": "EO-MEG-SHELL", "to": "MEG-PURIF", "stream": "Crude Glycol Solution"},
    {"from": "EO-MEG-SHELL", "to": "ETHOX-SHELL", "stream": "Ethylene Oxide Feed"},
    {"from": "MEG-PURIF", "to": "RAIL-SHELL", "stream": "Fiber-Grade MEG Rail"},
    {"from": "ETHOX-SHELL", "to": "RAIL-SHELL", "stream": "NEODOL Ethoxylates"},
    {"from": "SHELL-COGEN", "to": "SHOP-AO4", "stream": "42-Bar Process Steam"},
    {"from": "SHELL-COGEN", "to": "EO-MEG-SHELL", "stream": "42-Bar Steam / Power"},
    {"from": "CW-SHELL", "to": "SHOP-AO4", "stream": "Oligomerization Cooling Water"},
    {"from": "SHOP-AO4", "to": "FL-SHELL-MAIN", "stream": "Ethylene Recycle Relief"},
    {"from": "EO-MEG-SHELL", "to": "FL-SHELL-MAIN", "stream": "EO Reactor Relief"},
]


def enriched_shell_units() -> List[Dict[str, Any]]:
    return enrich_units_with_projection(SHELL_UNITS, SHELL_PROJECTION)


def fallback_shell_tanks() -> List[Dict[str, Any]]:
    pts = [
        (30.1845, -90.9990, 26.0), (30.1838, -91.0005, 28.0), (30.1825, -91.0020, 30.0),
        (30.1860, -90.9945, 24.0), (30.1872, -90.9922, 22.0), (30.1865, -90.9885, 24.0),
        (30.1852, -90.9875, 22.0), (30.1836, -90.9920, 20.0),
    ]
    out = []
    for idx, (lat, lon, diam) in enumerate(pts):
        zkey, zlbl, col = classify_shell_zone(lat, lon, diam)
        sx, sz = SHELL_PROJECTION.latlon_to_scene(lat, lon)
        h = shell_tank_height(diam)
        vol_m3 = math.pi * (diam * 0.5) ** 2 * h
        out.append({
            "osm_id": 960000 + idx, "lat": lat, "lon": lon,
            "scene_x": sx, "scene_z": sz, "diam_m": diam, "height_m": h,
            "zone": zkey, "zone_label": zlbl, "color": col,
            "capacity_m3": round(vol_m3, 1), "capacity_bbl": round(vol_m3 / 0.158987, 1),
        })
    return out


async def load_shell_geospatial(cache_dir: Path) -> Dict[str, Any]:
    return await load_osm_geospatial(
        cache_dir=cache_dir,
        site_id=SHELL_SITE_ID,
        proj=SHELL_PROJECTION,
        fence_way_id=SHELL_FENCE_WAY_ID,
        overpass_bbox=SHELL_OVERPASS_BBOX,
        fallback_fence=SHELL_FALLBACK_FENCE,
        classify_zone_fn=classify_shell_zone,
        pipe_style_fn=shell_pipe_style,
        fallback_tanks_fn=fallback_shell_tanks,
        cache_filename="shell_geismar_osm_3857.json",
        min_cached_tanks=20,
        min_live_tanks=20,
        tank_height_fn=shell_tank_height,
    )


async def fetch_shell_weather() -> Dict[str, Any]:
    return await fetch_site_weather(
        lat=SHELL_CENTER_LAT, lon=SHELL_CENTER_LON, location_label="Geismar, LA (Shell Chemical)", fallback_wind_dir=150.0
    )


async def fetch_shell_satellite_tile(cache_dir: Path) -> Tuple[bytes, bool]:
    return await fetch_site_satellite_tile(
        cache_dir=cache_dir, site_id=SHELL_SITE_ID, proj=SHELL_PROJECTION, tile_filename="shell_geismar_esri_3857_1536.jpg"
    )
