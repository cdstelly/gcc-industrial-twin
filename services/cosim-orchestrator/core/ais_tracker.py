"""
Live Gulf Coast Marine AIS Vessel Tracker (`core/ais_tracker.py`).

Connects via a single lightweight background WebSocket to Open Waters AIS
(`wss://ais.openwaters.io/v1/stream`, CC0-1.0 license, zero API key required)
subscribed to the TX-LA Gulf Coast industrial corridor (`29.20°N..30.60°N`,
`-94.30°W..-90.50°W` = 5.3 sq deg, well within anonymous limits).

Provides:
  - Live vessel positions (`mmsi`, `lat`, `lon`, `sog_kn`, `cog_deg`, `nav_status`)
  - Automatic enrichment from AIS Type 5 / 24 static data (`name`, `ship_type`, `destination`)
  - Per-site proximity matching + 3D `EPSG:3857` `(scene_x, scene_z)` projection for vessels
    on the Sabine-Neches, Calcasieu, and Lower Mississippi rivers
  - Corridor-wide vessel list for the 7-Site Fleet Command map
"""

from __future__ import annotations

import asyncio
import json
import math
import time
from typing import Any, Dict, List, Optional

import websockets

OPENWATERS_WS_URL = "wss://ais.openwaters.io/v1/stream"
GULF_CORRIDOR_BBOX = [[29.20, -94.30, 30.60, -90.50]]
USER_AGENT = "gcc-industrial-twin/1.2 (gulf-coast-cyber; open-source-digital-twin)"
VESSEL_TTL_S = 1200.0  # Keep seen vessels for 20 min
MAX_VESSELS = 350

# Real Marine Berth / River Dock GPS coordinates per Gulf Coast facility for live AIS-to-Dock coupling
SITE_BERTH_GPS: Dict[str, tuple[str, float, float]] = {
    "motiva_port_arthur": ("PAD-1 Neches Terminal", 29.9185, -93.9285),
    "sabine_pass_lng": ("BERTH-1/2 LNG Jetty", 29.7445, -93.8685),
    "lake_charles_cracker": ("Calcasieu Ship Channel", 30.1850, -93.3180),
    "exxon_baton_rouge": ("DOCK-XOM River Berth", 30.4815, -91.1932),
    "basf_geismar": ("BARGE-DOCK Mile 184", 30.1945, -91.0165),
    "shell_geismar": ("DOCK-SHELL Mile 183", 30.1795, -91.0052),
    "st_james_crude_hub": ("DOCK-PLAINS / NuStar", 30.0090, -90.8580),
}

NAV_STATUS_LABELS: Dict[int, str] = {
    0: "Underway (Engine)",
    1: "At Anchor",
    2: "Not Under Command",
    3: "Restricted Maneuver",
    4: "Constrained by Draught",
    5: "Moored",
    6: "Aground",
    7: "Fishing",
    8: "Underway (Sail)",
    11: "Power-Driven Towing Astern",
    12: "Pushing Ahead / Towing",
    15: "Undefined",
}


def _classify_ship_type(code: Optional[int]) -> str:
    if code is None:
        return "Vessel"
    c = int(code)
    if 80 <= c <= 89:
        return "Tanker / Chemical / LNG"
    if 70 <= c <= 79:
        return "Cargo"
    if c in (31, 32, 52):
        return "Tug / Barge Tow"
    if 60 <= c <= 69:
        return "Passenger"
    if 50 <= c <= 59:
        return "Pilot / Port Vessel"
    if 30 <= c <= 39:
        return "Workboat / Dredger"
    return "Vessel"


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * r * math.asin(min(1.0, math.sqrt(a)))


class GulfCoastAISTracker:
    def __init__(self):
        self._vessels: Dict[int, Dict[str, Any]] = {}
        self._task: Optional[asyncio.Task] = None
        self.connected: bool = False
        self.messages_received: int = 0
        self.last_event_ts: float = 0.0
        self.last_error: str = ""

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run_loop())

    def _prune(self) -> None:
        now = time.time()
        stale = [m for m, v in self._vessels.items() if (now - v["last_seen_ts"]) > VESSEL_TTL_S]
        for m in stale:
            self._vessels.pop(m, None)
        if len(self._vessels) > MAX_VESSELS:
            by_age = sorted(self._vessels.items(), key=lambda kv: kv[1]["last_seen_ts"])
            for m, _ in by_age[: len(self._vessels) - MAX_VESSELS]:
                self._vessels.pop(m, None)

    def _ingest_event(self, ev: Dict[str, Any]) -> None:
        mmsi = ev.get("mmsi")
        if not mmsi:
            return
        try:
            mmsi_i = int(mmsi)
        except Exception:
            return

        now = time.time()
        self.messages_received += 1
        self.last_event_ts = now

        rec = self._vessels.get(mmsi_i) or {
            "mmsi": mmsi_i,
            "name": f"MMSI {mmsi_i}",
            "ship_type": "Vessel",
            "ship_type_code": None,
            "destination": "",
            "lat": None,
            "lon": None,
            "sog_kn": 0.0,
            "cog_deg": 0.0,
            "heading_deg": None,
            "nav_status_code": 15,
            "nav_status": "Active",
            "last_seen_ts": now,
        }
        rec["last_seen_ts"] = now

        lat = ev.get("lat")
        lon = ev.get("lon")
        msg = ev.get("message") or {}

        if lat is not None and lon is not None:
            try:
                fl, fn = float(lat), float(lon)
                if 28.5 <= fl <= 31.2 and -95.0 <= fn <= -89.5:
                    rec["lat"] = round(fl, 6)
                    rec["lon"] = round(fn, 6)
            except Exception:
                pass

        if isinstance(msg, dict):
            if msg.get("Sog") is not None:
                try:
                    sog = float(msg["Sog"])
                    if 0.0 <= sog <= 50.0:
                        rec["sog_kn"] = round(sog, 1)
                except Exception:
                    pass
            if msg.get("Cog") is not None:
                try:
                    cog = float(msg["Cog"])
                    if 0.0 <= cog < 360.0:
                        rec["cog_deg"] = round(cog, 1)
                except Exception:
                    pass
            if msg.get("TrueHeading") is not None:
                try:
                    hdg = int(msg["TrueHeading"])
                    if 0 <= hdg < 360:
                        rec["heading_deg"] = hdg
                except Exception:
                    pass
            if msg.get("NavigationalStatus") is not None:
                try:
                    ns = int(msg["NavigationalStatus"])
                    rec["nav_status_code"] = ns
                    rec["nav_status"] = NAV_STATUS_LABELS.get(ns, "Active")
                    if ns in (11, 12) and rec["ship_type"] == "Vessel":
                        rec["ship_type"] = "Tug / Barge Tow"
                except Exception:
                    pass
            name = (msg.get("Name") or msg.get("ShipName") or "").strip().strip("@")
            if name:
                rec["name"] = name
            dest = (msg.get("Destination") or "").strip().strip("@")
            if dest:
                rec["destination"] = dest
            st_code = msg.get("Type") or msg.get("ShipType")
            if st_code is not None:
                try:
                    rec["ship_type_code"] = int(st_code)
                    rec["ship_type"] = _classify_ship_type(int(st_code))
                except Exception:
                    pass

        self._vessels[mmsi_i] = rec
        if self.messages_received % 50 == 0:
            self._prune()

    async def _run_loop(self) -> None:
        backoff = 4.0
        while True:
            try:
                async with websockets.connect(
                    OPENWATERS_WS_URL,
                    additional_headers={"User-Agent": USER_AGENT},
                    open_timeout=10,
                    ping_interval=25,
                    ping_timeout=20,
                ) as ws:
                    await ws.send(json.dumps({"type": "subscribe", "bbox": GULF_CORRIDOR_BBOX}))
                    self.connected = True
                    self.last_error = ""
                    backoff = 4.0
                    async for raw in ws:
                        try:
                            ev = json.loads(raw)
                            if ev.get("type") == "event":
                                self._ingest_event(ev)
                        except Exception:
                            pass
            except Exception as exc:
                self.connected = False
                self.last_error = str(exc)[:160]
                await asyncio.sleep(backoff)
                backoff = min(60.0, backoff * 1.8)

    def get_site_snapshot(self, site_id: str, proj: Any, radius_km: float = 22.0) -> Dict[str, Any]:
        self._prune()
        clat, clon = float(proj.center_lat), float(proj.center_lon)
        half_u = float(proj.half_span_m) / float(proj.meters_per_unit)
        nearby: List[Dict[str, Any]] = []
        in_scene: List[Dict[str, Any]] = []
        now = time.time()

        for v in self._vessels.values():
            if v["lat"] is None or v["lon"] is None:
                continue
            d_km = _haversine_km(clat, clon, v["lat"], v["lon"])
            if d_km <= radius_km:
                sx, sz = proj.latlon_to_scene(v["lat"], v["lon"])
                inside = abs(sx) <= half_u * 1.05 and abs(sz) <= half_u * 1.05
                item = {
                    "mmsi": v["mmsi"],
                    "name": v["name"],
                    "ship_type": v["ship_type"],
                    "destination": v["destination"],
                    "lat": v["lat"],
                    "lon": v["lon"],
                    "sog_kn": v["sog_kn"],
                    "cog_deg": v["cog_deg"],
                    "nav_status": v["nav_status"],
                    "dist_km": round(d_km, 2),
                    "age_s": round(max(0.0, now - v["last_seen_ts"]), 0),
                    "in_scene": inside,
                    "scene_xy": [round(sx, 2), round(sz, 2)] if inside else None,
                }
                nearby.append(item)
                if inside:
                    in_scene.append(item)

        nearby.sort(key=lambda x: x["dist_km"])
        in_scene.sort(key=lambda x: x["dist_km"])
        tankers = sum(1 for x in nearby if "Tanker" in x["ship_type"])
        tugs = sum(1 for x in nearby if "Tug" in x["ship_type"])
        moored = sum(1 for x in nearby if x["nav_status"] in ("Moored", "At Anchor") or x["sog_kn"] <= 0.3)

        # Live AIS-to-Marine-Berth proximity coupling
        berth_name, blat, blon = SITE_BERTH_GPS.get(site_id, ("Marine Berth", clat, clon))
        at_berth = []
        approaching = []
        for x in nearby:
            bd = _haversine_km(blat, blon, x["lat"], x["lon"])
            if bd <= 2.5 and (x["sog_kn"] <= 3.0 or x["nav_status"] in ("Moored", "At Anchor", "Pushing Ahead / Towing")):
                at_berth.append({**x, "berth_dist_km": round(bd, 2)})
            elif bd <= 8.0 and x["sog_kn"] > 1.0:
                approaching.append({**x, "berth_dist_km": round(bd, 2)})
        at_berth.sort(key=lambda x: x["berth_dist_km"])
        approaching.sort(key=lambda x: x["berth_dist_km"])
        berth_status = (
            f"VESSEL AT BERTH ({len(at_berth)})"
            if at_berth
            else (f"APPROACH ({len(approaching)})" if approaching else "BERTH OPEN")
        )

        return {
            "live": self.connected or self.messages_received > 0,
            "connected": self.connected,
            "source": "Open Waters AIS (CC0-1.0)",
            "attribution": "https://openwaters.io/ais/",
            "corridor_total": len([v for v in self._vessels.values() if v["lat"] is not None]),
            "nearby_count": len(nearby),
            "in_scene_count": len(in_scene),
            "tankers_nearby": tankers,
            "tugs_nearby": tugs,
            "moored_count": moored,
            "berth_name": berth_name,
            "berth_status": berth_status,
            "vessels_at_berth": at_berth[:5],
            "approaching_berth": approaching[:5],
            "radius_km": radius_km,
            "messages_received": self.messages_received,
            "vessels": nearby[:24],
            "scene_vessels": in_scene[:18],
        }

    def get_corridor_snapshot(self, limit: int = 80) -> Dict[str, Any]:
        self._prune()
        now = time.time()
        all_v = [v for v in self._vessels.values() if v["lat"] is not None and v["lon"] is not None]
        all_v.sort(key=lambda x: -x["last_seen_ts"])
        items = [
            {
                "mmsi": v["mmsi"],
                "name": v["name"],
                "ship_type": v["ship_type"],
                "lat": v["lat"],
                "lon": v["lon"],
                "sog_kn": v["sog_kn"],
                "cog_deg": v["cog_deg"],
                "nav_status": v["nav_status"],
                "age_s": round(max(0.0, now - v["last_seen_ts"]), 0),
            }
            for v in all_v[:limit]
        ]
        return {
            "live": self.connected or len(all_v) > 0,
            "connected": self.connected,
            "source": "Open Waters AIS (CC0-1.0)",
            "total_vessels": len(all_v),
            "tanker_count": sum(1 for x in all_v if "Tanker" in x["ship_type"]),
            "tug_count": sum(1 for x in all_v if "Tug" in x["ship_type"]),
            "vessels": items,
        }


# Singleton tracker shared across the orchestrator
ais_tracker = GulfCoastAISTracker()
