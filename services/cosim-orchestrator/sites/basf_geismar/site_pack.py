"""
BASF Geismar, LA Integrated Verbund Chemical Complex `SitePack` Implementation.

Encapsulates:
  - Conformal EPSG:3857 satellite + real OSM `way 621799919` + 160 real chemical storage tanks
  - Compiled native C FMI 2.0 `EOReactorCSTR.fmu` (Arrhenius exothermic epoxidation & runaway ODE)
  - `thermo` multi-species chemical EOS (`EO`, `Aniline`, `Cl₂`, `MEG`) + `CoolProp` HP steam
  - `pandapipes` Verbund chemical/export hydraulic solver in metric `t/h` & `m³`
  - 3 Tier-2 Chemical Equipment Skids (30 DEXPI assets: `EO-EG-1`, `PHOSGENE-1`, `CW-CHEM-1`)
  - 6 clickable spatial camera/FLIR/IIoT feeds (4 Nano Banana 5s MP4 loops + 2 oscilloscopes)
  - 4 Chemical OT Cyber-Physical Drills + 4 Physics-Residual IDS alerts
  - Dynamic NVIDIA Warp 1.20 dense toxic gas dispersion (`Cl₂ / COCl₂` yellow-green `#84cc16`, ERPG-2 3 ppm)
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from core.site_base import SitePack
from cyber_lab import send_modbus_coil, set_ot_spoof
from fmu_runner import EOReactorFMURunner
from shared.usd_simready import build_simready_usda, summarize_simready_usda
from sites.basf_geismar.chem_engine import BASFGeismarEngine, COOLPROP_OK, THERMO_OK
from sites.basf_geismar.chem_skids import BASFSkidManager
from sites.basf_geismar.site_data import (
    BASF_EDGES,
    BASF_FENCE_WAY_ID,
    BASF_PROJECTION,
    BASF_SITE_ID,
    enriched_basf_units,
    fetch_basf_satellite_tile,
    fetch_basf_weather,
    load_basf_geospatial,
)

BASF_CYBER_SCENARIOS: List[Dict[str, Any]] = [
    {
        "id": "basf_modbus_cw_trip",
        "name": "Unauthorized Modbus Verbund CW Trip",
        "short_label": "⚡ CW-CHEM-1 Trip",
        "mitre_ics": "T0855",
        "severity": "HIGH",
        "cue_feed": "CAM-BASF-EO-IR",
        "summary": "Sends a live Modbus/TCP FC 0x05 coil write (COIL_00001 = 0) over :5025 to trip Verbund Cooling Water CW-CHEM-1, starving both EO-EG-1 reactor jacket cooling and PHOSGENE-1 brine condensation.",
        "triage_prompt": (
            "An unauthorized Modbus trip hit BASF Geismar CW-CHEM-1! Call `get_cyber_ids_status`, "
            "`get_ot_protocol_audit`, and `inspect_vps5_skid` on CW-CHEM-1 & EO-EG-1, then give a concise Verbund OT-SOC triage report in Markdown."
        ),
    },
    {
        "id": "basf_tank_fdi_spoof",
        "name": "Isocyanate Tank Radar Spoof (Stuxnet FDI)",
        "short_label": "🎭 MDI FDI Spoof",
        "mitre_ics": "T0856 / T0831",
        "severity": "CRITICAL",
        "cue_feed": "CAM-BASF-MDI-WALK",
        "summary": "Freezes Modbus HR40009 / OPC-UA Isocyanate/Aniline Tank Farm level while halting River Barge & Rail loading so real pandapipes chemical inventories climb unobserved — caught by the independent SI Mass-Balance IDS.",
        "triage_prompt": (
            "CRITICAL False-Data Injection (FDI) spoof on BASF Geismar MDI/Aniline storage tanks! Call `get_cyber_ids_status` "
            "and `get_tank_ullage_horizons`, compare Reported vs. True Physics, and list containment steps in Markdown."
        ),
    },
    {
        "id": "basf_eo_runaway_attack",
        "name": "EO Reactor Arrhenius Thermal Runaway (FMU)",
        "short_label": "☢ EO Runaway",
        "mitre_ics": "T0836 / Safety",
        "severity": "CRITICAL",
        "cue_feed": "CAM-BASF-EO-IR",
        "summary": "Closes jacket coolant valve TV-801 to 10% and drives O₂ feed to 10.6 mol% inside the compiled native C FMI 2.0 `EOReactorCSTR.fmu`, triggering genuine Arrhenius exothermic runaway (>290 °C, selectivity collapse, PSV-801 relief).",
        "triage_prompt": (
            "CRITICAL Ethylene Oxide reactor exothermic runaway in BASF Geismar EO-EG-1! Call `get_cyber_ids_status` and "
            "`inspect_vps5_skid` with unit_id='EO-EG-1', report reactor temp/pressure/selectivity, and recommend immediate XV-801 N₂ quench recovery in Markdown."
        ),
    },
    {
        "id": "basf_cl2_scrubber_leak",
        "name": "Phosgene Caustic Scrubber Breach & Cl₂ Plume",
        "short_label": "☣ Cl₂ Scrubber Leak",
        "mitre_ics": "T0831 / T0836",
        "severity": "CRITICAL",
        "cue_feed": "CAM-BASF-FLARE-IR",
        "summary": "Trips NaOH scrubber pump P-901A and opens a caustic scrubber breach on PHOSGENE-1, driving AT-901 > 18 ppm and launching a ground-hugging yellow-green dense toxic Cl₂/COCl₂ cloud (ERPG-2: 3 ppm) in NVIDIA Warp 1.20.",
        "triage_prompt": (
            "CRITICAL toxic Cl₂ / COCl₂ caustic scrubber breach at BASF Geismar PHOSGENE-1! Call `get_cyber_ids_status` and "
            "`inspect_vps5_skid` with unit_id='PHOSGENE-1', assess downwind dense-gas hazard vs ERPG-2 (3 ppm), and provide emergency containment actions in Markdown."
        ),
    },
]


class BASFGeismarSite(SitePack):
    site_id = BASF_SITE_ID
    site_name = "BASF Geismar, LA — Verbund Chemical Co-Sim Twin"
    short_name = "BASF Geismar Verbund"
    facility_type = "Integrated Verbund Chemical Complex"
    location = "Geismar, LA"
    fence_way_id = BASF_FENCE_WAY_ID
    projection = BASF_PROJECTION

    def __init__(self, fmu_dir: str = "/app/fmus"):
        super().__init__()
        self.fmu_dir = fmu_dir
        self.units = enriched_basf_units()
        self.edges = BASF_EDGES
        self.plant: Optional[BASFGeismarEngine] = None
        self.fmu = EOReactorFMURunner(fmu_dir=fmu_dir)
        self.skids = BASFSkidManager()
        self.last_fmu: Dict[str, Any] = {}

    async def initialize(self, cache_dir: Path) -> None:
        self.geo = await load_basf_geospatial(cache_dir)
        self.weather = await fetch_basf_weather()
        self.plant = BASFGeismarEngine(
            units=self.units,
            tanks=self.geo.get("tanks", []),
            osm_pipelines=self.geo.get("pipelines", []),
        )
        self.plant.ambient_temp_k = float(self.weather.get("ambient_temp_k", 296.0))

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
        # Evaluate CW-CHEM-1 first so cooling-water loss cascades into the native C EO_Reactor.fmu!
        cw_pre = self.skids.step_cw_first(
            offline_units=self.plant.offline_units,
            cw_sp_temp_c=self.plant.cw_supply_temp_c,
        )
        cw_flow_frac = float(cw_pre["summary"]["cw_flow_frac"])
        eff_cool_frac = self.skids.eo.effective_coolant_frac(cw_flow_frac)

        # Step native C FMI 2.0 EOReactorCSTR.fmu
        eo_online = ("EO-EG-1" not in self.plant.offline_units) and self.skids.eo.k801_cycle_running
        ethylene_kg_s = (self.plant.ethylene_feed_th * 1000.0) / 3600.0
        self.last_fmu = self.fmu.do_step(
            current_time_s=sim_time_s,
            dt_s=max(0.0, sim_dt_s),
            ethylene_feed_kg_s=ethylene_kg_s,
            o2_mol_pct=self.skids.eo.fv801_o2_mol_pct,
            coolant_flow_frac=eff_cool_frac,
            fouling_factor=self.plant.hx_fouling_factor,
            quench_active=self.skids.eo.xv801_quench_open,
            ambient_temp_k=self.plant.ambient_temp_k,
            online=eo_online,
        )
        fmu_eo = self.last_fmu.get("eo_reactor") or {}

        # Step Verbund pandapipes + 160-tank SI integrator with live FMU EO production & CW health
        sub_dt = sim_dt_s / max(1, n_sub)
        for _ in range(max(1, n_sub)):
            self.plant.step(
                sub_dt,
                eo_fmu_prod_th=float(fmu_eo.get("eo_prod_t_h", 42.5)),
                cw_health_frac=cw_flow_frac,
            )

        # Sync EO-EG-1 live reactor temp/pressure directly onto unit telemetry
        self.plant.unit_temp_k["EO-EG-1"] = float(fmu_eo.get("reactor_temp_k", 515.15))
        self.plant.unit_press_bar["EO-EG-1"] = float(fmu_eo.get("reactor_press_bar", 18.8))

        # Step all 3 Tier-2 Chemical Skids
        self.skids.step_all(
            offline_units=self.plant.offline_units,
            cw_sp_temp_c=self.plant.cw_supply_temp_c,
            fmu_eo=fmu_eo,
        )

        # Dynamic NVIDIA Warp 1.20 Plume:
        # - On PHOSGENE-1 scrubber breach -> ground-hugging yellow-green dense Cl2/COCl2 plume at PHOSGENE-1 (EL +8m, ERPG-2: 3 ppm)
        # - Otherwise -> EO / Process Relief plume at Central-West Flare FL-WEST (EL +48m)
        ph_sum = (self.skids.last_snapshots.get("PHOSGENE-1") or {}).get("summary") or {}
        toxic_breach = bool(ph_sum.get("toxic_release", False))
        base_flare = (
            flare_override_mscfh
            if flare_override_mscfh is not None
            else float(self.plant.last_utilities.get("flare_mscfh", 16.0))
        )
        flare_rate = base_flare + float(self.skids.total_relief_flare_mscfh())
        src_uid = "PHOSGENE-1" if toxic_breach else "FL-WEST"
        src_unit = next((u for u in self.units if u["id"] == src_uid), None)
        sx, sz = src_unit["meters_xy"] if src_unit else (-120.0, -50.0)
        wind_mph = wind_override_mph if wind_override_mph is not None else float(self.weather.get("wind_mph", 9.0))
        wind_dir = wind_override_dir_deg if wind_override_dir_deg is not None else float(self.weather.get("wind_dir_deg", 150.0))

        return {
            "plume_request": {
                "sim_dt_s": max(0.0, min(600.0, sim_dt_s)),
                "source_x_m": sx,
                "source_z_m": sz,
                "source_elev_m": 8.0 if toxic_breach else 48.0,
                "domain_span_m": float(self.projection.half_span_m * 2.0),
                "meters_per_scene_unit": float(self.projection.meters_per_unit),
                "buoyancy_mode": "dense_vapor" if toxic_breach else "buoyant",
                "species": "Cl2 / COCl2 (Toxic Dense Gas)" if toxic_breach else "EO / Process Vent",
                "color_hex": "#84cc16" if toxic_breach else "#f59e0b",
                "erpg2_ppm": 3.0 if toxic_breach else 50.0,
                "idlh_ppm": 10.0 if toxic_breach else 800.0,
                "emission_rate_mscfh": flare_rate,
                "wind_mph": wind_mph,
                "wind_dir_deg": wind_dir,
                "ambient_temp_k": float(self.plant.ambient_temp_k),
            },
            "surrogate_request": {
                "duty_mw": float(fmu_eo.get("exo_duty_mw", 24.5)),
                "ambient_temp_k": float(self.plant.ambient_temp_k),
            },
        }

    def reset(self) -> None:
        assert self.plant is not None
        self.fmu.reset()
        self.skids.reset_all()
        self.plant.reset_inventories()

    def apply_controls(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        assert self.plant is not None
        applied: Dict[str, Any] = {}
        if patch.get("mdi_target_th") is not None:
            v = max(20.0, min(85.0, float(patch["mdi_target_th"])))
            self.plant.mdi_target_th = v
            applied["mdi_target_th"] = v
        if patch.get("ethylene_feed_th") is not None:
            v = max(12.0, min(52.0, float(patch["ethylene_feed_th"])))
            self.plant.ethylene_feed_th = v
            applied["ethylene_feed_th"] = v
        if patch.get("barge_rail_export_th") is not None:
            v = max(0.0, min(260.0, float(patch["barge_rail_export_th"])))
            self.plant.barge_rail_export_th = v
            applied["barge_rail_export_th"] = v
        if patch.get("cw_supply_temp_c") is not None:
            v = max(22.0, min(38.0, float(patch["cw_supply_temp_c"])))
            self.plant.cw_supply_temp_c = v
            applied["cw_supply_temp_c"] = v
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
            "thermo": {"thermo_available": THERMO_OK, "coolprop_available": COOLPROP_OK, "model": "thermo Multi-Species Chemical EOS"},
            "fmu": {"fmpy_version": self.fmu.fmpy_version, "loaded_fmus": self.fmu.loaded_fmus},
        }

    def get_ui_schema(self) -> Dict[str, Any]:
        tank_count = len(self.geo.get("tanks", [])) or 160
        return {
            "controls_title": "Verbund Chemical Controls (pandapipes + thermo + FMU)",
            "controls": [
                {"id": "sl-mdi", "lbl_id": "lbl-mdi", "label": "MDI Complex Rate", "key": "mdi_target_th", "min": 25, "max": 82, "step": 1.5, "default": 68.5, "unit": "t/h", "decimals": 1},
                {"id": "sl-eth", "lbl_id": "lbl-eth", "label": "Ethylene Feed (EO FMU)", "key": "ethylene_feed_th", "min": 15, "max": 50, "step": 1.0, "default": 37.8, "unit": "t/h", "decimals": 1},
                {"id": "sl-exp", "lbl_id": "lbl-exp", "label": "Barge & Rail Export", "key": "barge_rail_export_th", "min": 0, "max": 240, "step": 5, "default": 165, "unit": "t/h", "decimals": 0},
                {"id": "sl-cw", "lbl_id": "lbl-cw", "label": "Verbund CW Supply", "key": "cw_supply_temp_c", "min": 24, "max": 36, "step": 0.5, "default": 29.0, "unit": "°C", "decimals": 1},
            ],
            "outage_title": "Verbund Unit Isolation Valves (pandapipes)",
            "outage_buttons": [
                {"unit": "CW-CHEM-1", "label": "CW-CHEM-1"},
                {"unit": "EO-EG-1", "label": "EO-EG-1 FMU"},
                {"unit": "PHOSGENE-1", "label": "PHOSGENE-1"},
                {"unit": "MDI-1", "label": "MDI-1"},
                {"unit": "SYNGAS-AL", "label": "SYNGAS-AL"},
                {"unit": "BARGE-DOCK", "label": "BARGE-DOCK"},
            ],
            "tanks_title": f"{tank_count} OSM Tanks · Verbund Inventory",
            "flow_unit": "t/h",
            "volume_unit": "m³",
            "zone_flow_col": "Net t/h",
            "zone_labels": {
                "isocyanate_aniline": "MDI / Aniline",
                "eo_glycol_polyol": "EO / Glycols",
                "bdo_amines": "BDO / Amines",
                "river_export": "River Barge",
            },
            "trend_series": [
                {"key": "mdi_pct", "label": "MDI%", "color": "#f59e0b", "min": 0, "max": 100, "unit": "%", "decimals": 1},
                {"key": "eo_temp_c", "label": "EO°C", "color": "#06b6d4", "min": 200, "max": 340, "unit": "°C", "decimals": 0},
                {"key": "cl2_ppm_x4", "label": "Cl₂×4", "color": "#84cc16", "min": 0, "max": 100, "unit": "", "decimals": 1},
            ],
            "physics_title": "EOReactorCSTR.fmu · thermo · Toxic Plume",
            "pipes_title": "pandapipes Verbund Headers (Darcy-Weisbach)",
            "wind_anchor_unit": "FL-WEST",
            "skid_unit_ids": list(self.skids.SKID_ORDER),
            "default_skid_unit": "EO-EG-1",
            "default_cue_feed": "CAM-BASF-EO-IR",
            "plume_color": "#84cc16",
            "default_camera_pos": [62, 70, 82],
            "default_camera_target": [-4, 2, 0],
            "cyber_scenarios": BASF_CYBER_SCENARIOS,
            "chat_placeholder": "Ask about EO-EG-1 FMU, Phosgene scrubber, MDI tanks…",
            "chat_chips": [
                {"label": "Verbund Tanks", "q": "Give me a markdown table of BASF Geismar's 4 Verbund chemical tank zones with Fill %, Net t/h, and Horizon."},
                {"label": "EO Reactor FMU", "q": "Inspect the EO-EG-1 skid and report R-801 Arrhenius reactor temperature, selectivity %, and duty MW."},
                {"label": "Phosgene Safety", "q": "Inspect PHOSGENE-1 skid and report caustic scrubber efficiency and Cl₂/COCl₂ analyzer reading vs ERPG-2."},
                {"label": "12h CW Trip", "q": "Run a 12-hour what-if setting CW-CHEM-1 offline and summarize the Verbund cascade impact in Markdown."},
            ],
        }

    def build_openusd(self, live_state: Dict[str, Any]) -> Tuple[str, str]:
        usda = build_simready_usda(
            site_name="BASF Geismar Integrated Verbund Complex",
            center_lat=self.projection.center_lat,
            center_lon=self.projection.center_lon,
            fence_way_id=self.fence_way_id,
            units=self.units,
            tanks=self.geo.get("tanks", []),
            pipelines=self.geo.get("pipelines", []),
            edges=self.edges,
            live_state=live_state,
        )
        return usda, "basf_geismar_verbund_simready.usda"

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
        return await fetch_basf_satellite_tile(cache_dir)

    def build_history_point(self, sim_h: float, plume: Dict[str, Any]) -> Dict[str, float]:
        assert self.plant is not None
        zb = self.plant.last_zone_balances
        mdi_pct = round(float((zb.get("isocyanate_aniline") or {}).get("fill_pct", 55.0)), 2)
        eo_c = float((self.skids.last_snapshots.get("EO-EG-1") or {}).get("summary", {}).get("reactor_temp_c", 242.0))
        cl2_ppm = float((self.skids.last_snapshots.get("PHOSGENE-1") or {}).get("summary", {}).get("cl2_ppm", 0.04))
        plume_ppm = round(float(plume.get("max_conc_ppm", 0.0)), 2)
        return {
            "sim_h": round(sim_h, 3),
            "mdi_pct": mdi_pct,
            "eo_temp_c": round(eo_c, 1),
            "cl2_ppm_x4": round(min(100.0, cl2_ppm * 4.0), 2),
            "s1": mdi_pct,
            "s2": round(eo_c, 1),
            "s3": round(min(100.0, cl2_ppm * 4.0), 2),
            "plume_ppm": plume_ppm,
        }

    def _build_spatial_feeds(self, base: Dict[str, Any]) -> Dict[str, Any]:
        units_by_id = {u["id"]: u for u in self.units}
        zb = base.get("zone_balances") or {}
        util = base.get("utilities") or {}
        plume = base.get("plume") or {}
        skids = base.get("unit_skids") or {}
        eo_sum = (skids.get("EO-EG-1") or {}).get("summary") or {}
        ph_sum = (skids.get("PHOSGENE-1") or {}).get("summary") or {}
        cw_sum = (skids.get("CW-CHEM-1") or {}).get("summary") or {}
        offline = set(base.get("offline_units") or [])

        def _xy(uid: str, dx: float = 0.0, dz: float = 0.0):
            u = units_by_id.get(uid)
            if not u:
                return [dx, dz]
            return [round(u["scene_xy"][0] + dx, 2), round(u["scene_xy"][1] + dz, 2)]

        mdi_z = zb.get("isocyanate_aniline") or {}
        flare_mscfh = float(util.get("flare_mscfh", 16.0))
        plume_ppm = float(plume.get("max_conc_ppm", 0.0))
        cl2_ppm = float(ph_sum.get("cl2_ppm", 0.04))
        eo_temp_c = float(eo_sum.get("reactor_temp_c", 242.0))

        feeds: List[Dict[str, Any]] = [
            {
                "id": "CAM-BASF-EO-IR",
                "name": "EO-EG-1 Ag-Catalyst Reactor Thermal IR (FMU)",
                "kind": "camera_flir",
                "mount": "EO Reactor Structure Deck (EL +28m)",
                "unit_id": "EO-EG-1",
                "scene_pos": [round(_xy("EO-EG-1", 2.0, 1.0)[0], 2), 6.0, round(_xy("EO-EG-1", 2.0, 1.0)[1], 2)],
                "stream_url": "rtsp://ot-nvr.basf-geismar.local/cam/eo-reactor-flir",
                "video_url": "/media/cam-basf-eo-ir.mp4",
                "poster_url": "/media/cam-basf-eo-ir.jpg",
                "render_mode": "flir_heater",
                "alarm": bool(eo_sum.get("runaway_alarm") or cw_sum.get("low_flow_alarm") or "EO-EG-1" in offline),
                "alarm_reason": f"EO Reactor Runaway ({eo_temp_c:.1f}°C)" if eo_sum.get("runaway_alarm") else ("Verbund CW Starvation" if cw_sum.get("low_flow_alarm") else ""),
                "primary_metric": f"R-801 {eo_temp_c:.1f}°C · S {eo_sum.get('selectivity_pct', 84)}%",
                "flir_range": ["+28°C", f"+{max(280, int(eo_temp_c + 25))}°C"],
                "hud_strip": f"R-801 {eo_temp_c:.1f}°C · JACKET {eo_sum.get('jacket_temp_c', 227):.1f}°C · EXO {eo_sum.get('exo_duty_mw', 24.5)} MW · SEL {eo_sum.get('selectivity_pct', 84)}%",
                "telemetry": {
                    "reactor_temp_c": eo_temp_c,
                    "jacket_temp_c": eo_sum.get("jacket_temp_c", 227.0),
                    "selectivity_pct": eo_sum.get("selectivity_pct", 84.0),
                    "exo_duty_mw": eo_sum.get("exo_duty_mw", 24.5),
                },
            },
            {
                "id": "CAM-BASF-MDI-WALK",
                "name": "MDI / Aniline / Phosgene Verbund Pipe Rack Walkway",
                "kind": "camera_cctv",
                "mount": "West Isocyanate Pipe Rack (EL +18m)",
                "unit_id": "MDI-1",
                "scene_pos": [round(_xy("MDI-1", -2.2, 1.5)[0], 2), 5.0, round(_xy("MDI-1", -2.2, 1.5)[1], 2)],
                "stream_url": "rtsp://ot-nvr.basf-geismar.local/cam/mdi-walkway",
                "video_url": "/media/cam-basf-mdi-walk.mp4",
                "poster_url": "/media/cam-basf-mdi-walk.jpg",
                "render_mode": "cctv_tank_walkway",
                "alarm": bool(ph_sum.get("toxic_release") or mdi_z.get("alarm") != "OK" or "MDI-1" in offline),
                "alarm_reason": "Phosgene / Cl₂ Scrubber Breach Nearby" if ph_sum.get("toxic_release") else "",
                "primary_metric": f"MDI {util.get('mdi_prod_th', 68.5)} t/h · Fill {mdi_z.get('fill_pct', 55)}%",
                "hud_strip": f"MDI COMPLEX {util.get('mdi_prod_th', 68.5)} t/h · TANKS {mdi_z.get('fill_pct', 55)}% ({mdi_z.get('volume_m3', 0):,.0f} m³) · Cl₂ {cl2_ppm} ppm",
                "telemetry": {
                    "mdi_prod_th": util.get("mdi_prod_th", 68.5),
                    "fill_pct": mdi_z.get("fill_pct", 55.0),
                    "cl2_ppm": cl2_ppm,
                },
            },
            {
                "id": "CAM-BASF-BARGE",
                "name": "Mississippi River Chemical Barge Loading Dock PTZ",
                "kind": "camera_cctv",
                "mount": "Geismar River Dock Breasting Tower (EL +16m)",
                "unit_id": "BARGE-DOCK",
                "scene_pos": [round(_xy("BARGE-DOCK", 2.0, -1.2)[0], 2), 4.6, round(_xy("BARGE-DOCK", 2.0, -1.2)[1], 2)],
                "stream_url": "rtsp://ot-nvr.basf-geismar.local/cam/river-barge-dock",
                "video_url": "/media/cam-basf-barge.mp4",
                "poster_url": "/media/cam-basf-barge.jpg",
                "render_mode": "cctv_manifold",
                "alarm": "BARGE-DOCK" in offline,
                "alarm_reason": "River Barge Loading Halted" if "BARGE-DOCK" in offline else "",
                "primary_metric": f"Export {util.get('barge_rail_export_th', 165)} t/h",
                "hud_strip": f"RIVER BARGE + RAIL {util.get('barge_rail_export_th', 165)} t/h · TOTAL VERBUND {util.get('total_verbund_prod_th', 160)} t/h",
                "telemetry": {
                    "barge_rail_export_th": util.get("barge_rail_export_th", 165.0),
                    "total_verbund_prod_th": util.get("total_verbund_prod_th", 160.0),
                },
            },
            {
                "id": "CAM-BASF-FLARE-IR",
                "name": "Central-West Process Flare & Toxic Scrubber Vent FLIR",
                "kind": "camera_flir",
                "mount": "Central Flare Derrick (EL +44m)",
                "unit_id": "FL-WEST",
                "scene_pos": [round(_xy("FL-WEST", 2.2, 1.4)[0], 2), 7.6, round(_xy("FL-WEST", 2.2, 1.4)[1], 2)],
                "stream_url": "rtsp://ot-nvr.basf-geismar.local/cam/fl-west-flir",
                "video_url": "/media/cam-basf-flare-ir.mp4",
                "poster_url": "/media/cam-basf-flare-ir.jpg",
                "render_mode": "flir_flare",
                "alarm": bool(ph_sum.get("toxic_release") or flare_mscfh >= 55.0 or plume_ppm >= 3.0),
                "alarm_reason": "Toxic Cl₂/COCl₂ Scrubber Breach" if ph_sum.get("toxic_release") else ("Elevated Process Relief" if flare_mscfh >= 55.0 else ""),
                "primary_metric": f"{flare_mscfh:.0f} MSCFH · {plume_ppm:.1f} ppm",
                "flir_range": ["+22°C", "+620°C"],
                "hud_strip": f"FLARE/VENT {flare_mscfh:.0f} MSCFH · {plume.get('species', 'EO / Vent')} {plume_ppm:.1f} ppm · EXTENT {plume.get('plume_extent_m', 0)}m",
                "telemetry": {
                    "flare_mscfh": flare_mscfh,
                    "plume_max_ppm": plume_ppm,
                    "plume_extent_m": plume.get("plume_extent_m", 0),
                    "species": plume.get("species", "EO / Process Vent"),
                },
            },
            {
                "id": "SNS-CL2-PHOSGENE",
                "name": "PHOSGENE-1 Perimeter Cl₂ / COCl₂ Electrochemical Sensor",
                "kind": "sensor_gas",
                "mount": "Phosgene Unit Secondary Containment Fence (IIoT)",
                "unit_id": "PHOSGENE-1",
                "scene_pos": [round(_xy("PHOSGENE-1", 3.4, 2.2)[0], 2), 2.8, round(_xy("PHOSGENE-1", 3.4, 2.2)[1], 2)],
                "stream_url": "mqtt://iiot-gw.basf-geismar.local/gas/cl2-phosgene",
                "render_mode": "sensor_waveform",
                "alarm": cl2_ppm >= 3.0,
                "alarm_reason": f"Cl₂/COCl₂ {cl2_ppm} ppm >= ERPG-2 (3 ppm)!" if cl2_ppm >= 3.0 else "",
                "primary_metric": f"Cl₂ {cl2_ppm} ppm",
                "telemetry": {"cl2_ppm": cl2_ppm, "erpg2_ppm": 3.0, "scrubber_eff_pct": ph_sum.get("scrubber_eff_pct", 99.94)},
            },
            {
                "id": "SNS-EO-REACTOR",
                "name": "EO-EG-1 Hot-Spot Thermocouple Array (R-801 Bed)",
                "kind": "sensor_vibration",
                "mount": "R-801 Ag-Catalyst Multi-Tubular Bed",
                "unit_id": "EO-EG-1",
                "scene_pos": [round(_xy("EO-EG-1", -2.8, -2.0)[0], 2), 3.0, round(_xy("EO-EG-1", -2.8, -2.0)[1], 2)],
                "stream_url": "opc.tcp://iiot-gw.basf-geismar.local/temp/r801-hotspot",
                "render_mode": "sensor_waveform",
                "alarm": eo_temp_c >= 278.0,
                "alarm_reason": f"R-801 Catalyst Hot-Spot {eo_temp_c:.1f}°C (>= 278°C Runaway)" if eo_temp_c >= 278.0 else "",
                "primary_metric": f"{eo_temp_c:.1f}°C · {eo_sum.get('reactor_press_bar', 18.8)} bar",
                "telemetry": {"reactor_temp_c": eo_temp_c, "press_bar": eo_sum.get("reactor_press_bar", 18.8)},
            },
        ]
        active_alarms = [f["id"] for f in feeds if f["alarm"]]
        return {
            "count": len(feeds),
            "active_alarm_feeds": active_alarms,
            "recommended_cue_feed": active_alarms[0] if active_alarms else "CAM-BASF-EO-IR",
            "feeds": feeds,
        }

    def _evaluate_site_ids_alerts(self, base: Dict[str, Any]) -> List[Dict[str, Any]]:
        alerts: List[Dict[str, Any]] = []
        skids = base.get("unit_skids") or {}
        eo_sum = (skids.get("EO-EG-1") or {}).get("summary") or {}
        ph_sum = (skids.get("PHOSGENE-1") or {}).get("summary") or {}
        cw_sum = (skids.get("CW-CHEM-1") or {}).get("summary") or {}
        plume = base.get("plume") or {}
        plume_ppm = float(plume.get("max_conc_ppm", 0.0))

        if eo_sum.get("runaway_alarm"):
            alerts.append(
                {
                    "id": "IDS-BASF-EO-001",
                    "severity": "CRITICAL",
                    "mitre_ics": "T0836",
                    "title": f"EO-EG-1 Arrhenius Thermal Runaway ({eo_sum.get('reactor_temp_c')}°C / {eo_sum.get('reactor_press_bar')} bar)",
                    "detail": f"Compiled C FMI 2.0 EOReactorCSTR.fmu crossed 278°C runway threshold; selectivity dropped to {eo_sum.get('selectivity_pct')}% with {eo_sum.get('exo_duty_mw')} MW exothermic heat release.",
                    "cue_feed": "CAM-BASF-EO-IR",
                    "recommended_action": "Immediately open XV-801 N₂/CH₄ emergency quench, restore TV-801 jacket coolant to 100%, and cut FV-801 O₂ below 7.0%.",
                }
            )

        if ph_sum.get("toxic_release") or float(ph_sum.get("cl2_ppm", 0.0)) >= 3.0:
            alerts.append(
                {
                    "id": "IDS-BASF-CL2-002",
                    "severity": "CRITICAL",
                    "mitre_ics": "T0831",
                    "title": f"PHOSGENE-1 Caustic Scrubber Breach — Cl₂/COCl₂ {ph_sum.get('cl2_ppm')} ppm (ERPG-2: 3 ppm)",
                    "detail": f"SCRUB-901 efficiency collapsed to {ph_sum.get('scrubber_eff_pct')}%; ground-hugging dense toxic Cl₂/COCl₂ cloud dispersing downwind.",
                    "cue_feed": "CAM-BASF-FLARE-IR",
                    "recommended_action": "Start standby NaOH scrubber pump P-901B, close FV-901 Cl₂ feed valve, sound shelter-in-place, and track Warp dense-gas plume.",
                }
            )

        if cw_sum.get("low_flow_alarm"):
            alerts.append(
                {
                    "id": "IDS-BASF-CW-003",
                    "severity": "HIGH",
                    "mitre_ics": "T0855",
                    "title": f"Verbund Cooling Water Starvation ({cw_sum.get('hdr_press_bar')} bar · Brine {cw_sum.get('brine_out_c')}°C)",
                    "detail": "CW-CHEM-1 supply header pressure dropped below 3.4 bar, cascading into EO-EG-1 reactor boiling-water jacket and PHOSGENE-1 condenser.",
                    "cue_feed": "CAM-BASF-EO-IR",
                    "recommended_action": "Restart P-1001A/B Verbund cooling water pumps and open PV-1001 header pressure valve immediately.",
                }
            )

        if plume_ppm >= 3.0 and ph_sum.get("toxic_release"):
            alerts.append(
                {
                    "id": "IDS-BASF-PLUME-004",
                    "severity": "CRITICAL",
                    "mitre_ics": "T0831",
                    "title": f"Downwind Toxic Dense-Gas Cloud Above ERPG-2 ({plume_ppm:.1f} ppm · {plume.get('plume_extent_m', 0)}m)",
                    "detail": f"NVIDIA Warp 1.20 dense-vapor solver projects Cl₂/COCl₂ plume extending {plume.get('plume_extent_m', 0)}m across River Road corridor.",
                    "cue_feed": "CAM-BASF-FLARE-IR",
                    "recommended_action": "Activate perimeter water-spray fog curtains and coordinate Ascension Parish CAER shelter-in-place.",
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
                "active_wind_mph": wind_override_mph if wind_override_mph is not None else self.weather.get("wind_mph", 9.0),
                "active_wind_dir_deg": wind_override_dir_deg if wind_override_dir_deg is not None else self.weather.get("wind_dir_deg", 150.0),
            },
            **snap,
            "fmu": self.last_fmu,
            "plume": plume,
            "physicsnemo": physicsnemo,
            "history": history,
        }
        total_relief = float(self.skids.total_relief_flare_mscfh())
        if flare_override_mscfh is not None or total_relief > 0.0:
            base_fl = (
                float(flare_override_mscfh)
                if flare_override_mscfh is not None
                else float(base["utilities"].get("flare_mscfh", 16.0))
            )
            base["utilities"] = {**base["utilities"], "flare_mscfh": round(base_fl + total_relief, 1)}

        base["unit_skids"] = self.skids.last_snapshots
        base["vps5_skid"] = self.skids.last_snapshots.get("EO-EG-1") or {}
        base["sensor_feeds"] = self._build_spatial_feeds(base)
        base["site_ids_alerts"] = self._evaluate_site_ids_alerts(base)

        eos = base.get("thermo") or {}
        ut = base.get("utilities") or {}
        zb = base.get("zone_balances") or {}
        eo_sum = (self.skids.last_snapshots.get("EO-EG-1") or {}).get("summary") or {}
        ph_sum = (self.skids.last_snapshots.get("PHOSGENE-1") or {}).get("summary") or {}

        base["ui_cards"] = {
            "eos_cards": [
                {"k": "EO Density / BP (thermo)", "v": f"{eos.get('eo_rho_kg_m3', 882)} kg/m³ · {eos.get('eo_bp_c', 10.7)}°C"},
                {"k": "Aniline Density", "v": f"{eos.get('aniline_rho_kg_m3', 1020)} kg/m³"},
                {"k": "Cl₂ Vapor Press", "v": f"{eos.get('cl2_vp_bar', 5.9)} bar"},
                {"k": "Verbund Cogen + AL", "v": f"{ut.get('cogen_mw', 168.0)} MW"},
            ],
            "physics_cards": [
                {"k": "EO Reactor FMU (R-801)", "v": f"{eo_sum.get('reactor_temp_c', 242)}°C · {eo_sum.get('exo_duty_mw', 24.5)} MW"},
                {"k": "EO Selectivity / Rate", "v": f"{eo_sum.get('selectivity_pct', 84)}% · {eo_sum.get('eo_prod_t_h', 42.5)} t/h"},
                {"k": "Scrubber / Cl₂ (AT-901)", "v": f"{ph_sum.get('scrubber_eff_pct', 99.9)}% · {ph_sum.get('cl2_ppm', 0.04)} ppm"},
                {"k": "Mass Closure Err", "v": f"{ut.get('mass_closure_err_pct', 0)}%"},
                {"k": f"Plume ({plume.get('species', 'EO')[:10]})", "v": f"{plume.get('max_conc_ppm', 0)} ppm · {plume.get('plume_extent_m', 0)}m"},
                {"k": "Warp Kernel", "v": f"{plume.get('kernel_us', 0)} µs"},
            ],
        }
        base["control_values"] = {
            "mdi_target_th": self.plant.mdi_target_th,
            "ethylene_feed_th": self.plant.ethylene_feed_th,
            "barge_rail_export_th": self.plant.barge_rail_export_th,
            "cw_supply_temp_c": self.plant.cw_supply_temp_c,
        }
        base["ot_manifest"] = {
            "site_id": self.site_id,
            "opcua_object_name": "BASFGeismarVerbund",
            "coil_unit_map": ["CW-CHEM-1", "EO-EG-1", "PHOSGENE-1", "MDI-1", "SYNGAS-AL", "BARGE-DOCK"],
            "primary_fdi_tag": "CrudeZoneFillPct",
            "primary_fdi_cue_feed": "CAM-BASF-MDI-WALK",
            "primary_trip_cue_map": {"CW-CHEM-1": "CAM-BASF-EO-IR", "EO-EG-1": "CAM-BASF-EO-IR", "PHOSGENE-1": "CAM-BASF-FLARE-IR", "default": "CAM-BASF-MDI-WALK"},
            "primary_rate_control": "mdi_target_th",
            "primary_quality_control": "ethylene_feed_th",
            "primary_unit_id": "CW-CHEM-1",
            "secondary_unit_id": "EO-EG-1",
            "registers": {
                "SimTimeSec": float(clock_dict.get("sim_time_s", 0.0)),
                "SimSpeed": float(clock_dict.get("sim_speed", 0.0)),
                "CrudeChargeBPCD": float(ut.get("total_verbund_prod_th", 160.0)),
                "CrudeAPI": float(eo_sum.get("selectivity_pct", 84.0)),
                "CrudeRhoKgM3": float(eos.get("aniline_rho_kg_m3", 1020.0)),
                "CogenMW": float(ut.get("cogen_mw", 168.0)),
                "SteamEnthalpyKJkg": float(eos.get("hp_steam_enthalpy_kj_kg", 3212.0)),
                "FlareMSCFH": float(ut.get("flare_mscfh", 16.0)),
                "CrudeZoneFillPct": float((zb.get("isocyanate_aniline") or {}).get("fill_pct", 55.0)),
                "ExportZoneFillPct": float((zb.get("river_export") or {}).get("fill_pct", 55.0)),
                "VPS5CoilOutF": float(eo_sum.get("reactor_temp_c", 242.0) * 9.0 / 5.0 + 32.0),
                "VPS5TubeSkinF": float(eo_sum.get("jacket_temp_c", 227.0) * 9.0 / 5.0 + 32.0),
                "PlumeMaxPPM": float(plume.get("max_conc_ppm", 0.0)),
                "MassClosureErrPct": float(ut.get("mass_closure_err_pct", 0.0)),
            },
        }
        base["cyber_lab"] = {
            "active_drill": active_cyber_drill,
            "ids": cyber_ids.get("ids") or {},
            "audit_count": (cyber_ids.get("audit") or {}).get("count", 0),
            "audit_recent": (cyber_ids.get("audit") or {}).get("events", [])[-6:],
            "scenarios": BASF_CYBER_SCENARIOS,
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
        return BASF_CYBER_SCENARIOS

    async def execute_cyber_scenario(
        self,
        scenario_id: str,
        *,
        step_fn: Callable[[float, int, bool], Awaitable[None]],
        set_overrides_fn: Callable[[Optional[float], Optional[float], Optional[float]], None],
    ) -> Dict[str, Any]:
        assert self.plant is not None
        meta = next((s for s in BASF_CYBER_SCENARIOS if s["id"] == scenario_id), None)
        if not meta:
            raise ValueError(f"Unknown BASF Geismar scenario_id '{scenario_id}'")
        sid = meta["id"]

        if sid == "basf_modbus_cw_trip":
            await send_modbus_coil(0, False)
            await asyncio.sleep(0.75)
            self.plant.offline_units.add("CW-CHEM-1")
            await step_fn(600.0, 10, True)

        elif sid == "basf_tank_fdi_spoof":
            baseline_fill = round(float((self.plant.last_zone_balances.get("isocyanate_aniline") or {}).get("fill_pct", 55.0)), 2)
            await set_ot_spoof(
                active=True,
                tag="CrudeZoneFillPct",
                spoofed_value=baseline_fill,
                label=f"MDI/Aniline Tank Radar Freeze at {baseline_fill}% (HR40009 / OPC-UA)",
                mitre_ics="T0856 / T0831",
            )
            self.plant.barge_rail_export_th = 0.0
            await step_fn(8.0 * 3600.0, 16, True)

        elif sid == "basf_eo_runaway_attack":
            self.skids.eo.tv801_coolant_pos_pct = 10.0
            self.skids.eo.fv801_o2_mol_pct = 10.6
            self.skids.eo.xv801_quench_open = False
            await step_fn(480.0, 12, True)

        elif sid == "basf_cl2_scrubber_leak":
            self.skids.phosgene.p901a_naoh_running = False
            self.skids.phosgene.p901b_naoh_standby = False
            self.skids.phosgene.scrubber_leak_active = True
            set_overrides_fn(11.0, 145.0, 120.0)
            await step_fn(480.0, 8, True)

        return meta

    async def restore_after_containment(self) -> None:
        if self.plant and "CW-CHEM-1" in self.plant.offline_units:
            try:
                await send_modbus_coil(0, True)
                await asyncio.sleep(0.4)
            except Exception:
                pass
