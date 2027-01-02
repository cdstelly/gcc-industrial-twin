"""
Sasol / LyondellBasell Lake Charles Ethane Cracker Complex `SitePack` Implementation (1.54 Mt/yr LCCP).
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from core.site_base import SitePack
from cyber_lab import send_modbus_coil, set_ot_spoof
from fmu_runner import EthaneCrackerFMURunner, LDPETubularFMURunner
from shared.usd_simready import build_simready_usda, summarize_simready_usda
from sites.lake_charles_cracker.olefins_engine import COOLPROP_OK, LakeCharlesOlefinsEngine, THERMO_OK
from sites.lake_charles_cracker.olefins_skids import LakeCharlesSkidManager
from sites.lake_charles_cracker.site_data import (
    LC_EDGES,
    LC_FENCE_WAY_ID,
    LC_PROJECTION,
    LC_SITE_ID,
    enriched_lc_units,
    fetch_lc_satellite_tile,
    fetch_lc_weather,
    load_lc_geospatial,
)

LC_CYBER_SCENARIOS: List[Dict[str, Any]] = [
    {
        "id": "lc_modbus_cgc_trip",
        "name": "Unauthorized Modbus C2-Splitter Trip",
        "short_label": "⚡ C2-Splitter Trip",
        "mitre_ics": "T0855",
        "severity": "HIGH",
        "cue_feed": "CAM-LC-SPLITTER",
        "summary": "Sends a live Modbus/TCP FC 0x05 coil write (COIL_00001 = 0) tripping the cryogenic C2-SPLITTER offline, halting 1.54 Mt/yr polymer-grade ethylene supply to LDPE, LLDPE, EO/EG, and the Geismar pipeline.",
        "triage_prompt": (
            "An unauthorized Modbus trip hit Lake Charles C2-SPLITTER! Call `get_cyber_ids_status`, `get_ot_protocol_audit`, "
            "and `inspect_unit` on C2-SPLITTER, then give a concise Olefins OT-SOC triage report in Markdown."
        ),
    },
    {
        "id": "lc_sphere_fdi_spoof",
        "name": "Cryo Ethylene Sphere Radar FDI Spoof",
        "short_label": "🎭 Sphere FDI Spoof",
        "mitre_ics": "T0856 / T0831",
        "severity": "CRITICAL",
        "cue_feed": "CAM-LC-SPLITTER",
        "summary": "Freezes Modbus HR40009 / OPC-UA Cryo Ethylene Sphere inventory while halting rail/pipeline export so real sphere levels climb unseen — caught by the independent SI Mass-Balance IDS.",
        "triage_prompt": (
            "CRITICAL Cryo Ethylene Sphere FDI spoof at Lake Charles Cracker! Call `get_cyber_ids_status` and "
            "`get_tank_ullage_horizons`, summarize Reported vs. True Physics, and give containment steps in Markdown."
        ),
    },
    {
        "id": "lc_furnace_creep_attack",
        "name": "Radiant Cracking Furnace Tube Creep (FMU)",
        "short_label": "🔥 Tube Creep FMU",
        "mitre_ics": "T0836 / Safety",
        "severity": "CRITICAL",
        "cue_feed": "CAM-LC-FURN-IR",
        "summary": "Starves dilution steam valve FV-1401 (0.12 wt/wt) and over-fires COT to 892 °C inside the compiled C FMI 2.0 `EthaneCrackerFurnace.fmu`, driving radiant alloy TMT > 1,100 °C (tube rupture/creep zone).",
        "triage_prompt": (
            "CRITICAL radiant furnace tube creep alarm at Lake Charles CRACKER-FURN! Call `get_cyber_ids_status` and "
            "`inspect_vps5_skid` with unit_id='CRACKER-FURN', report TMT/COT/TLE from the FMU, and list emergency decoke/steam recovery steps in Markdown."
        ),
    },
    {
        "id": "lc_ldpe_decomp_attack",
        "name": "2,600-Bar LDPE Ethylene Decomp & Burst Disc",
        "short_label": "💥 LDPE Decomp",
        "mitre_ics": "T0831 / T0836",
        "severity": "CRITICAL",
        "cue_feed": "CAM-LC-FLARE-IR",
        "summary": "Overdoses peroxide initiator pump P-1601 to 92 ppm inside the 2,600-bar tubular LDPE reactor R-1601, triggering violent exothermic ethylene decomposition (3,140 bar) that blows RD-1601 rupture disc into FL-CRACKER-S.",
        "triage_prompt": (
            "CRITICAL 2,600-bar LDPE decomposition event at Lake Charles LDPE-1! Call `get_cyber_ids_status` and "
            "`inspect_vps5_skid` with unit_id='LDPE-1', report reactor pressure/temp, and provide immediate emergency depressurization steps in Markdown."
        ),
    },
]


class LakeCharlesCrackerSite(SitePack):
    site_id = LC_SITE_ID
    site_name = "Sasol Lake Charles Ethane Cracker — Co-Sim Twin"
    short_name = "Lake Charles Cracker"
    facility_type = "World-Scale Ethane Cracker (1.54 Mt/yr)"
    location = "Westlake / Lake Charles, LA"
    fence_way_id = LC_FENCE_WAY_ID
    projection = LC_PROJECTION

    def __init__(self, fmu_dir: str = "/app/fmus"):
        super().__init__()
        self.fmu_dir = fmu_dir
        self.units = enriched_lc_units()
        self.edges = LC_EDGES
        self.plant: Optional[LakeCharlesOlefinsEngine] = None
        self.fmu = EthaneCrackerFMURunner(fmu_dir=fmu_dir)
        self.ldpe_fmu = LDPETubularFMURunner(fmu_dir=fmu_dir)
        self.skids = LakeCharlesSkidManager()
        self.last_fmu: Dict[str, Any] = {}
        self.last_ldpe_fmu: Dict[str, Any] = {}

    async def initialize(self, cache_dir: Path) -> None:
        self.geo = await load_lc_geospatial(cache_dir)
        self.weather = await fetch_lc_weather()
        self.plant = LakeCharlesOlefinsEngine(
            units=self.units,
            tanks=self.geo.get("tanks", []),
            osm_pipelines=self.geo.get("pipelines", []),
        )
        self.plant.ambient_temp_k = float(self.weather.get("ambient_temp_k", 297.0))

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
        online_furn = "CRACKER-FURN" not in self.plant.offline_units
        self.last_fmu = self.fmu.do_step(
            current_time_s=sim_time_s,
            dt_s=max(0.0, sim_dt_s),
            ethane_feed_t_h=self.plant.ethane_feed_th,
            steam_ratio=self.skids.furnace.fv1401_steam_ratio,
            target_cot_c=self.skids.furnace.fv1402_cot_sp_c,
            coke_factor=max(self.plant.hx_fouling_factor, self.skids.furnace.coke_factor),
            decoke_active=self.skids.furnace.xv1401_decoke,
            ambient_temp_k=self.plant.ambient_temp_k,
            online=online_furn,
        )
        fmu_cr = self.last_fmu.get("cracker_furnace") or {}

        sub_dt = sim_dt_s / max(1, n_sub)
        for _ in range(max(1, n_sub)):
            self.plant.step(sub_dt, fmu_ethylene_th=float(fmu_cr.get("ethylene_t_h", 176.0)))

        self.plant.unit_temp_k["CRACKER-FURN"] = float(fmu_cr.get("cot_c", 845.0)) + 273.15
        ldpe_res = self.ldpe_fmu.do_step(
            current_time_s=sim_time_s,
            dt_s=max(0.0, sim_dt_s),
            ethylene_feed_th=float(self.plant.unit_flow_th.get("LDPE-1", 48.0)),
            hyper_press_sp_bar=2600.0,
            peroxide_dose_pct=max(20.0, min(115.0, self.skids.ldpe.initiator_ppm * 1.25)),
            jacket_cool_pct=92.0,
            decomp_fault=self.skids.ldpe.decomp_active,
            ambient_temp_k=self.plant.ambient_temp_k,
            online="LDPE-1" not in self.plant.offline_units,
        )
        self.last_ldpe_fmu = ldpe_res.get("ldpe_tubular") or {}
        self.skids.step_all(
            offline_units=self.plant.offline_units,
            fmu_cr=fmu_cr,
            unit_flows_th=self.plant.unit_flow_th,
            fmu_ldpe=self.last_ldpe_fmu,
        )

        ldpe_decomp = bool((self.skids.last_snapshots.get("LDPE-1") or {}).get("summary", {}).get("decomp_alarm", False))
        base_flare = (
            flare_override_mscfh
            if flare_override_mscfh is not None
            else float(self.plant.last_utilities.get("flare_mscfh", 20.0))
        )
        flare_rate = base_flare + float(self.skids.total_relief_flare_mscfh())
        src_uid = "FL-CRACKER-S" if ldpe_decomp else "FL-CRACKER-N"
        src_u = next((u for u in self.units if u["id"] == src_uid), None)
        sx, sz = src_u["meters_xy"] if src_u else (500.0, -250.0)
        wind_mph = wind_override_mph if wind_override_mph is not None else float(self.weather.get("wind_mph", 10.0))
        wind_dir = wind_override_dir_deg if wind_override_dir_deg is not None else float(self.weather.get("wind_dir_deg", 160.0))

        return {
            "plume_request": {
                "sim_dt_s": max(0.0, min(600.0, sim_dt_s)),
                "source_x_m": sx,
                "source_z_m": sz,
                "source_elev_m": 62.0,
                "domain_span_m": float(self.projection.half_span_m * 2.0),
                "meters_per_scene_unit": float(self.projection.meters_per_unit),
                "buoyancy_mode": "buoyant",
                "species": "C2H4 / LDPE Decomp Flare" if ldpe_decomp else "Ethylene Flare Relief",
                "color_hex": "#ec4899" if ldpe_decomp else "#f97316",
                "erpg2_ppm": 250.0,
                "idlh_ppm": 27000.0,
                "emission_rate_mscfh": flare_rate,
                "wind_mph": wind_mph,
                "wind_dir_deg": wind_dir,
                "ambient_temp_k": float(self.plant.ambient_temp_k),
            },
            "surrogate_request": {"duty_mw": float(fmu_cr.get("fired_duty_mw", 248.0)), "ambient_temp_k": float(self.plant.ambient_temp_k)},
        }

    def reset(self) -> None:
        assert self.plant is not None
        self.fmu.reset()
        self.ldpe_fmu.reset()
        self.skids.reset_all()
        self.plant.reset_inventories()

    def apply_controls(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        assert self.plant is not None
        applied: Dict[str, Any] = {}
        if patch.get("ethane_feed_th") is not None:
            v = max(80.0, min(300.0, float(patch["ethane_feed_th"])))
            self.plant.ethane_feed_th = v
            applied["ethane_feed_th"] = v
        if patch.get("target_cot_c") is not None:
            v = max(790.0, min(900.0, float(patch["target_cot_c"])))
            self.plant.target_cot_c = v
            self.skids.furnace.fv1402_cot_sp_c = v
            applied["target_cot_c"] = v
        if patch.get("steam_ratio") is not None:
            v = max(0.08, min(0.55, float(patch["steam_ratio"])))
            self.plant.steam_ratio = v
            self.skids.furnace.fv1401_steam_ratio = v
            applied["steam_ratio"] = v
        if patch.get("rail_pipeline_export_th") is not None:
            v = max(0.0, min(240.0, float(patch["rail_pipeline_export_th"])))
            self.plant.rail_pipeline_export_th = v
            applied["rail_pipeline_export_th"] = v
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
            "thermo": {"thermo_available": THERMO_OK, "coolprop_available": COOLPROP_OK, "model": "thermo Cryo Olefins EOS"},
            "fmu": {"fmpy_version": self.fmu.fmpy_version, "loaded_fmus": list(self.fmu.loaded_fmus) + list(self.ldpe_fmu.loaded_fmus)},
        }

    def get_ui_schema(self) -> Dict[str, Any]:
        tank_count = len(self.geo.get("tanks", [])) or 38
        return {
            "controls_title": "Ethane Cracker Controls (pandapipes + FMU)",
            "controls": [
                {"id": "sl-c2feed", "lbl_id": "lbl-c2feed", "label": "Fresh Ethane Feed", "key": "ethane_feed_th", "min": 100, "max": 280, "step": 5, "default": 235, "unit": "t/h", "decimals": 0},
                {"id": "sl-cot", "lbl_id": "lbl-cot", "label": "Cracking Coil COT", "key": "target_cot_c", "min": 800, "max": 890, "step": 2, "default": 845, "unit": "°C", "decimals": 0},
                {"id": "sl-sr", "lbl_id": "lbl-sr", "label": "Dilution Steam Ratio", "key": "steam_ratio", "min": 0.14, "max": 0.50, "step": 0.02, "default": 0.35, "unit": "wt/wt", "decimals": 2},
                {"id": "sl-lcexp", "lbl_id": "lbl-lcexp", "label": "Polymer & C2 Export", "key": "rail_pipeline_export_th", "min": 0, "max": 220, "step": 5, "default": 170, "unit": "t/h", "decimals": 0},
            ],
            "outage_title": "Olefins Unit Isolation Valves",
            "outage_buttons": [
                {"unit": "CRACKER-FURN", "label": "CRACKER FMU"},
                {"unit": "C2-SPLITTER", "label": "C2-SPLITTER"},
                {"unit": "LDPE-1", "label": "LDPE-1 (2600b)"},
                {"unit": "LLDPE-1", "label": "LLDPE-1"},
                {"unit": "EO-EG-LC", "label": "EO-EG-LC"},
                {"unit": "RAIL-EXPORT-LC", "label": "RAIL EXPORT"},
            ],
            "tanks_title": f"{tank_count} Spheres & Silos · Olefins Storage",
            "flow_unit": "t/h",
            "volume_unit": "m³",
            "zone_flow_col": "Net t/h",
            "zone_labels": {
                "cryo_olefins": "Cryo C₂ Spheres",
                "polyethylene_silos": "LDPE/LLDPE Silos",
                "eo_derivatives": "EO / MEG Tanks",
                "alcohols_specialty": "Alcohols / Spec",
            },
            "trend_series": [
                {"key": "c2_pct", "label": "C2%", "color": "#22d3ee", "min": 0, "max": 100, "unit": "%", "decimals": 1},
                {"key": "tmt_c", "label": "TMT°C", "color": "#f97316", "min": 850, "max": 1180, "unit": "°C", "decimals": 0},
                {"key": "ldpe_c", "label": "LDPE°C", "color": "#c084fc", "min": 200, "max": 420, "unit": "°C", "decimals": 0},
            ],
            "physics_title": "EthaneCrackerFurnace.fmu · Cryo C2 · Flare",
            "pipes_title": "pandapipes Ethylene Headers (Darcy-Weisbach)",
            "wind_anchor_unit": "FL-CRACKER-N",
            "skid_unit_ids": list(self.skids.SKID_ORDER),
            "default_skid_unit": "CRACKER-FURN",
            "default_cue_feed": "CAM-LC-FURN-IR",
            "plume_color": "#f97316",
            "default_camera_pos": [62, 68, 82],
            "default_camera_target": [0, 2, 0],
            "cyber_scenarios": LC_CYBER_SCENARIOS,
            "chat_placeholder": "Ask about Cracking FMU TMT, C2 Splitter, 2,600-bar LDPE…",
            "chat_chips": [
                {"label": "Cracker FMU", "q": "Inspect CRACKER-FURN skid and report radiant TMT °C, COT °C, conversion %, and ethylene t/h from the FMU."},
                {"label": "Olefins Storage", "q": "Give me a markdown table of Lake Charles Cracker's 4 storage zones with Fill %, Net t/h, and Horizon."},
                {"label": "LDPE Safety", "q": "Inspect LDPE-1 skid and report hyper-compressor pressure, peroxide dosing, and rupture disc status."},
                {"label": "12h LDPE Trip", "q": "Run a 12-hour what-if setting LDPE-1 offline and summarize the cryo ethylene sphere ullage impact in Markdown."},
            ],
        }

    def build_openusd(self, live_state: Dict[str, Any]) -> Tuple[str, str]:
        usda = build_simready_usda(
            site_name="Sasol Lake Charles 1.54 Mt/yr Ethane Cracker Complex",
            center_lat=self.projection.center_lat,
            center_lon=self.projection.center_lon,
            fence_way_id=self.fence_way_id,
            units=self.units,
            tanks=self.geo.get("tanks", []),
            pipelines=self.geo.get("pipelines", []),
            edges=self.edges,
            live_state=live_state,
        )
        return usda, "lake_charles_cracker_simready.usda"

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
        return await fetch_lc_satellite_tile(cache_dir)

    def build_history_point(self, sim_h: float, plume: Dict[str, Any]) -> Dict[str, float]:
        assert self.plant is not None
        zb = self.plant.last_zone_balances
        c2_pct = round(float((zb.get("cryo_olefins") or {}).get("fill_pct", 55.0)), 2)
        tmt_c = float((self.skids.last_snapshots.get("CRACKER-FURN") or {}).get("summary", {}).get("tmt_c", 982.0))
        ldpe_c = float((self.skids.last_snapshots.get("LDPE-1") or {}).get("summary", {}).get("reactor_temp_c", 275.0))
        return {
            "sim_h": round(sim_h, 3),
            "c2_pct": c2_pct,
            "tmt_c": round(tmt_c, 1),
            "ldpe_c": round(ldpe_c, 1),
            "s1": c2_pct,
            "s2": round(tmt_c, 1),
            "s3": round(ldpe_c, 1),
            "plume_ppm": round(float(plume.get("max_conc_ppm", 0.0)), 2),
        }

    def _build_spatial_feeds(self, base: Dict[str, Any]) -> Dict[str, Any]:
        units_by_id = {u["id"]: u for u in self.units}
        ut = base.get("utilities") or {}
        plume = base.get("plume") or {}
        skids = base.get("unit_skids") or {}
        f_sum = (skids.get("CRACKER-FURN") or {}).get("summary") or {}
        c2_sum = (skids.get("C2-SPLITTER") or {}).get("summary") or {}
        ld_sum = (skids.get("LDPE-1") or {}).get("summary") or {}
        offline = set(base.get("offline_units") or [])

        def _xy(uid: str, dx: float = 0.0, dz: float = 0.0):
            u = units_by_id.get(uid)
            return [round(u["scene_xy"][0] + dx, 2), round(u["scene_xy"][1] + dz, 2)] if u else [dx, dz]

        feeds: List[Dict[str, Any]] = [
            {
                "id": "CAM-LC-FURN-IR",
                "name": "Ethane Cracking Furnace Row Thermal IR (FMU)",
                "kind": "camera_flir",
                "mount": "Furnace Battery F-1401 Deck (EL +26m)",
                "unit_id": "CRACKER-FURN",
                "scene_pos": [_xy("CRACKER-FURN", 2.2, 1.0)[0], 6.2, _xy("CRACKER-FURN", 2.2, 1.0)[1]],
                "stream_url": "rtsp://ot-nvr.lccp-sasol.local/cam/furnace-flir",
                "video_url": "/media/cam-lc-furn-ir.mp4",
                "poster_url": "/media/cam-lc-furn-ir.jpg",
                "render_mode": "flir_heater",
                "alarm": bool(f_sum.get("creep_alarm") or "CRACKER-FURN" in offline),
                "alarm_reason": f"Tube Creep TMT {f_sum.get('tmt_c')}°C" if f_sum.get("creep_alarm") else "",
                "primary_metric": f"TMT {f_sum.get('tmt_c', 982)}°C · COT {f_sum.get('cot_c', 845)}°C",
                "flir_range": ["+340°C", f"+{max(1050, int(f_sum.get('tmt_c', 982) + 40))}°C"],
                "hud_strip": f"F-1401 TMT {f_sum.get('tmt_c', 982)}°C · COT {f_sum.get('cot_c', 845)}°C · DUTY {f_sum.get('fired_duty_mw', 248)} MW · C₂H₄ {f_sum.get('ethylene_t_h', 176)} t/h",
                "telemetry": {"tmt_c": f_sum.get("tmt_c", 982.0), "cot_c": f_sum.get("cot_c", 845.0), "ethylene_t_h": f_sum.get("ethylene_t_h", 176.0)},
            },
            {
                "id": "CAM-LC-SPLITTER",
                "name": "Cryo C2 Ethylene Splitter & Sphere Farm CCTV",
                "kind": "camera_cctv",
                "mount": "Cold-Box Pipe Rack Walkway (EL +24m)",
                "unit_id": "C2-SPLITTER",
                "scene_pos": [_xy("C2-SPLITTER", -2.2, 1.0)[0], 5.6, _xy("C2-SPLITTER", -2.2, 1.0)[1]],
                "stream_url": "rtsp://ot-nvr.lccp-sasol.local/cam/c2-splitter",
                "video_url": "/media/cam-lc-splitter.mp4",
                "poster_url": "/media/cam-lc-splitter.jpg",
                "render_mode": "cctv_tank_walkway",
                "alarm": bool(c2_sum.get("refrig_tripped") or "C2-SPLITTER" in offline),
                "alarm_reason": "C2 Refrig Trip / Overpressure" if c2_sum.get("refrig_tripped") else "",
                "primary_metric": f"{c2_sum.get('top_c', -30)}°C · {c2_sum.get('purity_pct', 99.96)}% C₂H₄",
                "hud_strip": f"C2 SPLITTER {c2_sum.get('top_c', -30)}°C · {c2_sum.get('press_bar', 19.2)} bar · PURITY {c2_sum.get('purity_pct', 99.96)}%",
                "telemetry": {"top_c": c2_sum.get("top_c", -30.0), "purity_pct": c2_sum.get("purity_pct", 99.96)},
            },
            {
                "id": "CAM-LC-LDPE",
                "name": "LDPE / LLDPE Pellet Silos & Hopper Rail Yard",
                "kind": "camera_cctv",
                "mount": "Polymer Silo Loading Bridge (EL +18m)",
                "unit_id": "LDPE-1",
                "scene_pos": [_xy("LDPE-1", 2.0, 1.5)[0], 5.0, _xy("LDPE-1", 2.0, 1.5)[1]],
                "stream_url": "rtsp://ot-nvr.lccp-sasol.local/cam/ldpe-silos",
                "video_url": "/media/cam-lc-ldpe.mp4",
                "poster_url": "/media/cam-lc-ldpe.jpg",
                "render_mode": "cctv_manifold",
                "alarm": bool(ld_sum.get("decomp_alarm") or "LDPE-1" in offline),
                "alarm_reason": "2,600-Bar LDPE Decomposition!" if ld_sum.get("decomp_alarm") else "",
                "primary_metric": f"LDPE {ld_sum.get('press_bar', 2600):,.0f} bar · {ld_sum.get('reactor_temp_c', 275)}°C",
                "hud_strip": f"LDPE R-1601 {ld_sum.get('press_bar', 2600):,.0f} bar · {ld_sum.get('reactor_temp_c', 275)}°C · POLYMER {ut.get('polymer_prod_th', 102)} t/h",
                "telemetry": {"press_bar": ld_sum.get("press_bar", 2600.0), "reactor_temp_c": ld_sum.get("reactor_temp_c", 275.0)},
            },
            {
                "id": "CAM-LC-FLARE-IR",
                "name": "LCCP Elevated Ethylene & Decomp Flare FLIR",
                "kind": "camera_flir",
                "mount": "North Flare Yard Derrick (EL +45m)",
                "unit_id": "FL-CRACKER-N",
                "scene_pos": [_xy("FL-CRACKER-N", 2.2, 1.4)[0], 7.8, _xy("FL-CRACKER-N", 2.2, 1.4)[1]],
                "stream_url": "rtsp://ot-nvr.lccp-sasol.local/cam/flare-flir",
                "video_url": "/media/cam-lc-flare-ir.mp4",
                "poster_url": "/media/cam-lc-flare-ir.jpg",
                "render_mode": "flir_flare",
                "alarm": bool(ld_sum.get("decomp_alarm") or c2_sum.get("refrig_tripped") or float(ut.get("flare_mscfh", 20.0)) >= 90.0),
                "alarm_reason": "LDPE Decomp / Ethylene Emergency Flare" if (ld_sum.get("decomp_alarm") or c2_sum.get("refrig_tripped")) else "",
                "primary_metric": f"{ut.get('flare_mscfh', 20):.0f} MSCFH · {plume.get('max_conc_ppm', 0)} ppm",
                "flir_range": ["+26°C", "+850°C"],
                "hud_strip": f"OLEFINS FLARE {ut.get('flare_mscfh', 20):.0f} MSCFH · {plume.get('species', 'C2H4')} {plume.get('max_conc_ppm', 0)} ppm",
                "telemetry": {"flare_mscfh": ut.get("flare_mscfh", 20.0), "plume_max_ppm": plume.get("max_conc_ppm", 0.0)},
            },
            {
                "id": "SNS-LC-TMT",
                "name": "F-1401 Radiant Coil Optical Pyrometer (TMT)",
                "kind": "sensor_vibration",
                "mount": "Furnace Battery Peep-Door Array",
                "unit_id": "CRACKER-FURN",
                "scene_pos": [_xy("CRACKER-FURN", -2.8, -1.8)[0], 3.0, _xy("CRACKER-FURN", -2.8, -1.8)[1]],
                "stream_url": "opc.tcp://iiot-gw.lccp-sasol.local/temp/tmt",
                "render_mode": "sensor_waveform",
                "alarm": bool(f_sum.get("creep_alarm")),
                "alarm_reason": f"TMT {f_sum.get('tmt_c')}°C >= 1075°C" if f_sum.get("creep_alarm") else "",
                "primary_metric": f"TMT {f_sum.get('tmt_c', 982)}°C",
                "telemetry": {"tmt_c": f_sum.get("tmt_c", 982.0)},
            },
            {
                "id": "SNS-LC-C2H4",
                "name": "Cryo Sphere Perimeter Ethylene Laser Detector",
                "kind": "sensor_gas",
                "mount": "Ethylene Sphere Containment Fence (IIoT)",
                "unit_id": "SPHERE-FARM",
                "scene_pos": [_xy("SPHERE-FARM", 2.8, 2.0)[0], 2.8, _xy("SPHERE-FARM", 2.8, 2.0)[1]],
                "stream_url": "mqtt://iiot-gw.lccp-sasol.local/gas/c2h4",
                "render_mode": "sensor_waveform",
                "alarm": float(plume.get("max_conc_ppm", 0.0)) >= 80.0,
                "alarm_reason": "Elevated Ethylene Vapor Cloud" if float(plume.get("max_conc_ppm", 0.0)) >= 80.0 else "",
                "primary_metric": f"C₂H₄ {plume.get('max_conc_ppm', 0)} ppm",
                "telemetry": {"plume_max_ppm": plume.get("max_conc_ppm", 0.0)},
            },
        ]
        active_alarms = [f["id"] for f in feeds if f["alarm"]]
        return {
            "count": len(feeds),
            "active_alarm_feeds": active_alarms,
            "recommended_cue_feed": active_alarms[0] if active_alarms else "CAM-LC-FURN-IR",
            "feeds": feeds,
        }

    def _evaluate_site_ids_alerts(self, base: Dict[str, Any]) -> List[Dict[str, Any]]:
        alerts: List[Dict[str, Any]] = []
        skids = base.get("unit_skids") or {}
        f_sum = (skids.get("CRACKER-FURN") or {}).get("summary") or {}
        c2_sum = (skids.get("C2-SPLITTER") or {}).get("summary") or {}
        ld_sum = (skids.get("LDPE-1") or {}).get("summary") or {}

        if f_sum.get("creep_alarm"):
            alerts.append(
                {
                    "id": "IDS-LC-TMT-001",
                    "severity": "CRITICAL",
                    "mitre_ics": "T0836",
                    "title": f"CRACKER-FURN Radiant Alloy Creep ({f_sum.get('tmt_c')}°C >= 1075°C)",
                    "detail": f"Compiled C EthaneCrackerFurnace.fmu crossed tube creep ceiling (COT {f_sum.get('cot_c')}°C, TLE {f_sum.get('tle_out_c')}°C).",
                    "cue_feed": "CAM-LC-FURN-IR",
                    "recommended_action": "Immediately restore FV-1401 dilution steam >= 0.35, cut COT setpoint below 840°C, and prepare XV-1401 decoke.",
                }
            )
        if c2_sum.get("refrig_tripped"):
            alerts.append(
                {
                    "id": "IDS-LC-C2-002",
                    "severity": "CRITICAL",
                    "mitre_ics": "T0831",
                    "title": f"C2-SPLITTER Ethylene Refrig Trip ({c2_sum.get('press_bar')} bar · Flaring)",
                    "detail": f"K-1501 refrigeration trip drove C-1503 pressure to {c2_sum.get('press_bar')} bar and purity down to {c2_sum.get('purity_pct')}%.",
                    "cue_feed": "CAM-LC-SPLITTER",
                    "recommended_action": "Restart K-1501 ethylene refrigeration compressor and cut ethane cracker charge to minimize flaring.",
                }
            )
        if ld_sum.get("decomp_alarm"):
            alerts.append(
                {
                    "id": "IDS-LC-LDPE-003",
                    "severity": "CRITICAL",
                    "mitre_ics": "T0831",
                    "title": f"LDPE-1 Ethylene Decomposition ({ld_sum.get('press_bar', 0):,.0f} bar · {ld_sum.get('reactor_temp_c')}°C)",
                    "detail": "2,600-bar tubular LDPE reactor R-1601 decomposed and blew rupture disc RD-1601 into emergency decomp stack.",
                    "cue_feed": "CAM-LC-FLARE-IR",
                    "recommended_action": "Trip P-1601 peroxide initiator pump, interlock hyper-compressor K-1601, and open PV-1601 dump.",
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
            "flow_unit": "t/h",
            "volume_unit": "m³",
            "clock": clock_dict,
            "weather": {
                **self.weather,
                "active_wind_mph": wind_override_mph if wind_override_mph is not None else self.weather.get("wind_mph", 10.0),
                "active_wind_dir_deg": wind_override_dir_deg if wind_override_dir_deg is not None else self.weather.get("wind_dir_deg", 160.0),
            },
            **snap,
            "fmu": {**(self.last_fmu or {}), "ldpe_tubular": self.last_ldpe_fmu},
            "plume": plume,
            "physicsnemo": physicsnemo,
            "history": history,
        }
        total_relief = float(self.skids.total_relief_flare_mscfh())
        if flare_override_mscfh is not None or total_relief > 0.0:
            base_fl = float(flare_override_mscfh) if flare_override_mscfh is not None else float(base["utilities"].get("flare_mscfh", 20.0))
            base["utilities"] = {**base["utilities"], "flare_mscfh": round(base_fl + total_relief, 1)}

        base["unit_skids"] = self.skids.last_snapshots
        base["vps5_skid"] = self.skids.last_snapshots.get("CRACKER-FURN") or {}
        base["sensor_feeds"] = self._build_spatial_feeds(base)
        base["site_ids_alerts"] = self._evaluate_site_ids_alerts(base)

        eos = base.get("thermo") or {}
        ut = base.get("utilities") or {}
        zb = base.get("zone_balances") or {}
        f_sum = (self.skids.last_snapshots.get("CRACKER-FURN") or {}).get("summary") or {}
        ld_sum = (self.skids.last_snapshots.get("LDPE-1") or {}).get("summary") or {}

        base["ui_cards"] = {
            "eos_cards": [
                {"k": "Ethylene Liq ρ (thermo)", "v": f"{eos.get('ethylene_rho_kg_m3', 438)} kg/m³"},
                {"k": "Ethylene NBP", "v": f"{eos.get('ethylene_bp_c', -103.7)} °C"},
                {"k": "115b Dilution Steam", "v": f"{eos.get('dilution_steam_kj_kg', 3395)} kJ/kg"},
                {"k": "Cracker Nameplate", "v": f"{ut.get('ethylene_mtyr', 1.54)} Mt/yr"},
            ],
            "physics_cards": [
                {"k": "Cracker FMU TMT/COT", "v": f"{f_sum.get('tmt_c', 982)}°C / {f_sum.get('cot_c', 845)}°C"},
                {"k": "Ethylene / Conversion", "v": f"{f_sum.get('ethylene_t_h', 176)} t/h · {f_sum.get('conversion_pct', 65)}%"},
                {"k": "LDPE Hyper-Comp", "v": f"{ld_sum.get('press_bar', 2600):,.0f} bar · {ld_sum.get('reactor_temp_c', 275)}°C"},
                {"k": "Mass Closure Err", "v": f"{ut.get('mass_closure_err_pct', 0)}%"},
                {"k": f"Plume ({plume.get('species', 'C2H4')[:10]})", "v": f"{plume.get('max_conc_ppm', 0)} ppm · {plume.get('plume_extent_m', 0)}m"},
                {"k": "Warp Kernel", "v": f"{plume.get('kernel_us', 0)} µs"},
            ],
        }
        base["control_values"] = {
            "ethane_feed_th": self.plant.ethane_feed_th,
            "target_cot_c": self.plant.target_cot_c,
            "steam_ratio": self.plant.steam_ratio,
            "rail_pipeline_export_th": self.plant.rail_pipeline_export_th,
        }
        base["ot_manifest"] = {
            "site_id": self.site_id,
            "opcua_object_name": "LakeCharlesCracker",
            "coil_unit_map": ["C2-SPLITTER", "CRACKER-FURN", "LDPE-1", "LLDPE-1", "EO-EG-LC", "RAIL-EXPORT-LC"],
            "primary_fdi_tag": "CrudeZoneFillPct",
            "primary_fdi_cue_feed": "CAM-LC-SPLITTER",
            "primary_trip_cue_map": {"CRACKER-FURN": "CAM-LC-FURN-IR", "LDPE-1": "CAM-LC-LDPE", "default": "CAM-LC-SPLITTER"},
            "primary_rate_control": "ethane_feed_th",
            "primary_quality_control": "target_cot_c",
            "primary_unit_id": "C2-SPLITTER",
            "secondary_unit_id": "CRACKER-FURN",
            "registers": {
                "SimTimeSec": float(clock_dict.get("sim_time_s", 0.0)),
                "SimSpeed": float(clock_dict.get("sim_speed", 0.0)),
                "CrudeChargeBPCD": float(ut.get("ethylene_prod_th", 176.0)),
                "CrudeAPI": float(f_sum.get("conversion_pct", 65.2)),
                "CrudeRhoKgM3": float(eos.get("ethylene_rho_kg_m3", 438.0)),
                "CogenMW": float(ut.get("cogen_mw", 98.0)),
                "SteamEnthalpyKJkg": float(eos.get("dilution_steam_kj_kg", 3395.0)),
                "FlareMSCFH": float(ut.get("flare_mscfh", 20.0)),
                "CrudeZoneFillPct": float((zb.get("cryo_olefins") or {}).get("fill_pct", 55.0)),
                "ExportZoneFillPct": float((zb.get("polyethylene_silos") or {}).get("fill_pct", 55.0)),
                "VPS5CoilOutF": float(f_sum.get("cot_c", 845.0) * 9.0 / 5.0 + 32.0),
                "VPS5TubeSkinF": float(f_sum.get("tmt_c", 982.0) * 9.0 / 5.0 + 32.0),
                "PlumeMaxPPM": float(plume.get("max_conc_ppm", 0.0)),
                "MassClosureErrPct": float(ut.get("mass_closure_err_pct", 0.0)),
            },
        }
        base["cyber_lab"] = {
            "active_drill": active_cyber_drill,
            "ids": cyber_ids.get("ids") or {},
            "audit_count": (cyber_ids.get("audit") or {}).get("count", 0),
            "audit_recent": (cyber_ids.get("audit") or {}).get("events", [])[-6:],
            "scenarios": LC_CYBER_SCENARIOS,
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
        return LC_CYBER_SCENARIOS

    async def execute_cyber_scenario(
        self,
        scenario_id: str,
        *,
        step_fn: Callable[[float, int, bool], Awaitable[None]],
        set_overrides_fn: Callable[[Optional[float], Optional[float], Optional[float]], None],
    ) -> Dict[str, Any]:
        assert self.plant is not None
        meta = next((s for s in LC_CYBER_SCENARIOS if s["id"] == scenario_id), None)
        if not meta:
            raise ValueError(f"Unknown Lake Charles scenario_id '{scenario_id}'")
        sid = meta["id"]

        if sid == "lc_modbus_cgc_trip":
            await send_modbus_coil(0, False)
            await asyncio.sleep(0.75)
            self.plant.offline_units.add("C2-SPLITTER")
            await step_fn(4.0 * 3600.0, 12, True)

        elif sid == "lc_sphere_fdi_spoof":
            baseline_fill = round(float((self.plant.last_zone_balances.get("cryo_olefins") or {}).get("fill_pct", 55.0)), 2)
            await set_ot_spoof(
                active=True,
                tag="CrudeZoneFillPct",
                spoofed_value=baseline_fill,
                label=f"Cryo Ethylene Sphere Radar Freeze at {baseline_fill}% (HR40009 / OPC-UA)",
                mitre_ics="T0856 / T0831",
            )
            self.plant.rail_pipeline_export_th = 0.0
            await step_fn(8.0 * 3600.0, 16, True)

        elif sid == "lc_furnace_creep_attack":
            self.skids.furnace.fv1401_steam_ratio = 0.12
            self.skids.furnace.fv1402_cot_sp_c = 892.0
            self.skids.furnace.coke_factor = 0.45
            await step_fn(360.0, 10, True)

        elif sid == "lc_ldpe_decomp_attack":
            self.skids.ldpe.initiator_ppm = 92.0
            self.skids.ldpe.decomp_active = True
            set_overrides_fn(14.0, 160.0, 165.0)
            await step_fn(300.0, 6, True)

        return meta

    async def restore_after_containment(self) -> None:
        if self.plant and "C2-SPLITTER" in self.plant.offline_units:
            try:
                await send_modbus_coil(0, True)
                await asyncio.sleep(0.4)
            except Exception:
                pass
