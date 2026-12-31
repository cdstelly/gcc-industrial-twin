"""
Gulf Coast Cyber — Industrial Co-Simulation Orchestrator (`cosim-orchestrator`)

Coordinates:
  - Unified SI `SimClock` (Pause / 1x / 10x / 60x / 600x / 1440x / 3600x / Step)
  - OpenUSD SimReady canonical plant topology (`shared/usd_simready.py`)
  - `pandapipes` Darcy-Weisbach hydraulics + 182 zone-coupled OSM tank inventories
  - `thermo` Peng-Robinson EOS + `CoolProp` IAPWS-95 steam properties
  - `FMPy` FMI 2.0/3.0 co-simulation runner
  - NVIDIA Warp 1.20 spatial plume & differentiable historian calibration (`warp-spatial`)
  - Optional Phase 2 NVIDIA PhysicsNeMo / Apollo GPU surrogate (`physicsnemo-surrogate`)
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
from pydantic import BaseModel

from fmu_runner import FMIUnitRunner
from hydraulic_net import IndustrialHydraulicPlant
from motiva_data import (
    MOTIVA_CENTER_LAT,
    MOTIVA_CENTER_LON,
    MOTIVA_EDGES,
    MOTIVA_FENCE_WAY_ID,
    compute_satellite_bbox,
    enriched_units,
    fetch_port_arthur_weather,
    fetch_satellite_tile,
    load_motiva_geospatial,
)
from shared.usd_simready import build_simready_usda, summarize_simready_usda
from cyber_lab import (
    CYBER_SCENARIOS,
    fetch_ot_ids_and_audit,
    get_scenario_meta,
    send_modbus_coil,
    set_ot_spoof,
)
from plant_chat import answer_plant_question, get_lmstudio_status
from sensors_cameras import build_spatial_feeds
from sim_clock import SimClock
from thermo_props import get_thermo_capabilities
from unit_skids import MultiSkidManager

WARP_SPATIAL_URL = os.getenv("WARP_SPATIAL_URL", "http://warp-spatial:8091")
OT_GATEWAY_URL = os.getenv("OT_GATEWAY_URL", "http://ot-gateway:8095")
PHYSICSNEMO_URL = os.getenv("PHYSICSNEMO_URL", "").strip()
CACHE_DIR = Path(os.getenv("CACHE_DIR", "/app/data_cache"))
FMU_DIR = os.getenv("FMU_DIR", "/app/fmus")

app = FastAPI(title="Gulf Coast Cyber — Industrial Co-Simulation Orchestrator", version="1.0.0")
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
        self.units = enriched_units()
        self.geo: Dict[str, Any] = {}
        self.weather: Dict[str, Any] = {}
        self.plant: Optional[IndustrialHydraulicPlant] = None
        self.fmu = FMIUnitRunner(fmu_dir=FMU_DIR)
        self.skids = MultiSkidManager()
        self.vps5_skid = self.skids.vps5
        self.last_fmu_state: Dict[str, Any] = {}
        self.last_plume: Dict[str, Any] = {}
        self.last_surrogate: Dict[str, Any] = {"available": False}
        self.flare_override_mscfh: Optional[float] = None
        self.wind_override_mph: Optional[float] = None
        self.wind_override_dir_deg: Optional[float] = None
        self.ws_clients: Set[WebSocket] = set()
        self.last_request_ts: float = time.time()
        self.history: Deque[Dict[str, float]] = deque(maxlen=120)
        self.active_cyber_drill: Optional[Dict[str, Any]] = None
        self.last_cyber_ids: Dict[str, Any] = {
            "ids": {"status": "NOMINAL", "alert_count": 0, "highest_severity": "OK", "spoof": {"active": False}, "reported_vs_physics": {}, "alerts": []},
            "audit": {"count": 0, "events": []},
        }
        self._ids_poll_counter: int = 0
        self.lock = asyncio.Lock()
        self._bg_task: Optional[asyncio.Task] = None

    async def initialize(self):
        self.geo = await load_motiva_geospatial(CACHE_DIR)
        self.weather = await fetch_port_arthur_weather()
        self.plant = IndustrialHydraulicPlant(
            units=self.units,
            tanks=self.geo.get("tanks", []),
            osm_pipelines=self.geo.get("pipelines", []),
        )
        self.plant.ambient_temp_k = float(self.weather.get("ambient_temp_k", 295.37))
        await self.execute_step(sim_dt_s=1.0, commit=False)
        self._bg_task = asyncio.create_task(self._loop())

    async def _step_warp_plume(self, sim_dt_s: float, flare_mscfh: float):
        fl_unit = next((u for u in self.units if u["id"] == "FL-MAIN"), None)
        sx, sz = fl_unit["meters_xy"] if fl_unit else (-680.0, 22.0)
        wind_mph = self.wind_override_mph if self.wind_override_mph is not None else float(self.weather.get("wind_mph", 10.0))
        wind_dir = self.wind_override_dir_deg if self.wind_override_dir_deg is not None else float(self.weather.get("wind_dir_deg", 155.0))
        payload = {
            "sim_dt_s": max(0.0, min(600.0, sim_dt_s)),
            "source_x_m": sx,
            "source_z_m": sz,
            "emission_rate_mscfh": flare_mscfh,
            "wind_mph": wind_mph,
            "wind_dir_deg": wind_dir,
            "ambient_temp_k": float(self.plant.ambient_temp_k) if self.plant else 295.37,
        }
        try:
            async with httpx.AsyncClient(timeout=2.5) as client:
                r = await client.post(f"{WARP_SPATIAL_URL}/plume/step", json=payload)
                if r.status_code == 200:
                    self.last_plume = r.json()
        except Exception as exc:
            self.last_plume = {"available": False, "error": str(exc)}

    async def _query_physicsnemo_if_configured(self, heater_duty_mw: float, ambient_k: float):
        if not PHYSICSNEMO_URL:
            self.last_surrogate = {"available": False, "mode": "local-macbook (GCP L4 profile disabled)"}
            return
        try:
            async with httpx.AsyncClient(timeout=1.5) as client:
                r = await client.post(
                    f"{PHYSICSNEMO_URL}/infer/thermal",
                    json={"duty_mw": heater_duty_mw, "ambient_temp_k": ambient_k},
                )
                if r.status_code == 200:
                    self.last_surrogate = r.json()
        except Exception as exc:
            self.last_surrogate = {"available": False, "error": str(exc)}

    async def execute_step(self, sim_dt_s: float, n_sub: int = 1, commit: bool = True):
        assert self.plant is not None
        sub_dt = sim_dt_s / max(1, n_sub)
        for _ in range(max(1, n_sub)):
            self.plant.step(sub_dt)

        # Step FMPy / FMI-contract VPS-5 fired heater using live `pandapipes` mass flow,
        # `thermo` Cp, and cascading E-101/E-102 preheat outlet temperature from VPS-5 skid!
        vps5_bpcd = self.plant.unit_flow_bpcd.get("VPS-5", 0.0)
        vps5_online = ("VPS-5" not in self.plant.offline_units) and self.vps5_skid.xv101_open
        rho = float(self.plant.last_thermo.get("rho_api_kg_m3", 868.0))
        mu = float(self.plant.last_thermo.get("mu_pa_s", 0.0045))
        cp = float(self.plant.last_thermo.get("cp_j_kg_k", 2150.0))
        vps5_kg_s = (vps5_bpcd * 0.158987294928 / 86400.0) * rho if vps5_online else 0.0
        preheat_out_k = self.vps5_skid.compute_preheat_outlet_k(
            crude_mdot_kg_s=vps5_kg_s,
            crude_cp_j_kg_k=cp,
            ambient_k=self.plant.ambient_temp_k,
            vps5_online=vps5_online,
        )
        self.last_fmu_state = self.fmu.do_step(
            current_time_s=self.clock.sim_time_s,
            dt_s=sim_dt_s,
            crude_mdot_kg_s=vps5_kg_s,
            crude_cp_j_kg_k=cp,
            inlet_temp_k=preheat_out_k,
            target_outlet_k=635.4,
            fouling_factor=self.plant.hx_fouling_factor,
            ambient_temp_k=self.plant.ambient_temp_k,
            online=vps5_online,
        )

        # Evaluate all 4 Tier-2 Unit Equipment Skids (44 assets: VPS-5, FCCU-3, DCU-2, HCU-2)
        self.skids.step_all(
            offline_units=self.plant.offline_units,
            unit_flows=self.plant.unit_flow_bpcd,
            unit_temps=self.plant.unit_temp_k,
            unit_press=self.plant.unit_press_bar,
            rho=rho,
            mu=mu,
            cp=cp,
            ambient_k=self.plant.ambient_temp_k,
            sim_hours=self.clock.sim_time_s / 3600.0,
            thermo=self.plant.last_thermo,
            heater_fmu=self.last_fmu_state.get("vps5_fired_heater") or {},
        )

        base_flare = (
            self.flare_override_mscfh
            if self.flare_override_mscfh is not None
            else float(self.plant.last_utilities.get("flare_mscfh", 14.0))
        )
        flare_rate = base_flare + float(self.skids.total_relief_flare_mscfh())
        await self._step_warp_plume(sim_dt_s, flare_rate)
        await self._query_physicsnemo_if_configured(
            self.last_fmu_state["vps5_fired_heater"]["duty_mw"],
            self.plant.ambient_temp_k,
        )

        if commit and sim_dt_s > 0.0:
            self.clock.commit_step(sim_dt_s)
            zb = self.plant.last_zone_balances
            ht = self.last_fmu_state.get("vps5_fired_heater") or {}
            self.history.append(
                {
                    "sim_h": round(self.clock.sim_time_s / 3600.0, 3),
                    "crude_pct": round(float((zb.get("crude") or {}).get("fill_pct", 58.0)), 2),
                    "export_pct": round(float((zb.get("export") or {}).get("fill_pct", 58.0)), 2),
                    "vps5_skin_f": round(float(ht.get("tube_skin_f", 740.0)), 1),
                    "plume_ppm": round(float(self.last_plume.get("max_conc_ppm", 0.0)), 2),
                }
            )

    def build_state_payload(self) -> Dict[str, Any]:
        assert self.plant is not None
        snap = self.plant.snapshot()
        base = {
            "site_name": "Motiva Port Arthur Refinery — Industrial Co-Sim Twin",
            "clock": self.clock.to_dict(),
            "weather": {
                **self.weather,
                "active_wind_mph": self.wind_override_mph if self.wind_override_mph is not None else self.weather.get("wind_mph", 10.0),
                "active_wind_dir_deg": self.wind_override_dir_deg if self.wind_override_dir_deg is not None else self.weather.get("wind_dir_deg", 155.0),
            },
            **snap,
            "fmu": self.last_fmu_state,
            "plume": self.last_plume,
            "physicsnemo": self.last_surrogate,
            "history": list(self.history),
        }
        total_relief = float(self.skids.total_relief_flare_mscfh())
        if self.flare_override_mscfh is not None or total_relief > 0.0:
            base_fl = (
                float(self.flare_override_mscfh)
                if self.flare_override_mscfh is not None
                else float(base["utilities"].get("flare_mscfh", 14.0))
            )
            base["utilities"] = {
                **base["utilities"],
                "flare_mscfh": round(base_fl + total_relief, 1),
            }
        base["vps5_skid"] = self.skids.last_snapshots.get("VPS-5") or self.vps5_skid.last_snapshot
        base["unit_skids"] = self.skids.last_snapshots
        base["sensor_feeds"] = build_spatial_feeds(self.units, self.geo.get("tanks", []), base)
        base["cyber_lab"] = {
            "active_drill": self.active_cyber_drill,
            "ids": self.last_cyber_ids.get("ids") or {},
            "audit_count": (self.last_cyber_ids.get("audit") or {}).get("count", 0),
            "audit_recent": (self.last_cyber_ids.get("audit") or {}).get("events", [])[-6:],
            "scenarios": CYBER_SCENARIOS,
        }
        return base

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

    return {
        "status": "ok",
        "service": "cosim-orchestrator",
        "clock": rt.clock.to_dict(),
        "solvers": {
            "hydraulics": rt.plant.last_network_summary if rt.plant else {},
            "thermo": get_thermo_capabilities(),
            "fmu": {"fmpy_version": rt.fmu.fmpy_version, "loaded_fmus": rt.fmu.loaded_fmus},
            "warp_spatial": warp_health,
            "physicsnemo": rt.last_surrogate,
        },
        "ws_clients": len(rt.ws_clients),
        "seconds_since_last_request": round(time.time() - rt.last_request_ts, 1),
    }


@app.get("/api/plant/profile")
async def get_profile():
    _touch()
    assert rt.plant is not None
    state = rt.build_state_payload()
    usda = build_simready_usda(
        site_name="Motiva Port Arthur Refinery",
        center_lat=MOTIVA_CENTER_LAT,
        center_lon=MOTIVA_CENTER_LON,
        fence_way_id=MOTIVA_FENCE_WAY_ID,
        units=rt.units,
        tanks=rt.geo.get("tanks", []),
        pipelines=rt.geo.get("pipelines", []),
        edges=MOTIVA_EDGES,
        live_state=state,
    )
    return {
        "site_name": "Motiva Port Arthur Refinery — Industrial Co-Sim Twin",
        "satellite_bbox": compute_satellite_bbox(),
        "units": rt.units,
        "edges": MOTIVA_EDGES,
        "geospatial": rt.geo,
        "openusd_summary": summarize_simready_usda(usda),
    }


@app.get("/api/plant/openusd")
async def export_openusd():
    _touch()
    assert rt.plant is not None
    state = rt.build_state_payload()
    usda = build_simready_usda(
        site_name="Motiva Port Arthur Refinery",
        center_lat=MOTIVA_CENTER_LAT,
        center_lon=MOTIVA_CENTER_LON,
        fence_way_id=MOTIVA_FENCE_WAY_ID,
        units=rt.units,
        tanks=rt.geo.get("tanks", []),
        pipelines=rt.geo.get("pipelines", []),
        edges=MOTIVA_EDGES,
        live_state=state,
    )
    return PlainTextResponse(
        content=usda,
        media_type="text/plain",
        headers={"Content-Disposition": 'attachment; filename="motiva_port_arthur_simready.usda"'},
    )


@app.get("/api/plant/satellite-image")
async def satellite_image():
    _touch()
    try:
        data, hit = await fetch_satellite_tile(CACHE_DIR)
        return Response(content=data, media_type="image/jpeg", headers={"X-GCC-Cache": "HIT" if hit else "MISS"})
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
    assert rt.plant is not None
    async with rt.lock:
        if req.reset:
            rt.clock.reset()
            rt.plant.reset_inventories()
            rt.fmu.reset()
            rt.skids.reset_all()
            rt.history.clear()
            rt.flare_override_mscfh = None
            rt.wind_override_mph = None
            rt.wind_override_dir_deg = None
            try:
                async with httpx.AsyncClient(timeout=2.0) as client:
                    await client.post(f"{WARP_SPATIAL_URL}/plume/reset")
            except Exception:
                pass
            await rt.execute_step(1.0, commit=False)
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
    crude_receipt_bpcd: Optional[float] = None
    crude_charge_bpcd: Optional[float] = None
    export_demand_bpcd: Optional[float] = None
    crude_api: Optional[float] = None
    ambient_temp_f: Optional[float] = None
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
    assert rt.plant is not None
    async with rt.lock:
        if req.crude_receipt_bpcd is not None:
            rt.plant.crude_receipt_bpcd = max(0.0, min(800000.0, req.crude_receipt_bpcd))
        if req.crude_charge_bpcd is not None:
            rt.plant.crude_charge_bpcd = max(0.0, min(740000.0, req.crude_charge_bpcd))
        if req.export_demand_bpcd is not None:
            rt.plant.export_demand_bpcd = max(0.0, min(740000.0, req.export_demand_bpcd))
        if req.crude_api is not None:
            rt.plant.crude_api = max(18.0, min(44.0, req.crude_api))
        if req.ambient_temp_f is not None:
            rt.plant.ambient_temp_k = (req.ambient_temp_f - 32.0) * 5.0 / 9.0 + 273.15
        if req.wind_mph is not None:
            rt.wind_override_mph = max(0.5, min(90.0, req.wind_mph))
        if req.wind_dir_deg is not None:
            rt.wind_override_dir_deg = req.wind_dir_deg % 360.0
        if req.flare_override_mscfh is not None:
            rt.flare_override_mscfh = max(0.0, req.flare_override_mscfh)
        if req.clear_outages:
            rt.plant.offline_units.clear()
        if req.toggle_unit_outage:
            if req.toggle_unit_outage in rt.plant.offline_units:
                rt.plant.offline_units.remove(req.toggle_unit_outage)
            else:
                rt.plant.offline_units.add(req.toggle_unit_outage)
        if req.set_unit_offline:
            for uid, off in req.set_unit_offline.items():
                if off:
                    rt.plant.offline_units.add(uid)
                else:
                    rt.plant.offline_units.discard(uid)
        if req.pipe_roughness_mm is not None:
            rt.plant.pipe_roughness_mm = max(0.005, min(2.0, req.pipe_roughness_mm))
        if req.hx_fouling_factor is not None:
            rt.plant.hx_fouling_factor = max(0.0, min(0.85, req.hx_fouling_factor))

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
    """
    Forwards historian observations (JSON or uploaded CSV) to NVIDIA Warp 1.20
    differentiable calibrator (`wp.Tape + Adam`) to jointly fit pipe roughness,
    valve loss K, and fired-heater fouling factor.
    """
    _touch()
    assert rt.plant is not None
    observations = req.observations
    if req.csv_text:
        observations = _parse_historian_csv(req.csv_text)
        if not observations:
            raise HTTPException(status_code=400, detail="CSV must include flow_kg_s and dp_bar columns.")

    async with httpx.AsyncClient(timeout=15.0) as client:
        r = await client.post(
            f"{WARP_SPATIAL_URL}/calibrate",
            json={
                "observations": observations,
                "initial_roughness_mm": rt.plant.pipe_roughness_mm,
                "initial_valve_k": rt.plant.valve_loss_k,
                "initial_fouling_factor": rt.plant.hx_fouling_factor,
                "iterations": req.iterations,
            },
        )
        if r.status_code != 200:
            raise HTTPException(status_code=502, detail=r.text)
        res = r.json()

    if req.apply_result and res.get("fitted_roughness_mm"):
        async with rt.lock:
            rt.plant.pipe_roughness_mm = float(res["fitted_roughness_mm"])
            rt.plant.valve_loss_k = float(res["fitted_valve_k"])
            if res.get("thermal_calibrated") and "fitted_fouling_factor" in res:
                rt.plant.hx_fouling_factor = float(res["fitted_fouling_factor"])
            await rt.execute_step(0.0, commit=False)
    return res


@app.get("/api/sensors/feeds")
async def get_sensor_feeds():
    _touch()
    st = rt.build_state_payload()
    return st["sensor_feeds"]


async def _execute_agentic_tool(name: str, args: Dict[str, Any]):
    """Execute one of the 10 live agentic plant tools directly against the running co-sim engine."""
    assert rt.plant is not None
    actions: List[Dict[str, Any]] = []

    if name == "get_plant_overview":
        st = rt.build_state_payload()
        res = {
            "clock": st.get("clock"),
            "offline_units": st.get("offline_units"),
            "utilities": st.get("utilities"),
            "thermo_cuts_mass_frac": (st.get("thermo") or {}).get("cuts_mass_frac"),
            "steam": st.get("steam"),
            "vps5_fmu": (st.get("fmu") or {}).get("vps5_fired_heater"),
            "plume": {
                k: (st.get("plume") or {}).get(k)
                for k in ("device", "max_conc_ppm", "plume_extent_m", "wind_ms", "wind_dir_deg")
            },
        }
        return res, actions, f"sim {st['clock']['sim_hours']:.2f}h · {st['utilities']['crude_charge_bpcd']:,.0f} BPCD"

    if name == "get_tank_ullage_horizons":
        st = rt.build_state_payload()
        zb = st.get("zone_balances") or {}
        zone = str(args.get("zone") or "all").strip().lower()
        if zone and zone != "all":
            matched = {k: v for k, v in zb.items() if zone in k.lower()}
            zb = matched or zb
        return {"clock": st.get("clock"), "zone_balances": zb}, actions, f"{len(zb)} tank zone(s)"

    if name == "inspect_tank":
        idx = int(args.get("tank_index", 0))
        tanks_meta = rt.geo.get("tanks") or []
        st = rt.build_state_payload()
        tl = st.get("tanks") or {}
        if idx < 0 or idx >= len(tanks_meta):
            return {"error": f"tank_index {idx} out of range (0..{len(tanks_meta)-1})"}, actions, "out of range"
        t = tanks_meta[idx]
        actions.append({"type": "focus_tank", "tank_index": idx})
        res = {
            "tank_index": idx,
            "osm_id": t["osm_id"],
            "zone": t["zone"],
            "zone_key": t["zone_key"],
            "diam_m": t["diam_m"],
            "height_m": t["height_m"],
            "capacity_bbl": t["cap_bbl"],
            "live_fill_pct": tl["levels_pct"][idx],
            "live_volume_bbl": tl["vol_bbl"][idx],
            "hydrostatic_psi": tl["hydro_psi"][idx],
            "net_flow_bpcd": tl["net_bpcd"][idx],
        }
        return res, actions, f"Tank #{idx} ({t['zone']}): {tl['levels_pct'][idx]}%, {tl['hydro_psi'][idx]} PSI"

    if name == "inspect_unit":
        uid = str(args.get("unit_id") or "").strip().upper()
        st = rt.build_state_payload()
        live = (st.get("units") or {}).get(uid)
        if not live:
            return {"error": f"Unknown unit '{uid}'", "available_units": sorted((st.get("units") or {}).keys())}, actions, "unknown unit"
        meta = next((u for u in rt.units if u["id"].upper() == uid), None)
        branch = next((p for p in (st.get("pipes") or []) if p.get("unit") == uid), None)
        actions.append({"type": "focus_unit", "unit_id": uid})
        res: Dict[str, Any] = {"unit_id": uid, "metadata": meta, "live": live, "pandapipes_branch": branch}
        if uid == "VPS-5":
            res["native_fmu"] = (st.get("fmu") or {}).get("vps5_fired_heater")
        return res, actions, f"{uid}: {live['status']} · {live['flow_bpcd']:,.0f} BPCD"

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
        applied: Dict[str, Any] = {}
        async with rt.lock:
            if args.get("restore_all_online"):
                rt.plant.offline_units.clear()
                applied["restore_all_online"] = True
            if args.get("set_offline"):
                u = str(args["set_offline"]).strip().upper()
                rt.plant.offline_units.add(u)
                applied["set_offline"] = u
            if args.get("toggle_outage"):
                u = str(args["toggle_outage"]).strip().upper()
                if u in rt.plant.offline_units:
                    rt.plant.offline_units.remove(u)
                else:
                    rt.plant.offline_units.add(u)
                applied["toggle_outage"] = u
            if args.get("crude_charge_bpcd") is not None:
                val = max(200000.0, min(720000.0, float(args["crude_charge_bpcd"])))
                rt.plant.crude_charge_bpcd = val
                applied["crude_charge_bpcd"] = val
            if args.get("crude_api") is not None:
                val = max(18.0, min(44.0, float(args["crude_api"])))
                rt.plant.crude_api = val
                applied["crude_api"] = val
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
            "applied_controls": applied,
            "stepped_hours": step_hours,
            "before_sim_hours": before["clock"]["sim_hours"],
            "after_sim_hours": after["clock"]["sim_hours"],
            "offline_units": after["offline_units"],
            "before_zones": {k: {"fill_pct": v["fill_pct"], "net_bpcd": v["net_flow_bpcd"]} for k, v in before["zone_balances"].items()},
            "after_zones": after["zone_balances"],
            "before_vps5_fmu": (before.get("fmu") or {}).get("vps5_fired_heater"),
            "after_vps5_fmu": (after.get("fmu") or {}).get("vps5_fired_heater"),
            "after_plume": {
                k: (after.get("plume") or {}).get(k)
                for k in ("max_conc_ppm", "plume_extent_m")
            },
        }
        return res, actions, f"stepped +{step_hours:g}h ({', '.join(f'{k}={v}' for k, v in applied.items()) or 'baseline'})"

    if name == "get_cyber_ids_status":
        rt.last_cyber_ids = await fetch_ot_ids_and_audit()
        ids = rt.last_cyber_ids.get("ids") or {}
        aud = rt.last_cyber_ids.get("audit") or {}
        res = {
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
        uid = str(args.get("unit_id") or "VPS-5").strip().upper()
        skid = rt.skids.last_snapshots.get(uid) or rt.vps5_skid.last_snapshot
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
        uid = str(args.get("unit_id") or "VPS-5").strip().upper()
        if uid == "VPS-5":
            patch = VPS5SkidPatch(
                p101a_speed_pct=args.get("p101a_speed_pct"),
                p101b_running=args.get("p101b_running"),
                xv101_open=args.get("xv101_open"),
                fv101_pos_pct=args.get("fv101_pos_pct"),
                e102_fouling_rf=args.get("e102_fouling_rf"),
                fv105_auto=args.get("fv105_auto"),
                fv105_pos_pct=args.get("fv105_pos_pct"),
                pv102_pos_pct=args.get("pv102_pos_pct"),
                fv301_auto=args.get("fv301_auto"),
                fv301_pos_pct=args.get("fv301_pos_pct"),
                k101_discharge_throttle_pct=args.get("k101_discharge_throttle_pct"),
                reset=args.get("reset"),
            )
            out = await update_vps5_skid_controls(patch)
        else:
            out = await update_unit_skid_controls(uid, dict(args))
        sk = (out.get("unit_skids") or {}).get(uid) or out["vps5_skid"]
        actions.append({"type": "open_skid", "unit_id": uid, "tag": None})
        return {"unit_id": uid, "skid_summary": sk["summary"], "alarms": sk["alarms"]}, actions, f"updated {uid} skid ({sk['summary']['alarm_count']} alarm)"

    return {"error": f"Unknown tool '{name}'"}, actions, "unknown tool"


class VPS5SkidPatch(BaseModel):
    p101a_speed_pct: Optional[float] = None
    p101b_running: Optional[bool] = None
    xv101_open: Optional[bool] = None
    fv101_pos_pct: Optional[float] = None
    e102_fouling_rf: Optional[float] = None
    fv105_auto: Optional[bool] = None
    fv105_pos_pct: Optional[float] = None
    pv102_pos_pct: Optional[float] = None
    fv301_auto: Optional[bool] = None
    fv301_pos_pct: Optional[float] = None
    k101_discharge_throttle_pct: Optional[float] = None
    reset: Optional[bool] = None


@app.get("/api/skids")
async def list_unit_skids():
    _touch()
    return {
        "order": rt.skids.SKID_ORDER,
        "count": len(rt.skids.last_snapshots),
        "total_assets": sum(s["summary"]["asset_count"] for s in rt.skids.last_snapshots.values()),
        "skids": rt.skids.last_snapshots,
    }


@app.get("/api/skids/{unit_id}")
async def get_unit_skid(unit_id: str):
    _touch()
    uid = unit_id.strip().upper()
    sk = rt.skids.last_snapshots.get(uid)
    if not sk:
        raise HTTPException(status_code=404, detail=f"No Tier-2 skid registered for '{uid}'. Available: {rt.skids.SKID_ORDER}")
    return sk


@app.post("/api/skids/{unit_id}/controls")
async def update_unit_skid_controls(unit_id: str, patch: Dict[str, Any]):
    _touch()
    assert rt.plant is not None
    uid = unit_id.strip().upper()
    if uid == "VPS-5":
        return await update_vps5_skid_controls(VPS5SkidPatch(**{k: v for k, v in patch.items() if k in VPS5SkidPatch.model_fields}))
    async with rt.lock:
        if not rt.skids.apply_patch(uid, patch):
            raise HTTPException(status_code=404, detail=f"No Tier-2 skid registered for '{uid}'")
        await rt.execute_step(10.0, n_sub=1, commit=False)
        payload = rt.build_state_payload()
    if rt.ws_clients:
        await rt._broadcast_ws(payload)
    return payload


@app.get("/api/skid/vps5")
async def get_vps5_skid():
    _touch()
    return rt.skids.last_snapshots.get("VPS-5") or rt.vps5_skid.last_snapshot


@app.post("/api/skid/vps5/controls")
async def update_vps5_skid_controls(req: VPS5SkidPatch):
    _touch()
    assert rt.plant is not None
    async with rt.lock:
        if req.reset:
            rt.vps5_skid.reset()
        if req.p101a_speed_pct is not None:
            rt.vps5_skid.p101a_speed_pct = max(0.0, min(115.0, float(req.p101a_speed_pct)))
        if req.p101b_running is not None:
            rt.vps5_skid.p101b_running = bool(req.p101b_running)
        if req.xv101_open is not None:
            rt.vps5_skid.xv101_open = bool(req.xv101_open)
        if req.fv101_pos_pct is not None:
            rt.vps5_skid.fv101_pos_pct = max(0.0, min(100.0, float(req.fv101_pos_pct)))
        if req.e102_fouling_rf is not None:
            rt.vps5_skid.e102_fouling_rf = max(0.0, min(0.004, float(req.e102_fouling_rf)))
        if req.fv105_auto is not None:
            rt.vps5_skid.fv105_auto = bool(req.fv105_auto)
        if req.fv105_pos_pct is not None:
            rt.vps5_skid.fv105_pos_pct = max(0.0, min(100.0, float(req.fv105_pos_pct)))
            if req.fv105_auto is None:
                rt.vps5_skid.fv105_auto = False
        if req.pv102_pos_pct is not None:
            rt.vps5_skid.pv102_pos_pct = max(2.0, min(100.0, float(req.pv102_pos_pct)))
        if req.fv301_auto is not None:
            rt.vps5_skid.fv301_auto = bool(req.fv301_auto)
        if req.fv301_pos_pct is not None:
            rt.vps5_skid.fv301_pos_pct = max(0.0, min(100.0, float(req.fv301_pos_pct)))
            if req.fv301_auto is None:
                rt.vps5_skid.fv301_auto = False
        if req.k101_discharge_throttle_pct is not None:
            rt.vps5_skid.k101_discharge_throttle_pct = max(15.0, min(100.0, float(req.k101_discharge_throttle_pct)))

        await rt.execute_step(10.0, n_sub=1, commit=False)
        payload = rt.build_state_payload()
    if rt.ws_clients:
        await rt._broadcast_ws(payload)
    return payload


class CyberScenarioRequest(BaseModel):
    scenario_id: str
    reset_first: bool = True


class CyberContainRequest(BaseModel):
    reset_sim: bool = True


async def _reset_plant_internal():
    assert rt.plant is not None
    rt.clock.reset()
    rt.plant.reset_inventories()
    rt.fmu.reset()
    rt.skids.reset_all()
    rt.history.clear()
    rt.flare_override_mscfh = None
    rt.wind_override_mph = None
    rt.wind_override_dir_deg = None
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            await client.post(f"{WARP_SPATIAL_URL}/plume/reset")
    except Exception:
        pass
    await rt.execute_step(1.0, commit=False)


@app.get("/api/cyber/status")
async def get_cyber_status():
    _touch()
    rt.last_cyber_ids = await fetch_ot_ids_and_audit()
    return {
        "active_drill": rt.active_cyber_drill,
        "ids": rt.last_cyber_ids.get("ids") or {},
        "audit": rt.last_cyber_ids.get("audit") or {"count": 0, "events": []},
        "scenarios": CYBER_SCENARIOS,
    }


@app.post("/api/cyber/scenario")
async def trigger_cyber_scenario(req: CyberScenarioRequest):
    _touch()
    assert rt.plant is not None
    meta = get_scenario_meta(req.scenario_id)
    if not meta:
        raise HTTPException(status_code=400, detail=f"Unknown scenario_id '{req.scenario_id}'")

    # Clear any prior spoof before launching a fresh scenario
    try:
        await set_ot_spoof(active=False)
    except Exception:
        pass

    if req.reset_first:
        async with rt.lock:
            await _reset_plant_internal()

    sid = meta["id"]
    if sid == "modbus_vps5_trip":
        # Genuine Modbus/TCP FC 0x05 coil write across Docker network -> ot-gateway:5025
        await send_modbus_coil(0, False)
        await asyncio.sleep(0.75)
        async with rt.lock:
            if "VPS-5" not in rt.plant.offline_units:
                rt.plant.offline_units.add("VPS-5")
            await rt.execute_step(4.0 * 3600.0, n_sub=12, commit=True)

    elif sid == "tank_fdi_spoof":
        # Freeze OT-broadcasted CrudeZoneFillPct at current level while real tanks climb +4–5%!
        baseline_fill = round(float((rt.plant.last_zone_balances.get("crude") or {}).get("fill_pct", 57.1)), 2)
        await set_ot_spoof(
            active=True,
            tag="CrudeZoneFillPct",
            spoofed_value=baseline_fill,
            label=f"Stuxnet-Style Tank Level Freeze at {baseline_fill}% (HR40009 / OPC-UA)",
            mitre_ics="T0856 / T0831",
        )
        async with rt.lock:
            rt.plant.crude_receipt_bpcd = 720000.0
            rt.plant.crude_charge_bpcd = 380000.0
            await rt.execute_step(18.0 * 3600.0, n_sub=24, commit=True)

    elif sid == "heater_coking_ramp":
        async with rt.lock:
            rt.plant.hx_fouling_factor = 0.65
            rt.plant.crude_charge_bpcd = 705000.0
            await rt.execute_step(2.0 * 3600.0, n_sub=10, commit=True)

    elif sid == "hurricane_flare_plume":
        async with rt.lock:
            rt.wind_override_mph = 26.0
            rt.wind_override_dir_deg = 95.0
            rt.flare_override_mscfh = 220.0
            await rt.execute_step(900.0, n_sub=6, commit=True)

    elif sid == "k101_surge_attack":
        async with rt.lock:
            rt.vps5_skid.fv301_auto = False
            rt.vps5_skid.fv301_pos_pct = 0.0
            rt.vps5_skid.k101_discharge_throttle_pct = 32.0
            await rt.execute_step(300.0, n_sub=4, commit=True)

    elif sid == "psv_overpressure":
        async with rt.lock:
            rt.vps5_skid.pv102_pos_pct = 8.0
            rt.vps5_skid.fv105_auto = False
            rt.vps5_skid.fv105_pos_pct = 92.0
            await rt.execute_step(600.0, n_sub=6, commit=True)

    rt.active_cyber_drill = {
        "id": meta["id"],
        "name": meta["name"],
        "mitre_ics": meta["mitre_ics"],
        "severity": meta["severity"],
        "cue_feed": meta["cue_feed"],
        "triage_prompt": meta["triage_prompt"],
        "started_ts": round(time.time(), 3),
    }

    # Wait briefly for ot-gateway's independent 0.5s Physics-Residual IDS loop to evaluate
    await asyncio.sleep(0.75)
    rt.last_cyber_ids = await fetch_ot_ids_and_audit()
    payload = rt.build_state_payload()
    if rt.ws_clients:
        await rt._broadcast_ws(payload)
    return payload


@app.post("/api/cyber/contain")
async def contain_cyber_drill(req: CyberContainRequest):
    _touch()
    assert rt.plant is not None
    try:
        await set_ot_spoof(active=False)
    except Exception:
        pass
    if "VPS-5" in rt.plant.offline_units:
        try:
            await send_modbus_coil(0, True)
            await asyncio.sleep(0.4)
        except Exception:
            pass
    async with rt.lock:
        if req.reset_sim:
            await _reset_plant_internal()
        else:
            rt.plant.offline_units.clear()
            rt.plant.hx_fouling_factor = 0.08
            rt.flare_override_mscfh = None
            rt.wind_override_mph = None
            rt.wind_override_dir_deg = None
            await rt.execute_step(1.0, commit=False)
    rt.active_cyber_drill = None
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
    prof = {"units": rt.units, "geospatial": rt.geo}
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
