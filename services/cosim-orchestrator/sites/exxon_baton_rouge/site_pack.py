"""
ExxonMobil Baton Rouge Refinery & Chemical Complex `SitePack` Implementation (523,500 BPCD).
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from core.site_base import SitePack
from cyber_lab import send_modbus_coil, set_ot_spoof
from fmu_runner import DelayedCokerFMURunner, FCCURiserRegenFMURunner
from shared.usd_simready import build_simready_usda, summarize_simready_usda
from sites.exxon_baton_rouge.site_data import (
    XOM_EDGES,
    XOM_FENCE_WAY_ID,
    XOM_PROJECTION,
    XOM_SITE_ID,
    enriched_xom_units,
    fetch_xom_satellite_tile,
    fetch_xom_weather,
    load_xom_geospatial,
)
from sites.exxon_baton_rouge.xom_engine import COOLPROP_OK, THERMO_OK, ExxonBatonRougeEngine
from sites.exxon_baton_rouge.xom_skids import ExxonSkidManager

XOM_CYBER_SCENARIOS: List[Dict[str, Any]] = [
    {
        "id": "xom_modbus_psla_trip",
        "name": "Unauthorized Modbus PSLA-7 Pipestill Trip",
        "short_label": "⚡ PSLA-7 Trip",
        "mitre_ics": "T0855",
        "severity": "HIGH",
        "cue_feed": "CAM-XOM-PSLA-IR",
        "summary": "Sends a live Modbus/TCP FC 0x05 coil write (COIL_00001 = 0) tripping the 225k BPCD PSLA-7 Mega-Pipestill offline, surging North Crude tank inventory and flaring overhead gas.",
        "triage_prompt": "Unauthorized Modbus trip hit ExxonMobil Baton Rouge PSLA-7! Call `get_cyber_ids_status`, `get_ot_protocol_audit`, and `get_tank_ullage_horizons`, then deliver an OT-SOC triage report in Markdown.",
    },
    {
        "id": "xom_fdi_tank_spoof",
        "name": "North Crude Farm Radar FDI Spoof",
        "short_label": "🎭 Crude FDI Spoof",
        "mitre_ics": "T0856 / T0831",
        "severity": "CRITICAL",
        "cue_feed": "CAM-XOM-DOCK",
        "summary": "Freezes Modbus HR40009 / OPC-UA North Crude tank levels while halting Colonial & Plantation export, causing 583 OSM refinery tanks to climb silently toward High-High overfill.",
        "triage_prompt": "CRITICAL ExxonMobil Baton Rouge crude tank FDI spoof! Call `get_cyber_ids_status` and `get_tank_ullage_horizons`, compare Reported vs. Physics Truth, and list containment steps in Markdown.",
    },
    {
        "id": "xom_fccu_afterburn_attack",
        "name": "PCLA-3 Mega-FCCU Regenerator Afterburn",
        "short_label": "🔥 PCLA-3 Afterburn",
        "mitre_ics": "T0836 / Safety",
        "severity": "CRITICAL",
        "cue_feed": "CAM-XOM-FCCU-IR",
        "summary": "Over-drives Main Air Blower MAB-301 to 102% during partial combustion in PCLA-3, spiking catalyst regenerator temperature above 760 °C and lifting flue gas relief PSV-301.",
        "triage_prompt": "CRITICAL PCLA-3 FCCU regenerator afterburn at ExxonMobil Baton Rouge! Call `get_cyber_ids_status` and `inspect_vps5_skid` with unit_id='PCLA-3', and recommend immediate air/torch-oil containment in Markdown.",
    },
    {
        "id": "xom_coker_foamover_attack",
        "name": "Delayed Coker COKER-2 Drum Foamover",
        "short_label": "🫧 Coker Foamover",
        "mitre_ics": "T0836 / Safety",
        "severity": "CRITICAL",
        "cue_feed": "CAM-XOM-COKER",
        "summary": "Cuts silicone antifoam injection FV-202 to 5% on Coke Drum D-201A, driving neutron foam level >90% and venting heavy sour hydrocarbon vapor to the blowdown flare.",
        "triage_prompt": "CRITICAL Delayed Coker COKER-2 foamover at ExxonMobil Baton Rouge! Call `get_cyber_ids_status` and `inspect_vps5_skid` with unit_id='COKER-2', and give immediate antifoam & feed-cut actions in Markdown.",
    },
]


class ExxonBatonRougeSite(SitePack):
    site_id = XOM_SITE_ID
    site_name = "ExxonMobil Baton Rouge Refinery — Co-Sim Twin"
    short_name = "Exxon Baton Rouge"
    facility_type = "Integrated Refinery & Chemical (523.5k BPCD)"
    location = "Baton Rouge, LA"
    fence_way_id = XOM_FENCE_WAY_ID
    projection = XOM_PROJECTION

    def __init__(self, fmu_dir: str = "/app/fmus"):
        super().__init__()
        self.fmu_dir = fmu_dir
        self.units = enriched_xom_units()
        self.edges = XOM_EDGES
        self.plant: Optional[ExxonBatonRougeEngine] = None
        self.skids = ExxonSkidManager()
        self.fccu_fmu = FCCURiserRegenFMURunner(fmu_dir=fmu_dir)
        self.coker_fmu = DelayedCokerFMURunner(fmu_dir=fmu_dir)
        self.last_fccu_fmu: Dict[str, Any] = {}
        self.last_coker_fmu: Dict[str, Any] = {}

    async def initialize(self, cache_dir: Path) -> None:
        self.geo = await load_xom_geospatial(cache_dir)
        self.weather = await fetch_xom_weather()
        self.plant = ExxonBatonRougeEngine(
            units=self.units,
            tanks=self.geo.get("tanks", []),
            osm_pipelines=self.geo.get("pipelines", []),
            fmu_dir=self.fmu_dir,
        )
        self.plant.ambient_temp_k = float(self.weather.get("ambient_temp_k", 299.0))

    def step(
        self, sim_dt_s: float, n_sub: int, sim_time_s: float,
        wind_override_mph: Optional[float], wind_override_dir_deg: Optional[float], flare_override_mscfh: Optional[float],
    ) -> Dict[str, Any]:
        assert self.plant is not None
        sub_dt = sim_dt_s / max(1, n_sub)
        for _ in range(max(1, n_sub)):
            self.plant.step(sub_dt, psla_target_k=self.skids.psla7.target_coil_k, psla_extra_fouling=self.skids.psla7.extra_fouling)
        fmu_p7 = (self.plant.last_fmu or {}).get("psla7_fired_heater") or {}
        fccu_res = self.fccu_fmu.do_step(
            current_time_s=sim_time_s,
            dt_s=sim_dt_s,
            vgo_feed_kbpd=float(self.plant.unit_flow_bpcd.get("PCLA-3", 136000.0)) / 1000.0,
            air_blower_pct=self.skids.pcla3.air_blower_pct,
            slide_valve_pct=self.skids.pcla3.slide_valve_pct,
            afterburn_fault=self.skids.pcla3.afterburn_fault,
            ambient_temp_k=self.plant.ambient_temp_k,
            online="PCLA-3" not in self.plant.offline_units,
        )
        self.last_fccu_fmu = fccu_res.get("fccu_riser_regen") or {}
        coker_res = self.coker_fmu.do_step(
            current_time_s=sim_time_s,
            dt_s=sim_dt_s,
            resid_feed_kbpd=float(self.plant.unit_flow_bpcd.get("COKER-2", 127600.0)) / 1000.0,
            furnace_cot_c=self.skids.coker2.furnace_cot_c,
            antifoam_pct=self.skids.coker2.antifoam_pct,
            foamover_fault=self.skids.coker2.foamover_fault,
            ambient_temp_k=self.plant.ambient_temp_k,
            online="COKER-2" not in self.plant.offline_units,
        )
        self.last_coker_fmu = coker_res.get("delayed_coker") or {}
        self.skids.step_all(
            self.plant.offline_units,
            self.plant.unit_flow_bpcd,
            fmu_p7,
            fmu_pcla3=self.last_fccu_fmu,
            fmu_coker2=self.last_coker_fmu,
        )

        fcc_sum = (self.skids.last_snapshots.get("PCLA-3") or {}).get("summary") or {}
        cok_sum = (self.skids.last_snapshots.get("COKER-2") or {}).get("summary") or {}
        afterburn = bool(fcc_sum.get("afterburn_alarm"))
        foam = bool(cok_sum.get("foamover_alarm"))

        base_fl = float(flare_override_mscfh) if flare_override_mscfh is not None else float(self.plant.last_utilities.get("flare_mscfh", 16.0))
        flare_rate = base_fl + float(self.skids.total_relief_flare_mscfh())
        src_uid = "PCLA-3" if afterburn else ("COKER-2" if foam else "FL-XOM-MAIN")
        u_src = next((u for u in self.units if u["id"] == src_uid), self.units[-1])
        mx, mz = u_src["meters_xy"]
        return {
            "plume_request": {
                "sim_dt_s": min(60.0, max(5.0, sim_dt_s)),
                "source_x_m": float(mx), "source_z_m": float(mz),
                "source_elev_m": 68.0 if (afterburn or foam) else 96.0,
                "domain_span_m": float(self.projection.half_span_m * 2.0),
                "meters_per_scene_unit": float(self.projection.meters_per_unit),
                "buoyancy_mode": "buoyant_flare",
                "species": "SO2 / CO Flue Gas" if afterburn else ("Coker H2S / VOC" if foam else "Refinery Flare"),
                "color_hex": "#ef4444" if afterburn else "#f97316",
                "erpg2_ppm": 30.0, "idlh_ppm": 100.0,
                "emission_rate_mscfh": flare_rate,
                "wind_mph": float(wind_override_mph if wind_override_mph is not None else self.weather.get("wind_mph", 9.5)),
                "wind_dir_deg": float(wind_override_dir_deg if wind_override_dir_deg is not None else self.weather.get("wind_dir_deg", 155.0)),
                "ambient_temp_k": float(self.plant.ambient_temp_k),
            },
            "surrogate_request": {"duty_mw": float(self.plant.last_utilities.get("cogen_mw", 165.0)), "ambient_temp_k": float(self.plant.ambient_temp_k)},
        }

    def reset(self) -> None:
        if self.plant:
            self.plant.reset()
        self.fccu_fmu.reset()
        self.coker_fmu.reset()
        self.skids.reset_all()

    def apply_controls(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        assert self.plant is not None
        if patch.get("crude_receipt_bpcd") is not None:
            self.plant.crude_receipt_bpcd = max(150_000.0, min(620_000.0, float(patch["crude_receipt_bpcd"])))
        if patch.get("refinery_charge_bpcd") is not None:
            self.plant.refinery_charge_bpcd = max(150_000.0, min(560_000.0, float(patch["refinery_charge_bpcd"])))
        if patch.get("colonial_export_bpcd") is not None:
            self.plant.colonial_export_bpcd = max(0.0, min(560_000.0, float(patch["colonial_export_bpcd"])))
        if patch.get("crude_api") is not None:
            self.plant.crude_api = max(18.0, min(44.0, float(patch["crude_api"])))
        if patch.get("toggle_unit_outage"):
            uid = str(patch["toggle_unit_outage"])
            if uid in self.plant.offline_units: self.plant.offline_units.remove(uid)
            else: self.plant.offline_units.add(uid)
        if patch.get("set_unit_offline"):
            for uid, is_off in dict(patch["set_unit_offline"]).items():
                if is_off: self.plant.offline_units.add(uid)
                else: self.plant.offline_units.discard(uid)
        if patch.get("clear_outages"):
            self.plant.offline_units.clear()
        if patch.get("pipe_roughness_mm") is not None:
            self.plant.pipe_roughness_mm = max(0.005, min(3.0, float(patch["pipe_roughness_mm"])))
        if patch.get("hx_fouling_factor") is not None:
            self.plant.hx_fouling_factor = max(0.0, min(0.85, float(patch["hx_fouling_factor"])))
        return {"ok": True}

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
        if res.get("fitted_roughness_mm") is not None: self.plant.pipe_roughness_mm = float(res["fitted_roughness_mm"])
        if res.get("fitted_valve_k") is not None: self.plant.valve_loss_k = float(res["fitted_valve_k"])
        if res.get("fitted_fouling_factor") is not None: self.plant.hx_fouling_factor = float(res["fitted_fouling_factor"])

    def get_solver_health(self) -> Dict[str, Any]:
        assert self.plant is not None
        return {
            "hydraulics": self.plant.last_hydraulics,
            "thermo": {"thermo_available": THERMO_OK, "coolprop_available": COOLPROP_OK, "eos_model": self.plant.last_thermo.get("library")},
            "fmu": {
                "loaded_fmus": [
                    {"name": "VPS5HeaterCDU", "file": "VPS5HeaterCDU.fmu", "fmi_version": "2.0", "native_binary": True},
                    {"name": "FCCURiserRegen", "file": "FCCURiserRegen.fmu", "fmi_version": "2.0", "native_binary": True},
                    {"name": "DelayedCokerDrum", "file": "DelayedCokerDrum.fmu", "fmi_version": "2.0", "native_binary": True},
                ]
            },
        }

    def get_ui_schema(self) -> Dict[str, Any]:
        return {
            "controls_title": "Baton Rouge Refinery Controls (pandapipes + PRMIX)",
            "outage_title": "Refinery Turnaround / Isolation Valves",
            "tanks_title": f"{len(self.geo.get('tanks', []))} OSM Tanks · Baton Rouge Tank Farms",
            "flow_unit": "BPCD",
            "volume_unit": "BBL",
            "zone_flow_col": "Net BPCD",
            "physics_title": "PSLA-7 FMU · PCLA-3 FCCU · Warp Plume",
            "pipes_title": "pandapipes Refinery Trunks (Darcy-Weisbach)",
            "wind_anchor_unit": "FL-XOM-MAIN",
            "skid_unit_ids": list(self.skids.SKID_ORDER),
            "default_skid_unit": "PSLA-7",
            "default_cue_feed": "CAM-XOM-FCCU-IR",
            "plume_color": "#f97316",
            "default_camera_pos": [0, 140, 152],
            "default_camera_target": [0, 0, 0],
            "cyber_scenarios": XOM_CYBER_SCENARIOS,
            "chat_placeholder": "Ask about PSLA-7 FMU, PCLA-3 FCCU, COKER-2, 583 OSM tanks…",
            "zone_labels": {
                "crude_receipt": "North Crude Farm",
                "fcc_gasoline": "Colonial Gasoline",
                "distillate_lubes": "ULSD / Jet / Lubes",
                "resid_coker_export": "South Coker / Resid",
            },
            "controls": [
                {"key": "crude_receipt_bpcd", "label": "River & Pipeline Crude Receipt", "min": 150000, "max": 620000, "step": 10000, "unit": "BPCD", "default": 523500},
                {"key": "refinery_charge_bpcd", "label": "Pipestill Crude Charge", "min": 150000, "max": 560000, "step": 10000, "unit": "BPCD", "default": 523500},
                {"key": "colonial_export_bpcd", "label": "Colonial / Plantation Export", "min": 0, "max": 560000, "step": 10000, "unit": "BPCD", "default": 495000},
                {"key": "crude_api", "label": "Crude Slate Gravity (°API)", "min": 18, "max": 44, "step": 0.5, "unit": "°API", "default": 33.2},
            ],
            "outage_buttons": [
                {"unit": "PSLA-7", "label": "PSLA-7 (225k)"},
                {"unit": "PCLA-3", "label": "PCLA-3 (136k)"},
                {"unit": "COKER-2", "label": "COKER-2 (128k)"},
                {"unit": "COGEN-XOM", "label": "COGEN 165MW"},
                {"unit": "DOCK-XOM", "label": "RIVER DOCK"},
                {"unit": "COLONIAL-OUT", "label": "COLONIAL OUT"},
            ],
            "trend_series": [
                {"key": "s1", "label": "Crude%", "color": "#38bdf8", "min": 0, "max": 100},
                {"key": "s2", "label": "Gas%", "color": "#10b981", "min": 0, "max": 100},
                {"key": "s3", "label": "Skin°F", "color": "#f97316", "min": 650, "max": 950},
            ],
            "chat_chips": [
                {"label": "Refinery Status", "q": "Summarize ExxonMobil Baton Rouge PSLA-7 & PCLA-3 status in Markdown"},
                {"label": "PCLA-3 FCCU", "q": "Inspect PCLA-3 Mega-FCCU regenerator & slide valve"},
                {"label": "FCCU FLIR Cam", "q": "Open CAM-XOM-FCCU-IR thermal FLIR feed"},
                {"label": "12h Colonial Out", "q": "Run a 12-hour what-if setting COLONIAL-OUT offline and summarize tank horizons"},
            ],
        }

    def build_profile(self, live_state: Dict[str, Any]) -> Dict[str, Any]:
        usda, _ = self.build_openusd(live_state)
        return {
            "site_id": self.site_id, "site_name": self.site_name, "short_name": self.short_name,
            "facility_type": self.facility_type, "location": self.location,
            "units": self.units, "edges": self.edges, "geospatial": self.geo,
            "satellite_bbox": self.projection.compute_satellite_bbox(),
            "openusd_summary": summarize_simready_usda(usda),
            "ui_schema": self.get_ui_schema(),
        }

    def build_openusd(self, live_state: Dict[str, Any]) -> Tuple[str, str]:
        usda = build_simready_usda(
            site_name=self.site_name,
            center_lat=self.projection.center_lat,
            center_lon=self.projection.center_lon,
            fence_way_id=self.fence_way_id,
            units=self.units,
            tanks=self.geo.get("tanks", []),
            pipelines=self.geo.get("pipelines", []),
            edges=self.edges,
            live_state=live_state,
        )
        return usda, "exxon_baton_rouge_simready.usda"

    async def fetch_satellite_tile(self, cache_dir: Path) -> Tuple[bytes, bool]:
        return await fetch_xom_satellite_tile(cache_dir)

    def build_history_point(self, sim_h: float, plume: Dict[str, Any]) -> Dict[str, float]:
        zb = self.plant.last_zone_balances if self.plant else {}
        p7 = (self.plant.last_fmu or {}).get("psla7_fired_heater") if self.plant else {}
        s1 = float((zb.get("crude_receipt") or {}).get("fill_pct", 57.0))
        s2 = float((zb.get("fcc_gasoline") or {}).get("fill_pct", 57.0))
        s3 = float((p7 or {}).get("tube_skin_f", 745.0))
        return {"sim_h": round(sim_h, 3), "s1": round(s1, 2), "s2": round(s2, 2), "s3": round(s3, 1), "plume_ppm": round(float(plume.get("max_conc_ppm", 0.0)), 1)}

    def _build_spatial_feeds(self, base: Dict[str, Any]) -> Dict[str, Any]:
        p7 = (self.skids.last_snapshots.get("PSLA-7") or {}).get("summary") or {}
        fcc = (self.skids.last_snapshots.get("PCLA-3") or {}).get("summary") or {}
        cok = (self.skids.last_snapshots.get("COKER-2") or {}).get("summary") or {}
        by_u = {u["id"]: u for u in self.units}
        def pos3(uid: str, y: float = 6.2, dx: float = 1.8, dz: float = 1.4) -> List[float]:
            u = by_u.get(uid)
            if not u:
                return [dx, y, dz]
            return [round(u["scene_xy"][0] + dx, 2), y, round(u["scene_xy"][1] + dz, 2)]

        regen_c = float(fcc.get("regen_temp_c", 704.0))
        skin_f = float(p7.get("tube_skin_f", 745.0))
        foam_p = float(cok.get("foam_pct", 58.0))
        feeds = [
            {
                "id": "CAM-XOM-FCCU-IR", "name": "PCLA-3 Mega-FCCU Regenerator FLIR", "kind": "camera_flir", "unit_id": "PCLA-3",
                "mount": "PCLA-3 Structure (EL +42m)", "stream_url": "rtsp://ot-nvr.xom-brrf.local/cam/pcla3-flir",
                "video_url": "/media/cam-xom-fccu-ir.mp4", "poster_url": "/media/cam-xom-fccu-ir.jpg",
                "scene_pos": pos3("PCLA-3", 7.2), "render_mode": "flir_flare",
                "alarm": bool(fcc.get("afterburn_alarm")),
                "alarm_reason": f"PCLA-3 Afterburn ({regen_c:.0f}°C)" if fcc.get("afterburn_alarm") else "",
                "primary_metric": f"Regen {regen_c:.0f}°C · FCC {base['utilities'].get('fcc_total_bpcd', 251000):,.0f} BPCD",
                "flir_range": ["+40°C", f"+{max(780, int(regen_c + 40))}°C"],
                "hud_strip": f"REG-301 {regen_c:.0f}°C · PCLA-2/3 {base['utilities'].get('fcc_total_bpcd', 251000):,.0f} BPCD · FLARE {base['utilities'].get('flare_mscfh', 16)} MSCFH",
                "telemetry": {"regen_temp_c": regen_c, "fcc_total_bpcd": base["utilities"].get("fcc_total_bpcd", 251000)},
            },
            {
                "id": "CAM-XOM-PSLA-IR", "name": "PSLA-7 Pipestill Fired Heater FLIR", "kind": "camera_flir", "unit_id": "PSLA-7",
                "mount": "Scenic Hwy Pipestill Rack (EL +28m)", "stream_url": "rtsp://ot-nvr.xom-brrf.local/cam/psla7-flir",
                "video_url": "/media/cam-xom-psla-ir.mp4", "poster_url": "/media/cam-xom-psla-ir.jpg",
                "scene_pos": pos3("PSLA-7", 6.4, -1.8, 1.2), "render_mode": "flir_heater",
                "alarm": bool(p7.get("overheat_alarm") or p7.get("psv_lifted")),
                "alarm_reason": f"PSLA-7 Overheat / PSV ({skin_f:.0f}°F)" if (p7.get("overheat_alarm") or p7.get("psv_lifted")) else "",
                "primary_metric": f"PSLA-7 Skin {skin_f:.0f}°F · Charge {base['utilities'].get('crude_charge_bpcd', 523500):,.0f} BPCD",
                "flir_range": ["+90°F", f"+{max(920, int(skin_f + 40))}°F"],
                "hud_strip": f"PSLA-7 FMU SKIN {skin_f:.0f}°F · CRUDE CHARGE {base['utilities'].get('crude_charge_bpcd', 523500):,.0f} BPCD",
                "telemetry": {"tube_skin_f": skin_f, "crude_charge_bpcd": base["utilities"].get("crude_charge_bpcd", 523500)},
            },
            {
                "id": "CAM-XOM-COKER", "name": "COKER-2 Cutting Derricks CCTV", "kind": "camera_cctv", "unit_id": "COKER-2",
                "mount": "South Coker Deck (EL +36m)", "stream_url": "rtsp://ot-nvr.xom-brrf.local/cam/coker2-cctv",
                "video_url": "/media/cam-xom-coker.mp4", "poster_url": "/media/cam-xom-coker.jpg",
                "scene_pos": pos3("COKER-2", 6.0, 1.6, -1.4), "render_mode": "cctv_tank_walkway",
                "alarm": bool(cok.get("foamover_alarm")),
                "alarm_reason": f"Coke Drum Foamover ({foam_p:.0f}%)" if cok.get("foamover_alarm") else "",
                "primary_metric": f"Foam {foam_p:.0f}% · Coker {base['utilities'].get('coker_bpcd', 127000):,.0f} BPCD",
                "hud_strip": f"D-201A FOAM {foam_p:.0f}% · COKER-2 {base['utilities'].get('coker_bpcd', 127000):,.0f} BPCD",
                "telemetry": {"foam_pct": foam_p, "coker_bpcd": base["utilities"].get("coker_bpcd", 127000)},
            },
            {
                "id": "CAM-XOM-DOCK", "name": "Mississippi River Tanker Dock CCTV", "kind": "camera_cctv", "unit_id": "DOCK-XOM",
                "mount": "East Bank Deepwater Berth (EL +16m)", "stream_url": "rtsp://ot-nvr.xom-brrf.local/cam/river-dock",
                "video_url": "/media/cam-xom-dock.mp4", "poster_url": "/media/cam-xom-dock.jpg",
                "scene_pos": pos3("DOCK-XOM", 5.0, -1.6, -1.2), "render_mode": "cctv_manifold",
                "alarm": "DOCK-XOM" in (base.get("offline_units") or []),
                "alarm_reason": "River Tanker Dock Offline" if "DOCK-XOM" in (base.get("offline_units") or []) else "",
                "primary_metric": f"Receipt {base['utilities'].get('crude_receipt_bpcd', 523500):,.0f} BPCD · 583 OSM Tanks",
                "hud_strip": f"RIVER RECEIPT {base['utilities'].get('crude_receipt_bpcd', 523500):,.0f} BPCD · 583 OSM TANKS · COGEN {base['utilities'].get('cogen_mw', 165)} MW",
                "telemetry": {"crude_receipt_bpcd": base["utilities"].get("crude_receipt_bpcd", 523500)},
            },
        ]
        alarm_feeds = [f for f in feeds if f["alarm"]]
        return {
            "count": len(feeds),
            "alarm_count": len(alarm_feeds),
            "recommended_cue_feed": alarm_feeds[0]["id"] if alarm_feeds else "CAM-XOM-FCCU-IR",
            "feeds": feeds,
        }

    def _evaluate_site_ids_alerts(self, base: Dict[str, Any]) -> List[Dict[str, Any]]:
        alerts: List[Dict[str, Any]] = []
        p7 = (self.skids.last_snapshots.get("PSLA-7") or {}).get("summary") or {}
        fcc = (self.skids.last_snapshots.get("PCLA-3") or {}).get("summary") or {}
        cok = (self.skids.last_snapshots.get("COKER-2") or {}).get("summary") or {}
        if p7.get("overheat_alarm") or p7.get("psv_lifted"):
            alerts.append({
                "id": "IDS-XOM-PSLA-001", "severity": "CRITICAL", "mitre_ics": "T0836",
                "title": f"PSLA-7 Pipestill Heater Overheat / PSV Lift ({p7.get('tube_skin_f')}°F)",
                "detail": "Compiled C VPS5HeaterCDU.fmu exceeded safe skin temperature or lifted PSV-101 overhead relief.",
                "cue_feed": "CAM-XOM-PSLA-IR",
                "recommended_action": "Cut H-101 fuel gas target, verify crude charge pump P-101A, and check E-101 fouling.",
            })
        if fcc.get("afterburn_alarm"):
            alerts.append({
                "id": "IDS-XOM-FCCU-002", "severity": "CRITICAL", "mitre_ics": "T0836",
                "title": f"PCLA-3 Mega-FCCU Regenerator Afterburn ({fcc.get('regen_temp_c')}°C > 755°C)",
                "detail": "Excess combustion air from MAB-301 triggered CO afterburning in REG-301 cyclone plenum, lifting PSV-301.",
                "cue_feed": "CAM-XOM-FCCU-IR",
                "recommended_action": "Trim MAB-301 air blower below 85%, inject steam quench to dilute phase, and stabilize SLV-301.",
            })
        if cok.get("foamover_alarm"):
            alerts.append({
                "id": "IDS-XOM-COK-003", "severity": "CRITICAL", "mitre_ics": "T0836",
                "title": f"COKER-2 Coke Drum Foamover ({cok.get('foam_pct')}% > 88%)",
                "detail": "Antifoam starvation on D-201A drove heavy hydrocarbon foam into overhead vapor line and blowdown flare.",
                "cue_feed": "CAM-XOM-COKER",
                "recommended_action": "Restore FV-202 silicone antifoam to 95%, trim H-201 furnace COT, and prepare drum switch.",
            })
        return alerts

    def build_state_payload(
        self, *, clock_dict: Dict[str, Any], wind_override_mph: Optional[float], wind_override_dir_deg: Optional[float],
        flare_override_mscfh: Optional[float], plume: Dict[str, Any], physicsnemo: Dict[str, Any],
        history: List[Dict[str, float]], active_cyber_drill: Optional[Dict[str, Any]], cyber_ids: Dict[str, Any],
    ) -> Dict[str, Any]:
        assert self.plant is not None
        snap = self.plant.snapshot()
        base = {
            "site_id": self.site_id, "site_name": self.site_name, "short_name": self.short_name,
            "facility_type": self.facility_type, "flow_unit": "BPCD", "volume_unit": "BBL",
            "clock": clock_dict,
            "weather": {
                **self.weather,
                "active_wind_mph": wind_override_mph if wind_override_mph is not None else self.weather.get("wind_mph", 9.5),
                "active_wind_dir_deg": wind_override_dir_deg if wind_override_dir_deg is not None else self.weather.get("wind_dir_deg", 155.0),
            },
            **snap, "plume": plume, "physicsnemo": physicsnemo, "history": history,
        }
        rel = float(self.skids.total_relief_flare_mscfh())
        if flare_override_mscfh is not None or rel > 0.0:
            bf = float(flare_override_mscfh) if flare_override_mscfh is not None else float(base["utilities"].get("flare_mscfh", 16.0))
            base["utilities"] = {**base["utilities"], "flare_mscfh": round(bf + rel, 1)}

        base["unit_skids"] = self.skids.last_snapshots
        base["fmu"] = {**(base.get("fmu") or {}), "fccu_riser_regen": self.last_fccu_fmu, "delayed_coker": self.last_coker_fmu}
        base["vps5_skid"] = self.skids.last_snapshots.get("PSLA-7") or {}
        base["sensor_feeds"] = self._build_spatial_feeds(base)
        base["site_ids_alerts"] = self._evaluate_site_ids_alerts(base)

        th = base.get("thermo") or {}
        ut = base.get("utilities") or {}
        zb = base.get("zone_balances") or {}
        p7 = (base.get("fmu") or {}).get("psla7_fired_heater") or {}
        fcc = (self.skids.last_snapshots.get("PCLA-3") or {}).get("summary") or {}

        base["ui_cards"] = {
            "eos_cards": [
                {"k": "Crude Density (PRMIX)", "v": f"{th.get('density_kg_m3', 859)} kg/m³"},
                {"k": "CDU Flash VF", "v": f"{round(float(th.get('cdu_flash_vf', 0.76))*100, 1)}%"},
                {"k": "600# Steam (IAPWS)", "v": f"{th.get('steam_600_kj_kg', 3308)} kJ/kg"},
                {"k": "Turbine Cogen", "v": f"{ut.get('cogen_mw', 165)} MW"},
            ],
            "physics_cards": [
                {"k": "PSLA-7 FMU Skin", "v": f"{p7.get('coil_out_f', 680)}°F / {p7.get('tube_skin_f', 745)}°F"},
                {"k": "PCLA-3 FCCU Regen", "v": f"{fcc.get('regen_temp_c', 704)}°C · {ut.get('fcc_total_bpcd', 251000):,.0f} BPCD"},
                {"k": "Refinery Charge", "v": f"{ut.get('crude_charge_bpcd', 523500):,.0f} BPCD"},
                {"k": "Mass Closure Err", "v": f"{ut.get('mass_closure_err_pct', 0)}%"},
                {"k": f"Plume ({plume.get('species', 'Flare')[:10]})", "v": f"{plume.get('max_conc_ppm', 0)} ppm · {plume.get('plume_extent_m', 0)}m"},
                {"k": "Warp Kernel", "v": f"{plume.get('kernel_us', 0)} µs"},
            ],
        }
        base["control_values"] = {
            "crude_receipt_bpcd": self.plant.crude_receipt_bpcd,
            "refinery_charge_bpcd": self.plant.refinery_charge_bpcd,
            "colonial_export_bpcd": self.plant.colonial_export_bpcd,
            "crude_api": self.plant.crude_api,
        }
        base["ot_manifest"] = {
            "site_id": self.site_id,
            "opcua_object_name": "ExxonBatonRougeRefinery",
            "coil_unit_map": ["PSLA-7", "PCLA-3", "COKER-2", "COGEN-XOM", "DOCK-XOM", "COLONIAL-OUT"],
            "primary_fdi_tag": "CrudeZoneFillPct",
            "primary_fdi_cue_feed": "CAM-XOM-DOCK",
            "primary_trip_cue_map": {"PSLA-7": "CAM-XOM-PSLA-IR", "PCLA-3": "CAM-XOM-FCCU-IR", "COKER-2": "CAM-XOM-COKER", "default": "CAM-XOM-DOCK"},
            "primary_rate_control": "refinery_charge_bpcd",
            "primary_quality_control": "crude_api",
            "primary_unit_id": "PSLA-7",
            "secondary_unit_id": "COLONIAL-OUT",
            "registers": {
                "SimTimeSec": float(clock_dict.get("sim_time_s", 0.0)),
                "SimSpeed": float(clock_dict.get("sim_speed", 0.0)),
                "CrudeChargeBPCD": float(ut.get("crude_charge_bpcd", 523500.0)),
                "CrudeAPI": float(self.plant.crude_api),
                "CrudeRhoKgM3": float(th.get("density_kg_m3", 859.0)),
                "CogenMW": float(ut.get("cogen_mw", 165.0)),
                "SteamEnthalpyKJkg": float(th.get("steam_600_kj_kg", 3308.0)),
                "FlareMSCFH": float(ut.get("flare_mscfh", 16.0)),
                "CrudeZoneFillPct": float((zb.get("crude_receipt") or {}).get("fill_pct", 57.0)),
                "ExportZoneFillPct": float((zb.get("fcc_gasoline") or {}).get("fill_pct", 57.0)),
                "VPS5CoilOutF": float(p7.get("coil_out_f", 680.0)),
                "VPS5TubeSkinF": float(p7.get("tube_skin_f", 745.0)),
                "PlumeMaxPPM": float(plume.get("max_conc_ppm", 0.0)),
                "MassClosureErrPct": float(ut.get("mass_closure_err_pct", 0.0)),
            },
        }
        base["cyber_lab"] = {
            "active_drill": active_cyber_drill,
            "ids": cyber_ids.get("ids") or {},
            "audit_count": (cyber_ids.get("audit") or {}).get("count", 0),
            "audit_recent": (cyber_ids.get("audit") or {}).get("events", [])[-6:],
            "scenarios": XOM_CYBER_SCENARIOS,
        }
        return base

    def list_skids(self) -> Dict[str, Any]:
        return {
            "site_id": self.site_id, "order": self.skids.SKID_ORDER, "count": len(self.skids.last_snapshots),
            "total_assets": sum(s["summary"]["asset_count"] for s in self.skids.last_snapshots.values()),
            "skids": self.skids.last_snapshots,
        }

    def get_skid(self, unit_id: str) -> Optional[Dict[str, Any]]:
        return self.skids.last_snapshots.get(unit_id.strip().upper())

    def apply_skid_controls(self, unit_id: str, patch: Dict[str, Any]) -> bool:
        return self.skids.apply_patch(unit_id, patch)

    def get_cyber_scenarios(self) -> List[Dict[str, Any]]:
        return XOM_CYBER_SCENARIOS

    async def execute_cyber_scenario(
        self, scenario_id: str, *, step_fn: Callable[[float, int, bool], Awaitable[None]],
        set_overrides_fn: Callable[[Optional[float], Optional[float], Optional[float]], None],
    ) -> Dict[str, Any]:
        assert self.plant is not None
        meta = next((s for s in XOM_CYBER_SCENARIOS if s["id"] == scenario_id), None)
        if not meta:
            raise ValueError(f"Unknown Exxon Baton Rouge scenario_id '{scenario_id}'")
        sid = meta["id"]
        if sid == "xom_modbus_psla_trip":
            await send_modbus_coil(0, False)
            await asyncio.sleep(0.6)
            self.plant.offline_units.add("PSLA-7")
            await step_fn(4.0 * 3600.0, 10, True)
        elif sid == "xom_fdi_tank_spoof":
            base_fill = round(float((self.plant.last_zone_balances.get("crude_receipt") or {}).get("fill_pct", 57.0)), 2)
            await set_ot_spoof(active=True, tag="CrudeZoneFillPct", spoofed_value=base_fill, label=f"Exxon Baton Rouge North Crude Radar Freeze at {base_fill}%", mitre_ics="T0856 / T0831")
            self.plant.colonial_export_bpcd = 0.0
            await step_fn(10.0 * 3600.0, 14, True)
        elif sid == "xom_fccu_afterburn_attack":
            self.skids.pcla3.afterburn_fault = True
            self.skids.pcla3.air_blower_pct = 102.0
            set_overrides_fn(11.0, 155.0, 140.0)
            await step_fn(600.0, 8, True)
        elif sid == "xom_coker_foamover_attack":
            self.skids.coker2.foamover_fault = True
            self.skids.coker2.antifoam_pct = 5.0
            set_overrides_fn(10.0, 160.0, 130.0)
            await step_fn(600.0, 8, True)
        return meta

    async def restore_after_containment(self) -> None:
        if self.plant and "PSLA-7" in self.plant.offline_units:
            try:
                await send_modbus_coil(0, True)
                await asyncio.sleep(0.3)
            except Exception:
                pass
