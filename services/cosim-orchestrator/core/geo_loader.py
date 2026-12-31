"""
Site-Agnostic Conformal Geospatial (EPSG:3857), OSM, Weather & Esri Satellite Loader.

Provides exact conformal Web Mercator projection matching Esri World_Imagery 1:1
for any industrial facility worldwide, plus disk-cached Overpass OSM tank/fence/pipeline
ingestion and live Open-Meteo weather fetching keyed by `site_id`.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx

OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
ESRI_EXPORT_URL = (
    "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export"
)
_R_EARTH_3857 = 6378137.0


def geo_scale(lat: float) -> Tuple[float, float]:
    return 111132.0, 111320.0 * math.cos(math.radians(lat))


def latlon_to_3857(lat: float, lon: float) -> Tuple[float, float]:
    x = _R_EARTH_3857 * math.radians(lon)
    y = _R_EARTH_3857 * math.log(math.tan(math.pi / 4.0 + math.radians(lat) / 2.0))
    return x, y


def point_in_polygon(lat: float, lon: float, poly: List[Tuple[float, float]]) -> bool:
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


def way_diameter(geom: List[Dict[str, float]]) -> Tuple[float, float, float]:
    lats = [p["lat"] for p in geom]
    lons = [p["lon"] for p in geom]
    clat, clon = sum(lats) / len(lats), sum(lons) / len(lons)
    m_lat, m_lon = geo_scale(clat)
    d = max(4.5, ((max(lats) - min(lats)) * m_lat + (max(lons) - min(lons)) * m_lon) * 0.5)
    return clat, clon, round(d, 1)


@dataclass(frozen=True)
class GeoSiteProjection:
    """Conformal EPSG:3857 ground-meter & Three.js scene projection centered on any facility."""

    center_lat: float
    center_lon: float
    half_span_m: float = 2200.0
    meters_per_unit: float = 25.0
    image_size: int = 1536

    @property
    def cos_lat0(self) -> float:
        return math.cos(math.radians(self.center_lat))

    @property
    def cx_3857(self) -> float:
        return _R_EARTH_3857 * math.radians(self.center_lon)

    @property
    def cy_3857(self) -> float:
        return _R_EARTH_3857 * math.log(math.tan(math.pi / 4.0 + math.radians(self.center_lat) / 2.0))

    @property
    def half_span_3857(self) -> float:
        return self.half_span_m / self.cos_lat0

    @property
    def plane_units(self) -> float:
        return (self.half_span_m * 2.0) / self.meters_per_unit

    def latlon_to_meters(self, lat: float, lon: float) -> Tuple[float, float]:
        x, y = latlon_to_3857(lat, lon)
        return round((x - self.cx_3857) * self.cos_lat0, 2), round(-((y - self.cy_3857) * self.cos_lat0), 2)

    def latlon_to_scene(self, lat: float, lon: float) -> Tuple[float, float]:
        mx, mz = self.latlon_to_meters(lat, lon)
        return round(mx / self.meters_per_unit, 3), round(mz / self.meters_per_unit, 3)

    def compute_satellite_bbox(self) -> Dict[str, Any]:
        xmin = self.cx_3857 - self.half_span_3857
        xmax = self.cx_3857 + self.half_span_3857
        ymin = self.cy_3857 - self.half_span_3857
        ymax = self.cy_3857 + self.half_span_3857
        min_lon = math.degrees(xmin / _R_EARTH_3857)
        max_lon = math.degrees(xmax / _R_EARTH_3857)
        min_lat = math.degrees(2.0 * math.atan(math.exp(ymin / _R_EARTH_3857)) - math.pi / 2.0)
        max_lat = math.degrees(2.0 * math.atan(math.exp(ymax / _R_EARTH_3857)) - math.pi / 2.0)
        return {
            "projection": "EPSG:3857",
            "center_lat": self.center_lat,
            "center_lon": self.center_lon,
            "min_lat": round(min_lat, 6),
            "max_lat": round(max_lat, 6),
            "min_lon": round(min_lon, 6),
            "max_lon": round(max_lon, 6),
            "xmin_3857": round(xmin, 3),
            "ymin_3857": round(ymin, 3),
            "xmax_3857": round(xmax, 3),
            "ymax_3857": round(ymax, 3),
            "span_m": int(self.half_span_m * 2),
            "meters_per_unit": self.meters_per_unit,
            "plane_size_units": self.plane_units,
            "image_size": self.image_size,
        }


def enrich_units_with_projection(
    units: List[Dict[str, Any]],
    proj: GeoSiteProjection,
) -> List[Dict[str, Any]]:
    out = []
    for u in units:
        lat, lon = u["gps"]
        mx, mz = proj.latlon_to_meters(lat, lon)
        sx, sz = proj.latlon_to_scene(lat, lon)
        out.append({**u, "meters_xy": [mx, mz], "scene_xy": [sx, sz]})
    return out


async def load_osm_geospatial(
    *,
    cache_dir: Path,
    site_id: str,
    proj: GeoSiteProjection,
    fence_way_id: Optional[int],
    overpass_bbox: str,
    fallback_fence: List[Tuple[float, float]],
    classify_zone_fn: Callable[[float, float, float], Tuple[str, str, str]],
    pipe_style_fn: Callable[[str, str], Tuple[str, str]],
    fallback_tanks_fn: Callable[[], List[Dict[str, Any]]],
    cache_filename: Optional[str] = None,
    min_cached_tanks: int = 3,
    min_live_tanks: int = 3,
    tank_height_fn: Optional[Callable[[float], float]] = None,
    force_refresh: bool = False,
) -> Dict[str, Any]:
    """Loads OSM perimeter fence, storage tanks, and pipelines for any site with conformal EPSG:3857 projection."""
    cache_path = cache_dir / (cache_filename or f"{site_id}_osm_cache_3857.json")
    if not force_refresh and cache_path.exists():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if cached.get("tanks") and len(cached["tanks"]) >= min_cached_tanks:
                for t in cached["tanks"]:
                    t["x_m"], t["z_m"] = proj.latlon_to_meters(t["lat"], t["lon"])
                    t["scene_x"], t["scene_z"] = proj.latlon_to_scene(t["lat"], t["lon"])
                cached["cache_hit"] = True
                return cached
        except Exception:
            pass

    fence_clause = f"way({fence_way_id});" if fence_way_id else ""
    query = f"""
    [out:json][timeout:30];
    (
      {fence_clause}
      way["man_made"="storage_tank"]({overpass_bbox});
      way["man_made"="silo"]({overpass_bbox});
      way["man_made"="pipeline"]({overpass_bbox});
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
    if fence_way_id:
        for el in elements:
            if el.get("type") == "way" and el.get("id") == fence_way_id and el.get("geometry"):
                fence_latlon = [(p["lat"], p["lon"]) for p in el["geometry"]]
                break
    if not fence_latlon:
        fence_latlon = list(fallback_fence)

    step = max(1, len(fence_latlon) // 160)
    fence_scene = [
        list(proj.latlon_to_scene(lat, lon))
        for i, (lat, lon) in enumerate(fence_latlon)
        if i % step == 0 or i == len(fence_latlon) - 1
    ]

    tanks: List[Dict[str, Any]] = []
    pipelines: List[Dict[str, Any]] = []
    half_u = proj.plane_units * 0.5
    default_h_fn = tank_height_fn or (lambda diam: round(min(22.0, max(9.5, 8.5 + diam * 0.18)), 1))

    for el in elements:
        if fence_way_id and el.get("id") == fence_way_id:
            continue
        tags = el.get("tags") or {}
        mm = tags.get("man_made", "")
        geom = el.get("geometry") or []
        if mm in ("storage_tank", "silo") and geom:
            clat, clon, diam = way_diameter(geom)
            if point_in_polygon(clat, clon, fence_latlon):
                sx, sz = proj.latlon_to_scene(clat, clon)
                mx, mz = proj.latlon_to_meters(clat, clon)
                h = default_h_fn(diam)
                cap_m3 = math.pi * (diam * 0.5) ** 2 * h
                cap_bbl = round(cap_m3 * 6.28981, 0)
                zkey, zlbl, col = classify_zone_fn(clat, clon, diam)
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
                        "cap_m3": round(cap_m3, 0),
                        "cap_bbl": cap_bbl,
                        "zone_key": zkey,
                        "zone": zlbl,
                        "color": col,
                    }
                )
        elif mm == "pipeline" and len(geom) >= 2:
            pts_scene, pts_m = [], []
            inside = False
            for p in geom:
                sx, sz = proj.latlon_to_scene(p["lat"], p["lon"])
                if abs(sx) <= half_u * 1.15 and abs(sz) <= half_u * 1.15:
                    inside = True
                csx = max(-half_u, min(half_u, sx))
                csz = max(-half_u, min(half_u, sz))
                pts_scene.append([round(csx, 2), round(csz, 2)])
                pts_m.append([round(csx * proj.meters_per_unit, 1), round(csz * proj.meters_per_unit, 1)])
            if inside and len(pts_scene) >= 2:
                seg_m = sum(
                    math.hypot(pts_m[i + 1][0] - pts_m[i][0], pts_m[i + 1][1] - pts_m[i][1])
                    for i in range(len(pts_m) - 1)
                )
                pname = tags.get("name") or tags.get("operator") or "Facility Pipeline"
                subst = tags.get("substance") or "hydrocarbon"
                pcol, pcat = pipe_style_fn(subst, pname)
                pipelines.append(
                    {
                        "osm_id": el.get("id"),
                        "name": pname,
                        "substance": subst,
                        "category": pcat,
                        "color": pcol,
                        "diameter_m": 0.610 if ("Crude" in pcat or "LNG" in pcat) else 0.508,
                        "length_km": round(max(0.05, seg_m / 1000.0), 3),
                        "points_scene": pts_scene,
                        "points_m": pts_m,
                    }
                )

    if len(tanks) < min_live_tanks:
        tanks = fallback_tanks_fn()

    res = {
        "source": source_used,
        "cache_hit": False,
        "fence_way_id": fence_way_id or 0,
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


async def fetch_site_weather(
    lat: float,
    lon: float,
    location_label: str,
    fallback_wind_dir: float = 155.0,
) -> Dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            r = await client.get(
                OPEN_METEO_URL,
                params={
                    "latitude": lat,
                    "longitude": lon,
                    "current": "temperature_2m,relative_humidity_2m,wind_speed_10m,wind_direction_10m",
                    "temperature_unit": "fahrenheit",
                    "wind_speed_unit": "mph",
                },
            )
            if r.status_code == 200:
                c = r.json().get("current") or {}
                tf = round(float(c.get("temperature_2m", 72.0)), 1)
                return {
                    "source": f"Open-Meteo Live ({location_label})",
                    "ambient_temp_f": tf,
                    "ambient_temp_k": round((tf - 32.0) * 5.0 / 9.0 + 273.15, 2),
                    "humidity_pct": float(c.get("relative_humidity_2m", 64.0)),
                    "wind_mph": round(float(c.get("wind_speed_10m", 9.0)), 1),
                    "wind_dir_deg": float(c.get("wind_direction_10m", fallback_wind_dir)),
                }
    except Exception:
        pass
    return {
        "source": f"{location_label} Baseline Weather",
        "ambient_temp_f": 72.0,
        "ambient_temp_k": 295.37,
        "humidity_pct": 64.0,
        "wind_mph": 10.5,
        "wind_dir_deg": fallback_wind_dir,
    }


async def fetch_site_satellite_tile(
    cache_dir: Path,
    site_id: str,
    proj: GeoSiteProjection,
    tile_filename: Optional[str] = None,
) -> Tuple[bytes, bool]:
    tile_path = cache_dir / (tile_filename or f"{site_id}_esri_3857_{proj.image_size}.jpg")
    if tile_path.exists() and tile_path.stat().st_size > 10000:
        return tile_path.read_bytes(), True
    bb = proj.compute_satellite_bbox()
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
