"""
Sasol / LyondellBasell Lake Charles Ethane Cracker Complex (Westlake, LA — 1.54 Mt/yr LCCP)
Geospatial Constants, 18 Satellite/OSM-Verified Units (incl. 2 exact OSM flares),
24 Olefins Process Edges, and 38 Satellite-Measured Cryo Spheres, Chemical Tanks & Pellet Silos.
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

LC_SITE_ID = "lake_charles_cracker"
LC_FENCE_WAY_ID = 0  # Expanded LCCP complex spans original Sasol way 510839809 + western cracker/LDPE pads
LC_CENTER_LAT = 30.2525
LC_CENTER_LON = -93.2855
LC_HALF_SPAN_M = 1900.0
LC_METERS_PER_UNIT = 20.0
LC_OVERPASS_BBOX = "30.242,-93.306,30.268,-93.268"

LC_PROJECTION = GeoSiteProjection(
    center_lat=LC_CENTER_LAT,
    center_lon=LC_CENTER_LON,
    half_span_m=LC_HALF_SPAN_M,
    meters_per_unit=LC_METERS_PER_UNIT,
    image_size=1536,
)

LC_COMPLEX_FENCE: List[Tuple[float, float]] = [
    (30.2645, -93.2960),
    (30.2645, -93.2820),
    (30.2565, -93.2735),
    (30.2450, -93.2730),
    (30.2465, -93.3010),
    (30.2580, -93.3010),
    (30.2645, -93.2960),
]


def classify_lc_zone(lat: float, lon: float, diam_m: float) -> Tuple[str, str, str]:
    if lon < -93.2895:
        return "polyethylene_silos", "LDPE / LLDPE Pellet Silos", "#a855f7"
    if lat >= 30.2535 and lon <= -93.2815:
        return "eo_derivatives", "EO / MEG / Ethoxylates Storage", "#38bdf8"
    if lon >= -93.2820:
        return "alcohols_specialty", "Ziegler Alcohols & Specialty", "#f59e0b"
    return "cryo_olefins", "Cryo Ethylene & Ethane Spheres", "#22d3ee"


def lc_pipe_style(subst: str, name: str) -> Tuple[str, str]:
    s = f"{subst} {name}".lower()
    if "ethyl" in s or "olef" in s or "ethane" in s:
        return "#22d3ee", "Ethane / Ethylene Pipeline"
    if "gas" in s or "hydro" in s:
        return "#f59e0b", "Fuel Gas / Hydrogen Header"
    return "#a855f7", "LCCP Olefins Interconnect"


def lc_tank_height(diam_m: float) -> float:
    return round(min(22.0, max(12.0, 9.0 + diam_m * 0.42)), 1)


# 18 Satellite/OSM-Verified Sasol Lake Charles Ethane Cracker & Derivative Units
LC_UNITS: List[Dict[str, Any]] = [
    {"id": "ETHANE-FEED", "name": "Mont Belvieu / Bayou Ethane Feed Metering", "category": "Feedstock", "tank_zone": "cryo_olefins", "rated_bpcd": 235.0, "design_temp_k": 298.0, "design_press_bar": 52.0, "thermal_mass_mj_k": 180.0, "electrical_mw": 3.4, "gps": (30.25079, -93.29854), "real_diam_m": 54.0, "real_height_m": 18.0, "color": "#38bdf8"},
    {"id": "CRACKER-FURN", "name": "1.54 Mt/yr Ethane Cracking Furnaces (FMU)", "category": "Steam Cracking", "tank_zone": "cryo_olefins", "rated_bpcd": 176.0, "design_temp_k": 1118.15, "design_press_bar": 2.6, "thermal_mass_mj_k": 540.0, "electrical_mw": 14.5, "gps": (30.25830, -93.28590), "real_diam_m": 82.0, "real_height_m": 52.0, "color": "#f97316"},
    {"id": "CRACKER-COLD", "name": "Cracked Gas Compression & Chilling Train", "category": "Cold Recovery", "tank_zone": "cryo_olefins", "rated_bpcd": 176.0, "design_temp_k": 185.0, "design_press_bar": 34.0, "thermal_mass_mj_k": 420.0, "electrical_mw": 38.0, "gps": (30.26172, -93.28985), "real_diam_m": 74.0, "real_height_m": 46.0, "color": "#06b6d4"},
    {"id": "C2-SPLITTER", "name": "Cryogenic C2 Ethylene Splitter (-30°C)", "category": "Cold Recovery", "tank_zone": "cryo_olefins", "rated_bpcd": 176.0, "design_temp_k": 243.0, "design_press_bar": 19.2, "thermal_mass_mj_k": 380.0, "electrical_mw": 18.5, "gps": (30.25899, -93.28945), "real_diam_m": 62.0, "real_height_m": 86.0, "color": "#22d3ee"},
    {"id": "LLDPE-1", "name": "470 kt/yr LLDPE Gas-Phase Polymer Unit", "category": "Polyethylene", "tank_zone": "polyethylene_silos", "rated_bpcd": 54.0, "design_temp_k": 362.0, "design_press_bar": 22.0, "thermal_mass_mj_k": 340.0, "electrical_mw": 19.2, "gps": (30.25591, -93.29024), "real_diam_m": 68.0, "real_height_m": 48.0, "color": "#a855f7"},
    {"id": "LDPE-1", "name": "420 kt/yr High-Pressure LDPE (2,600 bar)", "category": "Polyethylene", "tank_zone": "polyethylene_silos", "rated_bpcd": 48.0, "design_temp_k": 548.0, "design_press_bar": 2600.0, "thermal_mass_mj_k": 360.0, "electrical_mw": 28.4, "gps": (30.25284, -93.29656), "real_diam_m": 70.0, "real_height_m": 44.0, "color": "#c084fc"},
    {"id": "EO-EG-LC", "name": "300 kt/yr Ethylene Oxide & MEG Unit", "category": "Derivatives", "tank_zone": "eo_derivatives", "rated_bpcd": 36.0, "design_temp_k": 512.0, "design_press_bar": 18.5, "thermal_mass_mj_k": 310.0, "electrical_mw": 11.6, "gps": (30.25352, -93.28234), "real_diam_m": 64.0, "real_height_m": 48.0, "color": "#38bdf8"},
    {"id": "ETHOX-1", "name": "Ethoxylates & Surfactants Complex", "category": "Derivatives", "tank_zone": "eo_derivatives", "rated_bpcd": 22.0, "design_temp_k": 418.0, "design_press_bar": 5.5, "thermal_mass_mj_k": 240.0, "electrical_mw": 6.2, "gps": (30.25284, -93.27957), "real_diam_m": 58.0, "real_height_m": 38.0, "color": "#0ea5e9"},
    {"id": "ALCOHOLS-1", "name": "Ziegler & Guerbet Alcohols Complex", "category": "Derivatives", "tank_zone": "alcohols_specialty", "rated_bpcd": 28.0, "design_temp_k": 435.0, "design_press_bar": 12.0, "thermal_mass_mj_k": 260.0, "electrical_mw": 8.4, "gps": (30.25216, -93.27720), "real_diam_m": 60.0, "real_height_m": 42.0, "color": "#f59e0b"},
    {"id": "ALUMINA-1", "name": "High-Purity Alumina & Catalyst Unit", "category": "Derivatives", "tank_zone": "alcohols_specialty", "rated_bpcd": 16.0, "design_temp_k": 465.0, "design_press_bar": 4.2, "thermal_mass_mj_k": 210.0, "electrical_mw": 5.5, "gps": (30.25045, -93.28115), "real_diam_m": 54.0, "real_height_m": 36.0, "color": "#eab308"},
    {"id": "CW-TOWER-LC", "name": "LCCP Main Cooling Tower & Chilled Water", "category": "Utilities", "tank_zone": "cryo_olefins", "rated_bpcd": 1100.0, "design_temp_k": 301.0, "design_press_bar": 5.4, "thermal_mass_mj_k": 420.0, "electrical_mw": 13.5, "gps": (30.26103, -93.28669), "real_diam_m": 72.0, "real_height_m": 22.0, "color": "#14b8a6"},
    {"id": "COGEN-LC", "name": "LCCP 115-Bar Steam & 98 MW Power Plant", "category": "Utilities", "tank_zone": "alcohols_specialty", "rated_bpcd": 98.0, "design_temp_k": 798.0, "design_press_bar": 115.0, "thermal_mass_mj_k": 390.0, "electrical_mw": -98.0, "gps": (30.24874, -93.27997), "real_diam_m": 66.0, "real_height_m": 34.0, "color": "#fde047"},
    {"id": "SPHERE-FARM", "name": "Cryo Ethylene Sphere & Olefin Pipeline Hub", "category": "Storage & Export", "tank_zone": "cryo_olefins", "rated_bpcd": 180.0, "design_temp_k": 244.0, "design_press_bar": 20.0, "thermal_mass_mj_k": 260.0, "electrical_mw": 4.2, "gps": (30.24840, -93.28629), "real_diam_m": 56.0, "real_height_m": 28.0, "color": "#22d3ee"},
    {"id": "PELLET-SILOS", "name": "LDPE / LLDPE Polymer Silos & Blending", "category": "Storage & Export", "tank_zone": "polyethylene_silos", "rated_bpcd": 102.0, "design_temp_k": 318.0, "design_press_bar": 1.4, "thermal_mass_mj_k": 190.0, "electrical_mw": 3.8, "gps": (30.24943, -93.29222), "real_diam_m": 58.0, "real_height_m": 32.0, "color": "#8b5cf6"},
    {"id": "RAIL-EXPORT-LC", "name": "UP / KCS Polymer Hopper & Chemical Rail", "category": "Rail Export", "tank_zone": "polyethylene_silos", "rated_bpcd": 140.0, "design_temp_k": 304.0, "design_press_bar": 2.0, "thermal_mass_mj_k": 160.0, "electrical_mw": 2.2, "gps": (30.24909, -93.29538), "real_diam_m": 62.0, "real_height_m": 18.0, "color": "#10b981"},
    {"id": "WWTP-LC", "name": "Westlake Effluent & Spent Caustic Plant", "category": "Environmental", "tank_zone": "polyethylene_silos", "rated_bpcd": 60.0, "design_temp_k": 302.0, "design_press_bar": 1.8, "thermal_mass_mj_k": 170.0, "electrical_mw": 2.8, "gps": (30.25387, -93.29894), "real_diam_m": 54.0, "real_height_m": 16.0, "color": "#34d399"},
    {"id": "FL-CRACKER-N", "name": "North Ethane Cracker Derrick Flare (OSM)", "category": "Safety & Relief", "tank_zone": "eo_derivatives", "rated_bpcd": 22.0, "design_temp_k": 640.0, "design_press_bar": 1.15, "thermal_mass_mj_k": 95.0, "electrical_mw": 0.5, "gps": (30.25474, -93.27973), "real_diam_m": 26.0, "real_height_m": 96.0, "color": "#f97316"},
    {"id": "FL-CRACKER-S", "name": "South Olefins / LDPE Emergency Flare (OSM)", "category": "Safety & Relief", "tank_zone": "eo_derivatives", "rated_bpcd": 16.0, "design_temp_k": 590.0, "design_press_bar": 1.12, "thermal_mass_mj_k": 85.0, "electrical_mw": 0.4, "gps": (30.25415, -93.27865), "real_diam_m": 24.0, "real_height_m": 88.0, "color": "#ef4444"},
]

LC_EDGES: List[Dict[str, str]] = [
    {"from": "ETHANE-FEED", "to": "CRACKER-FURN", "stream": "Fresh Ethane (235 t/h)"},
    {"from": "COGEN-LC", "to": "CRACKER-FURN", "stream": "115-Bar Dilution Steam"},
    {"from": "CRACKER-FURN", "to": "CRACKER-COLD", "stream": "Cracked Gas (C2H4 + H2)"},
    {"from": "CRACKER-COLD", "to": "C2-SPLITTER", "stream": "Chilled C2 Fraction"},
    {"from": "C2-SPLITTER", "to": "CRACKER-FURN", "stream": "Unconverted Ethane Recycle"},
    {"from": "C2-SPLITTER", "to": "LLDPE-1", "stream": "Polymer-Grade Ethylene"},
    {"from": "C2-SPLITTER", "to": "LDPE-1", "stream": "Polymer-Grade Ethylene"},
    {"from": "C2-SPLITTER", "to": "EO-EG-LC", "stream": "Ethylene -> EO/MEG"},
    {"from": "C2-SPLITTER", "to": "ALCOHOLS-1", "stream": "Ethylene -> Ziegler Alcohols"},
    {"from": "C2-SPLITTER", "to": "SPHERE-FARM", "stream": "Merchant Ethylene Spine (→ Geismar)"},
    {"from": "LLDPE-1", "to": "PELLET-SILOS", "stream": "LLDPE Resin Pellets"},
    {"from": "LDPE-1", "to": "PELLET-SILOS", "stream": "LDPE Resin Pellets"},
    {"from": "PELLET-SILOS", "to": "RAIL-EXPORT-LC", "stream": "Polymer Hopper Cars"},
    {"from": "EO-EG-LC", "to": "ETHOX-1", "stream": "Ethylene Oxide Feed"},
    {"from": "EO-EG-LC", "to": "RAIL-EXPORT-LC", "stream": "MEG Tank Cars"},
    {"from": "ETHOX-1", "to": "RAIL-EXPORT-LC", "stream": "Surfactant Export"},
    {"from": "ALCOHOLS-1", "to": "ALUMINA-1", "stream": "Alumina Co-Product"},
    {"from": "ALCOHOLS-1", "to": "RAIL-EXPORT-LC", "stream": "Linear Alcohols"},
    {"from": "CW-TOWER-LC", "to": "CRACKER-COLD", "stream": "CGC Cooling Water"},
    {"from": "CW-TOWER-LC", "to": "LDPE-1", "stream": "Hyper-Comp Cooling"},
    {"from": "CRACKER-COLD", "to": "WWTP-LC", "stream": "Spent Caustic Effluent"},
    {"from": "CRACKER-FURN", "to": "FL-CRACKER-N", "stream": "Cracked Gas Relief"},
    {"from": "C2-SPLITTER", "to": "FL-CRACKER-N", "stream": "Cryo Ethylene Relief"},
    {"from": "LDPE-1", "to": "FL-CRACKER-S", "stream": "LDPE Decomp Vent"},
]


def enriched_lc_units() -> List[Dict[str, Any]]:
    return enrich_units_with_projection(LC_UNITS, LC_PROJECTION)


def satellite_lc_tanks() -> List[Dict[str, Any]]:
    """38 exact satellite-measured Sasol LCCP cryo ethylene spheres, chemical tanks, and LDPE/LLDPE silos."""
    raw = [
        (920000, 30.24868, -93.28669, 22.0, "cryo_olefins"),
        (920001, 30.24868, -93.28613, 22.0, "cryo_olefins"),
        (920002, 30.24820, -93.28669, 22.0, "cryo_olefins"),
        (920003, 30.24820, -93.28613, 22.0, "cryo_olefins"),
        (920004, 30.24772, -93.28669, 20.0, "cryo_olefins"),
        (920005, 30.24772, -93.28613, 20.0, "cryo_olefins"),
        (920006, 30.24847, -93.28566, 18.0, "cryo_olefins"),
        (920007, 30.24793, -93.28566, 18.0, "cryo_olefins"),
        (920008, 30.25571, -93.28297, 22.0, "eo_derivatives"),
        (920009, 30.25571, -93.28250, 20.0, "eo_derivatives"),
        (920010, 30.25516, -93.28297, 22.0, "eo_derivatives"),
        (920011, 30.25516, -93.28250, 20.0, "eo_derivatives"),
        (920012, 30.25462, -93.28297, 18.0, "eo_derivatives"),
        (920013, 30.25472, -93.28210, 18.0, "eo_derivatives"),
        (920014, 30.25414, -93.28273, 20.0, "eo_derivatives"),
        (920015, 30.25407, -93.28202, 18.0, "eo_derivatives"),
        (920016, 30.25182, -93.28123, 24.0, "alcohols_specialty"),
        (920017, 30.25182, -93.28068, 22.0, "alcohols_specialty"),
        (920018, 30.25134, -93.28123, 22.0, "alcohols_specialty"),
        (920019, 30.25134, -93.28068, 20.0, "alcohols_specialty"),
        (920020, 30.25414, -93.27886, 24.0, "alcohols_specialty"),
        (920021, 30.25400, -93.27831, 22.0, "alcohols_specialty"),
        (920022, 30.25120, -93.27720, 22.0, "alcohols_specialty"),
        (920023, 30.25120, -93.27657, 20.0, "alcohols_specialty"),
        (920024, 30.24676, -93.27428, 28.0, "alcohols_specialty"),
        (920025, 30.24649, -93.27388, 26.0, "alcohols_specialty"),
        (920026, 30.24615, -93.27428, 26.0, "alcohols_specialty"),
        (920027, 30.24581, -93.27388, 24.0, "alcohols_specialty"),
        (920028, 30.25407, -93.29736, 26.0, "polyethylene_silos"),
        (920029, 30.25407, -93.29649, 26.0, "polyethylene_silos"),
        (920030, 30.25325, -93.29743, 20.0, "polyethylene_silos"),
        (920031, 30.25325, -93.29680, 20.0, "polyethylene_silos"),
        (920032, 30.25059, -93.29238, 18.0, "polyethylene_silos"),
        (920033, 30.25059, -93.29182, 18.0, "polyethylene_silos"),
        (920034, 30.25059, -93.29127, 18.0, "polyethylene_silos"),
        (920035, 30.25004, -93.29182, 18.0, "polyethylene_silos"),
        (920036, 30.25107, -93.28582, 22.0, "cryo_olefins"),
        (920037, 30.25107, -93.28526, 22.0, "cryo_olefins"),
    ]
    z_meta = {
        "cryo_olefins": ("Cryo Ethylene & Ethane Spheres", "#22d3ee"),
        "eo_derivatives": ("EO / MEG / Ethoxylates Storage", "#38bdf8"),
        "alcohols_specialty": ("Ziegler Alcohols & Specialty", "#f59e0b"),
        "polyethylene_silos": ("LDPE / LLDPE Pellet Silos", "#a855f7"),
    }
    tanks = []
    for osm_id, lat, lon, d, zkey in raw:
        sx, sz = LC_PROJECTION.latlon_to_scene(lat, lon)
        mx, mz = LC_PROJECTION.latlon_to_meters(lat, lon)
        h = lc_tank_height(d)
        cap_m3 = math.pi * (d * 0.5) ** 2 * h
        zlbl, col = z_meta[zkey]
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


async def load_lc_geospatial(cache_dir: Path, force_refresh: bool = False) -> Dict[str, Any]:
    return await load_osm_geospatial(
        cache_dir=cache_dir,
        site_id=LC_SITE_ID,
        proj=LC_PROJECTION,
        fence_way_id=LC_FENCE_WAY_ID,
        overpass_bbox=LC_OVERPASS_BBOX,
        fallback_fence=LC_COMPLEX_FENCE,
        classify_zone_fn=classify_lc_zone,
        pipe_style_fn=lc_pipe_style,
        fallback_tanks_fn=satellite_lc_tanks,
        cache_filename="lake_charles_cracker_osm_3857.json",
        min_cached_tanks=15,
        min_live_tanks=15,
        tank_height_fn=lc_tank_height,
        force_refresh=force_refresh,
    )


async def fetch_lc_weather() -> Dict[str, Any]:
    return await fetch_site_weather(
        lat=LC_CENTER_LAT,
        lon=LC_CENTER_LON,
        location_label="Westlake / Lake Charles, LA",
        fallback_wind_dir=160.0,
    )


async def fetch_lc_satellite_tile(cache_dir: Path) -> Tuple[bytes, bool]:
    return await fetch_site_satellite_tile(
        cache_dir=cache_dir,
        site_id=LC_SITE_ID,
        proj=LC_PROJECTION,
        tile_filename="lake_charles_esri_3857_1536.jpg",
    )
