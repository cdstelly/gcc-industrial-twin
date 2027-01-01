"""
ExxonMobil Baton Rouge Refinery & Chemical Complex (4045 Scenic Hwy, Baton Rouge, LA — 523,500 BPCD).

Exact OSM `way 1175113009` (88-point perimeter, 583 real OSM refinery tanks up to 74.1 m Ø),
18 satellite-verified process units (incl. PSLA Pipestills, historic PCLA FCCUs, Delayed Coker,
and 975 kt/yr Chemical Plant link), and 24 refining streams.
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

XOM_SITE_ID = "exxon_baton_rouge"
XOM_FENCE_WAY_ID = 1175113009
XOM_CENTER_LAT = 30.4835
XOM_CENTER_LON = -91.1810
XOM_HALF_SPAN_M = 2200.0
XOM_METERS_PER_UNIT = 25.0
XOM_OVERPASS_BBOX = "30.471,-91.195,30.495,-91.167"

XOM_PROJECTION = GeoSiteProjection(
    center_lat=XOM_CENTER_LAT,
    center_lon=XOM_CENTER_LON,
    half_span_m=XOM_HALF_SPAN_M,
    meters_per_unit=XOM_METERS_PER_UNIT,
    image_size=1536,
)

XOM_FALLBACK_FENCE: List[Tuple[float, float]] = [
    (30.4935, -91.1920),
    (30.4935, -91.1690),
    (30.4730, -91.1690),
    (30.4730, -91.1925),
    (30.4935, -91.1920),
]


def classify_xom_zone(lat: float, lon: float, diam_m: float) -> Tuple[str, str, str]:
    if lat >= 30.4865:
        return "crude_receipt", "North Crude & River Tank Farm", "#38bdf8"
    if lon >= -91.1775:
        return "fcc_gasoline", "East Blending & Colonial Export", "#10b981"
    if lat < 30.4800:
        return "resid_coker_export", "South Coker, Resid & Plantation", "#f59e0b"
    return "distillate_lubes", "Central ULSD, Jet & Base Lubes", "#a855f7"


def xom_pipe_style(subst: str, name: str) -> Tuple[str, str]:
    s = f"{subst} {name}".lower()
    if "crude" in s or "oil" in s:
        return "#f59e0b", "Mississippi Crude Header"
    if "gas" in s or "fuel" in s:
        return "#fde047", "Refinery Fuel Gas / H2"
    return "#38bdf8", "Colonial / Plantation Product Header"


def xom_tank_height(diam_m: float) -> float:
    return round(min(20.0, max(10.0, 9.0 + diam_m * 0.16)), 1)


# 18 Satellite-Verified ExxonMobil Baton Rouge Units positioned on real aerial refinery blocks
XOM_UNITS: List[Dict[str, Any]] = [
    {"id": "CRUDE-FEED-XOM", "name": "River Tanker & St. James Crude Receipt", "category": "Feedstock", "tank_zone": "crude_receipt", "rated_bpcd": 523500.0, "design_temp_k": 302.0, "design_press_bar": 12.0, "thermal_mass_mj_k": 240.0, "electrical_mw": 6.4, "gps": (30.4882, -91.1892), "real_diam_m": 62.0, "real_height_m": 18.0, "color": "#38bdf8"},
    {"id": "PSLA-7", "name": "Pipestill 7 Mega-CDU / VDU (Native C FMU)", "category": "Crude Distillation", "tank_zone": "crude_receipt", "rated_bpcd": 225000.0, "design_temp_k": 638.0, "design_press_bar": 2.8, "thermal_mass_mj_k": 540.0, "electrical_mw": 14.2, "gps": (30.4858, -91.1846), "real_diam_m": 82.0, "real_height_m": 58.0, "color": "#f97316"},
    {"id": "PSLA-10", "name": "Pipestill 10 Atmospheric / Vacuum Unit", "category": "Crude Distillation", "tank_zone": "crude_receipt", "rated_bpcd": 168500.0, "design_temp_k": 634.0, "design_press_bar": 2.6, "thermal_mass_mj_k": 440.0, "electrical_mw": 11.4, "gps": (30.4846, -91.1836), "real_diam_m": 74.0, "real_height_m": 52.0, "color": "#fb923c"},
    {"id": "PSLA-11", "name": "Pipestill 11 Crude Unit", "category": "Crude Distillation", "tank_zone": "crude_receipt", "rated_bpcd": 130000.0, "design_temp_k": 630.0, "design_press_bar": 2.5, "thermal_mass_mj_k": 380.0, "electrical_mw": 9.8, "gps": (30.4832, -91.1842), "real_diam_m": 68.0, "real_height_m": 48.0, "color": "#f59e0b"},
    {"id": "PCLA-2", "name": "Historic PCLA-2 Fluid Cat Cracker (Est. 1942)", "category": "Catalytic Cracking", "tank_zone": "fcc_gasoline", "rated_bpcd": 115000.0, "design_temp_k": 805.0, "design_press_bar": 2.4, "thermal_mass_mj_k": 460.0, "electrical_mw": 18.5, "gps": (30.4838, -91.1812), "real_diam_m": 76.0, "real_height_m": 68.0, "color": "#ef4444"},
    {"id": "PCLA-3", "name": "PCLA-3 Mega Fluid Catalytic Cracker (136k BPD)", "category": "Catalytic Cracking", "tank_zone": "fcc_gasoline", "rated_bpcd": 136100.0, "design_temp_k": 810.0, "design_press_bar": 2.6, "thermal_mass_mj_k": 510.0, "electrical_mw": 22.4, "gps": (30.4822, -91.1806), "real_diam_m": 84.0, "real_height_m": 74.0, "color": "#dc2626"},
    {"id": "COKER-2", "name": "Baton Rouge Delayed Coker (127.6k BPD)", "category": "Resid Upgrading", "tank_zone": "resid_coker_export", "rated_bpcd": 127600.0, "design_temp_k": 765.0, "design_press_bar": 3.4, "thermal_mass_mj_k": 490.0, "electrical_mw": 15.8, "gps": (30.4796, -91.1835), "real_diam_m": 78.0, "real_height_m": 64.0, "color": "#eab308"},
    {"id": "HCU-XOM", "name": "Catalytic Hydrocracker (28k BPD)", "category": "Hydroprocessing", "tank_zone": "distillate_lubes", "rated_bpcd": 27900.0, "design_temp_k": 668.0, "design_press_bar": 138.0, "thermal_mass_mj_k": 320.0, "electrical_mw": 12.6, "gps": (30.4816, -91.1828), "real_diam_m": 64.0, "real_height_m": 44.0, "color": "#a855f7"},
    {"id": "POWERFORM-1", "name": "Catalytic Powerformer / Octane Reformer", "category": "Gasoline Upgrading", "tank_zone": "fcc_gasoline", "rated_bpcd": 88000.0, "design_temp_k": 778.0, "design_press_bar": 14.5, "thermal_mass_mj_k": 310.0, "electrical_mw": 11.2, "gps": (30.4848, -91.1794), "real_diam_m": 64.0, "real_height_m": 46.0, "color": "#22d3ee"},
    {"id": "ALKY-XOM", "name": "Sulfuric Acid Alkylation Unit", "category": "Gasoline Upgrading", "tank_zone": "fcc_gasoline", "rated_bpcd": 42000.0, "design_temp_k": 284.0, "design_press_bar": 9.5, "thermal_mass_mj_k": 240.0, "electrical_mw": 8.4, "gps": (30.4810, -91.1790), "real_diam_m": 58.0, "real_height_m": 38.0, "color": "#06b6d4"},
    {"id": "HYDROFINER-1", "name": "ULSD & Aviation Jet Hydrofiner Complex", "category": "Hydroprocessing", "tank_zone": "distillate_lubes", "rated_bpcd": 145000.0, "design_temp_k": 625.0, "design_press_bar": 62.0, "thermal_mass_mj_k": 340.0, "electrical_mw": 13.5, "gps": (30.4830, -91.1782), "real_diam_m": 66.0, "real_height_m": 40.0, "color": "#8b5cf6"},
    {"id": "LUBE-XOM", "name": "Baton Rouge Base Lube Oil & Wax Plant", "category": "Lubricants", "tank_zone": "distillate_lubes", "rated_bpcd": 24000.0, "design_temp_k": 540.0, "design_press_bar": 18.0, "thermal_mass_mj_k": 260.0, "electrical_mw": 7.6, "gps": (30.4782, -91.1810), "real_diam_m": 64.0, "real_height_m": 36.0, "color": "#c084fc"},
    {"id": "CHEM-LINK", "name": "Baton Rouge Chemical Plant Feed Link (975 kt/yr)", "category": "Petrochemicals", "tank_zone": "crude_receipt", "rated_bpcd": 62000.0, "design_temp_k": 318.0, "design_press_bar": 28.0, "thermal_mass_mj_k": 210.0, "electrical_mw": 5.2, "gps": (30.4926, -91.1745), "real_diam_m": 58.0, "real_height_m": 32.0, "color": "#14b8a6"},
    {"id": "SRU-XOM", "name": "Claus Sulfur Recovery & Tail Gas Plant", "category": "Environmental", "tank_zone": "resid_coker_export", "rated_bpcd": 650.0, "design_temp_k": 590.0, "design_press_bar": 1.8, "thermal_mass_mj_k": 190.0, "electrical_mw": 4.2, "gps": (30.4778, -91.1846), "real_diam_m": 56.0, "real_height_m": 34.0, "color": "#facc15"},
    {"id": "COGEN-XOM", "name": "Baton Rouge 165 MW Turbine Cogen (OSM)", "category": "Utilities", "tank_zone": "crude_receipt", "rated_bpcd": 165.0, "design_temp_k": 768.0, "design_press_bar": 42.0, "thermal_mass_mj_k": 420.0, "electrical_mw": -165.0, "gps": (30.4897, -91.1875), "real_diam_m": 68.0, "real_height_m": 36.0, "color": "#fde047"},
    {"id": "DOCK-XOM", "name": "Mississippi River Deepwater Tanker & Barge Dock", "category": "Marine Terminal", "tank_zone": "crude_receipt", "rated_bpcd": 320000.0, "design_temp_k": 301.0, "design_press_bar": 8.5, "thermal_mass_mj_k": 220.0, "electrical_mw": 5.4, "gps": (30.4815, -91.1932), "real_diam_m": 64.0, "real_height_m": 18.0, "color": "#0ea5e9"},
    {"id": "COLONIAL-OUT", "name": "Colonial & Plantation Product Pipeline Station", "category": "Pipeline Export", "tank_zone": "fcc_gasoline", "rated_bpcd": 495000.0, "design_temp_k": 303.0, "design_press_bar": 48.0, "thermal_mass_mj_k": 240.0, "electrical_mw": 14.8, "gps": (30.4772, -91.1725), "real_diam_m": 66.0, "real_height_m": 20.0, "color": "#10b981"},
    {"id": "FL-XOM-MAIN", "name": "Baton Rouge Elevated Main Flare Stack", "category": "Safety & Relief", "tank_zone": "resid_coker_export", "rated_bpcd": 22.0, "design_temp_k": 640.0, "design_press_bar": 1.15, "thermal_mass_mj_k": 95.0, "electrical_mw": 0.5, "gps": (30.4864, -91.1818), "real_diam_m": 26.0, "real_height_m": 96.0, "color": "#f97316"},
]

XOM_EDGES: List[Dict[str, str]] = [
    {"from": "DOCK-XOM", "to": "CRUDE-FEED-XOM", "stream": "River Tanker Crude Receipt"},
    {"from": "CRUDE-FEED-XOM", "to": "PSLA-7", "stream": "Crude Charge (225k BPCD)"},
    {"from": "CRUDE-FEED-XOM", "to": "PSLA-10", "stream": "Crude Charge (168k BPCD)"},
    {"from": "CRUDE-FEED-XOM", "to": "PSLA-11", "stream": "Crude Charge (130k BPCD)"},
    {"from": "PSLA-7", "to": "PCLA-3", "stream": "VGO -> PCLA-3 Mega-FCCU"},
    {"from": "PSLA-10", "to": "PCLA-2", "stream": "VGO -> PCLA-2 Historic FCCU"},
    {"from": "PSLA-7", "to": "COKER-2", "stream": "Vacuum Resid -> Delayed Coker"},
    {"from": "PSLA-10", "to": "COKER-2", "stream": "Heavy Resid -> Coker"},
    {"from": "PSLA-11", "to": "HCU-XOM", "stream": "Heavy Gas Oil -> Hydrocracker"},
    {"from": "PSLA-7", "to": "POWERFORM-1", "stream": "Heavy Naphtha -> Powerformer"},
    {"from": "PSLA-11", "to": "HYDROFINER-1", "stream": "Diesel / Jet -> Hydrofiner"},
    {"from": "PSLA-10", "to": "LUBE-XOM", "stream": "Lube Distillate"},
    {"from": "PSLA-7", "to": "CHEM-LINK", "stream": "Light Naphtha -> BR Chemical Cracker"},
    {"from": "PCLA-3", "to": "ALKY-XOM", "stream": "C3/C4 Olefins -> Alkylation"},
    {"from": "PCLA-3", "to": "COLONIAL-OUT", "stream": "FCC Gasoline -> Colonial Pipeline"},
    {"from": "PCLA-2", "to": "COLONIAL-OUT", "stream": "FCC Gasoline Blendstock"},
    {"from": "POWERFORM-1", "to": "COLONIAL-OUT", "stream": "High-Octane Reformate"},
    {"from": "ALKY-XOM", "to": "COLONIAL-OUT", "stream": "Alkylate Blendstock"},
    {"from": "HYDROFINER-1", "to": "COLONIAL-OUT", "stream": "ULSD / Jet-A -> Colonial/Plantation"},
    {"from": "HCU-XOM", "to": "HYDROFINER-1", "stream": "Hydrocracked Distillate"},
    {"from": "COKER-2", "to": "SRU-XOM", "stream": "Acid Gas (H2S) -> Claus SRU"},
    {"from": "COGEN-XOM", "to": "PSLA-7", "stream": "600# Steam & 165 MW Power"},
    {"from": "PCLA-3", "to": "FL-XOM-MAIN", "stream": "FCC Wet Gas Relief"},
    {"from": "COKER-2", "to": "FL-XOM-MAIN", "stream": "Coker Blowdown Relief"},
]


def enriched_xom_units() -> List[Dict[str, Any]]:
    return enrich_units_with_projection(XOM_UNITS, XOM_PROJECTION)


def fallback_xom_tanks() -> List[Dict[str, Any]]:
    pts = [
        (30.4895, -91.1830, 54.0), (30.4895, -91.1790, 56.0), (30.4880, -91.1750, 50.0),
        (30.4855, -91.1735, 48.0), (30.4820, -91.1735, 48.0), (30.4785, -91.1745, 46.0),
        (30.4775, -91.1820, 44.0), (30.4835, -91.1870, 52.0),
    ]
    out = []
    for idx, (lat, lon, diam) in enumerate(pts):
        zkey, zlbl, col = classify_xom_zone(lat, lon, diam)
        sx, sz = XOM_PROJECTION.latlon_to_scene(lat, lon)
        h = xom_tank_height(diam)
        vol_m3 = math.pi * (diam * 0.5) ** 2 * h
        out.append({
            "osm_id": 970000 + idx, "lat": lat, "lon": lon,
            "scene_x": sx, "scene_z": sz, "diam_m": diam, "height_m": h,
            "zone": zkey, "zone_label": zlbl, "color": col,
            "capacity_m3": round(vol_m3, 1), "capacity_bbl": round(vol_m3 / 0.158987, 1),
        })
    return out


async def load_xom_geospatial(cache_dir: Path) -> Dict[str, Any]:
    return await load_osm_geospatial(
        cache_dir=cache_dir,
        site_id=XOM_SITE_ID,
        proj=XOM_PROJECTION,
        fence_way_id=XOM_FENCE_WAY_ID,
        overpass_bbox=XOM_OVERPASS_BBOX,
        fallback_fence=XOM_FALLBACK_FENCE,
        classify_zone_fn=classify_xom_zone,
        pipe_style_fn=xom_pipe_style,
        fallback_tanks_fn=fallback_xom_tanks,
        cache_filename="exxon_baton_rouge_osm_3857.json",
        min_cached_tanks=40,
        min_live_tanks=40,
        tank_height_fn=xom_tank_height,
    )


async def fetch_xom_weather() -> Dict[str, Any]:
    return await fetch_site_weather(
        lat=XOM_CENTER_LAT, lon=XOM_CENTER_LON, location_label="Baton Rouge, LA (ExxonMobil)", fallback_wind_dir=155.0
    )


async def fetch_xom_satellite_tile(cache_dir: Path) -> Tuple[bytes, bool]:
    return await fetch_site_satellite_tile(
        cache_dir=cache_dir, site_id=XOM_SITE_ID, proj=XOM_PROJECTION, tile_filename="exxon_baton_rouge_esri_3857_1536.jpg"
    )
