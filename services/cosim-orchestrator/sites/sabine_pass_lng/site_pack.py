"""
Cheniere Sabine Pass LNG Export Terminal `SitePack` Implementation.

Encapsulates:
  - Conformal EPSG:3857 satellite + real OSM 5× 80m full-containment LNG tanks + 6 aux tanks
  - `CoolProp` Methane cryogenic EOS (-161.5°C) + `pandapipes` feed-gas/LNG hydraulic solver
  - 3 Tier-2 Cryogenic Equipment Skids (30 DEXPI assets: `TRAIN-1` MCHE/C3MR, `BOG-1`, `BERTH-1` ESD)
  - 6 clickable spatial camera/FLIR/IIoT feeds (4 Nano Banana 5s MP4 loops + 2 oscilloscopes)
  - 4 LNG OT Cyber-Physical Attack Drills + 4 LNG Physics-Residual IDS alerts
  - Dense-vapor NVIDIA Warp 1.20 methane/LNG dispersion plume
  - Dynamic `ui_schema`, `ui_cards`, and `ot_manifest`
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from core.site_base import SitePack
from cyber_lab import send_modbus_coil, set_ot_spoof
from fmu_runner import C3MRLiquefactionFMURunner
from shared.usd_simready import build_simready_usda, summarize_simready_usda
from sites.sabine_pass_lng.lng_engine import COOLPROP_OK, SabinePassLNGEngine
from sites.sabine_pass_lng.lng_skids import SabineSkidManager
from sites.sabine_pass_lng.site_data import (
    SABINE_EDGES,
    SABINE_FENCE_WAY_ID,
    SABINE_PROJECTION,
    SABINE_SITE_ID,
    enriched_sabine_units,
    fetch_sabine_satellite_tile,
    fetch_sabine_weather,
    load_sabine_geospatial,
)

SABINE_CYBER_SCENARIOS: List[Dict[str, Any]] = [
    {
        "id": "lng_modbus_train1_trip",
        "name": "Unauthorized Modbus Train-1 Trip",
        "short_label": "⚡ Train-1 Trip",
        "mitre_ics": "T0855",
        "severity": "HIGH",
        "cue_feed": "CAM-LNG-MCHE-IR",
        "summary": "Sends a live Modbus/TCP FC 0x05 coil write (COIL_00001 = 0) over :5025 to trip Liquefaction Train 1 offline, cutting 5 MTPA LNG rundown while marine berth loading draws down tank inventory.",
        "triage_prompt": (
            "An unauthorized Modbus trip fired on Sabine Pass TRAIN-1! Call `get_cyber_ids_status`, "
            "`get_ot_protocol_audit`, and `inspect_unit` on TRAIN-1, then give a concise LNG OT-SOC triage report in Markdown."
        ),
    },
    {
        "id": "lng_tank_fdi_spoof",
        "name": "LNG Tank Radar Spoof (Stuxnet FDI)",
        "short_label": "🎭 LNG FDI Spoof",
        "mitre_ics": "T0856 / T0831",
        "severity": "CRITICAL",
        "cue_feed": "CAM-LNG-TANKS",
        "summary": "Freezes Modbus HR40009 / OPC-UA LNG Tank Farm level while silently stopping Berth 1 loading so real pandapipes cryogenic tanks climb +4–5% unobserved — caught by the independent SI Mass-Balance IDS.",
        "triage_prompt": (
            "CRITICAL False-Data Injection (FDI) spoof on Sabine Pass LNG storage tanks! Call `get_cyber_ids_status` "
            "and `get_tank_ullage_horizons`, summarize Reported vs. True Physics, and give containment steps in Markdown."
        ),
    },
    {
        "id": "lng_tank_rollover_bog",
        "name": "Cryogenic Tank Rollover & BOG Trip",
        "short_label": "🌋 Tank Rollover",
        "mitre_ics": "T0836 / Safety",
        "severity": "CRITICAL",
        "cue_feed": "CAM-LNG-FLARE-IR",
        "summary": "Induces stratified LNG rollover (4.6× BOG surge) while tripping LP BOG compressor K-601A, driving tank pressure >1.26 bar so PSV-601 vents dense cryogenic CH₄ vapor into the Warp 1.20 dense-vapor plume.",
        "triage_prompt": (
            "CRITICAL LNG tank rollover & BOG overpressure event at Sabine Pass! Call `get_cyber_ids_status` and "
            "`inspect_vps5_skid` with unit_id='BOG-1', then give immediate pressure stabilization steps in Markdown."
        ),
    },
    {
        "id": "lng_berth_esd_attack",
        "name": "Berth-1 SIL-3 ESD Bypass & Arm Surge",
        "short_label": "🚨 Berth ESD Bypass",
        "mitre_ics": "T0831 / T0836",
        "severity": "CRITICAL",
        "cue_feed": "CAM-LNG-BERTH1",
        "summary": "Bypasses SIL-3 Marine Emergency Shutdown valve ESD-701 during active LNG carrier loading while injecting a 4.5 bar cryogenic hydraulic hammer surge across Marine Loading Arm MLA-701.",
        "triage_prompt": (
            "CRITICAL Berth-1 Marine ESD bypass & hydraulic surge alert! Call `get_cyber_ids_status` and "
            "`inspect_vps5_skid` with unit_id='BERTH-1', then deliver immediate marine safety containment steps in Markdown."
        ),
    },
]


class SabinePassLNGSite(SitePack):
    site_id = SABINE_SITE_ID
    site_name = "Cheniere Sabine Pass LNG — Industrial Co-Sim Twin"
    short_name = "Sabine Pass LNG"
    facility_type = "LNG Export Terminal (30 MTPA)"
    location = "Sabine Pass, LA"
    fence_way_id = SABINE_FENCE_WAY_ID
    projection = SABINE_PROJECTION

    def __init__(self, fmu_dir: str = "/app/fmus"):
        super().__init__()
        self.fmu_dir = fmu_dir
        self.units = enriched_sabine_units()
        self.edges = SABINE_EDGES
        self.plant: Optional[SabinePassLNGEngine] = None
        self.skids = SabineSkidManager()
        self.c3mr_fmu = C3MRLiquefactionFMURunner(fmu_dir=fmu_dir)
        self.last_c3mr_fmu: Dict[str, Any] = {}

    async def initialize(self, cache_dir: Path) -> None:
        self.geo = await load_sabine_geospatial(cache_dir)
        self.weather = await fetch_sabine_weather()
        self.plant = SabinePassLNGEngine(
            units=self.units,
            tanks=self.geo.get("tanks", []),
            osm_pipelines=self.geo.get("pipelines", []),
        )
        self.plant.ambient_temp_k = float(self.weather.get("ambient_temp_k", 295.37))

    def step(
        self,
        sim_dt_s: float,
        n_sub: int,
        sim_time_s: float,
        wind_override_mph: Optional[float],
        wind_override_dir_deg: Optional[float],
        flare_override_mscfh: Optional[float],
    ) -> Dict[str, Any]:
        assert self.plant is not None
        sub_dt = sim_dt_s / max(1, n_sub)
        for _ in range(max(1, n_sub)):
            self.plant.step(sub_dt)

        thermo = self.plant.last_thermo
        if self.skids.train1.fv502_antisurge_auto:
            self.skids.train1.fv502_pos_pct = 85.0 if self.skids.train1.k502_mr_speed_pct < 68.0 else 12.0
        c3mr_res = self.c3mr_fmu.do_step(
            current_time_s=sim_time_s,
            dt_s=sim_dt_s,
            feed_gas_mmscfd=self.plant.feed_gas_mmscfd / 6.0,
            mr_comp_speed_pct=self.skids.train1.k502_mr_speed_pct,
            mche_fouling_rf=self.skids.train1.e501_fouling_rf,
            jt_valve_pct=self.skids.train1.fv501_jt_pos_pct,
            antisurge_valve_pct=self.skids.train1.fv502_pos_pct,
            ambient_temp_k=self.plant.ambient_temp_k,
            online="TRAIN-1" not in self.plant.offline_units,
        )
        self.last_c3mr_fmu = c3mr_res.get("c3mr_liquefaction") or {}
        self.skids.step_all(
            offline_units=self.plant.offline_units,
            unit_flows_m3h=self.plant.unit_flow_m3h,
            rho_lng=float(thermo.get("rho_lng_kg_m3", 420.5)),
            cp_lng=float(thermo.get("cp_lng_j_kg_k", 3485.0)),
            target_subcool_c=self.plant.mr_subcool_c,
            base_bog_kg_s=float(self.plant.last_utilities.get("bog_rate_kg_s", 3.5)),
            tank_press_sp_bar=self.plant.tank_press_sp_bar,
            c3mr_fmu=self.last_c3mr_fmu,
        )

        base_flare = (
            flare_override_mscfh
            if flare_override_mscfh is not None
            else float(self.plant.last_utilities.get("flare_mscfh", 18.0))
        )
        flare_rate = base_flare + float(self.skids.total_relief_flare_mscfh())
        rollover = self.skids.bog1.rollover_active
        src_uid = "BOG-1" if rollover else "FL-WET"
        fl_unit = next((u for u in self.units if u["id"] == src_uid), None)
        sx, sz = fl_unit["meters_xy"] if fl_unit else (-260.0, -1100.0)
        wind_mph = wind_override_mph if wind_override_mph is not None else float(self.weather.get("wind_mph", 10.0))
        wind_dir = wind_override_dir_deg if wind_override_dir_deg is not None else float(self.weather.get("wind_dir_deg", 165.0))

        return {
            "plume_request": {
                "sim_dt_s": max(0.0, min(600.0, sim_dt_s)),
                "source_x_m": sx,
                "source_z_m": sz,
                "source_elev_m": 22.0 if rollover else 45.0,
                "domain_span_m": float(self.projection.half_span_m * 2.0),
                "meters_per_scene_unit": float(self.projection.meters_per_unit),
                "buoyancy_mode": "dense_vapor",
                "species": "CH4 (Cryo LNG Vapor)",
                "color_hex": "#38bdf8",
                "erpg2_ppm": 5000.0,
                "idlh_ppm": 50000.0,
                "emission_rate_mscfh": flare_rate,
                "wind_mph": wind_mph,
                "wind_dir_deg": wind_dir,
                "ambient_temp_k": float(self.plant.ambient_temp_k),
            },
            "surrogate_request": {
                "duty_mw": float((self.skids.last_snapshots.get("TRAIN-1") or {}).get("summary", {}).get("mche_duty_mw", 0.0)),
                "ambient_temp_k": float(self.plant.ambient_temp_k),
            },
        }

    def reset(self) -> None:
        assert self.plant is not None
        self.plant.reset_inventories()
        self.c3mr_fmu.reset()
        self.skids.reset_all()

    def apply_controls(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        assert self.plant is not None
        applied: Dict[str, Any] = {}
        if patch.get("feed_gas_mmscfd") is not None:
            v = max(1000.0, min(5200.0, float(patch["feed_gas_mmscfd"])))
            self.plant.feed_gas_mmscfd = v
            applied["feed_gas_mmscfd"] = v
        if patch.get("berth_loading_m3h") is not None:
            v = max(0.0, min(14000.0, float(patch["berth_loading_m3h"])))
            self.plant.berth_loading_m3h = v
            applied["berth_loading_m3h"] = v
        if patch.get("tank_press_sp_bar") is not None:
            v = max(1.06, min(1.30, float(patch["tank_press_sp_bar"])))
            self.plant.tank_press_sp_bar = v
            applied["tank_press_sp_bar"] = v
        if patch.get("mr_subcool_c") is not None:
            v = max(-166.0, min(-150.0, float(patch["mr_subcool_c"])))
            self.plant.mr_subcool_c = v
            applied["mr_subcool_c"] = v
        if patch.get("clear_outages") or patch.get("restore_all_online"):
            self.plant.offline_units.clear()
            applied["clear_outages"] = True
        if patch.get("set_offline"):
            u = str(patch["set_offline"]).strip().upper()
            self.plant.offline_units.add(u)
            applied["set_offline"] = u
        if patch.get("toggle_unit_outage"):
            u = str(patch["toggle_unit_outage"]).strip().upper()
            if u in self.plant.offline_units:
                self.plant.offline_units.remove(u)
            else:
                self.plant.offline_units.add(u)
            applied["toggle_unit_outage"] = u
        if patch.get("set_unit_offline"):
            for uid, off in (patch["set_unit_offline"] or {}).items():
                if off:
                    self.plant.offline_units.add(uid)
                else:
                    self.plant.offline_units.discard(uid)
            applied["set_unit_offline"] = patch["set_unit_offline"]
        if patch.get("pipe_roughness_mm") is not None:
            v = max(0.005, min(2.0, float(patch["pipe_roughness_mm"])))
            self.plant.pipe_roughness_mm = v
            applied["pipe_roughness_mm"] = v
        if patch.get("hx_fouling_factor") is not None:
            v = max(0.0, min(0.85, float(patch["hx_fouling_factor"])))
            self.plant.hx_fouling_factor = v
            applied["hx_fouling_factor"] = v
        return applied

    def get_offline_units(self) -> set[str]:
        return set(self.plant.offline_units) if self.plant else set()

    def get_calibration_params(self) -> Dict[str, float]:
        assert self.plant is not None
        return {
            "initial_roughness_mm": self.plant.pipe_roughness_mm,
            "initial_valve_k": self.plant.valve_loss_k,
            "initial_fouling_factor": self.plant.hx_fouling_factor,
        }

    def apply_calibration_result(self, res: Dict[str, Any]) -> None:
        assert self.plant is not None
        if res.get("fitted_roughness_mm"):
            self.plant.pipe_roughness_mm = float(res["fitted_roughness_mm"])
            self.plant.valve_loss_k = float(res["fitted_valve_k"])
            if res.get("thermal_calibrated") and "fitted_fouling_factor" in res:
                self.plant.hx_fouling_factor = float(res["fitted_fouling_factor"])

    def get_solver_health(self) -> Dict[str, Any]:
        return {
            "hydraulics": self.plant.last_network_summary if self.plant else {},
            "thermo": {"coolprop_available": COOLPROP_OK, "model": "CoolProp Cryogenic Methane EOS"},
            "fmu": {"fmpy_version": self.c3mr_fmu.fmpy_version, "loaded_fmus": self.c3mr_fmu.loaded_fmus},
        }

    def get_ui_schema(self) -> Dict[str, Any]:
        tank_count = len(self.geo.get("tanks", [])) or 11
        return {
            "controls_title": "Cryogenic Controls (pandapipes + CoolProp)",
            "controls": [
                {"id": "sl-feed", "lbl_id": "lbl-feed", "label": "Feed Gas Receipt", "key": "feed_gas_mmscfd", "min": 1500, "max": 5000, "step": 100, "default": 4400, "unit": "MMscfd", "decimals": 0},
                {"id": "sl-berth", "lbl_id": "lbl-berth", "label": "Marine Berth Loading", "key": "berth_loading_m3h", "min": 0, "max": 12000, "step": 250, "default": 7800, "unit": "m³/h", "decimals": 0},
                {"id": "sl-tankp", "lbl_id": "lbl-tankp", "label": "LNG Tank Pressure SP", "key": "tank_press_sp_bar", "min": 1.08, "max": 1.25, "step": 0.01, "default": 1.16, "unit": "bar", "decimals": 2},
                {"id": "sl-subcool", "lbl_id": "lbl-subcool", "label": "MCHE Subcool Target", "key": "mr_subcool_c", "min": -165, "max": -154, "step": 0.5, "default": -161.5, "unit": "°C", "decimals": 1},
            ],
            "outage_title": "Train / Berth Isolation Valves (pandapipes)",
            "outage_buttons": [
                {"unit": "TRAIN-1", "label": "TRAIN-1 (5M)"},
                {"unit": "TRAIN-2", "label": "TRAIN-2 (5M)"},
                {"unit": "TRAIN-5", "label": "TRAIN-5 (5M)"},
                {"unit": "BOG-1", "label": "BOG-1 Vapor"},
                {"unit": "BERTH-1", "label": "BERTH-1 West"},
                {"unit": "BERTH-2", "label": "BERTH-2 East"},
            ],
            "tanks_title": f"{tank_count} OSM Tanks · Cryogenic Ullage",
            "flow_unit": "m³/h",
            "volume_unit": "m³",
            "zone_flow_col": "Net m³/h",
            "zone_labels": {
                "lng_storage": "5× LNG Tanks",
                "refrigerant_condensate": "Refrig / Cond",
            },
            "trend_series": [
                {"key": "lng_pct", "label": "LNG%", "color": "#22d3ee", "min": 0, "max": 100, "unit": "%", "decimals": 1},
                {"key": "bog_bar_x50", "label": "TankP", "color": "#a855f7", "min": 50, "max": 70, "unit": "", "decimals": 1},
                {"key": "mche_c", "label": "MCHE°C", "color": "#f97316", "min": -170, "max": -130, "unit": "°C", "decimals": 0},
            ],
            "physics_title": "CoolProp CH₄ · BOG · Dense-Vapor Plume",
            "pipes_title": "pandapipes Cryo Headers (Darcy-Weisbach)",
            "wind_anchor_unit": "FL-WET",
            "skid_unit_ids": list(self.skids.SKID_ORDER),
            "default_skid_unit": "TRAIN-1",
            "default_cue_feed": "CAM-LNG-BERTH1",
            "plume_color": "#38bdf8",
            "default_camera_pos": [58, 64, 78],
            "default_camera_target": [-4, 2, -2],
            "cyber_scenarios": SABINE_CYBER_SCENARIOS,
            "chat_placeholder": "Ask about LNG tanks, Train-1 MCHE, BOG, Berth-1…",
            "chat_chips": [
                {"label": "LNG Ullage", "q": "Give me a markdown table of Sabine Pass LNG storage zones with Fill %, Net m³/h, and Horizon."},
                {"label": "TRAIN-1 MCHE", "q": "Inspect the TRAIN-1 liquefaction skid and report MCHE outlet temp, duty MW, and K-502 surge margin."},
                {"label": "12h Train Trip", "q": "Run a 12-hour what-if setting TRAIN-1 offline and summarize the LNG tank ullage impact in Markdown."},
                {"label": "Berth-1 Cam", "q": "Open the CAM-LNG-BERTH1 marine loading camera and report active loading rate."},
            ],
        }

    def build_openusd(self, live_state: Dict[str, Any]) -> Tuple[str, str]:
        usda = build_simready_usda(
            site_name="Cheniere Sabine Pass LNG Terminal",
            center_lat=self.projection.center_lat,
            center_lon=self.projection.center_lon,
            fence_way_id=self.fence_way_id,
            units=self.units,
            tanks=self.geo.get("tanks", []),
            pipelines=self.geo.get("pipelines", []),
            edges=self.edges,
            live_state=live_state,
        )
        return usda, "sabine_pass_lng_simready.usda"

    def build_profile(self, live_state: Dict[str, Any]) -> Dict[str, Any]:
        usda, _ = self.build_openusd(live_state)
        return {
            "site_id": self.site_id,
            "site_name": self.site_name,
            "short_name": self.short_name,
            "facility_type": self.facility_type,
            "location": self.location,
            "satellite_bbox": self.projection.compute_satellite_bbox(),
            "units": self.units,
            "edges": self.edges,
            "geospatial": self.geo,
            "openusd_summary": summarize_simready_usda(usda),
            "ui_schema": self.get_ui_schema(),
        }

    async def fetch_satellite_tile(self, cache_dir: Path) -> Tuple[bytes, bool]:
        return await fetch_sabine_satellite_tile(cache_dir)

    def build_history_point(self, sim_h: float, plume: Dict[str, Any]) -> Dict[str, float]:
        assert self.plant is not None
        zb = self.plant.last_zone_balances
        lng_pct = round(float((zb.get("lng_storage") or {}).get("fill_pct", 58.0)), 2)
        bog_bar = float((self.skids.last_snapshots.get("BOG-1") or {}).get("summary", {}).get("tank_press_bar", 1.16))
        mche_c = float((self.skids.last_snapshots.get("TRAIN-1") or {}).get("summary", {}).get("mche_out_c", -161.0))
        plume_ppm = round(float(plume.get("max_conc_ppm", 0.0)), 2)
        return {
            "sim_h": round(sim_h, 3),
            "lng_pct": lng_pct,
            "bog_bar_x50": round(bog_bar * 50.0, 2),
            "mche_c": round(mche_c, 1),
            "s1": lng_pct,
            "s2": round(bog_bar * 50.0, 2),
            "s3": round(mche_c, 1),
            "plume_ppm": plume_ppm,
        }

    def _build_spatial_feeds(self, base: Dict[str, Any]) -> Dict[str, Any]:
        units_by_id = {u["id"]: u for u in self.units}
        zb = base.get("zone_balances") or {}
        util = base.get("utilities") or {}
        plume = base.get("plume") or {}
        skids = base.get("unit_skids") or {}
        tr1_sum = (skids.get("TRAIN-1") or {}).get("summary") or {}
        bog_sum = (skids.get("BOG-1") or {}).get("summary") or {}
        berth_sum = (skids.get("BERTH-1") or {}).get("summary") or {}
        offline = set(base.get("offline_units") or [])

        def _xy(uid: str, dx: float = 0.0, dz: float = 0.0):
            u = units_by_id.get(uid)
            if not u:
                return [dx, dz]
            return [round(u["scene_xy"][0] + dx, 2), round(u["scene_xy"][1] + dz, 2)]

        lng_tanks = [t for t in self.geo.get("tanks", []) if t.get("zone_key") == "lng_storage"]
        t0 = lng_tanks[0] if lng_tanks else None
        tank_xy = [round(t0["scene_x"] + 1.2, 2), round(t0["scene_z"], 2)] if t0 else _xy("BOG-1")

        lng_z = zb.get("lng_storage") or {}
        flare_mscfh = float(util.get("flare_mscfh", 18.0))
        plume_ppm = float(plume.get("max_conc_ppm", 0.0))
        ch4_lel_pct = round(min(100.0, plume_ppm * 0.48 + (1.2 if flare_mscfh < 35 else 8.5)), 1)
        k502_vib = float(((skids.get("TRAIN-1") or {}).get("equipment_by_tag", {}).get("K-502") or {}).get("metrics", {}).get("vibration_mm_s", 2.2))

        feeds: List[Dict[str, Any]] = [
            {
                "id": "CAM-LNG-BERTH1",
                "name": "Berth 1 Cryogenic Loading Arms & LNG Carrier PTZ",
                "kind": "camera_cctv",
                "mount": "West Marine Jetty Gantry (EL +24m)",
                "unit_id": "BERTH-1",
                "scene_pos": [round(_xy("BERTH-1", 2.2, 1.0)[0], 2), 4.8, round(_xy("BERTH-1", 2.2, 1.0)[1], 2)],
                "stream_url": "rtsp://ot-nvr.sabinepass.local/cam/berth1-ptz",
                "video_url": "/media/cam-lng-berth1.mp4",
                "poster_url": "/media/cam-lng-berth1.jpg",
                "render_mode": "cctv_manifold",
                "alarm": bool(berth_sum.get("esd_bypassed") or berth_sum.get("overpress_alarm") or "BERTH-1" in offline),
                "alarm_reason": "Berth-1 ESD Bypass / Arm Surge" if (berth_sum.get("esd_bypassed") or berth_sum.get("overpress_alarm")) else "",
                "primary_metric": f"{util.get('marine_loading_m3h', 0):,.0f} m³/h · {berth_sum.get('arm_press_bar', 7.5)} bar",
                "hud_strip": f"BERTH LOADING {util.get('marine_loading_m3h', 0):,.0f} m³/h · ARM {berth_sum.get('arm_press_bar', 7.5)} bar · ESD {'BYPASSED' if berth_sum.get('esd_bypassed') else 'ARMED'}",
                "telemetry": {
                    "loading_m3h": util.get("marine_loading_m3h", 0.0),
                    "arm_press_bar": berth_sum.get("arm_press_bar", 7.5),
                    "esd_armed": not bool(berth_sum.get("esd_bypassed")),
                },
            },
            {
                "id": "CAM-LNG-TANKS",
                "name": "5× Full-Containment LNG Tank Dome Catwalk",
                "kind": "camera_cctv",
                "mount": "Tank T-101 Roof Dome Walkway (EL +38m)",
                "unit_id": "BOG-1",
                "scene_pos": [tank_xy[0], 5.2, tank_xy[1]],
                "stream_url": "rtsp://ot-nvr.sabinepass.local/cam/lng-tanks-dome",
                "video_url": "/media/cam-lng-tanks.mp4",
                "poster_url": "/media/cam-lng-tanks.jpg",
                "render_mode": "cctv_tank_walkway",
                "alarm": bool(bog_sum.get("tank_overpress") or bog_sum.get("rollover_active") or lng_z.get("alarm") != "OK"),
                "alarm_reason": "Tank Rollover / High Pressure" if bog_sum.get("tank_overpress") else "",
                "primary_metric": f"Fill {lng_z.get('fill_pct', 58)}% · {bog_sum.get('tank_press_bar', 1.16)} bar",
                "hud_strip": f"LNG TANKS {lng_z.get('fill_pct', 58)}% ({lng_z.get('volume_m3', 450000):,.0f} m³) · {bog_sum.get('tank_press_bar', 1.16)} bar · BOG {bog_sum.get('bog_in_kg_s', 3.5)} kg/s",
                "telemetry": {
                    "fill_pct": lng_z.get("fill_pct", 58.0),
                    "tank_press_bar": bog_sum.get("tank_press_bar", 1.16),
                    "bog_kg_s": bog_sum.get("bog_in_kg_s", 3.5),
                    "hours_to_hh_90": lng_z.get("hours_to_hh_90"),
                },
            },
            {
                "id": "CAM-LNG-MCHE-IR",
                "name": "TRAIN-1 MCHE Cold-Box Thermal IR (-162°C)",
                "kind": "camera_flir",
                "mount": "Train 1 Cold-Box Structure (EL +32m)",
                "unit_id": "TRAIN-1",
                "scene_pos": [round(_xy("TRAIN-1", 2.4, 0.6)[0], 2), 6.2, round(_xy("TRAIN-1", 2.4, 0.6)[1], 2)],
                "stream_url": "rtsp://ot-nvr.sabinepass.local/cam/train1-mche-flir",
                "video_url": "/media/cam-lng-mche-ir.mp4",
                "poster_url": "/media/cam-lng-mche-ir.jpg",
                "render_mode": "flir_heater",
                "alarm": bool(tr1_sum.get("mche_warmup_alarm") or tr1_sum.get("k502_in_surge") or "TRAIN-1" in offline),
                "alarm_reason": "MCHE Warm-Up / MR Surge" if (tr1_sum.get("mche_warmup_alarm") or tr1_sum.get("k502_in_surge")) else ("Train 1 Offline" if "TRAIN-1" in offline else ""),
                "primary_metric": f"MCHE {tr1_sum.get('mche_out_c', -161)}°C · {tr1_sum.get('mche_duty_mw', 0)} MW",
                "flir_range": [f"{tr1_sum.get('mche_out_c', -161):.0f}°C", "+25°C"],
                "hud_strip": f"MCHE OUT {tr1_sum.get('mche_out_c', -161)}°C · DUTY {tr1_sum.get('mche_duty_mw', 0)} MW · K-502 SM {tr1_sum.get('k502_surge_margin_pct', 15)}%",
                "telemetry": {
                    "mche_out_c": tr1_sum.get("mche_out_c", -161.0),
                    "mche_duty_mw": tr1_sum.get("mche_duty_mw", 0.0),
                    "k502_surge_margin_pct": tr1_sum.get("k502_surge_margin_pct", 15.0),
                },
            },
            {
                "id": "CAM-LNG-FLARE-IR",
                "name": "North Wet/Dry Cryogenic Flare & Vapor FLIR",
                "kind": "camera_flir",
                "mount": "North Flare Yard Derrick (EL +42m)",
                "unit_id": "FL-WET",
                "scene_pos": [round(_xy("FL-WET", 2.2, 1.4)[0], 2), 7.6, round(_xy("FL-WET", 2.2, 1.4)[1], 2)],
                "stream_url": "rtsp://ot-nvr.sabinepass.local/cam/fl-wet-flir",
                "video_url": "/media/cam-lng-flare-ir.mp4",
                "poster_url": "/media/cam-lng-flare-ir.jpg",
                "render_mode": "flir_flare",
                "alarm": flare_mscfh >= 70.0 or plume_ppm >= 15.0,
                "alarm_reason": "Elevated BOG Relief / Dense CH₄ Cloud" if flare_mscfh >= 70.0 else "",
                "primary_metric": f"{flare_mscfh:.0f} MSCFH · {plume_ppm:.1f} ppm",
                "flir_range": ["-160°C", "+480°C"],
                "hud_strip": f"CRYO FLARE {flare_mscfh:.0f} MSCFH · DENSE CH₄ {plume_ppm:.1f} ppm · EXTENT {plume.get('plume_extent_m', 0)}m",
                "telemetry": {
                    "flare_mscfh": flare_mscfh,
                    "plume_max_ppm": plume_ppm,
                    "plume_extent_m": plume.get("plume_extent_m", 0),
                    "buoyancy_mode": "dense_vapor",
                },
            },
            {
                "id": "SNS-CH4-BERTH",
                "name": "Jetty Open-Path Methane Laser Sniffer (% LEL)",
                "kind": "sensor_gas",
                "mount": "Berth 1 Perimeter Fence (IIoT LoRaWAN)",
                "unit_id": "BERTH-1",
                "scene_pos": [round(_xy("BERTH-1", -4.5, -2.5)[0], 2), 2.8, round(_xy("BERTH-1", -4.5, -2.5)[1], 2)],
                "stream_url": "mqtt://iiot-gw.sabinepass.local/gas/ch4-berth1",
                "render_mode": "sensor_waveform",
                "alarm": ch4_lel_pct >= 20.0,
                "alarm_reason": "Methane >= 20% LEL Hazard" if ch4_lel_pct >= 20.0 else "",
                "primary_metric": f"CH₄ {ch4_lel_pct}% LEL",
                "telemetry": {"ch4_lel_pct": ch4_lel_pct, "plume_max_ppm": plume_ppm},
            },
            {
                "id": "SNS-VIB-MRCOMP",
                "name": "TRAIN-1 Mixed-Refrigerant Compressor K-502 Vib",
                "kind": "sensor_vibration",
                "mount": "Train 1 MR Compressor Turbine Bearing",
                "unit_id": "TRAIN-1",
                "scene_pos": [round(_xy("TRAIN-1", -3.0, 2.5)[0], 2), 3.0, round(_xy("TRAIN-1", -3.0, 2.5)[1], 2)],
                "stream_url": "opc.tcp://iiot-gw.sabinepass.local/vib/k502",
                "render_mode": "sensor_waveform",
                "alarm": k502_vib >= 5.5,
                "alarm_reason": "High MR Compressor Bearing Vibration" if k502_vib >= 5.5 else "",
                "primary_metric": f"{k502_vib} mm/s RMS",
                "telemetry": {"rms_mm_s": k502_vib, "surge_margin_pct": tr1_sum.get("k502_surge_margin_pct", 15.0)},
            },
        ]
        active_alarms = [f["id"] for f in feeds if f["alarm"]]
        return {
            "count": len(feeds),
            "active_alarm_feeds": active_alarms,
            "recommended_cue_feed": active_alarms[0] if active_alarms else "CAM-LNG-BERTH1",
            "feeds": feeds,
        }

    def _evaluate_site_ids_alerts(self, base: Dict[str, Any]) -> List[Dict[str, Any]]:
        alerts: List[Dict[str, Any]] = []
        skids = base.get("unit_skids") or {}
        bog_sum = (skids.get("BOG-1") or {}).get("summary") or {}
        tr1_sum = (skids.get("TRAIN-1") or {}).get("summary") or {}
        berth_sum = (skids.get("BERTH-1") or {}).get("summary") or {}
        plume = base.get("plume") or {}
        plume_ppm = float(plume.get("max_conc_ppm", 0.0))

        if bog_sum.get("tank_overpress") or bog_sum.get("rollover_active"):
            alerts.append(
                {
                    "id": "IDS-LNG-BOG-001",
                    "severity": "CRITICAL",
                    "mitre_ics": "T0836",
                    "title": f"LNG Tank Rollover / BOG Overpressure ({bog_sum.get('tank_press_bar')} bar)",
                    "detail": f"Full-containment tank vapor space exceeded 1.24 bar with BOG rate {bog_sum.get('bog_in_kg_s')} kg/s; PSV-601 venting dense CH₄ vapor.",
                    "cue_feed": "CAM-LNG-FLARE-IR",
                    "recommended_action": "Start standby LP BOG compressor K-601B, open PV-601/PV-602 controlled relief, and verify CAM-LNG-TANKS.",
                }
            )

        if tr1_sum.get("mche_warmup_alarm") or tr1_sum.get("k502_in_surge"):
            alerts.append(
                {
                    "id": "IDS-LNG-MCHE-002",
                    "severity": "CRITICAL",
                    "mitre_ics": "T0831",
                    "title": f"TRAIN-1 MCHE Warm-Up / K-502 MR Surge ({tr1_sum.get('mche_out_c')}°C)",
                    "detail": f"Main Cryogenic Heat Exchanger outlet warmed to {tr1_sum.get('mche_out_c')}°C; K-502 surge margin {tr1_sum.get('k502_surge_margin_pct')}%.",
                    "cue_feed": "CAM-LNG-MCHE-IR",
                    "recommended_action": "Return FV-502 MR anti-surge valve to AUTO, restore K-502 speed, and inspect CAM-LNG-MCHE-IR.",
                }
            )

        if berth_sum.get("esd_bypassed") or berth_sum.get("overpress_alarm"):
            alerts.append(
                {
                    "id": "IDS-LNG-ESD-003",
                    "severity": "CRITICAL",
                    "mitre_ics": "T0831",
                    "title": f"BERTH-1 SIL-3 ESD Bypass / Loading Arm Surge ({berth_sum.get('arm_press_bar')} bar)",
                    "detail": "Marine Loading Arm MLA-701 experiencing hydraulic surge with SIL-3 ESD-701 safety interlock bypassed.",
                    "cue_feed": "CAM-LNG-BERTH1",
                    "recommended_action": "Immediately re-arm SIL-3 ESD-701, throttle FV-701 loading valve, and verify CAM-LNG-BERTH1.",
                }
            )

        if plume_ppm >= 25.0:
            alerts.append(
                {
                    "id": "IDS-LNG-PLUME-004",
                    "severity": "HIGH",
                    "mitre_ics": "T0831",
                    "title": f"Dense Cryogenic Methane Vapor Cloud ({plume_ppm:.1f} ppm)",
                    "detail": f"Warp 1.20 dense-vapor dispersion plume reached {plume.get('plume_extent_m', 0)}m downwind across jetty perimeter.",
                    "cue_feed": "CAM-LNG-FLARE-IR",
                    "recommended_action": "Activate jetty water-curtain deluge, halt hot work, and verify SNS-CH4-BERTH % LEL.",
                }
            )
        return alerts

    def build_state_payload(
        self,
        *,
        clock_dict: Dict[str, Any],
        wind_override_mph: Optional[float],
        wind_override_dir_deg: Optional[float],
        flare_override_mscfh: Optional[float],
        plume: Dict[str, Any],
        physicsnemo: Dict[str, Any],
        history: List[Dict[str, float]],
        active_cyber_drill: Optional[Dict[str, Any]],
        cyber_ids: Dict[str, Any],
    ) -> Dict[str, Any]:
        assert self.plant is not None
        snap = self.plant.snapshot()
        base = {
            "site_id": self.site_id,
            "site_name": self.site_name,
            "short_name": self.short_name,
            "facility_type": self.facility_type,
            "flow_unit": "m³/h",
            "volume_unit": "m³",
            "clock": clock_dict,
            "weather": {
                **self.weather,
                "active_wind_mph": wind_override_mph if wind_override_mph is not None else self.weather.get("wind_mph", 10.0),
                "active_wind_dir_deg": wind_override_dir_deg if wind_override_dir_deg is not None else self.weather.get("wind_dir_deg", 165.0),
            },
            **snap,
            "fmu": {"c3mr_liquefaction": self.last_c3mr_fmu},
            "plume": plume,
            "physicsnemo": physicsnemo,
            "history": history,
        }
        total_relief = float(self.skids.total_relief_flare_mscfh())
        if flare_override_mscfh is not None or total_relief > 0.0:
            base_fl = (
                float(flare_override_mscfh)
                if flare_override_mscfh is not None
                else float(base["utilities"].get("flare_mscfh", 18.0))
            )
            base["utilities"] = {**base["utilities"], "flare_mscfh": round(base_fl + total_relief, 1)}

        base["unit_skids"] = self.skids.last_snapshots
        base["vps5_skid"] = self.skids.last_snapshots.get("TRAIN-1") or {}
        base["sensor_feeds"] = self._build_spatial_feeds(base)
        base["site_ids_alerts"] = self._evaluate_site_ids_alerts(base)

        eos = base.get("thermo") or {}
        ut = base.get("utilities") or {}
        zb = base.get("zone_balances") or {}
        tr1_sum = (self.skids.last_snapshots.get("TRAIN-1") or {}).get("summary") or {}
        bog_sum = (self.skids.last_snapshots.get("BOG-1") or {}).get("summary") or {}

        base["ui_cards"] = {
            "eos_cards": [
                {"k": "LNG Density (CH₄)", "v": f"{eos.get('rho_lng_kg_m3', 420.5)} kg/m³"},
                {"k": "Boiling Pt (CoolProp)", "v": f"{eos.get('t_sat_c', -160.3)} °C"},
                {"k": "Latent Heat h_fg", "v": f"{eos.get('h_fg_kj_kg', 509.2)} kJ/kg"},
                {"k": "Liquefaction Rate", "v": f"{ut.get('lng_production_mtpa', 28.0)} MTPA"},
            ],
            "physics_cards": [
                {"k": "TRAIN-1 MCHE Out", "v": f"{tr1_sum.get('mche_out_c', -161.0)}°C · {tr1_sum.get('mche_duty_mw', 0)} MW"},
                {"k": "BOG Rate / Tank P", "v": f"{bog_sum.get('bog_in_kg_s', 3.5)} kg/s · {bog_sum.get('tank_press_bar', 1.16)} bar"},
                {"k": "Marine Loading", "v": f"{ut.get('marine_loading_m3h', 0):,.0f} m³/h"},
                {"k": "Mass Closure Err", "v": f"{ut.get('mass_closure_err_pct', 0)}%"},
                {"k": f"Dense CH₄ ({plume.get('device', 'cpu')})", "v": f"{plume.get('max_conc_ppm', 0)} ppm · {plume.get('plume_extent_m', 0)}m"},
                {"k": "Warp Kernel", "v": f"{plume.get('kernel_us', 0)} µs"},
            ],
        }
        base["control_values"] = {
            "feed_gas_mmscfd": self.plant.feed_gas_mmscfd,
            "berth_loading_m3h": self.plant.berth_loading_m3h,
            "tank_press_sp_bar": self.plant.tank_press_sp_bar,
            "mr_subcool_c": self.plant.mr_subcool_c,
        }
        base["ot_manifest"] = {
            "site_id": self.site_id,
            "opcua_object_name": "SabinePassLNG",
            "coil_unit_map": ["TRAIN-1", "TRAIN-2", "TRAIN-5", "BOG-1", "BERTH-1", "BERTH-2"],
            "primary_fdi_tag": "CrudeZoneFillPct",
            "primary_fdi_cue_feed": "CAM-LNG-TANKS",
            "primary_trip_cue_map": {"TRAIN-1": "CAM-LNG-MCHE-IR", "BERTH-1": "CAM-LNG-BERTH1", "default": "CAM-LNG-TANKS"},
            "primary_rate_control": "feed_gas_mmscfd",
            "primary_quality_control": "tank_press_sp_bar",
            "primary_unit_id": "TRAIN-1",
            "secondary_unit_id": "BERTH-1",
            "registers": {
                "SimTimeSec": float(clock_dict.get("sim_time_s", 0.0)),
                "SimSpeed": float(clock_dict.get("sim_speed", 0.0)),
                "CrudeChargeBPCD": float(ut.get("feed_gas_mmscfd", 4400.0)),
                "CrudeAPI": float(self.plant.tank_press_sp_bar * 10.0),
                "CrudeRhoKgM3": float(eos.get("rho_lng_kg_m3", 420.5)),
                "CogenMW": float(ut.get("cogen_mw", 204.0)),
                "SteamEnthalpyKJkg": float(eos.get("h_fg_kj_kg", 509.2)),
                "FlareMSCFH": float(ut.get("flare_mscfh", 18.0)),
                "CrudeZoneFillPct": float((zb.get("lng_storage") or {}).get("fill_pct", 58.0)),
                "ExportZoneFillPct": float((zb.get("refrigerant_condensate") or {}).get("fill_pct", 58.0)),
                "VPS5CoilOutF": float(tr1_sum.get("mche_out_c", -161.0) * 9.0 / 5.0 + 32.0),
                "VPS5TubeSkinF": float(bog_sum.get("tank_press_bar", 1.16) * 100.0),
                "PlumeMaxPPM": float(plume.get("max_conc_ppm", 0.0)),
                "MassClosureErrPct": float(ut.get("mass_closure_err_pct", 0.0)),
            },
        }
        base["cyber_lab"] = {
            "active_drill": active_cyber_drill,
            "ids": cyber_ids.get("ids") or {},
            "audit_count": (cyber_ids.get("audit") or {}).get("count", 0),
            "audit_recent": (cyber_ids.get("audit") or {}).get("events", [])[-6:],
            "scenarios": SABINE_CYBER_SCENARIOS,
        }
        return base

    def list_skids(self) -> Dict[str, Any]:
        return {
            "site_id": self.site_id,
            "order": self.skids.SKID_ORDER,
            "count": len(self.skids.last_snapshots),
            "total_assets": sum(s["summary"]["asset_count"] for s in self.skids.last_snapshots.values()),
            "skids": self.skids.last_snapshots,
        }

    def get_skid(self, unit_id: str) -> Optional[Dict[str, Any]]:
        return self.skids.last_snapshots.get(unit_id.strip().upper())

    def apply_skid_controls(self, unit_id: str, patch: Dict[str, Any]) -> bool:
        return self.skids.apply_patch(unit_id, patch)

    def get_cyber_scenarios(self) -> List[Dict[str, Any]]:
        return SABINE_CYBER_SCENARIOS

    async def execute_cyber_scenario(
        self,
        scenario_id: str,
        *,
        step_fn: Callable[[float, int, bool], Awaitable[None]],
        set_overrides_fn: Callable[[Optional[float], Optional[float], Optional[float]], None],
    ) -> Dict[str, Any]:
        assert self.plant is not None
        meta = next((s for s in SABINE_CYBER_SCENARIOS if s["id"] == scenario_id), None)
        if not meta:
            raise ValueError(f"Unknown Sabine Pass scenario_id '{scenario_id}'")
        sid = meta["id"]

        if sid == "lng_modbus_train1_trip":
            await send_modbus_coil(0, False)
            await asyncio.sleep(0.75)
            self.plant.offline_units.add("TRAIN-1")
            await step_fn(4.0 * 3600.0, 12, True)

        elif sid == "lng_tank_fdi_spoof":
            baseline_fill = round(float((self.plant.last_zone_balances.get("lng_storage") or {}).get("fill_pct", 58.0)), 2)
            await set_ot_spoof(
                active=True,
                tag="CrudeZoneFillPct",
                spoofed_value=baseline_fill,
                label=f"LNG Tank Radar Freeze at {baseline_fill}% (HR40009 / OPC-UA)",
                mitre_ics="T0856 / T0831",
            )
            self.plant.berth_loading_m3h = 0.0
            await step_fn(8.0 * 3600.0, 16, True)

        elif sid == "lng_tank_rollover_bog":
            self.skids.bog1.rollover_active = True
            self.skids.bog1.k601a_running = False
            self.skids.bog1.pv601_pos_pct = 15.0
            set_overrides_fn(18.0, 130.0, 140.0)
            await step_fn(900.0, 6, True)

        elif sid == "lng_berth_esd_attack":
            self.skids.berth1.esd701_armed = False
            self.skids.berth1.surge_hammer_bar = 4.5
            self.skids.berth1.fv701_pos_pct = 96.0
            await step_fn(300.0, 4, True)

        return meta

    async def restore_after_containment(self) -> None:
        if self.plant and "TRAIN-1" in self.plant.offline_units:
            try:
                await send_modbus_coil(0, True)
                await asyncio.sleep(0.4)
            except Exception:
                pass
