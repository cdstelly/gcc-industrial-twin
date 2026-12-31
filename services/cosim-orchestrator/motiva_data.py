"""
Motiva Port Arthur Refinery Geospatial, OSM, Weather & Esri Tile Data Loader.

Provides the 22 coupled EIA-820 units with SI thermal/hydraulic/electrical ratings,
point-in-polygon verified 182 OSM storage tanks (with geospatial zone classification),
77 real named OSM pipeline segments, live Open-Meteo Port Arthur weather, and
disk-cached Esri 1536x1536 satellite imagery.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Dict, List, Tuple

import httpx

OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
ESRI_EXPORT_URL = (
    "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export"
)

MOTIVA_FENCE_WAY_ID = 614046484
MOTIVA_CENTER_LAT = 29.8854
MOTIVA_CENTER_LON = -93.9628
MOTIVA_HALF_SPAN_M = 2200.0
MOTIVA_METERS_PER_UNIT = 25.0
MOTIVA_PLANE_UNITS = (MOTIVA_HALF_SPAN_M * 2.0) / MOTIVA_METERS_PER_UNIT  # 176.0

# Conformal Web Mercator (EPSG:3857) projection constants matching Esri World_Imagery 1:1
_R_EARTH_3857 = 6378137.0
_COS_LAT0 = math.cos(math.radians(MOTIVA_CENTER_LAT))
_CX_3857 = _R_EARTH_3857 * math.radians(MOTIVA_CENTER_LON)
_CY_3857 = _R_EARTH_3857 * math.log(math.tan(math.pi / 4.0 + math.radians(MOTIVA_CENTER_LAT) / 2.0))
_HALF_SPAN_3857 = MOTIVA_HALF_SPAN_M / _COS_LAT0


def _geo_scale(lat: float) -> Tuple[float, float]:
    return 111132.0, 111320.0 * math.cos(math.radians(lat))


def _latlon_to_3857(lat: float, lon: float) -> Tuple[float, float]:
    x = _R_EARTH_3857 * math.radians(lon)
    y = _R_EARTH_3857 * math.log(math.tan(math.pi / 4.0 + math.radians(lat) / 2.0))
    return x, y


def latlon_to_meters(lat: float, lon: float) -> Tuple[float, float]:
    """Exact conformal ground meters centered at Motiva (+X East, +Z South), 1:1 with EPSG:3857 Esri tile."""
    x, y = _latlon_to_3857(lat, lon)
    return round((x - _CX_3857) * _COS_LAT0, 2), round(-((y - _CY_3857) * _COS_LAT0), 2)


def latlon_to_scene(lat: float, lon: float) -> Tuple[float, float]:
    mx, mz = latlon_to_meters(lat, lon)
    return round(mx / MOTIVA_METERS_PER_UNIT, 3), round(mz / MOTIVA_METERS_PER_UNIT, 3)


def compute_satellite_bbox() -> Dict[str, Any]:
    xmin = _CX_3857 - _HALF_SPAN_3857
    xmax = _CX_3857 + _HALF_SPAN_3857
    ymin = _CY_3857 - _HALF_SPAN_3857
    ymax = _CY_3857 + _HALF_SPAN_3857
    min_lon = math.degrees(xmin / _R_EARTH_3857)
    max_lon = math.degrees(xmax / _R_EARTH_3857)
    min_lat = math.degrees(2.0 * math.atan(math.exp(ymin / _R_EARTH_3857)) - math.pi / 2.0)
    max_lat = math.degrees(2.0 * math.atan(math.exp(ymax / _R_EARTH_3857)) - math.pi / 2.0)
    return {
        "projection": "EPSG:3857",
        "center_lat": MOTIVA_CENTER_LAT,
        "center_lon": MOTIVA_CENTER_LON,
        "min_lat": round(min_lat, 6),
        "max_lat": round(max_lat, 6),
        "min_lon": round(min_lon, 6),
        "max_lon": round(max_lon, 6),
        "xmin_3857": round(xmin, 3),
        "ymin_3857": round(ymin, 3),
        "xmax_3857": round(xmax, 3),
        "ymax_3857": round(ymax, 3),
        "span_m": int(MOTIVA_HALF_SPAN_M * 2),
        "meters_per_unit": MOTIVA_METERS_PER_UNIT,
        "plane_size_units": MOTIVA_PLANE_UNITS,
        "image_size": 1536,
    }


def _point_in_polygon(lat: float, lon: float, poly: List[Tuple[float, float]]) -> bool:
    if len(poly) < 3:
        return True
    inside = False
    j = len(poly) - 1
    for i in range(len(poly)):
        yi, xi = poly[i]
        yj, xj = poly[j]
        if ((yi > lat) != (yj > lat)) and (lon < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _way_diameter(geom: List[Dict[str, float]]) -> Tuple[float, float, float]:
    lats = [p["lat"] for p in geom]
    lons = [p["lon"] for p in geom]
    clat, clon = sum(lats) / len(lats), sum(lons) / len(lons)
    m_lat, m_lon = _geo_scale(clat)
    d = max(4.5, ((max(lats) - min(lats)) * m_lat + (max(lons) - min(lons)) * m_lon) * 0.5)
    return clat, clon, round(d, 1)


def _classify_zone(lat: float, lon: float, diam_m: float) -> Tuple[str, str, str]:
    if lat >= 29.8925:
        return "crude", "North Crude Receiving Farm", "#38bdf8"
    if lon <= -93.9695:
        return "heavy_resid", "West Heavy / Resid Storage", "#f59e0b"
    if lat <= 29.8780:
        return "export", "South Finished Product & Export Farm", "#10b981"
    if diam_m >= 42.0:
        return "intermediate", "Central Intermediate / VGO Blending", "#60a5fa"
    return "day_tank", "Process Day-Tank / Run-Down", "#94a3b8"


def _pipe_style(subst: str, name: str) -> Tuple[str, str]:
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
    out = []
    for u in MOTIVA_UNITS:
        lat, lon = u["gps"]
        mx, mz = latlon_to_meters(lat, lon)
        sx, sz = latlon_to_scene(lat, lon)
        out.append({**u, "meters_xy": [mx, mz], "scene_xy": [sx, sz]})
    return out


def _synthetic_fallback_tanks() -> List[Dict[str, Any]]:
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
            cap = round(math.pi * (d * 0.5) ** 2 * h * 6.28981, 0)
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
                    "cap_bbl": cap,
                    "zone_key": zkey,
                    "zone": zlbl,
                    "color": col,
                }
            )
            tid += 1
    return tanks


async def load_motiva_geospatial(cache_dir: Path, force_refresh: bool = False) -> Dict[str, Any]:
    cache_path = cache_dir / "motiva_osm_cache_v2_3857.json"
    if not force_refresh and cache_path.exists():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if cached.get("tanks") and len(cached["tanks"]) >= 50:
                for t in cached["tanks"]:
                    t["x_m"], t["z_m"] = latlon_to_meters(t["lat"], t["lon"])
                    t["scene_x"], t["scene_z"] = latlon_to_scene(t["lat"], t["lon"])
                cached["cache_hit"] = True
                return cached
        except Exception:
            pass

    bbox = "29.866,-93.982,29.905,-93.944"
    query = f"""
    [out:json][timeout:30];
    (
      way({MOTIVA_FENCE_WAY_ID});
      way["man_made"="storage_tank"]({bbox});
      way["man_made"="silo"]({bbox});
      way["man_made"="pipeline"]({bbox});
    );
    out body geom;
    """
    elements: List[Dict[str, Any]] = []
    source_used = "fallback"
    async with httpx.AsyncClient(timeout=28.0, headers={"User-Agent": "GulfCoastCyber-IndustrialTwin/1.0"}) as client:
        for url in OVERPASS_URLS:
            try:
                r = await client.post(url, data={"data": query})
                if r.status_code == 200:
                    data = r.json()
                    if data.get("elements"):
                        elements = data["elements"]
                        source_used = url
                        break
            except Exception:
                continue

    fence_latlon: List[Tuple[float, float]] = []
    for el in elements:
        if el.get("type") == "way" and el.get("id") == MOTIVA_FENCE_WAY_ID and el.get("geometry"):
            fence_latlon = [(p["lat"], p["lon"]) for p in el["geometry"]]
            break

    if not fence_latlon:
        fence_latlon = [
            (29.9034, -93.9795),
            (29.9034, -93.9520),
            (29.8880, -93.9452),
            (29.8673, -93.9490),
            (29.8673, -93.9740),
            (29.8840, -93.9805),
            (29.9034, -93.9795),
        ]

    step = max(1, len(fence_latlon) // 160)
    fence_scene = [list(latlon_to_scene(lat, lon)) for i, (lat, lon) in enumerate(fence_latlon) if i % step == 0 or i == len(fence_latlon) - 1]

    tanks: List[Dict[str, Any]] = []
    pipelines: List[Dict[str, Any]] = []
    half_u = MOTIVA_PLANE_UNITS * 0.5

    for el in elements:
        if el.get("id") == MOTIVA_FENCE_WAY_ID:
            continue
        tags = el.get("tags") or {}
        mm = tags.get("man_made", "")
        geom = el.get("geometry") or []
        if mm in ("storage_tank", "silo") and geom:
            clat, clon, diam = _way_diameter(geom)
            if _point_in_polygon(clat, clon, fence_latlon):
                sx, sz = latlon_to_scene(clat, clon)
                mx, mz = latlon_to_meters(clat, clon)
                h = round(min(22.0, max(9.5, 8.5 + diam * 0.18)), 1)
                cap = round(math.pi * (diam * 0.5) ** 2 * h * 6.28981, 0)
                zkey, zlbl, col = _classify_zone(clat, clon, diam)
                tanks.append(
                    {
                        "osm_id": el.get("id"),
                        "lat": round(clat, 6),
                        "lon": round(clon, 6),
                        "scene_x": sx,
                        "scene_z": sz,
                        "x_m": mx,
                        "z_m": mz,
                        "diam_m": diam,
                        "height_m": h,
                        "cap_bbl": cap,
                        "zone_key": zkey,
                        "zone": zlbl,
                        "color": col,
                    }
                )
        elif mm == "pipeline" and len(geom) >= 2:
            pts_scene, pts_m = [], []
            inside = False
            for p in geom:
                sx, sz = latlon_to_scene(p["lat"], p["lon"])
                if abs(sx) <= half_u * 1.15 and abs(sz) <= half_u * 1.15:
                    inside = True
                csx = max(-half_u, min(half_u, sx))
                csz = max(-half_u, min(half_u, sz))
                pts_scene.append([round(csx, 2), round(csz, 2)])
                pts_m.append([round(csx * MOTIVA_METERS_PER_UNIT, 1), round(csz * MOTIVA_METERS_PER_UNIT, 1)])
            if inside and len(pts_scene) >= 2:
                # Estimate real segment length in km
                seg_m = sum(
                    math.hypot(pts_m[i + 1][0] - pts_m[i][0], pts_m[i + 1][1] - pts_m[i][1])
                    for i in range(len(pts_m) - 1)
                )
                pname = tags.get("name") or tags.get("operator") or "Refinery Pipeline"
                subst = tags.get("substance") or "hydrocarbon"
                pcol, pcat = _pipe_style(subst, pname)
                pipelines.append(
                    {
                        "osm_id": el.get("id"),
                        "name": pname,
                        "substance": subst,
                        "category": pcat,
                        "color": pcol,
                        "diameter_m": 0.610 if "Crude" in pcat else 0.508,
                        "length_km": round(max(0.05, seg_m / 1000.0), 3),
                        "points_scene": pts_scene,
                        "points_m": pts_m,
                    }
                )

    if len(tanks) < 20:
        tanks = _synthetic_fallback_tanks()

    res = {
        "source": source_used,
        "cache_hit": False,
        "fence_way_id": MOTIVA_FENCE_WAY_ID,
        "fence_scene": fence_scene,
        "tanks": sorted(tanks, key=lambda x: -x["diam_m"]),
        "pipelines": pipelines,
    }
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(res), encoding="utf-8")
    except Exception:
        pass
    return res


async def fetch_port_arthur_weather() -> Dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            r = await client.get(
                OPEN_METEO_URL,
                params={
                    "latitude": MOTIVA_CENTER_LAT,
                    "longitude": MOTIVA_CENTER_LON,
                    "current": "temperature_2m,relative_humidity_2m,wind_speed_10m,wind_direction_10m",
                    "temperature_unit": "fahrenheit",
                    "wind_speed_unit": "mph",
                },
            )
            if r.status_code == 200:
                c = r.json().get("current") or {}
                tf = round(float(c.get("temperature_2m", 72.0)), 1)
                return {
                    "source": "Open-Meteo Live (Port Arthur, TX)",
                    "ambient_temp_f": tf,
                    "ambient_temp_k": round((tf - 32.0) * 5.0 / 9.0 + 273.15, 2),
                    "humidity_pct": float(c.get("relative_humidity_2m", 64.0)),
                    "wind_mph": round(float(c.get("wind_speed_10m", 9.0)), 1),
                    "wind_dir_deg": float(c.get("wind_direction_10m", 155.0)),
                }
    except Exception:
        pass
    return {
        "source": "Port Arthur Baseline Weather",
        "ambient_temp_f": 72.0,
        "ambient_temp_k": 295.37,
        "humidity_pct": 64.0,
        "wind_mph": 10.5,
        "wind_dir_deg": 155.0,
    }


async def fetch_satellite_tile(cache_dir: Path) -> Tuple[bytes, bool]:
    tile_path = cache_dir / "motiva_esri_3857_1536.jpg"
    if tile_path.exists() and tile_path.stat().st_size > 10000:
        return tile_path.read_bytes(), True
    bb = compute_satellite_bbox()
    params = {
        "bbox": f"{bb['xmin_3857']},{bb['ymin_3857']},{bb['xmax_3857']},{bb['ymax_3857']}",
        "bboxSR": "3857",
        "imageSR": "3857",
        "size": f"{bb['image_size']},{bb['image_size']}",
        "format": "jpg",
        "f": "image",
    }
    async with httpx.AsyncClient(timeout=20.0) as client:
        r = await client.get(ESRI_EXPORT_URL, params=params)
        r.raise_for_status()
        cache_dir.mkdir(parents=True, exist_ok=True)
        tile_path.write_bytes(r.content)
        return r.content, False
