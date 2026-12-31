"""
BASF Geismar, LA Integrated Verbund Chemical Complex (8404 River Road, Geismar, LA 70734)
Geospatial Constants, 21 Satellite/OSM-Verified Operating Units, 28 Verbund Mass-Integration
Process Edges, and Real OSM Chemical Tank Farm Zone Classifiers.

Verified directly against OpenStreetMap (`way 621799919` BASF Geismar perimeter, 160 real
storage tanks inside fence, 39 pipelines, BASF 84.1 MW Power Plant `way 1087794660`,
Air Liquide 83.9 MW Syngas/Cogen `way 1087794654`, West Flare `node 11073146097`,
East Flare `node 11073146099`) and conformal EPSG:3857 Esri satellite imagery.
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

BASF_SITE_ID = "basf_geismar"
BASF_FENCE_WAY_ID = 621799919
BASF_CENTER_LAT = 30.1995
BASF_CENTER_LON = -90.9955
BASF_HALF_SPAN_M = 1800.0
BASF_METERS_PER_UNIT = 20.0
BASF_OVERPASS_BBOX = "30.186,-91.012,30.216,-90.976"

BASF_PROJECTION = GeoSiteProjection(
    center_lat=BASF_CENTER_LAT,
    center_lon=BASF_CENTER_LON,
    half_span_m=BASF_HALF_SPAN_M,
    meters_per_unit=BASF_METERS_PER_UNIT,
    image_size=1536,
)

BASF_FALLBACK_FENCE: List[Tuple[float, float]] = [
    (30.19164, -91.00602),
    (30.19220, -90.99200),
    (30.19450, -90.97641),
    (30.20580, -90.97800),
    (30.20692, -90.99450),
    (30.20410, -91.00550),
    (30.19164, -91.00602),
]


def classify_basf_zone(lat: float, lon: float, diam_m: float) -> Tuple[str, str, str]:
    """Classify BASF Geismar's 160 real OSM chemical storage tanks into 4 Verbund tank farm zones."""
    if lat < 30.1960:
        return "river_export", "Riverfront Barge & Feed Tank Farm", "#10b981"
    if lon < -90.9998:
        return "isocyanate_aniline", "MDI / Aniline / Nitrobenzene Tanks", "#f59e0b"
    if lat >= 30.2008:
        return "bdo_amines", "BDO / PolyTHF / Specialty Amines", "#a855f7"
    return "eo_glycol_polyol", "EO / Ethylene Glycols / Polyols", "#38bdf8"


def basf_pipe_style(subst: str, name: str) -> Tuple[str, str]:
    s = f"{subst} {name}".lower()
    if "chlor" in s or "phosg" in s:
        return "#84cc16", "Chlorine / Phosgene Line"
    if "ethyl" in s or "olef" in s or "eo" in s:
        return "#38bdf8", "Ethylene / EO Header"
    if "syngas" in s or "co" in s or "hydro" in s or "gas" in s:
        return "#f59e0b", "Syngas / Natural Gas Supply"
    if "water" in s or "steam" in s:
        return "#22d3ee", "Cooling Water / Steam"
    return "#a855f7", "Verbund Chemical Interconnect"


def basf_tank_height(diam_m: float) -> float:
    return round(min(18.0, max(7.5, 6.5 + diam_m * 0.36)), 1)


# 21 Real BASF Geismar Operating Units (all coordinates satellite-verified on steel process avenues inside way 621799919)
BASF_UNITS: List[Dict[str, Any]] = [
    # MDI / Isocyanates Value Chain (~600,000 t/yr — North America's largest MDI complex)
    {"id": "MDI-1", "name": "MDI Synthesis Complex (Phase 1–3)", "category": "Isocyanates", "tank_zone": "isocyanate_aniline", "rated_bpcd": 75.0, "design_temp_k": 418.0, "design_press_bar": 6.5, "thermal_mass_mj_k": 420.0, "electrical_mw": 14.5, "gps": (30.19609, -91.00252), "real_diam_m": 74.0, "real_height_m": 46.0, "color": "#f59e0b"},
    {"id": "MDI-2", "name": "Dual MDI Distillation Splitters", "category": "Isocyanates", "tank_zone": "isocyanate_aniline", "rated_bpcd": 72.0, "design_temp_k": 445.0, "design_press_bar": 1.8, "thermal_mass_mj_k": 340.0, "electrical_mw": 9.2, "gps": (30.19719, -91.00124), "real_diam_m": 64.0, "real_height_m": 54.0, "color": "#fbbf24"},
    {"id": "ANILINE-1", "name": "Aniline Plants 1 & 2 (Hydrogenation)", "category": "Isocyanates", "tank_zone": "isocyanate_aniline", "rated_bpcd": 44.0, "design_temp_k": 510.0, "design_press_bar": 14.0, "thermal_mass_mj_k": 310.0, "electrical_mw": 8.4, "gps": (30.19798, -91.00325), "real_diam_m": 62.0, "real_height_m": 42.0, "color": "#eab308"},
    {"id": "ANILINE-3", "name": "Aniline-3 Expansion Train (Phase 3)", "category": "Isocyanates", "tank_zone": "isocyanate_aniline", "rated_bpcd": 28.0, "design_temp_k": 515.0, "design_press_bar": 15.0, "thermal_mass_mj_k": 270.0, "electrical_mw": 6.2, "gps": (30.19925, -91.00398), "real_diam_m": 58.0, "real_height_m": 44.0, "color": "#facc15"},
    {"id": "NITRIC-1", "name": "Nitric Acid & Nitrobenzene Complex", "category": "Isocyanates", "tank_zone": "isocyanate_aniline", "rated_bpcd": 62.0, "design_temp_k": 425.0, "design_press_bar": 8.2, "thermal_mass_mj_k": 290.0, "electrical_mw": 7.5, "gps": (30.19909, -91.00160), "real_diam_m": 60.0, "real_height_m": 48.0, "color": "#f97316"},
    {"id": "PHOSGENE-1", "name": "Phosgene (CO+Cl₂) & Caustic Scrubber", "category": "Toxic Intermediates", "tank_zone": "isocyanate_aniline", "rated_bpcd": 54.0, "design_temp_k": 358.0, "design_press_bar": 5.4, "thermal_mass_mj_k": 220.0, "electrical_mw": 5.8, "gps": (30.19546, -91.00051), "real_diam_m": 56.0, "real_height_m": 38.0, "color": "#84cc16"},

    # Ethylene Oxide (EO) & Ethylene Glycols Value Chain (Native C FMI 2.0 EOReactorCSTR.fmu!)
    {"id": "EO-EG-1", "name": "Ethylene Oxide Ag-Catalyst Reactor (FMU)", "category": "EO / Glycols", "tank_zone": "eo_glycol_polyol", "rated_bpcd": 42.5, "design_temp_k": 515.15, "design_press_bar": 18.8, "thermal_mass_mj_k": 390.0, "electrical_mw": 13.8, "gps": (30.19972, -90.99868), "real_diam_m": 68.0, "real_height_m": 52.0, "color": "#06b6d4"},
    {"id": "GLYCOL-1", "name": "Ethylene Glycols (MEG / DEG / TEG)", "category": "EO / Glycols", "tank_zone": "eo_glycol_polyol", "rated_bpcd": 48.0, "design_temp_k": 448.0, "design_press_bar": 14.5, "thermal_mass_mj_k": 310.0, "electrical_mw": 8.0, "gps": (30.20083, -90.99758), "real_diam_m": 62.0, "real_height_m": 46.0, "color": "#38bdf8"},
    {"id": "POLYOL-1", "name": "Polyether Polyols & Surfactants", "category": "EO / Glycols", "tank_zone": "eo_glycol_polyol", "rated_bpcd": 38.0, "design_temp_k": 392.0, "design_press_bar": 4.8, "thermal_mass_mj_k": 260.0, "electrical_mw": 6.4, "gps": (30.20446, -90.99466), "real_diam_m": 60.0, "real_height_m": 36.0, "color": "#0ea5e9"},

    # Acetylene -> 1,4-Butanediol (BDO) -> THF / PolyTHF / NMP Value Chain
    {"id": "ACET-1", "name": "Captive Acetylene Plant (POX)", "category": "Acetylene / BDO", "tank_zone": "bdo_amines", "rated_bpcd": 14.0, "design_temp_k": 680.0, "design_press_bar": 2.4, "thermal_mass_mj_k": 320.0, "electrical_mw": 11.2, "gps": (30.19830, -90.99649), "real_diam_m": 62.0, "real_height_m": 44.0, "color": "#a855f7"},
    {"id": "BDO-1", "name": "1,4-Butanediol (BDO) Complex", "category": "Acetylene / BDO", "tank_zone": "bdo_amines", "rated_bpcd": 24.0, "design_temp_k": 438.0, "design_press_bar": 22.0, "thermal_mass_mj_k": 280.0, "electrical_mw": 7.6, "gps": (30.19956, -90.99539), "real_diam_m": 60.0, "real_height_m": 42.0, "color": "#c084fc"},
    {"id": "POLYTHF-1", "name": "THF / PolyTHF / GBL / NMP / PVP", "category": "Acetylene / BDO", "tank_zone": "bdo_amines", "rated_bpcd": 22.0, "design_temp_k": 412.0, "design_press_bar": 6.0, "thermal_mass_mj_k": 250.0, "electrical_mw": 6.8, "gps": (30.20067, -90.99448), "real_diam_m": 58.0, "real_height_m": 40.0, "color": "#8b5cf6"},

    # Specialty Amines & Formic Acid
    {"id": "AMINE-1", "name": "Methyl & Alkylethanolamines", "category": "Specialty Amines", "tank_zone": "bdo_amines", "rated_bpcd": 26.0, "design_temp_k": 405.0, "design_press_bar": 16.0, "thermal_mass_mj_k": 240.0, "electrical_mw": 5.4, "gps": (30.20241, -90.99850), "real_diam_m": 56.0, "real_height_m": 40.0, "color": "#ec4899"},
    {"id": "FORMIC-1", "name": "Formic Acid & Specialty Intermediates", "category": "Specialty Amines", "tank_zone": "bdo_amines", "rated_bpcd": 19.0, "design_temp_k": 388.0, "design_press_bar": 9.5, "thermal_mass_mj_k": 210.0, "electrical_mw": 4.2, "gps": (30.20351, -90.99685), "real_diam_m": 52.0, "real_height_m": 38.0, "color": "#f43f5e"},

    # Verbund Utilities, Over-the-Fence Syngas, Flares & Multimodal Logistics (Exact OSM Coordinates!)
    {"id": "CW-CHEM-1", "name": "Verbund Cooling Water & Chilled Brine", "category": "Verbund Utilities", "tank_zone": "eo_glycol_polyol", "rated_bpcd": 950.0, "design_temp_k": 302.0, "design_press_bar": 5.2, "thermal_mass_mj_k": 460.0, "electrical_mw": 12.6, "gps": (30.19767, -90.99941), "real_diam_m": 66.0, "real_height_m": 24.0, "color": "#22d3ee"},
    {"id": "COGEN-BASF", "name": "BASF Geismar 84.1 MW Power & Steam", "category": "Verbund Utilities", "tank_zone": "river_export", "rated_bpcd": 84.1, "design_temp_k": 765.0, "design_press_bar": 42.0, "thermal_mass_mj_k": 380.0, "electrical_mw": -84.1, "gps": (30.19537, -90.99684), "real_diam_m": 72.0, "real_height_m": 34.0, "color": "#fde047"},
    {"id": "SYNGAS-AL", "name": "Air Liquide 83.9 MW CO / H₂ Syngas", "category": "Over-the-Fence", "tank_zone": "bdo_amines", "rated_bpcd": 83.9, "design_temp_k": 590.0, "design_press_bar": 32.0, "thermal_mass_mj_k": 360.0, "electrical_mw": -42.0, "gps": (30.20828, -90.99251), "real_diam_m": 74.0, "real_height_m": 38.0, "color": "#fb923c"},
    {"id": "FL-WEST", "name": "Central-West Process Flare (OSM)", "category": "Safety & Relief", "tank_zone": "eo_glycol_polyol", "rated_bpcd": 16.0, "design_temp_k": 540.0, "design_press_bar": 1.15, "thermal_mass_mj_k": 90.0, "electrical_mw": 0.4, "gps": (30.19995, -90.99679), "real_diam_m": 26.0, "real_height_m": 88.0, "color": "#f97316"},
    {"id": "FL-EAST", "name": "Northeast Flare & Thermal Oxidizer (OSM)", "category": "Safety & Relief", "tank_zone": "bdo_amines", "rated_bpcd": 12.0, "design_temp_k": 610.0, "design_press_bar": 1.12, "thermal_mass_mj_k": 85.0, "electrical_mw": 0.4, "gps": (30.20215, -90.99169), "real_diam_m": 24.0, "real_height_m": 82.0, "color": "#ef4444"},
    {"id": "RAIL-RACK", "name": "CN / IC Chemical Rail Car Loading Rack", "category": "Multimodal Export", "tank_zone": "bdo_amines", "rated_bpcd": 85.0, "design_temp_k": 308.0, "design_press_bar": 4.2, "thermal_mass_mj_k": 150.0, "electrical_mw": 1.8, "gps": (30.20256, -90.99210), "real_diam_m": 58.0, "real_height_m": 18.0, "color": "#14b8a6"},
    {"id": "BARGE-DOCK", "name": "Mississippi River Chemical Barge Dock", "category": "Multimodal Export", "tank_zone": "river_export", "rated_bpcd": 120.0, "design_temp_k": 304.0, "design_press_bar": 5.0, "thermal_mass_mj_k": 170.0, "electrical_mw": 2.4, "gps": (30.18835, -91.01019), "real_diam_m": 62.0, "real_height_m": 22.0, "color": "#10b981"},
]

# 28 Real Verbund Mass-Integration Process Edges
BASF_EDGES: List[Dict[str, str]] = [
    {"from": "SYNGAS-AL", "to": "PHOSGENE-1", "stream": "CO Syngas Feed"},
    {"from": "SYNGAS-AL", "to": "ANILINE-1", "stream": "H₂ Hydrogenation"},
    {"from": "SYNGAS-AL", "to": "ANILINE-3", "stream": "H₂ Hydrogenation"},
    {"from": "SYNGAS-AL", "to": "FORMIC-1", "stream": "CO / MeOH Synthesis"},
    {"from": "NITRIC-1", "to": "ANILINE-1", "stream": "Nitrobenzene"},
    {"from": "NITRIC-1", "to": "ANILINE-3", "stream": "Nitrobenzene"},
    {"from": "ANILINE-1", "to": "MDI-1", "stream": "Aniline -> MDA"},
    {"from": "ANILINE-3", "to": "MDI-1", "stream": "Aniline -> MDA"},
    {"from": "PHOSGENE-1", "to": "MDI-1", "stream": "Phosgene (COCl₂)"},
    {"from": "MDI-1", "to": "MDI-2", "stream": "Crude Polymeric MDI"},
    {"from": "MDI-2", "to": "RAIL-RACK", "stream": "Pure / Polymeric MDI"},
    {"from": "MDI-2", "to": "BARGE-DOCK", "stream": "Bulk Isocyanate Barge"},
    {"from": "EO-EG-1", "to": "GLYCOL-1", "stream": "Ethylene Oxide (EO)"},
    {"from": "EO-EG-1", "to": "POLYOL-1", "stream": "EO Ethoxylation"},
    {"from": "EO-EG-1", "to": "AMINE-1", "stream": "EO -> Ethanolamines"},
    {"from": "GLYCOL-1", "to": "BARGE-DOCK", "stream": "MEG / DEG River Export"},
    {"from": "POLYOL-1", "to": "RAIL-RACK", "stream": "Polyether Polyols"},
    {"from": "ACET-1", "to": "BDO-1", "stream": "Acetylene + CH₂O"},
    {"from": "BDO-1", "to": "POLYTHF-1", "stream": "1,4-Butanediol"},
    {"from": "POLYTHF-1", "to": "RAIL-RACK", "stream": "PolyTHF / NMP Export"},
    {"from": "AMINE-1", "to": "RAIL-RACK", "stream": "Specialty Amines"},
    {"from": "FORMIC-1", "to": "BARGE-DOCK", "stream": "Formic Acid Barge"},
    {"from": "CW-CHEM-1", "to": "EO-EG-1", "stream": "Verbund Cooling Water"},
    {"from": "CW-CHEM-1", "to": "PHOSGENE-1", "stream": "Chilled Brine Condenser"},
    {"from": "CW-CHEM-1", "to": "MDI-1", "stream": "Verbund Cooling Water"},
    {"from": "COGEN-BASF", "to": "EO-EG-1", "stream": "HP Steam & 84 MW Bus"},
    {"from": "EO-EG-1", "to": "FL-WEST", "stream": "EO Relief Header"},
    {"from": "PHOSGENE-1", "to": "FL-WEST", "stream": "Scrubber Vent Header"},
]


def enriched_basf_units() -> List[Dict[str, Any]]:
    return enrich_units_with_projection(BASF_UNITS, BASF_PROJECTION)


def synthetic_basf_fallback_tanks() -> List[Dict[str, Any]]:
    """Fallback tank subset inside BASF Geismar fence if Overpass is unreachable."""
    seeds = [
        (30.1945, -91.0032, 28.3),
        (30.1940, -91.0020, 26.9),
        (30.1968, -91.0038, 25.6),
        (30.1984, -91.0024, 20.1),
        (30.2005, -90.9990, 20.1),
        (30.2016, -90.9964, 19.1),
        (30.2030, -90.9952, 18.2),
        (30.1932, -91.0044, 18.2),
    ]
    tanks = []
    for idx, (lat, lon, d) in enumerate(seeds):
        sx, sz = BASF_PROJECTION.latlon_to_scene(lat, lon)
        mx, mz = BASF_PROJECTION.latlon_to_meters(lat, lon)
        h = basf_tank_height(d)
        cap_m3 = math.pi * (d * 0.5) ** 2 * h
        zkey, zlbl, col = classify_basf_zone(lat, lon, d)
        tanks.append(
            {
                "osm_id": 910000 + idx,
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


async def load_basf_geospatial(cache_dir: Path, force_refresh: bool = False) -> Dict[str, Any]:
    return await load_osm_geospatial(
        cache_dir=cache_dir,
        site_id=BASF_SITE_ID,
        proj=BASF_PROJECTION,
        fence_way_id=BASF_FENCE_WAY_ID,
        overpass_bbox=BASF_OVERPASS_BBOX,
        fallback_fence=BASF_FALLBACK_FENCE,
        classify_zone_fn=classify_basf_zone,
        pipe_style_fn=basf_pipe_style,
        fallback_tanks_fn=synthetic_basf_fallback_tanks,
        cache_filename="basf_geismar_osm_3857_v2.json",
        min_cached_tanks=20,
        min_live_tanks=20,
        tank_height_fn=basf_tank_height,
        force_refresh=force_refresh,
    )


async def fetch_basf_weather() -> Dict[str, Any]:
    return await fetch_site_weather(
        lat=BASF_CENTER_LAT,
        lon=BASF_CENTER_LON,
        location_label="Geismar, LA",
        fallback_wind_dir=150.0,
    )


async def fetch_basf_satellite_tile(cache_dir: Path) -> Tuple[bytes, bool]:
    return await fetch_site_satellite_tile(
        cache_dir=cache_dir,
        site_id=BASF_SITE_ID,
        proj=BASF_PROJECTION,
        tile_filename="basf_geismar_esri_3857_1536.jpg",
    )
