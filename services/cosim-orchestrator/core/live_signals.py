"""
Live Real-Time External Signals Module (`core/live_signals.py`).

Pulls 3 verified, zero-API-key federal & regional real-time telemetry feeds for all
7 Gulf Coast industrial facilities with non-blocking async HTTP, 5-minute TTL caching,
and deterministic graceful fallback:

  1. NOAA Hydrology & Coastal Marine Tides:
     - NOAA NWPS River Gauges (`api.water.noaa.gov/nwps/v1/gauges/{BTRL1,DONL1}`)
       for Mississippi River stage (ft), discharge (kcfs), and flood status.
     - NOAA CO-OPS Marine Stations (`api.tidesandcurrents.noaa.gov`):
       `8770822` (Texas Point, Sabine Pass), `8768094` (Calcasieu Pass),
       `8761927` (New Canal water temp) for live tide (ft MLLW) & intake water °C.
  2. MISO Real-Time Bulk Power Grid Telemetry:
     - `public-api.misoenergy.org/api/FuelMix` for live 5-min total grid load (MW),
       Natural Gas / Coal / Nuclear / Renewables breakdown, Grid Stress, and
       plant cogen export posture.
  3. NOAA NWS Active Weather Advisories + Open-Meteo Real-Time Air Quality:
     - `api.weather.gov/alerts/active?point=LAT,LON` for live federal advisories
       (Dense Fog, Gale/High Wind, Freeze, Tropical Storm/Hurricane).
     - `air-quality-api.open-meteo.com/v1/air-quality` for live GPS-pinned
       US AQI, PM2.5, SO2, NO2, O3, CO — establishing a real ambient background
       baseline combined with NVIDIA Warp 1.20 simulated plumes.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, List, Optional

import httpx

TTL_SECONDS = 300.0  # 5-minute cache to keep site switching instant (<1s)

# Per-site hydrologic / coastal station binding
SITE_HYDRO_CONFIG: Dict[str, Dict[str, Any]] = {
    "motiva_port_arthur": {
        "kind": "coastal",
        "station_id": "8770822",
        "station_name": "NOAA Texas Point, Sabine Pass",
        "water_temp_station": "8770822",
        "waterway": "Sabine-Neches Ship Channel",
    },
    "sabine_pass_lng": {
        "kind": "coastal",
        "station_id": "8770822",
        "station_name": "NOAA Texas Point, Sabine Pass",
        "water_temp_station": "8770822",
        "waterway": "Sabine Pass Marine Channel",
    },
    "lake_charles_cracker": {
        "kind": "coastal",
        "station_id": "8768094",
        "station_name": "NOAA Calcasieu Pass",
        "water_temp_station": "8770822",
        "waterway": "Calcasieu Ship Channel",
    },
    "exxon_baton_rouge": {
        "kind": "river",
        "gauge_id": "BTRL1",
        "station_name": "NOAA NWPS Mississippi River @ Baton Rouge",
        "water_temp_station": "8761927",
        "waterway": "Lower Mississippi River (Mile 228)",
        "low_stage_ft": 4.0,
        "high_stage_ft": 35.0,
    },
    "basf_geismar": {
        "kind": "river",
        "gauge_id": "DONL1",
        "flow_gauge_id": "BTRL1",
        "station_name": "NOAA NWPS Mississippi River @ Donaldsonville",
        "water_temp_station": "8761927",
        "waterway": "Lower Mississippi River (Mile 184)",
        "low_stage_ft": 2.5,
        "high_stage_ft": 27.0,
    },
    "shell_geismar": {
        "kind": "river",
        "gauge_id": "DONL1",
        "flow_gauge_id": "BTRL1",
        "station_name": "NOAA NWPS Mississippi River @ Donaldsonville",
        "water_temp_station": "8761927",
        "waterway": "Lower Mississippi River (Mile 183)",
        "low_stage_ft": 2.5,
        "high_stage_ft": 27.0,
    },
    "st_james_crude_hub": {
        "kind": "river",
        "gauge_id": "DONL1",
        "flow_gauge_id": "BTRL1",
        "station_name": "NOAA NWPS Mississippi River @ Donaldsonville",
        "water_temp_station": "8761927",
        "waterway": "Lower Mississippi River (Mile 158)",
        "low_stage_ft": 2.5,
        "high_stage_ft": 27.0,
    },
}

_HEADERS = {"User-Agent": "gcc-industrial-twin/1.2 (industrial-digital-twin)"}

# Shared TTL caches
_cache: Dict[str, tuple[float, Any]] = {}


def _cache_get(key: str, force: bool = False) -> Optional[Any]:
    if force:
        return None
    entry = _cache.get(key)
    if entry and (time.time() - entry[0]) < TTL_SECONDS:
        return entry[1]
    return None


def _cache_set(key: str, val: Any) -> Any:
    _cache[key] = (time.time(), val)
    return val


async def _fetch_noaa_nwps(client: httpx.AsyncClient, gauge_id: str, force: bool = False) -> Dict[str, Any]:
    ck = f"nwps:{gauge_id}"
    hit = _cache_get(ck, force)
    if hit is not None:
        return hit
    try:
        r = await client.get(f"https://api.water.noaa.gov/nwps/v1/gauges/{gauge_id}", headers=_HEADERS)
        if r.status_code == 200:
            d = r.json()
            obs = (d.get("status") or {}).get("observed") or {}
            prim = obs.get("primary")
            sec = obs.get("secondary")
            out = {
                "live": True,
                "gauge_id": gauge_id,
                "name": d.get("name") or gauge_id,
                "stage_ft": round(float(prim), 2) if prim is not None and float(prim) > -900 else None,
                "flow_kcfs": round(float(sec), 1) if sec is not None and float(sec) > -900 else None,
                "flood_category": str(obs.get("floodCategory") or "no_flooding"),
                "valid_time": obs.get("validTime") or "",
            }
            return _cache_set(ck, out)
    except Exception:
        pass
    return {
        "live": False,
        "gauge_id": gauge_id,
        "name": f"Mississippi River ({gauge_id})",
        "stage_ft": 13.4 if gauge_id == "BTRL1" else 7.2,
        "flow_kcfs": 360.0 if gauge_id == "BTRL1" else None,
        "flood_category": "no_flooding",
        "valid_time": "baseline",
    }


async def _fetch_coops_product(
    client: httpx.AsyncClient, station_id: str, product: str, units: str, datum: Optional[str] = None, force: bool = False
) -> Dict[str, Any]:
    ck = f"coops:{station_id}:{product}"
    hit = _cache_get(ck, force)
    if hit is not None:
        return hit
    params = {
        "date": "latest",
        "station": station_id,
        "product": product,
        "units": units,
        "time_zone": "gmt",
        "format": "json",
    }
    if datum:
        params["datum"] = datum
    try:
        r = await client.get("https://api.tidesandcurrents.noaa.gov/api/prod/datagetter", params=params, headers=_HEADERS)
        if r.status_code == 200:
            d = r.json()
            rows = d.get("data") or []
            if rows and rows[-1].get("v") not in (None, ""):
                out = {
                    "live": True,
                    "station_id": station_id,
                    "station_name": (d.get("metadata") or {}).get("name") or station_id,
                    "value": round(float(rows[-1]["v"]), 2),
                    "time_gmt": rows[-1].get("t") or "",
                }
                return _cache_set(ck, out)
    except Exception:
        pass
    fallback = 1.4 if product == "water_level" else 16.0
    return {"live": False, "station_id": station_id, "station_name": station_id, "value": fallback, "time_gmt": "baseline"}


async def fetch_miso_grid(client: httpx.AsyncClient, force: bool = False) -> Dict[str, Any]:
    ck = "miso:fuelmix"
    hit = _cache_get(ck, force)
    if hit is not None:
        return hit
    try:
        r = await client.get("https://public-api.misoenergy.org/api/FuelMix", headers=_HEADERS)
        if r.status_code == 200:
            d = r.json()
            total_mw = float(d.get("TotalMW") or 0.0)
            fuels: Dict[str, float] = {}
            for item in (d.get("Fuel") or {}).get("Type") or []:
                cat = str(item.get("CATEGORY") or "Other")
                try:
                    fuels[cat] = float(item.get("ACT") or 0.0)
                except Exception:
                    pass
            gas_mw = fuels.get("Natural Gas", 0.0)
            coal_mw = fuels.get("Coal", 0.0)
            nuc_mw = fuels.get("Nuclear", 0.0)
            wind_mw = fuels.get("Wind", 0.0)
            solar_mw = fuels.get("Solar", 0.0)
            gas_pct = round((gas_mw / total_mw) * 100.0, 1) if total_mw > 0 else 40.0
            ren_pct = round(((wind_mw + solar_mw) / total_mw) * 100.0, 1) if total_mw > 0 else 15.0
            stress = "PEAK" if total_mw >= 95_000 else ("ELEVATED" if total_mw >= 78_000 else "NORMAL")
            cogen_posture = (
                "MAX COGEN EXPORT (PEAK)" if stress == "PEAK"
                else ("EXPORT SURPLUS" if stress == "ELEVATED" else "BALANCED PARALLEL")
            )
            out = {
                "live": True,
                "source": "MISO Real-Time Bulk Grid",
                "ref_time": d.get("RefId") or "",
                "total_load_mw": round(total_mw, 0),
                "natural_gas_mw": round(gas_mw, 0),
                "natural_gas_pct": gas_pct,
                "coal_mw": round(coal_mw, 0),
                "nuclear_mw": round(nuc_mw, 0),
                "renewables_pct": ren_pct,
                "grid_stress": stress,
                "cogen_posture": cogen_posture,
            }
            return _cache_set(ck, out)
    except Exception:
        pass
    return {
        "live": False,
        "source": "MISO Grid Baseline",
        "ref_time": "baseline",
        "total_load_mw": 74000.0,
        "natural_gas_mw": 31000.0,
        "natural_gas_pct": 41.9,
        "coal_mw": 22800.0,
        "nuclear_mw": 10800.0,
        "renewables_pct": 12.5,
        "grid_stress": "NORMAL",
        "cogen_posture": "BALANCED PARALLEL",
    }


async def _fetch_air_quality(client: httpx.AsyncClient, site_id: str, lat: float, lon: float, force: bool = False) -> Dict[str, Any]:
    ck = f"aq:{site_id}"
    hit = _cache_get(ck, force)
    if hit is not None:
        return hit
    try:
        r = await client.get(
            "https://air-quality-api.open-meteo.com/v1/air-quality",
            params={
                "latitude": round(lat, 4),
                "longitude": round(lon, 4),
                "current": "us_aqi,pm2_5,nitrogen_dioxide,sulphur_dioxide,ozone,carbon_monoxide",
            },
            headers=_HEADERS,
        )
        if r.status_code == 200:
            c = r.json().get("current") or {}
            so2_ug = float(c.get("sulphur_dioxide") or 0.0)
            # 1 ppm SO2 ≈ 2620 µg/m³ at 25°C, 1 atm
            so2_ppm = round(so2_ug / 2620.0, 4)
            aqi = int(round(float(c.get("us_aqi") or 32)))
            cat = (
                "GOOD" if aqi <= 50
                else ("MODERATE" if aqi <= 100 else ("USG" if aqi <= 150 else "UNHEALTHY"))
            )
            out = {
                "live": True,
                "source": "Open-Meteo Real-Time Air Quality",
                "time_gmt": c.get("time") or "",
                "us_aqi": aqi,
                "aqi_category": cat,
                "pm2_5_ug_m3": round(float(c.get("pm2_5") or 0.0), 1),
                "so2_ug_m3": round(so2_ug, 1),
                "ambient_so2_ppm": so2_ppm,
                "no2_ug_m3": round(float(c.get("nitrogen_dioxide") or 0.0), 1),
                "ozone_ug_m3": round(float(c.get("ozone") or 0.0), 1),
                "co_ug_m3": round(float(c.get("carbon_monoxide") or 0.0), 0),
            }
            return _cache_set(ck, out)
    except Exception:
        pass
    return {
        "live": False,
        "source": "Ambient Baseline",
        "time_gmt": "baseline",
        "us_aqi": 35,
        "aqi_category": "GOOD",
        "pm2_5_ug_m3": 8.2,
        "so2_ug_m3": 4.0,
        "ambient_so2_ppm": 0.0015,
        "no2_ug_m3": 12.0,
        "ozone_ug_m3": 68.0,
        "co_ug_m3": 240.0,
    }


async def _fetch_nws_alerts(client: httpx.AsyncClient, site_id: str, lat: float, lon: float, force: bool = False) -> Dict[str, Any]:
    ck = f"nws:{site_id}"
    hit = _cache_get(ck, force)
    if hit is not None:
        return hit
    try:
        r = await client.get(
            "https://api.weather.gov/alerts/active",
            params={"point": f"{lat:.4f},{lon:.4f}"},
            headers=_HEADERS,
        )
        if r.status_code == 200:
            feats = r.json().get("features") or []
            alerts: List[Dict[str, Any]] = []
            for f in feats[:4]:
                p = f.get("properties") or {}
                alerts.append(
                    {
                        "event": p.get("event") or "Weather Advisory",
                        "severity": p.get("severity") or "Moderate",
                        "headline": p.get("headline") or p.get("event") or "",
                        "expires": p.get("expires") or "",
                    }
                )
            out = {
                "live": True,
                "source": "NOAA National Weather Service",
                "count": len(alerts),
                "alerts": alerts,
                "status": alerts[0]["event"] if alerts else "No Active Advisories",
            }
            return _cache_set(ck, out)
    except Exception:
        pass
    return {
        "live": False,
        "source": "NOAA NWS",
        "count": 0,
        "alerts": [],
        "status": "No Active Advisories",
    }


async def fetch_site_live_signals(
    site_id: str, lat: float, lon: float, *, force_refresh: bool = False
) -> Dict[str, Any]:
    """Fetch all 3 live external signals concurrently for a specific Gulf Coast facility."""
    cfg = SITE_HYDRO_CONFIG.get(site_id, SITE_HYDRO_CONFIG["motiva_port_arthur"])
    async with httpx.AsyncClient(timeout=5.0) as client:
        tasks: Dict[str, Any] = {
            "miso": fetch_miso_grid(client, force=force_refresh),
            "air": _fetch_air_quality(client, site_id, lat, lon, force=force_refresh),
            "nws": _fetch_nws_alerts(client, site_id, lat, lon, force=force_refresh),
            "wtemp": _fetch_coops_product(
                client, cfg["water_temp_station"], "water_temperature", "metric", force=force_refresh
            ),
        }
        if cfg["kind"] == "river":
            tasks["river"] = _fetch_noaa_nwps(client, cfg["gauge_id"], force=force_refresh)
            if cfg.get("flow_gauge_id"):
                tasks["flow_river"] = _fetch_noaa_nwps(client, cfg["flow_gauge_id"], force=force_refresh)
        else:
            tasks["tide"] = _fetch_coops_product(
                client, cfg["station_id"], "water_level", "english", datum="MLLW", force=force_refresh
            )

        keys = list(tasks.keys())
        results = await asyncio.gather(*tasks.values(), return_exceptions=True)
        res = {k: (v if not isinstance(v, Exception) else {}) for k, v in zip(keys, results)}

    wtemp_val = float((res.get("wtemp") or {}).get("value", 16.0))
    # Physically realistic plant cooling-water supply temperature driven by live river/coastal water intake
    # (blended with cooling-tower heat-rejection approach so winter water doesn't under-cool towers)
    coupled_cw_supply_c = round(max(21.0, min(34.5, wtemp_val + 11.5)), 1)

    if cfg["kind"] == "river":
        rv = res.get("river") or {}
        flv = res.get("flow_river") or rv
        stage_ft = rv.get("stage_ft")
        flow_kcfs = rv.get("flow_kcfs") or flv.get("flow_kcfs")
        fcat = str(rv.get("flood_category") or "no_flooding")
        if fcat not in ("no_flooding", "not_defined", ""):
            marine_status = f"FLOOD WATCH ({fcat.upper()})"
        elif stage_ft is not None and stage_ft <= cfg.get("low_stage_ft", 3.0):
            marine_status = "LOW-WATER DRAFT LIMIT"
        elif stage_ft is not None and stage_ft >= cfg.get("high_stage_ft", 30.0):
            marine_status = "HIGH-WATER CAUTION"
        else:
            marine_status = "NORMAL DRAFT"

        hydrology = {
            "kind": "river",
            "live": bool(rv.get("live")),
            "source": cfg["station_name"],
            "gauge_id": cfg["gauge_id"],
            "waterway": cfg["waterway"],
            "stage_ft": stage_ft,
            "flow_kcfs": flow_kcfs,
            "flood_category": fcat,
            "water_temp_c": round(wtemp_val, 1),
            "coupled_cw_supply_c": coupled_cw_supply_c,
            "marine_status": marine_status,
            "valid_time": rv.get("valid_time") or "",
        }
    else:
        td = res.get("tide") or {}
        tide_ft = td.get("value")
        if tide_ft is not None and tide_ft >= 4.0:
            marine_status = "STORM SURGE ALERT"
        elif tide_ft is not None and tide_ft <= -1.0:
            marine_status = "LOW-TIDE DRAFT CAUTION"
        else:
            marine_status = "NORMAL BERTH"
        hydrology = {
            "kind": "coastal",
            "live": bool(td.get("live")),
            "source": cfg["station_name"],
            "station_id": cfg["station_id"],
            "waterway": cfg["waterway"],
            "tide_ft_mllw": tide_ft,
            "water_temp_c": round(wtemp_val, 1),
            "coupled_cw_supply_c": coupled_cw_supply_c,
            "marine_status": marine_status,
            "valid_time": td.get("time_gmt") or "",
        }

    miso = res.get("miso") or {}
    air = res.get("air") or {}
    nws = res.get("nws") or {}
    live_count = sum(1 for x in (hydrology, miso, air) if x.get("live"))

    return {
        "site_id": site_id,
        "fetched_at_unix": round(time.time(), 1),
        "live_sources_ok": live_count,
        "live_sources_total": 3,
        "hydrology": hydrology,
        "power_grid": miso,
        "air_quality": air,
        "nws_alerts": nws,
    }


async def fetch_corridor_live_summary(force_refresh: bool = False) -> Dict[str, Any]:
    """Lightweight Gulf Coast corridor summary for Fleet Command (River + Sabine Tide + MISO Grid)."""
    async with httpx.AsyncClient(timeout=5.0) as client:
        btr, don, sab, wtemp, miso = await asyncio.gather(
            _fetch_noaa_nwps(client, "BTRL1", force=force_refresh),
            _fetch_noaa_nwps(client, "DONL1", force=force_refresh),
            _fetch_coops_product(client, "8770822", "water_level", "english", datum="MLLW", force=force_refresh),
            _fetch_coops_product(client, "8770822", "water_temperature", "metric", force=force_refresh),
            fetch_miso_grid(client, force=force_refresh),
            return_exceptions=True,
        )
    btr = btr if isinstance(btr, dict) else {}
    don = don if isinstance(don, dict) else {}
    sab = sab if isinstance(sab, dict) else {}
    wtemp = wtemp if isinstance(wtemp, dict) else {}
    miso = miso if isinstance(miso, dict) else {}
    return {
        "mississippi_br_ft": btr.get("stage_ft"),
        "mississippi_br_kcfs": btr.get("flow_kcfs"),
        "mississippi_don_ft": don.get("stage_ft"),
        "sabine_tide_ft": sab.get("value"),
        "gulf_water_temp_c": wtemp.get("value"),
        "miso_load_mw": miso.get("total_load_mw"),
        "miso_gas_pct": miso.get("natural_gas_pct"),
        "miso_stress": miso.get("grid_stress", "NORMAL"),
        "live": bool(btr.get("live") or sab.get("live") or miso.get("live")),
    }
