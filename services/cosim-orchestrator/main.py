"""
Gulf Coast Cyber — Site-Agnostic Industrial Co-Simulation Orchestrator (`cosim-orchestrator`).

Coordinates any registered industrial `SitePack` (e.g., Motiva Port Arthur Refinery,
Sabine Pass LNG Terminal) through one unified engine:
  - Unified SI `SimClock` (Pause / 1x / 10x / 60x / 600x / 1440x / 3600x / Step)
  - Site-Pack Registry (`GET /api/sites`, `POST /api/sites/select`)
  - OpenUSD SimReady canonical plant topology (`shared/usd_simready.py`)
  - External physics solvers (`pandapipes`, `thermo`/`CoolProp`, `ht`, `fluids`, `FMPy`)
  - NVIDIA Warp 1.20 3D spatial plume & differentiable historian calibration (`warp-spatial`)
  - Bi-directional OT Gateway & Physics-Residual IDS (`ot-gateway`)
  - Agentic Plant Operations AI (`plant_chat.py`)
"""

from __future__ import annotations

import asyncio
import csv
import io
import os
import time
from collections import deque
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Set

import httpx
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel, ConfigDict

from core.ais_tracker import ais_tracker
from core.live_signals import fetch_site_live_signals
from core.purdue_sis import purdue_sis
from core.site_base import SitePack
from core.site_registry import SiteRegistry
from cyber_lab import fetch_ot_ids_and_audit, set_ot_spoof
from fleet_manager import build_fleet_overview, execute_fleet_scenario, reset_fleet
from fmu_runner import get_fmu_solver_settings, set_fmu_solver_mode
from plant_chat import answer_plant_question, get_lmstudio_status
from sim_clock import SimClock
from sites.basf_geismar import BASFGeismarSite
from sites.exxon_baton_rouge import ExxonBatonRougeSite
from sites.lake_charles_cracker import LakeCharlesCrackerSite
from sites.motiva_port_arthur import MotivaPortArthurSite
from sites.sabine_pass_lng import SabinePassLNGSite
from sites.shell_geismar import ShellGeismarSite
from sites.st_james_crude_hub import StJamesCrudeHubSite

WARP_SPATIAL_URL = os.getenv("WARP_SPATIAL_URL", "http://warp-spatial:8091")
OT_GATEWAY_URL = os.getenv("OT_GATEWAY_URL", "http://ot-gateway:8095")
PHYSICSNEMO_URL = os.getenv("PHYSICSNEMO_URL", "").strip()
CACHE_DIR = Path(os.getenv("CACHE_DIR", "/app/data_cache"))
SEED_CACHE_DIR = Path(os.getenv("SEED_CACHE_DIR", "/app/data_cache_seed"))
FMU_DIR = os.getenv("FMU_DIR", "/app/fmus")


def _seed_cache_dir() -> None:
    """Populate CACHE_DIR from bundled verified EPSG:3857 OSM/Esri seed files when missing."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    if not SEED_CACHE_DIR.is_dir():
        return
    import shutil
    for src in SEED_CACHE_DIR.iterdir():
        if src.is_file():
            dst = CACHE_DIR / src.name
            if not dst.exists() or dst.stat().st_size == 0:
                try:
                    shutil.copy2(src, dst)
                except Exception:
                    pass

app = FastAPI(title="Gulf Coast Cyber — Industrial Co-Simulation Orchestrator", version="2.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class OrchestratorRuntime:
    def __init__(self):
        self.clock = SimClock(sim_speed=60.0)
        self.registry = SiteRegistry(
            sites=[
                MotivaPortArthurSite(fmu_dir=FMU_DIR),
                SabinePassLNGSite(fmu_dir=FMU_DIR),
                LakeCharlesCrackerSite(fmu_dir=FMU_DIR),
                ExxonBatonRougeSite(fmu_dir=FMU_DIR),
                BASFGeismarSite(fmu_dir=FMU_DIR),
                ShellGeismarSite(fmu_dir=FMU_DIR),
                StJamesCrudeHubSite(),
            ],
            default_site_id="motiva_port_arthur",
        )
        self.last_plume: Dict[str, Any] = {}
        self.last_surrogate: Dict[str, Any] = {"available": False}
        self.flare_override_mscfh: Optional[float] = None
        self.wind_override_mph: Optional[float] = None
        self.wind_override_dir_deg: Optional[float] = None
        self.ws_clients: Set[WebSocket] = set()
        self.last_request_ts: float = time.time()
        self.history: Deque[Dict[str, float]] = deque(maxlen=120)
        self.active_cyber_drill: Optional[Dict[str, Any]] = None
        self.active_fleet_event: Optional[Dict[str, Any]] = None
        self.site_overrides: Dict[str, Dict[str, Any]] = {}
        self.live_signals_enabled: bool = True
        self.live_signals_by_site: Dict[str, Dict[str, Any]] = {}
        self._live_sig_ticks: int = 0
        self.last_cyber_ids: Dict[str, Any] = {
            "ids": {
                "status": "NOMINAL",
                "alert_count": 0,
                "highest_severity": "OK",
                "spoof": {"active": False},
                "reported_vs_physics": {},
                "alerts": [],
            },
            "audit": {"count": 0, "events": []},
        }
        self._ids_poll_counter: int = 0
        self.lock = asyncio.Lock()
        self._bg_task: Optional[asyncio.Task] = None

    @property
    def site(self) -> SitePack:
        return self.registry.active

    async def refresh_live_signals(self, site_id: Optional[str] = None, force: bool = False) -> Dict[str, Any]:
        sid = (site_id or self.registry.active_site_id).strip()
        site = self.registry.get(sid) or self.site
        sig = await fetch_site_live_signals(
            site.site_id,
            site.projection.center_lat,
            site.projection.center_lon,
            force_refresh=force,
        )
        self.live_signals_by_site[site.site_id] = sig
        if self.live_signals_enabled and site.initialized:
            cw_c = (sig.get("hydrology") or {}).get("coupled_cw_supply_c")
            if cw_c is not None:
                try:
                    site.apply_controls({"cw_supply_c": cw_c, "cw_supply_temp_c": cw_c})
                except Exception:
                    pass
        return sig

    async def initialize(self):
        _seed_cache_dir()
        ais_tracker.start()
        await self.registry.ensure_initialized(self.registry.active_site_id, CACHE_DIR)
        await self.refresh_live_signals(self.registry.active_site_id)
        await self.execute_step(sim_dt_s=1.0, commit=False)
        self._bg_task = asyncio.create_task(self._loop())

    async def _step_warp_plume(self, payload: Dict[str, Any]):
        try:
            async with httpx.AsyncClient(timeout=2.5) as client:
                r = await client.post(f"{WARP_SPATIAL_URL}/plume/step", json=payload)
                if r.status_code == 200:
                    self.last_plume = r.json()
        except Exception as exc:
            self.last_plume = {"available": False, "error": str(exc)}

    async def _reset_warp_plume(self):
        try:
            async with httpx.AsyncClient(timeout=2.0) as client:
                await client.post(f"{WARP_SPATIAL_URL}/plume/reset")
        except Exception:
            pass

    async def _query_physicsnemo_if_configured(self, req: Dict[str, Any]):
        if not PHYSICSNEMO_URL:
            self.last_surrogate = {"available": False, "mode": "local-macbook (GCP L4 profile disabled)"}
            return
        try:
            async with httpx.AsyncClient(timeout=1.5) as client:
                r = await client.post(f"{PHYSICSNEMO_URL}/infer/thermal", json=req)
                if r.status_code == 200:
                    self.last_surrogate = r.json()
        except Exception as exc:
            self.last_surrogate = {"available": False, "error": str(exc)}

    async def execute_step(self, sim_dt_s: float, n_sub: int = 1, commit: bool = True):
        step_out = self.site.step(
            sim_dt_s=sim_dt_s,
            n_sub=n_sub,
            sim_time_s=self.clock.sim_time_s,
            wind_override_mph=self.wind_override_mph,
            wind_override_dir_deg=self.wind_override_dir_deg,
            flare_override_mscfh=self.flare_override_mscfh,
        )
        await self._step_warp_plume(step_out["plume_request"])
        await self._query_physicsnemo_if_configured(step_out["surrogate_request"])

        if commit and sim_dt_s > 0.0:
            self.clock.commit_step(sim_dt_s)
            self.history.append(self.site.build_history_point(self.clock.sim_time_s / 3600.0, self.last_plume))

    def build_state_payload(self) -> Dict[str, Any]:
        payload = self.site.build_state_payload(
            clock_dict=self.clock.to_dict(),
            wind_override_mph=self.wind_override_mph,
            wind_override_dir_deg=self.wind_override_dir_deg,
            flare_override_mscfh=self.flare_override_mscfh,
            plume=self.last_plume,
            physicsnemo=self.last_surrogate,
            history=list(self.history),
            active_cyber_drill=self.active_cyber_drill,
            cyber_ids=self.last_cyber_ids,
        )
        sig = self.live_signals_by_site.get(self.site.site_id)
        ais_snap = ais_tracker.get_site_snapshot(self.site.site_id, self.site.projection)
        if sig:
            amb_so2 = float((sig.get("air_quality") or {}).get("ambient_so2_ppm", 0.0))
            plume_ppm = float((self.last_plume or {}).get("max_conc_ppm", 0.0))
            ok_cnt = int(sig.get("live_sources_ok", 0)) + (1 if ais_snap.get("live") else 0)
            payload["live_signals"] = {
                **sig,
                "live_sources_ok": ok_cnt,
                "live_sources_total": 4,
                "ais": ais_snap,
                "coupled": self.live_signals_enabled,
                "combined_fenceline_ppm": round(amb_so2 + plume_ppm, 3),
            }
        else:
            payload["live_signals"] = {
                "site_id": self.site.site_id,
                "coupled": self.live_signals_enabled,
                "live_sources_ok": 1 if ais_snap.get("live") else 0,
                "live_sources_total": 4,
                "ais": ais_snap,
            }
        payload["sim_settings"] = {
            "live_signals_enabled": self.live_signals_enabled,
            "fmu": get_fmu_solver_settings(),
        }
        payload["purdue_sis"] = purdue_sis.snapshot(self.site.site_id)
        sis_alerts = purdue_sis.active_alerts(self.site.site_id)
        if sis_alerts:
            ids_b = (payload.get("cyber_lab") or {}).get("ids") or {}
            merged = list(sis_alerts) + list(ids_b.get("alerts") or [])
            ids_b["alerts"] = merged
            ids_b["alert_count"] = len(merged)
            ids_b["status"] = "ALERT"
            ids_b["highest_severity"] = "CRITICAL" if any(a.get("severity") == "CRITICAL" for a in merged) else "HIGH"
            payload.setdefault("cyber_lab", {})["ids"] = ids_b
        return payload

    async def get_site_snapshot(self, site_id: Optional[str] = None) -> tuple[SitePack, Dict[str, Any]]:
        """Non-destructively retrieve any registered site's live snapshot without disturbing the active UI site."""
        if not site_id or site_id.strip() == self.registry.active_site_id:
            return self.site, self.build_state_payload()
        sid = site_id.strip()
        if self.registry.get(sid) is None:
            raise KeyError(f"Unknown site_id '{sid}'")
        async with self.lock:
            site = await self.registry.ensure_initialized(sid, CACHE_DIR)
            ov = self.site_overrides.get(sid) or {}
            if not site.list_skids().get("skids"):
                site.step(1.0, 1, 0.0, ov.get("wind_mph"), ov.get("wind_dir_deg"), ov.get("flare_mscfh"))
            snap = site.build_state_payload(
                clock_dict={"sim_time_s": 0.0, "sim_hours": 0.0, "sim_days": 0.0, "sim_speed": 0.0, "paused": True},
                wind_override_mph=ov.get("wind_mph"),
                wind_override_dir_deg=ov.get("wind_dir_deg"),
                flare_override_mscfh=ov.get("flare_mscfh"),
                plume={"available": True, "device": "standby", "max_conc_ppm": 0.0, "plume_extent_m": 0.0},
                physicsnemo={"available": False},
                history=[],
                active_cyber_drill=None,
                cyber_ids={"ids": {"status": "NOMINAL", "alert_count": 0, "highest_severity": "OK", "alerts": []}, "audit": {"count": 0, "events": []}},
            )
            site_alerts = snap.get("site_ids_alerts") or []
            if site_alerts:
                snap["cyber_lab"]["ids"] = {
                    "status": "ALERT",
                    "alert_count": len(site_alerts),
                    "highest_severity": site_alerts[0].get("severity", "HIGH"),
                    "spoof": {"active": False},
                    "reported_vs_physics": {},
                    "alerts": site_alerts,
                }
            return site, snap

    async def _reset_active_site_internal(self):
        self.clock.reset()
        self.site.reset()
        self.history.clear()
        self.flare_override_mscfh = None
        self.wind_override_mph = None
        self.wind_override_dir_deg = None
        await self._reset_warp_plume()
        await self.execute_step(1.0, commit=False)

    async def _broadcast_ws(self, payload: Dict[str, Any]):
        dead = []
        for ws in list(self.ws_clients):
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.ws_clients.discard(ws)

    async def _loop(self):
        while True:
            try:
                self._ids_poll_counter += 1
                if self._ids_poll_counter % 2 == 0:
                    self.last_cyber_ids = await fetch_ot_ids_and_audit()
                self._live_sig_ticks += 1
                if self._live_sig_ticks >= 600:
                    self._live_sig_ticks = 0
                    asyncio.create_task(self.refresh_live_signals(self.registry.active_site_id))
                async with self.lock:
                    sim_dt, n_sub, _ = self.clock.compute_advance()
                    if sim_dt > 0.0:
                        await self.execute_step(sim_dt, n_sub=n_sub, commit=True)
                    payload = self.build_state_payload()
                if self.ws_clients:
                    await self._broadcast_ws(payload)
            except Exception as exc:
                print(f"[cosim-orchestrator] loop warning: {exc}")
            await asyncio.sleep(0.5)


rt = OrchestratorRuntime()


@app.on_event("startup")
async def on_startup():
    await rt.initialize()


def _touch():
    rt.last_request_ts = time.time()


@app.get("/api/health")
async def health():
    warp_health: Dict[str, Any] = {"status": "unreachable"}
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            r = await client.get(f"{WARP_SPATIAL_URL}/health")
            if r.status_code == 200:
                warp_health = r.json()
    except Exception as exc:
        warp_health = {"status": "error", "error": str(exc)}

    solvers = rt.site.get_solver_health()
    return {
        "status": "ok",
        "service": "cosim-orchestrator",
        "active_site_id": rt.registry.active_site_id,
        "available_sites": [s["site_id"] for s in rt.registry.list_sites()],
        "clock": rt.clock.to_dict(),
        "solvers": {
            **solvers,
            "warp_spatial": warp_health,
            "physicsnemo": rt.last_surrogate,
        },
        "ws_clients": len(rt.ws_clients),
        "seconds_since_last_request": round(time.time() - rt.last_request_ts, 1),
    }


@app.get("/api/sites")
async def list_sites():
    _touch()
    return {
        "active_site_id": rt.registry.active_site_id,
        "count": len(rt.registry.list_sites()),
        "sites": rt.registry.list_sites(),
    }


class SiteSelectRequest(BaseModel):
    site_id: str
    preserve_state: bool = False


@app.post("/api/sites/select")
async def select_site(req: SiteSelectRequest):
    _touch()
    sid = req.site_id.strip()
    if rt.registry.get(sid) is None:
        raise HTTPException(
            status_code=404,
            detail=f"Unknown site_id '{sid}'. Available: {[s['site_id'] for s in rt.registry.list_sites()]}",
        )
    try:
        await set_ot_spoof(active=False)
    except Exception:
        pass
    async with rt.lock:
        await rt.registry.select(sid, CACHE_DIR)
        rt.active_cyber_drill = None
        if req.preserve_state or rt.active_fleet_event is not None:
            ov = rt.site_overrides.get(sid) or {}
            rt.wind_override_mph = ov.get("wind_mph")
            rt.wind_override_dir_deg = ov.get("wind_dir_deg")
            rt.flare_override_mscfh = ov.get("flare_mscfh")
            rt.history.clear()
            await rt._reset_warp_plume()
            await rt.execute_step(10.0, n_sub=1, commit=False)
        else:
            await rt._reset_active_site_internal()
        if sid not in rt.live_signals_by_site:
            await rt.refresh_live_signals(sid)
        state = rt.build_state_payload()
        profile = rt.site.build_profile(state)
    if rt.ws_clients:
        await rt._broadcast_ws(state)
    return {"active_site_id": rt.registry.active_site_id, "profile": profile, "state": state}


class FleetScenarioRequest(BaseModel):
    scenario_id: str


@app.get("/api/fleet/overview")
async def get_fleet_overview():
    """Return live Gulf Coast Fleet Command overview across all registered industrial sites."""
    _touch()
    return await build_fleet_overview(rt, CACHE_DIR)


@app.post("/api/fleet/scenario")
async def trigger_fleet_scenario(req: FleetScenarioRequest):
    """Execute a synchronized regional multi-site disruption scenario across all 3 Gulf Coast facilities."""
    _touch()
    try:
        await set_ot_spoof(active=False)
    except Exception:
        pass
    try:
        return await execute_fleet_scenario(rt, CACHE_DIR, req.scenario_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/fleet/reset")
async def reset_all_fleet():
    """Restore all 3 Gulf Coast facilities to nominal baselines and clear regional events."""
    _touch()
    try:
        await set_ot_spoof(active=False)
    except Exception:
        pass
    return await reset_fleet(rt, CACHE_DIR)


@app.get("/api/sites/compare")
async def compare_sites():
    """Non-destructive side-by-side fleet comparison across all registered industrial facilities."""
    _touch()
    items: List[Dict[str, Any]] = []
    for meta in rt.registry.list_sites():
        sid = meta["site_id"]
        site, st = await rt.get_site_snapshot(sid)
        skids_b = site.list_skids()
        skid_alarms = sum(int((s.get("summary") or {}).get("alarm_count", 0)) for s in (skids_b.get("skids") or {}).values())
        ids_alerts = (st.get("cyber_lab") or {}).get("ids", {}).get("alerts") or st.get("site_ids_alerts") or []
        items.append(
            {
                "site_id": sid,
                "site_name": site.site_name,
                "short_name": site.short_name,
                "facility_type": site.facility_type,
                "location": site.location,
                "active_in_hud": sid == rt.registry.active_site_id,
                "unit_count": len(site.units),
                "offline_units": st.get("offline_units") or [],
                "tank_count": len(site.geo.get("tanks", [])),
                "zone_balances": st.get("zone_balances") or {},
                "skid_count": skids_b.get("count", 0),
                "skid_total_assets": skids_b.get("total_assets", 0),
                "skid_ids": skids_b.get("order") or [],
                "skid_alarm_count": skid_alarms,
                "ids_alert_count": len(ids_alerts),
                "utilities": st.get("utilities") or {},
                "ui_cards": st.get("ui_cards") or {},
                "hydraulics_library": (st.get("hydraulics") or {}).get("library"),
                "thermo_library": (st.get("thermo") or {}).get("library"),
                "plume_buoyancy_mode": (st.get("plume") or {}).get("buoyancy_mode", "buoyant_flare"),
                "mcp_endpoint": f"/sites/{sid}/mcp",
            }
        )
    return {
        "active_site_id": rt.registry.active_site_id,
        "site_count": len(items),
        "fleet_mcp_endpoint": "/mcp",
        "sites": items,
    }


@app.get("/api/sites/{site_id}/state")
async def get_site_state(site_id: str):
    _touch()
    try:
        _, snap = await rt.get_site_snapshot(site_id)
        return snap
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.get("/api/sites/{site_id}/profile")
async def get_site_profile(site_id: str):
    _touch()
    try:
        site, snap = await rt.get_site_snapshot(site_id)
        return site.build_profile(snap)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.get("/api/sites/{site_id}/skids")
async def get_site_skids(site_id: str):
    _touch()
    try:
        site, _ = await rt.get_site_snapshot(site_id)
        return site.list_skids()
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.get("/api/sites/{site_id}/skids/{unit_id}")
async def get_site_skid_detail(site_id: str, unit_id: str):
    _touch()
    try:
        site, _ = await rt.get_site_snapshot(site_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    sk = site.get_skid(unit_id)
    if not sk:
        raise HTTPException(status_code=404, detail=f"No Tier-2 skid '{unit_id}' in '{site_id}'. Available: {site.list_skids().get('order')}")
    return sk


@app.get("/api/sites/{site_id}/sensors/feeds")
async def get_site_sensor_feeds(site_id: str):
    _touch()
    try:
        _, snap = await rt.get_site_snapshot(site_id)
        return snap["sensor_feeds"]
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/api/sites/{site_id}/skids/{unit_id}/controls")
async def update_site_skid_controls(site_id: str, unit_id: str, patch: Dict[str, Any]):
    _touch()
    sid = site_id.strip()
    if sid == rt.registry.active_site_id:
        return await update_unit_skid_controls(unit_id, patch)
    if rt.registry.get(sid) is None:
        raise HTTPException(status_code=404, detail=f"Unknown site_id '{sid}'")
    async with rt.lock:
        site = await rt.registry.ensure_initialized(sid, CACHE_DIR)
        if not site.apply_skid_controls(unit_id.strip().upper(), patch):
            raise HTTPException(status_code=404, detail=f"No Tier-2 skid '{unit_id}' in '{sid}'")
        site.step(10.0, 1, 0.0, None, None, None)
    _, snap = await rt.get_site_snapshot(sid)
    return snap


@app.post("/api/sites/{site_id}/controls")
async def update_site_controls(site_id: str, patch: Dict[str, Any]):
    _touch()
    sid = site_id.strip()
    step_dt_s = float(patch.pop("step_dt_s", 0.0) or 0.0)
    if sid == rt.registry.active_site_id:
        async with rt.lock:
            rt.site.apply_controls(patch)
            if step_dt_s > 0.0:
                n_sub = max(1, min(60, int(step_dt_s / rt.clock.max_substep_s) + 1))
                await rt.execute_step(step_dt_s, n_sub=n_sub, commit=True)
            else:
                await rt.execute_step(0.0, commit=False)
            payload = rt.build_state_payload()
        if rt.ws_clients:
            await rt._broadcast_ws(payload)
        return payload
    if rt.registry.get(sid) is None:
        raise HTTPException(status_code=404, detail=f"Unknown site_id '{sid}'")
    async with rt.lock:
        site = await rt.registry.ensure_initialized(sid, CACHE_DIR)
        site.apply_controls(patch)
        n_sub = max(1, min(30, int(step_dt_s / 3600.0) + 1)) if step_dt_s > 0.0 else 1
        site.step(max(0.0, step_dt_s), n_sub, step_dt_s, None, None, None)
    _, snap = await rt.get_site_snapshot(sid)
    return snap


@app.get("/api/plant/profile")
async def get_profile():
    _touch()
    state = rt.build_state_payload()
    return rt.site.build_profile(state)


@app.get("/api/plant/openusd")
async def export_openusd():
    _touch()
    state = rt.build_state_payload()
    usda, filename = rt.site.build_openusd(state)
    return PlainTextResponse(
        content=usda,
        media_type="text/plain",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/plant/satellite-image")
async def satellite_image(site: Optional[str] = None):
    _touch()
    target_site = rt.registry.get(site.strip()) if site else rt.site
    if target_site is None:
        raise HTTPException(status_code=404, detail=f"Unknown site_id '{site}'")
    try:
        data, hit = await target_site.fetch_satellite_tile(CACHE_DIR)
        return Response(
            content=data,
            media_type="image/jpeg",
            headers={
                "X-GCC-Cache": "HIT" if hit else "MISS",
                "X-GCC-Site": target_site.site_id,
                "Cache-Control": "public, max-age=3600",
            },
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Satellite fetch failed: {exc}")


@app.get("/api/sim/state")
async def get_sim_state():
    _touch()
    return rt.build_state_payload()


class ClockPatch(BaseModel):
    paused: Optional[bool] = None
    sim_speed: Optional[float] = None
    step_dt_s: Optional[float] = None
    reset: Optional[bool] = None


@app.post("/api/sim/clock")
async def update_clock(req: ClockPatch):
    _touch()
    async with rt.lock:
        if req.reset:
            await rt._reset_active_site_internal()
        if req.sim_speed is not None:
            rt.clock.set_speed(req.sim_speed)
        if req.paused is not None:
            rt.clock.set_paused(req.paused)
        if req.step_dt_s is not None and req.step_dt_s > 0.0:
            n_sub = max(1, min(60, int(req.step_dt_s / rt.clock.max_substep_s) + 1))
            await rt.execute_step(req.step_dt_s, n_sub=n_sub, commit=True)
        payload = rt.build_state_payload()
    if rt.ws_clients:
        await rt._broadcast_ws(payload)
    return payload


class ControlsPatch(BaseModel):
    model_config = ConfigDict(extra="allow")

    wind_mph: Optional[float] = None
    wind_dir_deg: Optional[float] = None
    flare_override_mscfh: Optional[float] = None
    toggle_unit_outage: Optional[str] = None
    set_unit_offline: Optional[Dict[str, bool]] = None
    clear_outages: Optional[bool] = None
    pipe_roughness_mm: Optional[float] = None
    hx_fouling_factor: Optional[float] = None


@app.post("/api/sim/controls")
async def update_controls(req: ControlsPatch):
    _touch()
    raw_patch = req.model_dump(exclude_none=True)
    async with rt.lock:
        if req.wind_mph is not None:
            rt.wind_override_mph = max(0.5, min(90.0, req.wind_mph))
        if req.wind_dir_deg is not None:
            rt.wind_override_dir_deg = req.wind_dir_deg % 360.0
        if req.flare_override_mscfh is not None:
            rt.flare_override_mscfh = max(0.0, req.flare_override_mscfh)
        rt.site.apply_controls(raw_patch)
        await rt.execute_step(0.0, commit=False)
        payload = rt.build_state_payload()
    if rt.ws_clients:
        await rt._broadcast_ws(payload)
    return payload


class CalibrateRequest(BaseModel):
    observations: Optional[List[Dict[str, float]]] = None
    csv_text: Optional[str] = None
    iterations: int = 100
    apply_result: bool = True


def _parse_historian_csv(csv_text: str) -> List[Dict[str, float]]:
    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    obs: List[Dict[str, float]] = []
    for row in reader:
        norm = {k.strip().lower(): v.strip() for k, v in row.items() if k and v is not None}
        if "flow_kg_s" not in norm or "dp_bar" not in norm:
            continue
        item = {"flow_kg_s": float(norm["flow_kg_s"]), "dp_bar": float(norm["dp_bar"])}
        for opt in ("duty_mw", "coil_out_k", "tube_skin_k"):
            if opt in norm and norm[opt]:
                item[opt] = float(norm[opt])
        obs.append(item)
    return obs


@app.post("/api/sim/calibrate")
async def run_differentiable_calibration(req: CalibrateRequest):
    _touch()
    observations = req.observations
    if req.csv_text:
        observations = _parse_historian_csv(req.csv_text)
        if not observations:
            raise HTTPException(status_code=400, detail="CSV must include flow_kg_s and dp_bar columns.")

    init_params = rt.site.get_calibration_params()
    async with httpx.AsyncClient(timeout=15.0) as client:
        r = await client.post(
            f"{WARP_SPATIAL_URL}/calibrate",
            json={
                "observations": observations,
                **init_params,
                "iterations": req.iterations,
            },
        )
        if r.status_code != 200:
            raise HTTPException(status_code=502, detail=r.text)
        res = r.json()

    if req.apply_result and res.get("fitted_roughness_mm"):
        async with rt.lock:
            rt.site.apply_calibration_result(res)
            await rt.execute_step(0.0, commit=False)
    return res


@app.get("/api/sensors/feeds")
async def get_sensor_feeds():
    _touch()
    st = rt.build_state_payload()
    return st["sensor_feeds"]


async def _execute_agentic_tool(name: str, args: Dict[str, Any]):
    """Execute one of the live agentic plant tools directly against the active SitePack."""
    actions: List[Dict[str, Any]] = []

    if name == "get_plant_overview":
        st = rt.build_state_payload()
        res = {
            "site_id": st.get("site_id"),
            "site_name": st.get("site_name"),
            "facility_type": st.get("facility_type"),
            "clock": st.get("clock"),
            "offline_units": st.get("offline_units"),
            "utilities": st.get("utilities"),
            "ui_cards": st.get("ui_cards"),
            "thermo_cuts_mass_frac": (st.get("thermo") or {}).get("cuts_mass_frac"),
            "steam": st.get("steam"),
            "fmu": st.get("fmu"),
            "plume": {
                k: (st.get("plume") or {}).get(k)
                for k in ("device", "max_conc_ppm", "plume_extent_m", "wind_ms", "wind_dir_deg")
            },
        }
        return res, actions, f"{rt.site.short_name} · sim {st['clock']['sim_hours']:.2f}h"

    if name == "get_tank_ullage_horizons":
        st = rt.build_state_payload()
        zb = st.get("zone_balances") or {}
        zone = str(args.get("zone") or "all").strip().lower()
        if zone and zone != "all":
            matched = {k: v for k, v in zb.items() if zone in k.lower()}
            zb = matched or zb
        return {"site_id": st.get("site_id"), "clock": st.get("clock"), "zone_balances": zb}, actions, f"{len(zb)} tank zone(s)"

    if name == "inspect_tank":
        idx = int(args.get("tank_index", 0))
        tanks_meta = rt.site.geo.get("tanks") or []
        st = rt.build_state_payload()
        tl = st.get("tanks") or {}
        if idx < 0 or idx >= len(tanks_meta):
            return {"error": f"tank_index {idx} out of range (0..{len(tanks_meta)-1})"}, actions, "out of range"
        t = tanks_meta[idx]
        actions.append({"type": "focus_tank", "tank_index": idx})
        vol_unit = st.get("volume_unit") or "BBL"
        flow_unit = st.get("flow_unit") or "BPCD"
        cap_val = t.get("cap_m3", t["cap_bbl"]) if vol_unit == "m³" else t["cap_bbl"]
        vol_val = (tl.get("vol_m3") or tl["vol_bbl"])[idx] if vol_unit == "m³" else tl["vol_bbl"][idx]
        res = {
            "site_id": st.get("site_id"),
            "tank_index": idx,
            "osm_id": t["osm_id"],
            "zone": t["zone"],
            "zone_key": t["zone_key"],
            "diam_m": t["diam_m"],
            "height_m": t["height_m"],
            "volume_unit": vol_unit,
            "flow_unit": flow_unit,
            "capacity": cap_val,
            "live_fill_pct": tl["levels_pct"][idx],
            "live_volume": vol_val,
            "hydrostatic_psi": tl["hydro_psi"][idx],
            "net_flow": tl["net_bpcd"][idx],
        }
        return res, actions, f"Tank #{idx} ({t['zone']}): {tl['levels_pct'][idx]}%, {tl['hydro_psi'][idx]} PSI"

    if name == "inspect_unit":
        uid = str(args.get("unit_id") or "").strip().upper()
        st = rt.build_state_payload()
        live = (st.get("units") or {}).get(uid)
        if not live:
            return {"error": f"Unknown unit '{uid}'", "available_units": sorted((st.get("units") or {}).keys())}, actions, "unknown unit"
        meta = next((u for u in rt.site.units if u["id"].upper() == uid), None)
        branch = next((p for p in (st.get("pipes") or []) if p.get("unit") == uid), None)
        actions.append({"type": "focus_unit", "unit_id": uid})
        res: Dict[str, Any] = {"site_id": st.get("site_id"), "unit_id": uid, "metadata": meta, "live": live, "pandapipes_branch": branch}
        if uid == "VPS-5" and (st.get("fmu") or {}).get("vps5_fired_heater"):
            res["native_fmu"] = st["fmu"]["vps5_fired_heater"]
        return res, actions, f"{uid}: {live['status']}"

    if name == "get_pipe_hydraulics":
        st = rt.build_state_payload()
        kind = str(args.get("kind") or "trunk").strip().lower()
        pipes = st.get("pipes") or []
        if kind in ("trunk", "branch"):
            pipes = [p for p in pipes if p.get("kind") == kind]
        return {"hydraulics": st.get("hydraulics"), "pipes": pipes}, actions, f"{len(pipes)} {kind} pipes"

    if name == "get_process_history":
        st = rt.build_state_payload()
        limit = max(1, min(60, int(args.get("limit") or 20)))
        hist = (st.get("history") or [])[-limit:]
        return {"clock": st.get("clock"), "samples": len(hist), "history": hist}, actions, f"{len(hist)} history samples"

    if name == "get_ot_protocol_audit":
        ot_h: Dict[str, Any] = {}
        ot_a: Dict[str, Any] = {"count": 0, "events": []}
        try:
            async with httpx.AsyncClient(timeout=2.5) as client:
                rh = await client.get(f"{OT_GATEWAY_URL}/health")
                ra = await client.get(f"{OT_GATEWAY_URL}/audit")
                if rh.status_code == 200:
                    ot_h = rh.json()
                if ra.status_code == 200:
                    ot_a = ra.json()
        except Exception:
            pass
        return {"gateway": ot_h, "audit": ot_a}, actions, f"{ot_a.get('count', 0)} OT audit events"

    if name == "get_camera_and_sensor_feeds":
        st = rt.build_state_payload()
        feeds = st["sensor_feeds"]
        uid = str(args.get("unit_id") or "").strip().upper()
        if uid:
            items = [f for f in feeds["feeds"] if f["unit_id"].upper() == uid or uid in f["id"].upper()]
            return {"count": len(items), "feeds": items}, actions, f"{len(items)} feed(s) for {uid}"
        return feeds, actions, f"{feeds['count']} feeds ({len(feeds['active_alarm_feeds'])} alarm)"

    if name == "open_camera_view":
        st = rt.build_state_payload()
        feeds = st["sensor_feeds"]["feeds"]
        fid = str(args.get("feed_id") or "").strip().upper()
        matched = next((f for f in feeds if f["id"].upper() == fid), None)
        if not matched:
            matched = next((f for f in feeds if fid in f["id"].upper() or fid in f["unit_id"].upper()), feeds[0])
        actions.append({"type": "open_camera", "feed_id": matched["id"]})
        return {"opened_feed": matched}, actions, f"opened {matched['id']}"

    if name == "run_whatif_simulation":
        before = rt.build_state_payload()
        step_hours = max(0.0, min(48.0, float(args.get("step_hours", 4.0))))
        async with rt.lock:
            applied = rt.site.apply_controls(args)
            if args.get("flare_override_mscfh") is not None:
                val = max(0.0, float(args["flare_override_mscfh"]))
                rt.flare_override_mscfh = val
                applied["flare_override_mscfh"] = val

            dt_s = step_hours * 3600.0
            if dt_s > 0.0:
                n_sub = max(1, min(60, int(dt_s / rt.clock.max_substep_s) + 1))
                await rt.execute_step(dt_s, n_sub=n_sub, commit=True)
            else:
                await rt.execute_step(0.0, commit=False)
            after = rt.build_state_payload()
        if rt.ws_clients:
            await rt._broadcast_ws(after)

        res = {
            "site_id": after.get("site_id"),
            "applied_controls": applied,
            "stepped_hours": step_hours,
            "before_sim_hours": before["clock"]["sim_hours"],
            "after_sim_hours": after["clock"]["sim_hours"],
            "offline_units": after["offline_units"],
            "before_zones": {k: {"fill_pct": v["fill_pct"], "net_bpcd": v.get("net_flow_bpcd")} for k, v in before["zone_balances"].items()},
            "after_zones": after["zone_balances"],
            "before_vps5_fmu": (before.get("fmu") or {}).get("vps5_fired_heater"),
            "after_vps5_fmu": (after.get("fmu") or {}).get("vps5_fired_heater"),
            "after_plume": {
                k: (after.get("plume") or {}).get(k)
                for k in ("max_conc_ppm", "plume_extent_m")
            },
        }
        return res, actions, f"stepped +{step_hours:g}h ({', '.join(f'{k}={v}' for k, v in applied.items()) or 'baseline'})"

    if name == "get_live_external_signals":
        ls = st.get("live_signals") or {}
        ais = ls.get("ais") or {}
        return ls, actions, f"LIVE {ls.get('live_sources_ok', 0)}/{ls.get('live_sources_total', 4)} (AIS {ais.get('nearby_count', 0)} nearby)"

    if name == "get_cyber_ids_status":
        rt.last_cyber_ids = await fetch_ot_ids_and_audit()
        ids = rt.last_cyber_ids.get("ids") or {}
        aud = rt.last_cyber_ids.get("audit") or {}
        res = {
            "site_id": rt.registry.active_site_id,
            "active_drill": rt.active_cyber_drill,
            "ids": ids,
            "audit_count": aud.get("count", 0),
            "audit_recent": (aud.get("events") or [])[-6:],
        }
        return res, actions, f"IDS {ids.get('status', 'NOMINAL')} ({ids.get('alert_count', 0)} alert(s))"

    if name == "trigger_or_contain_cyber_drill":
        action_kind = str(args.get("action") or "contain").strip().lower()
        if action_kind == "contain":
            out = await contain_cyber_drill(CyberContainRequest(reset_sim=bool(args.get("reset_sim", True))))
            return {"contained": True, "ids": out["cyber_lab"]["ids"]}, actions, "contained & restored"
        sid = str(args.get("scenario_id") or "").strip()
        out = await trigger_cyber_scenario(CyberScenarioRequest(scenario_id=sid, reset_first=True))
        return {
            "triggered": sid,
            "active_drill": out["cyber_lab"]["active_drill"],
            "ids": out["cyber_lab"]["ids"],
        }, actions, f"triggered {sid}"

    if name == "inspect_vps5_skid":
        skids_bundle = rt.site.list_skids()
        default_uid = (skids_bundle.get("order") or ["VPS-5"])[0]
        uid = str(args.get("unit_id") or default_uid).strip().upper()
        skid = rt.site.get_skid(uid) or rt.site.get_skid(default_uid)
        if not skid:
            return {"error": f"No Tier-2 skid registered for '{uid}'"}, actions, "no skid"
        tag = str(args.get("tag") or "").strip().upper()
        if tag:
            eq = (skid.get("equipment_by_tag") or {}).get(tag)
            if not eq:
                return {"error": f"Unknown tag '{tag}' in {uid}", "tags": list((skid.get("equipment_by_tag") or {}).keys())}, actions, "unknown tag"
            actions.append({"type": "open_skid", "unit_id": uid, "tag": tag})
            return {"unit_id": uid, "tag": tag, "equipment": eq, "summary": skid.get("summary")}, actions, f"{uid}/{tag}: {eq['status']} ({eq['primary']})"
        actions.append({"type": "open_skid", "unit_id": uid, "tag": None})
        return {
            "unit_id": uid,
            "skid_name": skid.get("skid_name"),
            "libraries": skid.get("libraries"),
            "summary": skid.get("summary"),
            "alarms": skid.get("alarms"),
            "equipment": [{k: e[k] for k in ("tag", "name", "dexpi_class", "status", "primary", "alarm_reason", "metrics")} for e in skid.get("equipment", [])],
        }, actions, f"{uid}: {skid.get('summary', {}).get('asset_count', 0)} assets ({skid.get('summary', {}).get('alarm_count', 0)} alarm)"

    if name == "control_vps5_equipment":
        skids_bundle = rt.site.list_skids()
        default_uid = (skids_bundle.get("order") or ["VPS-5"])[0]
        uid = str(args.get("unit_id") or default_uid).strip().upper()
        merged_patch = {k: v for k, v in args.items() if k not in ("unit_id", "site_id", "controls", "controls_json") and v is not None}
        if isinstance(args.get("controls"), dict):
            merged_patch.update(args["controls"])
        if isinstance(args.get("controls_json"), str) and args["controls_json"].strip():
            try:
                parsed = json.loads(args["controls_json"])
                if isinstance(parsed, dict):
                    merged_patch.update(parsed)
            except Exception:
                pass
        out = await update_unit_skid_controls(uid, merged_patch)
        sk = (out.get("unit_skids") or {}).get(uid) or out.get("vps5_skid") or {}
        actions.append({"type": "open_skid", "unit_id": uid, "tag": None})
        return {"unit_id": uid, "skid_summary": sk.get("summary"), "alarms": sk.get("alarms")}, actions, f"updated {uid} skid ({(sk.get('summary') or {}).get('alarm_count', 0)} alarm)"

    if name == "compare_sites":
        comp = await build_fleet_overview(rt, CACHE_DIR)
        return comp, actions, f"compared {comp['site_count']} facilities"

    if name == "switch_active_site":
        sid = str(args.get("site_id") or "").strip()
        out = await select_site(SiteSelectRequest(site_id=sid))
        actions.append({"type": "switch_site", "site_id": out["active_site_id"]})
        return {
            "switched_to": out["active_site_id"],
            "site_name": out["state"].get("site_name"),
            "facility_type": out["state"].get("facility_type"),
            "ui_cards": out["state"].get("ui_cards"),
        }, actions, f"switched HUD to {out['active_site_id']}"

    return {"error": f"Unknown tool '{name}'"}, actions, "unknown tool"


@app.get("/api/skids")
async def list_unit_skids():
    _touch()
    return rt.site.list_skids()


@app.get("/api/skids/{unit_id}")
async def get_unit_skid(unit_id: str):
    _touch()
    uid = unit_id.strip().upper()
    sk = rt.site.get_skid(uid)
    if not sk:
        raise HTTPException(status_code=404, detail=f"No Tier-2 skid registered for '{uid}'. Available: {rt.site.list_skids().get('order')}")
    return sk


@app.post("/api/skids/{unit_id}/controls")
async def update_unit_skid_controls(unit_id: str, patch: Dict[str, Any]):
    _touch()
    uid = unit_id.strip().upper()
    async with rt.lock:
        if not rt.site.apply_skid_controls(uid, patch):
            raise HTTPException(status_code=404, detail=f"No Tier-2 skid registered for '{uid}'")
        await rt.execute_step(10.0, n_sub=1, commit=False)
        payload = rt.build_state_payload()
    if rt.ws_clients:
        await rt._broadcast_ws(payload)
    return payload


@app.get("/api/skid/vps5")
async def get_vps5_skid():
    _touch()
    sk = rt.site.get_skid("VPS-5")
    if not sk:
        order = rt.site.list_skids().get("order") or []
        sk = rt.site.get_skid(order[0]) if order else {}
    return sk


@app.post("/api/skid/vps5/controls")
async def update_vps5_skid_controls(patch: Dict[str, Any]):
    return await update_unit_skid_controls("VPS-5", patch)


class CyberScenarioRequest(BaseModel):
    scenario_id: str
    reset_first: bool = True


class CyberContainRequest(BaseModel):
    reset_sim: bool = True


@app.get("/api/cyber/status")
async def get_cyber_status():
    _touch()
    rt.last_cyber_ids = await fetch_ot_ids_and_audit()
    return {
        "site_id": rt.registry.active_site_id,
        "active_drill": rt.active_cyber_drill,
        "ids": rt.last_cyber_ids.get("ids") or {},
        "audit": rt.last_cyber_ids.get("audit") or {"count": 0, "events": []},
        "scenarios": rt.site.get_cyber_scenarios(),
    }


@app.post("/api/cyber/scenario")
async def trigger_cyber_scenario(req: CyberScenarioRequest):
    _touch()
    try:
        await set_ot_spoof(active=False)
    except Exception:
        pass

    if req.reset_first:
        async with rt.lock:
            await rt._reset_active_site_internal()

    async def _step_hook(dt_s: float, n_sub: int, commit: bool):
        async with rt.lock:
            await rt.execute_step(dt_s, n_sub=n_sub, commit=commit)

    def _override_hook(wind_mph: Optional[float], wind_dir_deg: Optional[float], flare_mscfh: Optional[float]):
        if wind_mph is not None:
            rt.wind_override_mph = wind_mph
        if wind_dir_deg is not None:
            rt.wind_override_dir_deg = wind_dir_deg
        if flare_mscfh is not None:
            rt.flare_override_mscfh = flare_mscfh

    try:
        meta = await rt.site.execute_cyber_scenario(
            req.scenario_id,
            step_fn=_step_hook,
            set_overrides_fn=_override_hook,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    rt.active_cyber_drill = {
        "id": meta["id"],
        "name": meta["name"],
        "mitre_ics": meta["mitre_ics"],
        "severity": meta["severity"],
        "cue_feed": meta["cue_feed"],
        "triage_prompt": meta["triage_prompt"],
        "started_ts": round(time.time(), 3),
    }

    await asyncio.sleep(0.75)
    rt.last_cyber_ids = await fetch_ot_ids_and_audit()
    payload = rt.build_state_payload()
    if rt.ws_clients:
        await rt._broadcast_ws(payload)
    return payload


@app.post("/api/cyber/contain")
async def contain_cyber_drill(req: CyberContainRequest):
    _touch()
    try:
        await set_ot_spoof(active=False)
    except Exception:
        pass
    await rt.site.restore_after_containment()
    async with rt.lock:
        if req.reset_sim:
            await rt._reset_active_site_internal()
        else:
            rt.site.apply_controls({"clear_outages": True, "hx_fouling_factor": 0.08})
            rt.flare_override_mscfh = None
            rt.wind_override_mph = None
            rt.wind_override_dir_deg = None
            await rt.execute_step(1.0, commit=False)
    rt.active_cyber_drill = None
    purdue_sis.reset(rt.site.site_id)
    await asyncio.sleep(0.75)
    rt.last_cyber_ids = await fetch_ot_ids_and_audit()
    payload = rt.build_state_payload()
    if rt.ws_clients:
        await rt._broadcast_ws(payload)
    return payload


class ChatRequest(BaseModel):
    question: str
    history: Optional[List[Dict[str, str]]] = None
    model: Optional[str] = None
    use_llm: bool = True


@app.get("/api/chat/status")
async def plant_chat_status():
    _touch()
    return await get_lmstudio_status()


@app.post("/api/chat")
async def plant_chat(req: ChatRequest):
    _touch()
    st = rt.build_state_payload()
    prof = {"site_id": rt.site.site_id, "site_name": rt.site.site_name, "units": rt.site.units, "geospatial": rt.site.geo}
    ot_audit: Dict[str, Any] = {"count": 0, "events": []}
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            r = await client.get(f"{OT_GATEWAY_URL}/audit")
            if r.status_code == 200:
                ot_audit = r.json()
    except Exception:
        pass
    return await answer_plant_question(
        req.question,
        st,
        prof,
        st["sensor_feeds"],
        ot_audit,
        history=req.history,
        preferred_model=req.model,
        use_llm=req.use_llm,
        tool_executor=_execute_agentic_tool,
    )


class SimSettingsPatch(BaseModel):
    live_signals_enabled: Optional[bool] = None
    fmu_modes: Optional[Dict[str, str]] = None


class PurduePatch(BaseModel):
    sis_keyswitch: Optional[str] = None
    dmz_enforced: Optional[bool] = None


@app.get("/api/cyber/purdue")
async def get_purdue_status():
    _touch()
    return purdue_sis.snapshot(rt.site.site_id)


@app.post("/api/cyber/purdue")
async def update_purdue_status(req: PurduePatch):
    _touch()
    purdue_sis.update(site_id=rt.site.site_id, sis_keyswitch=req.sis_keyswitch, dmz_enforced=req.dmz_enforced)
    payload = rt.build_state_payload()
    if rt.ws_clients:
        await rt._broadcast_ws(payload)
    return payload


@app.get("/api/cyber/soc-export")
async def export_soc_telemetry(format: str = "json"):
    _touch()
    st = rt.build_state_payload()
    ids_alerts = (st.get("cyber_lab") or {}).get("ids", {}).get("alerts") or []
    ot_audit = (rt.last_cyber_ids.get("audit") or {}).get("events") or []
    content, media_type, fname = purdue_sis.export_soc_bundle(
        site_id=rt.site.site_id,
        site_name=rt.site.site_name,
        ids_alerts=ids_alerts,
        ot_audit_events=ot_audit,
        fmt=format,
    )
    return PlainTextResponse(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@app.get("/api/ais/vessels")
async def get_ais_vessels(site_id: Optional[str] = None, radius_km: float = 22.0):
    _touch()
    if site_id and site_id.strip().lower() == "corridor":
        return ais_tracker.get_corridor_snapshot()
    sid = (site_id or rt.registry.active_site_id).strip()
    site = rt.registry.get(sid)
    if site is None:
        raise HTTPException(status_code=404, detail=f"Unknown site_id '{sid}'")
    return ais_tracker.get_site_snapshot(site.site_id, site.projection, radius_km=max(2.0, min(100.0, float(radius_km))))


@app.get("/api/live-signals")
async def get_live_signals(site_id: Optional[str] = None, refresh: bool = False):
    _touch()
    sid = (site_id or rt.registry.active_site_id).strip()
    if rt.registry.get(sid) is None:
        raise HTTPException(status_code=404, detail=f"Unknown site_id '{sid}'")
    sig = await rt.refresh_live_signals(sid, force=bool(refresh))
    return {
        **sig,
        "coupled": rt.live_signals_enabled,
    }


@app.get("/api/sim/settings")
async def get_sim_settings():
    _touch()
    return {
        "live_signals_enabled": rt.live_signals_enabled,
        "fmu": get_fmu_solver_settings(),
    }


@app.post("/api/sim/settings")
async def update_sim_settings(req: SimSettingsPatch):
    _touch()
    async with rt.lock:
        if req.live_signals_enabled is not None:
            rt.live_signals_enabled = bool(req.live_signals_enabled)
            if rt.live_signals_enabled:
                sig = rt.live_signals_by_site.get(rt.site.site_id)
                cw_c = ((sig or {}).get("hydrology") or {}).get("coupled_cw_supply_c")
                if cw_c is not None:
                    try:
                        rt.site.apply_controls({"cw_supply_c": cw_c, "cw_supply_temp_c": cw_c})
                    except Exception:
                        pass
        if req.fmu_modes:
            for name, mode in req.fmu_modes.items():
                set_fmu_solver_mode(name, mode)
        await rt.execute_step(1.0, commit=False)
        payload = rt.build_state_payload()
    if rt.ws_clients:
        await rt._broadcast_ws(payload)
    return payload


@app.websocket("/ws/telemetry")
async def ws_telemetry(websocket: WebSocket):
    await websocket.accept()
    rt.ws_clients.add(websocket)
    _touch()
    try:
        await websocket.send_json(rt.build_state_payload())
        while True:
            await websocket.receive_text()
            _touch()
    except WebSocketDisconnect:
        rt.ws_clients.discard(websocket)
    except Exception:
        rt.ws_clients.discard(websocket)
