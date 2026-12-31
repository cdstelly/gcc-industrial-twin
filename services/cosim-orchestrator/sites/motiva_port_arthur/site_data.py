"""
Motiva Port Arthur Refinery Site-Specific Geospatial Constants, 22 EIA-820 Units,
29 Process Edges, and Zone/Pipeline Classifiers.

Delegates all conformal EPSG:3857 math, Overpass OSM fetching, Esri satellite tile
caching, and Open-Meteo weather fetching to `core/geo_loader.py`.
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

MOTIVA_SITE_ID = "motiva_port_arthur"
MOTIVA_FENCE_WAY_ID = 614046484
MOTIVA_CENTER_LAT = 29.8854
MOTIVA_CENTER_LON = -93.9628
MOTIVA_HALF_SPAN_M = 2200.0
MOTIVA_METERS_PER_UNIT = 25.0
MOTIVA_PLANE_UNITS = (MOTIVA_HALF_SPAN_M * 2.0) / MOTIVA_METERS_PER_UNIT  # 176.0
MOTIVA_OVERPASS_BBOX = "29.866,-93.982,29.905,-93.944"

MOTIVA_PROJECTION = GeoSiteProjection(
    center_lat=MOTIVA_CENTER_LAT,
    center_lon=MOTIVA_CENTER_LON,
    half_span_m=MOTIVA_HALF_SPAN_M,
    meters_per_unit=MOTIVA_METERS_PER_UNIT,
    image_size=1536,
)

MOTIVA_FALLBACK_FENCE: List[Tuple[float, float]] = [
    (29.9034, -93.9795),
    (29.9034, -93.9520),
    (29.8880, -93.9452),
    (29.8673, -93.9490),
    (29.8673, -93.9740),
    (29.8840, -93.9805),
    (29.9034, -93.9795),
]


def latlon_to_meters(lat: float, lon: float) -> Tuple[float, float]:
    return MOTIVA_PROJECTION.latlon_to_meters(lat, lon)


def latlon_to_scene(lat: float, lon: float) -> Tuple[float, float]:
    return MOTIVA_PROJECTION.latlon_to_scene(lat, lon)


def compute_satellite_bbox() -> Dict[str, Any]:
    return MOTIVA_PROJECTION.compute_satellite_bbox()


def classify_motiva_zone(lat: float, lon: float, diam_m: float) -> Tuple[str, str, str]:
    if lat >= 29.8925:
        return "crude", "North Crude Receiving Farm", "#38bdf8"
    if lon <= -93.9695:
        return "heavy_resid", "West Heavy / Resid Storage", "#f59e0b"
    if lat <= 29.8780:
        return "export", "South Finished Product & Export Farm", "#10b981"
    if diam_m >= 42.0:
        return "intermediate", "Central Intermediate / VGO Blending", "#60a5fa"
    return "day_tank", "Process Day-Tank / Run-Down", "#94a3b8"


def motiva_pipe_style(subst: str, name: str) -> Tuple[str, str]:
    s = f"{subst} {name}".lower()
    if "hydrogen" in s or "h2" in s:
        return "#a855f7", "Hydrogen (H₂)"
    if any(k in s for k in ("oil", "crude", "lucas", "nederland")):
        return "#06b6d4", "Crude Oil Feed"
    if any(k in s for k in ("gasoline", "diesel", "jet", "colonial", "refined", "product")):
        return "#10b981", "Refined Products"
    if any(k in s for k in ("ethylene", "propylene", "chemical")):
        return "#ec4899", "Petrochemical / Olefins"
    return "#f59e0b", "NGL / Natural Gas"


# 22-Unit Motiva Port Arthur Specification (SI Engineering Ratings + Satellite/OSM-Verified Pads)
MOTIVA_UNITS: List[Dict[str, Any]] = [
    {"id": "TF-CRUDE", "name": "North Crude Pump & Manifold", "category": "Storage", "tank_zone": "crude", "rated_bpcd": 656400, "design_temp_k": 302.0, "design_press_bar": 8.2, "thermal_mass_mj_k": 800.0, "electrical_mw": 3.5, "gps": (29.89350, -93.96212), "real_diam_m": 62.0, "real_height_m": 18.0, "color": "#38bdf8"},
    {"id": "VPS-2", "name": "VPS-2 Crude / Vacuum Unit", "category": "Distillation", "tank_zone": "crude", "rated_bpcd": 120000, "design_temp_k": 629.0, "design_press_bar": 2.35, "thermal_mass_mj_k": 210.0, "electrical_mw": 8.5, "gps": (29.89022, -93.96362), "real_diam_m": 80.0, "real_height_m": 58.0, "color": "#22d3ee"},
    {"id": "VPS-4", "name": "VPS-4 Crude / Vacuum Unit", "category": "Distillation", "tank_zone": "crude", "rated_bpcd": 211400, "design_temp_k": 632.0, "design_press_bar": 2.40, "thermal_mass_mj_k": 320.0, "electrical_mw": 14.2, "gps": (29.88943, -93.96253), "real_diam_m": 92.0, "real_height_m": 64.0, "color": "#22d3ee"},
    {"id": "VPS-5", "name": "VPS-5 Mega-CDU (CEP)", "category": "Distillation", "tank_zone": "crude", "rated_bpcd": 325000, "design_temp_k": 635.4, "design_press_bar": 2.49, "thermal_mass_mj_k": 450.0, "electrical_mw": 21.8, "gps": (29.89417, -93.97091), "real_diam_m": 110.0, "real_height_m": 74.0, "color": "#06b6d4"},
    {"id": "DCU-1", "name": "DCU-1 Delayed Coker", "category": "Resid Conversion", "tank_zone": "heavy_resid", "rated_bpcd": 63000, "design_temp_k": 768.0, "design_press_bar": 3.4, "thermal_mass_mj_k": 360.0, "electrical_mw": 9.4, "gps": (29.88876, -93.96025), "real_diam_m": 85.0, "real_height_m": 78.0, "color": "#f97316"},
    {"id": "DCU-2", "name": "DCU-2 CEP 4-Drum Coker", "category": "Resid Conversion", "tank_zone": "heavy_resid", "rated_bpcd": 95000, "design_temp_k": 771.0, "design_press_bar": 3.5, "thermal_mass_mj_k": 490.0, "electrical_mw": 13.8, "gps": (29.89323, -93.97201), "real_diam_m": 96.0, "real_height_m": 86.0, "color": "#ea580c"},
    {"id": "FCCU-3", "name": "FCCU-3 Fluid Cat Cracker", "category": "VGO Conversion", "tank_zone": "intermediate", "rated_bpcd": 89700, "design_temp_k": 803.0, "design_press_bar": 3.04, "thermal_mass_mj_k": 420.0, "electrical_mw": 18.5, "gps": (29.88967, -93.95861), "real_diam_m": 96.0, "real_height_m": 76.0, "color": "#ef4444"},
    {"id": "HCU-1", "name": "HCU-1 Hydrocracker", "category": "Hydrocracking", "tank_zone": "intermediate", "rated_bpcd": 45000, "design_temp_k": 665.0, "design_press_bar": 144.4, "thermal_mass_mj_k": 310.0, "electrical_mw": 14.0, "gps": (29.88730, -93.96089), "real_diam_m": 78.0, "real_height_m": 44.0, "color": "#8b5cf6"},
    {"id": "HCU-2", "name": "HCU-2 CEP Hydrocracker", "category": "Hydrocracking", "tank_zone": "intermediate", "rated_bpcd": 62300, "design_temp_k": 670.0, "design_press_bar": 148.6, "thermal_mass_mj_k": 380.0, "electrical_mw": 19.2, "gps": (29.89307, -93.97000), "real_diam_m": 88.0, "real_height_m": 48.0, "color": "#7c3aed"},
    {"id": "LUBE-1", "name": "LUBE-1 Group II/III Base Oil", "category": "Base Oils", "tank_zone": "intermediate", "rated_bpcd": 40000, "design_temp_k": 603.0, "design_press_bar": 128.5, "thermal_mass_mj_k": 290.0, "electrical_mw": 11.4, "gps": (29.88651, -93.95651), "real_diam_m": 92.0, "real_height_m": 42.0, "color": "#14b8a6"},
    {"id": "GOHT-1", "name": "GOHT-1 Gas Oil Hydrotreater", "category": "Hydrotreating", "tank_zone": "intermediate", "rated_bpcd": 128000, "design_temp_k": 651.0, "design_press_bar": 82.4, "thermal_mass_mj_k": 240.0, "electrical_mw": 8.8, "gps": (29.88777, -93.96271), "real_diam_m": 78.0, "real_height_m": 38.0, "color": "#3b82f6"},
    {"id": "NHT-1", "name": "NHT-1 Naphtha/Jet HT", "category": "Hydrotreating", "tank_zone": "day_tank", "rated_bpcd": 165000, "design_temp_k": 584.0, "design_press_bar": 30.0, "thermal_mass_mj_k": 210.0, "electrical_mw": 6.4, "gps": (29.88560, -93.96029), "real_diam_m": 78.0, "real_height_m": 38.0, "color": "#3b82f6"},
    {"id": "DHT-1", "name": "DHT-1 ULSD Diesel HT", "category": "Hydrotreating", "tank_zone": "day_tank", "rated_bpcd": 189800, "design_temp_k": 621.0, "design_press_bar": 58.9, "thermal_mass_mj_k": 260.0, "electrical_mw": 9.8, "gps": (29.88350, -93.95970), "real_diam_m": 84.0, "real_height_m": 40.0, "color": "#2563eb"},
    {"id": "CRU-4", "name": "CRU-4 CCR Reformer", "category": "Reforming", "tank_zone": "day_tank", "rated_bpcd": 54000, "design_temp_k": 793.0, "design_press_bar": 5.3, "thermal_mass_mj_k": 250.0, "electrical_mw": 7.6, "gps": (29.88532, -93.96335), "real_diam_m": 74.0, "real_height_m": 54.0, "color": "#ec4899"},
    {"id": "CRU-5", "name": "CRU-5 CEP Reformer", "category": "Reforming", "tank_zone": "day_tank", "rated_bpcd": 67825, "design_temp_k": 796.0, "design_press_bar": 5.0, "thermal_mass_mj_k": 290.0, "electrical_mw": 9.2, "gps": (29.88334, -93.96380), "real_diam_m": 80.0, "real_height_m": 58.0, "color": "#db2777"},
    {"id": "ALKU-1", "name": "ALKU-1 Sulfuric Alkylation", "category": "Alkylation", "tank_zone": "day_tank", "rated_bpcd": 26500, "design_temp_k": 282.0, "design_press_bar": 8.9, "thermal_mass_mj_k": 180.0, "electrical_mw": 5.1, "gps": (29.88204, -93.96166), "real_diam_m": 70.0, "real_height_m": 48.0, "color": "#f43f5e"},
    {"id": "H2-SMR", "name": "H2-SMR Hydrogen Plant", "category": "Hydrogen", "tank_zone": "day_tank", "rated_bpcd": 210, "design_temp_k": 1100.0, "design_press_bar": 27.6, "thermal_mass_mj_k": 320.0, "electrical_mw": 6.0, "gps": (29.88441, -93.96531), "real_diam_m": 74.0, "real_height_m": 34.0, "color": "#a855f7"},
    {"id": "SRU-1", "name": "SRU-1 Claus Sulfur Complex", "category": "Sulfur Recovery", "tank_zone": "heavy_resid", "rated_bpcd": 1600, "design_temp_k": 1500.0, "design_press_bar": 1.8, "thermal_mass_mj_k": 350.0, "electrical_mw": 4.8, "gps": (29.88714, -93.96636), "real_diam_m": 78.0, "real_height_m": 46.0, "color": "#eab308"},
    {"id": "COGEN-1", "name": "Motiva Cogen Power & Steam", "category": "Utilities", "tank_zone": "day_tank", "rated_bpcd": 183, "design_temp_k": 715.0, "design_press_bar": 42.4, "thermal_mass_mj_k": 410.0, "electrical_mw": -183.0, "gps": (29.88860, -93.96572), "real_diam_m": 94.0, "real_height_m": 32.0, "color": "#fbbf24"},
    {"id": "CW-1", "name": "Main Cooling Water Tower", "category": "Utilities", "tank_zone": "day_tank", "rated_bpcd": 325000, "design_temp_k": 304.0, "design_press_bar": 4.7, "thermal_mass_mj_k": 600.0, "electrical_mw": 7.5, "gps": (29.88469, -93.95815), "real_diam_m": 82.0, "real_height_m": 22.0, "color": "#0ea5e9"},
    {"id": "FL-MAIN", "name": "Main Relief Flare Stack", "category": "Safety & Relief", "tank_zone": "heavy_resid", "rated_bpcd": 14, "design_temp_k": 550.0, "design_press_bar": 1.15, "thermal_mass_mj_k": 90.0, "electrical_mw": 0.4, "gps": (29.88520, -93.96991), "real_diam_m": 35.0, "real_height_m": 115.0, "color": "#f97316"},
    {"id": "PAD-1", "name": "South Product Export Manifold", "category": "Export", "tank_zone": "export", "rated_bpcd": 590000, "design_temp_k": 302.0, "design_press_bar": 10.8, "thermal_mass_mj_k": 500.0, "electrical_mw": 5.5, "gps": (29.87611, -93.96303), "real_diam_m": 62.0, "real_height_m": 16.0, "color": "#10b981"},
]

MOTIVA_EDGES: List[Dict[str, str]] = [
    {"from": "TF-CRUDE", "to": "VPS-2", "stream": "Crude Charge"},
    {"from": "TF-CRUDE", "to": "VPS-4", "stream": "Crude Charge"},
    {"from": "TF-CRUDE", "to": "VPS-5", "stream": "CEP Mega-Crude"},
    {"from": "VPS-2", "to": "DCU-1", "stream": "Vac Resid"},
    {"from": "VPS-4", "to": "DCU-2", "stream": "Vac Resid"},
    {"from": "VPS-5", "to": "DCU-2", "stream": "CEP Vac Resid"},
    {"from": "VPS-5", "to": "FCCU-3", "stream": "VGO Feed"},
    {"from": "VPS-4", "to": "GOHT-1", "stream": "Sour Gas Oil"},
    {"from": "VPS-5", "to": "LUBE-1", "stream": "Lube Distillate"},
    {"from": "DCU-1", "to": "GOHT-1", "stream": "Coker Gas Oil"},
    {"from": "DCU-2", "to": "HCU-2", "stream": "Heavy Coker GO"},
    {"from": "GOHT-1", "to": "FCCU-3", "stream": "Hydrotreated FCC Feed"},
    {"from": "VPS-2", "to": "NHT-1", "stream": "Straight-Run Naphtha"},
    {"from": "VPS-4", "to": "DHT-1", "stream": "Straight-Run Diesel"},
    {"from": "HCU-1", "to": "DHT-1", "stream": "Hydrocracked ULSD"},
    {"from": "HCU-2", "to": "PAD-1", "stream": "Jet-A & Clean Diesel"},
    {"from": "NHT-1", "to": "CRU-4", "stream": "Treated Naphtha"},
    {"from": "NHT-1", "to": "CRU-5", "stream": "CEP Reformer Feed"},
    {"from": "FCCU-3", "to": "ALKU-1", "stream": "C3/C4 Olefins"},
    {"from": "FCCU-3", "to": "PAD-1", "stream": "Cat Gasoline"},
    {"from": "CRU-4", "to": "PAD-1", "stream": "101 RON Reformate"},
    {"from": "CRU-5", "to": "PAD-1", "stream": "CEP Reformate"},
    {"from": "ALKU-1", "to": "PAD-1", "stream": "Clean Alkylate"},
    {"from": "DHT-1", "to": "PAD-1", "stream": "ULSD (<10 ppm S)"},
    {"from": "LUBE-1", "to": "PAD-1", "stream": "Group II/III Base Oils"},
    {"from": "H2-SMR", "to": "HCU-2", "stream": "High-Pressure H₂"},
    {"from": "COGEN-1", "to": "VPS-5", "stream": "600# HP Steam"},
    {"from": "CW-1", "to": "COGEN-1", "stream": "Cooling Water"},
    {"from": "FCCU-3", "to": "FL-MAIN", "stream": "API 521 Relief"},
]


def enriched_units() -> List[Dict[str, Any]]:
    return enrich_units_with_projection(MOTIVA_UNITS, MOTIVA_PROJECTION)


def synthetic_fallback_tanks() -> List[Dict[str, Any]]:
    """Fallback 182-tank layout if Overpass is offline on first boot."""
    tanks = []
    zones = [
        ("crude", "North Crude Receiving Farm", "#38bdf8", 29.8960, -93.9625, 42, 60.0),
        ("heavy_resid", "West Heavy / Resid Storage", "#f59e0b", 29.8880, -93.9720, 28, 36.0),
        ("intermediate", "Central Intermediate / VGO Blending", "#60a5fa", 29.8860, -93.9620, 36, 46.0),
        ("day_tank", "Process Day-Tank / Run-Down", "#94a3b8", 29.8840, -93.9650, 38, 22.0),
        ("export", "South Finished Product & Export Farm", "#10b981", 29.8745, -93.9630, 38, 44.0),
    ]
    tid = 900000
    for zkey, zlbl, col, blat, blon, cnt, diam in zones:
        cols = max(1, int(math.sqrt(cnt)))
        for i in range(cnt):
            r, c = divmod(i, cols)
            lat = blat + (r - cols * 0.5) * 0.0009
            lon = blon + (c - cols * 0.5) * 0.0011
            sx, sz = latlon_to_scene(lat, lon)
            mx, mz = latlon_to_meters(lat, lon)
            d = round(max(12.0, diam - (i % 6) * 2.5), 1)
            h = round(min(22.0, max(9.5, 8.5 + d * 0.18)), 1)
            cap_m3 = math.pi * (d * 0.5) ** 2 * h
            tanks.append(
                {
                    "osm_id": tid,
                    "lat": round(lat, 6),
                    "lon": round(lon, 6),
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
            tid += 1
    return tanks


async def load_motiva_geospatial(cache_dir: Path, force_refresh: bool = False) -> Dict[str, Any]:
    return await load_osm_geospatial(
        cache_dir=cache_dir,
        site_id=MOTIVA_SITE_ID,
        proj=MOTIVA_PROJECTION,
        fence_way_id=MOTIVA_FENCE_WAY_ID,
        overpass_bbox=MOTIVA_OVERPASS_BBOX,
        fallback_fence=MOTIVA_FALLBACK_FENCE,
        classify_zone_fn=classify_motiva_zone,
        pipe_style_fn=motiva_pipe_style,
        fallback_tanks_fn=synthetic_fallback_tanks,
        cache_filename="motiva_osm_cache_v2_3857.json",
        min_cached_tanks=50,
        min_live_tanks=20,
        force_refresh=force_refresh,
    )


async def fetch_port_arthur_weather() -> Dict[str, Any]:
    return await fetch_site_weather(
        lat=MOTIVA_CENTER_LAT,
        lon=MOTIVA_CENTER_LON,
        location_label="Port Arthur, TX",
        fallback_wind_dir=155.0,
    )


async def fetch_satellite_tile(cache_dir: Path) -> Tuple[bytes, bool]:
    return await fetch_site_satellite_tile(
        cache_dir=cache_dir,
        site_id=MOTIVA_SITE_ID,
        proj=MOTIVA_PROJECTION,
        tile_filename="motiva_esri_3857_1536.jpg",
    )
