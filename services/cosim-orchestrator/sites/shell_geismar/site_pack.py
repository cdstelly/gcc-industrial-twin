"""
Shell Geismar Chemical Complex `SitePack` Implementation (1.3+ Mt/yr SHOP Alpha Olefins + EO/MEG + NEODOL).
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from core.site_base import SitePack
from cyber_lab import send_modbus_coil, set_ot_spoof
from fmu_runner import SHOPOligomerFMURunner
from shared.usd_simready import build_simready_usda, summarize_simready_usda
from sites.shell_geismar.shell_engine import COOLPROP_OK, THERMO_OK, ShellGeismarEngine
from sites.shell_geismar.shell_skids import ShellSkidManager
from sites.shell_geismar.site_data import (
    SHELL_EDGES,
    SHELL_FENCE_WAY_ID,
    SHELL_PROJECTION,
    SHELL_SITE_ID,
    enriched_shell_units,
    fetch_shell_satellite_tile,
    fetch_shell_weather,
    load_shell_geospatial,
)

SHELL_CYBER_SCENARIOS: List[Dict[str, Any]] = [
    {
        "id": "shell_modbus_ao4_trip",
        "name": "Unauthorized Modbus SHOP AO-4 Trip",
        "short_label": "⚡ AO-4 Trip",
        "mitre_ics": "T0855",
        "severity": "HIGH",
        "cue_feed": "CAM-SH-AO4-IR",
        "summary": "Sends a live Modbus/TCP FC 0x05 coil write (COIL_00001 = 0) to trip the 425 kt/yr SHOP-AO4 Alpha Olefins unit offline, forcing ethylene flaring and starving downstream NEODOL alcohols.",
        "triage_prompt": "Unauthorized Modbus trip on Shell Geismar SHOP-AO4! Call `get_cyber_ids_status`, `get_ot_protocol_audit`, and `get_tank_ullage_horizons`, then deliver an OT-SOC triage report in Markdown.",
    },
    {
        "id": "shell_fdi_tank_spoof",
        "name": "LAO Tank Farm Radar FDI Spoof",
        "short_label": "🎭 LAO FDI Spoof",
        "mitre_ics": "T0856 / T0831",
        "severity": "CRITICAL",
        "cue_feed": "CAM-SH-NEODOL",
        "summary": "Freezes OPC-UA / Modbus HR40009 Alpha Olefins tank farm level while halting river barge & rail export, causing 251 OSM chemical tanks to climb silently toward High-High overfill.",
        "triage_prompt": "CRITICAL Shell Geismar LAO tank radar FDI spoof! Call `get_cyber_ids_status` and `get_tank_ullage_horizons`, compare Reported vs. Physics Truth, and give containment steps in Markdown.",
    },
    {
        "id": "shell_ao4_oligomer_exotherm",
        "name": "SHOP AO-4 Oligomerization Reactor Exotherm",
        "short_label": "🔥 AO-4 Exotherm",
        "mitre_ics": "T0836 / Safety",
        "severity": "CRITICAL",
        "cue_feed": "CAM-SH-AO4-IR",
        "summary": "Throttles E-401 loop cooling water to 32% and induces a nickel-catalyst exotherm inside R-401 (>135 °C / >128 bar), lifting PSV-401 to the olefins flare.",
        "triage_prompt": "CRITICAL SHOP-AO4 reactor exotherm at Shell Geismar! Call `get_cyber_ids_status` and `inspect_vps5_skid` with unit_id='SHOP-AO4', then recommend immediate cooling and isolation steps in Markdown.",
    },
    {
        "id": "shell_eo_runaway_attack",
        "name": "EO/MEG Reactor Thermal Runaway (C FMU)",
        "short_label": "☣ EO Runaway FMU",
        "mitre_ics": "T0836 / Safety",
        "severity": "CRITICAL",
        "cue_feed": "CAM-SH-EO-IR",
        "summary": "Drives Shell Geismar's compiled C EOReactorCSTR.fmu above 278 °C by starving jacket coolant to 24% and spiking O₂ to 9.1 mol%, lifting PSV-501 and dispersing an EO relief plume.",
        "triage_prompt": "CRITICAL Shell Geismar EO/MEG reactor runaway! Call `get_cyber_ids_status` and `inspect_vps5_skid` with unit_id='EO-MEG-SHELL', and give immediate N2 quench & containment steps in Markdown.",
    },
]


class ShellGeismarSite(SitePack):
    site_id = SHELL_SITE_ID
    site_name = "Shell Geismar Chemical Complex — Co-Sim Twin"
    short_name = "Shell Geismar"
    facility_type = "Alpha Olefins (1.3+ Mt/yr SHOP) & EO/NEODOL"
    location = "Geismar, LA"
    fence_way_id = SHELL_FENCE_WAY_ID
    projection = SHELL_PROJECTION

    def __init__(self, fmu_dir: str = "/app/fmus"):
        super().__init__()
        self.fmu_dir = fmu_dir
        self.units = enriched_shell_units()
        self.edges = SHELL_EDGES
        self.plant: Optional[ShellGeismarEngine] = None
        self.skids = ShellSkidManager()
        self.shop_fmu = SHOPOligomerFMURunner(fmu_dir=fmu_dir)
        self.last_shop_fmu: Dict[str, Any] = {}

    async def initialize(self, cache_dir: Path) -> None:
        self.geo = await load_shell_geospatial(cache_dir)
        self.weather = await fetch_shell_weather()
        self.plant = ShellGeismarEngine(
            units=self.units,
            tanks=self.geo.get("tanks", []),
            osm_pipelines=self.geo.get("pipelines", []),
            fmu_dir=self.fmu_dir,
        )
        self.plant.ambient_temp_k = float(self.weather.get("ambient_temp_k", 299.0))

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
            self.plant.step(
                sub_dt,
                eo_coolant_frac=self.skids.eo.coolant_flow_frac,
                eo_o2_pct=self.skids.eo.o2_mol_pct,
                eo_quench=self.skids.eo.quench_active,
            )
        fmu_eo = (self.plant.last_fmu or {}).get("eo_reactor") or {}
        ao_feed = float(self.plant.unit_flow_th.get("SHOP-AO4", 52.0)) * (self.skids.ao4.fv401_pct / 78.0) if self.skids.ao4.xv401_open else 0.0
        shop_res = self.shop_fmu.do_step(
            current_time_s=sim_time_s,
            dt_s=sim_dt_s,
            ethylene_feed_th=ao_feed,
            cw_flow_pct=self.skids.ao4.cw_flow_pct,
            recycle_comp_pct=self.skids.ao4.k401_recycle_pct,
            hx_fouling_rf=self.skids.ao4.e401_fouling,
            exotherm_fault=self.skids.ao4.exotherm_fault,
            cw_supply_c=self.plant.cw_supply_c,
            online=("SHOP-AO4" not in self.plant.offline_units) and self.skids.ao4.xv401_open,
        )
        self.last_shop_fmu = shop_res.get("shop_oligomer") or {}
        self.skids.step_all(self.plant.offline_units, self.plant.unit_flow_th, fmu_eo, fmu_ao4=self.last_shop_fmu)

        eo_sum = (self.skids.last_snapshots.get("EO-MEG-SHELL") or {}).get("summary") or {}
        ao_sum = (self.skids.last_snapshots.get("SHOP-AO4") or {}).get("summary") or {}
        runaway = bool(eo_sum.get("runaway_alarm"))
        exo = bool(ao_sum.get("exotherm_alarm"))

        base_fl = float(flare_override_mscfh) if flare_override_mscfh is not None else float(self.plant.last_utilities.get("flare_mscfh", 14.0))
        flare_rate = base_fl + float(self.skids.total_relief_flare_mscfh())
        src_uid = "EO-MEG-SHELL" if runaway else ("SHOP-AO4" if exo else "FL-SHELL-MAIN")
        u_src = next((u for u in self.units if u["id"] == src_uid), self.units[-1])
        mx, mz = u_src["meters_xy"]
        return {
            "plume_request": {
                "sim_dt_s": min(60.0, max(5.0, sim_dt_s)),
                "source_x_m": float(mx),
                "source_z_m": float(mz),
                "source_elev_m": 42.0 if (runaway or exo) else 88.0,
                "domain_span_m": float(self.projection.half_span_m * 2.0),
                "meters_per_scene_unit": float(self.projection.meters_per_unit),
                "buoyancy_mode": "dense_vapor" if runaway else "buoyant_flare",
                "species": "Ethylene Oxide (EO)" if runaway else "C2H4 / LAO Flare",
                "color_hex": "#eab308" if runaway else "#f97316",
                "erpg2_ppm": 50.0 if runaway else 100.0,
                "idlh_ppm": 800.0,
                "emission_rate_mscfh": flare_rate,
                "wind_mph": float(wind_override_mph if wind_override_mph is not None else self.weather.get("wind_mph", 9.0)),
                "wind_dir_deg": float(wind_override_dir_deg if wind_override_dir_deg is not None else self.weather.get("wind_dir_deg", 150.0)),
                "ambient_temp_k": float(self.plant.ambient_temp_k),
            },
            "surrogate_request": {"duty_mw": float(self.plant.last_utilities.get("cogen_mw", 112.0)), "ambient_temp_k": float(self.plant.ambient_temp_k)},
        }

    def reset(self) -> None:
        if self.plant:
            self.plant.reset()
        self.shop_fmu.reset()
        self.skids.reset_all()

    def apply_controls(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        assert self.plant is not None
        if patch.get("ethylene_feed_th") is not None:
            self.plant.ethylene_feed_th = max(60.0, min(280.0, float(patch["ethylene_feed_th"])))
        if patch.get("ao4_rate_th") is not None:
            self.plant.ao4_rate_th = max(0.0, min(72.0, float(patch["ao4_rate_th"])))
        if patch.get("eo_feed_th") is not None:
            self.plant.eo_feed_th = max(0.0, min(65.0, float(patch["eo_feed_th"])))
        if patch.get("barge_rail_export_th") is not None:
            self.plant.barge_rail_export_th = max(0.0, min(280.0, float(patch["barge_rail_export_th"])))
        if patch.get("cw_supply_c") is not None:
            self.plant.cw_supply_c = max(20.0, min(42.0, float(patch["cw_supply_c"])))
        if patch.get("toggle_unit_outage"):
            uid = str(patch["toggle_unit_outage"])
            if uid in self.plant.offline_units:
                self.plant.offline_units.remove(uid)
            else:
                self.plant.offline_units.add(uid)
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
                    {"name": "EOReactorCSTR", "file": "EOReactorCSTR.fmu", "fmi_version": "2.0", "native_binary": True},
                    {"name": "SHOPOligomerReactor", "file": "SHOPOligomerReactor.fmu", "fmi_version": "2.0", "native_binary": True},
                ]
            },
        }

    def get_ui_schema(self) -> Dict[str, Any]:
        return {
            "controls_title": "Shell Geismar Controls (pandapipes + SHOP + FMU)",
            "outage_title": "Process Unit Isolation Valves (pandapipes)",
            "tanks_title": f"{len(self.geo.get('tanks', []))} OSM Tanks · Geismar Chemical Inventory",
            "flow_unit": "t/h",
            "volume_unit": "m³",
            "zone_flow_col": "Net t/h",
            "physics_title": "SHOP AO-4 · EO FMU · Warp Plume",
            "pipes_title": "pandapipes Chemical Headers (Darcy-Weisbach)",
            "wind_anchor_unit": "FL-SHELL-MAIN",
            "skid_unit_ids": list(self.skids.SKID_ORDER),
            "default_skid_unit": "SHOP-AO4",
            "default_cue_feed": "CAM-SH-AO4-IR",
            "plume_color": "#eab308",
            "default_camera_pos": [0, 128, 138],
            "default_camera_target": [0, 0, 0],
            "cyber_scenarios": SHELL_CYBER_SCENARIOS,
            "chat_placeholder": "Ask about SHOP AO-4, EO/MEG FMU, NEODOL, 251 OSM tanks…",
            "zone_labels": {
                "alpha_olefins": "SHOP Alpha Olefins",
                "eo_glycols": "EO / MEG Storage",
                "neodol_alcohols": "NEODOL Alcohols",
                "river_rail_export": "River & Rail Export",
            },
            "controls": [
                {"key": "ethylene_feed_th", "label": "Ethylene Pipeline Feed", "min": 60, "max": 280, "step": 5, "unit": "t/h", "default": 215},
                {"key": "ao4_rate_th", "label": "SHOP AO-4 Expansion Rate", "min": 0, "max": 72, "step": 2, "unit": "t/h", "default": 52},
                {"key": "eo_feed_th", "label": "EO / MEG Reactor Feed", "min": 0, "max": 65, "step": 2, "unit": "t/h", "default": 42},
                {"key": "barge_rail_export_th", "label": "River Barge & Rail Export", "min": 0, "max": 280, "step": 5, "unit": "t/h", "default": 210},
            ],
            "outage_buttons": [
                {"unit": "SHOP-AO4", "label": "SHOP-AO4"},
                {"unit": "EO-MEG-SHELL", "label": "EO-MEG FMU"},
                {"unit": "NEODOL-1", "label": "NEODOL-1"},
                {"unit": "SHELL-COGEN", "label": "COGEN 112MW"},
                {"unit": "CW-SHELL", "label": "CW-SHELL"},
                {"unit": "DOCK-SHELL", "label": "RIVER DOCK"},
            ],
            "trend_series": [
                {"key": "s1", "label": "LAO%", "color": "#f59e0b", "min": 0, "max": 100},
                {"key": "s2", "label": "Exp%", "color": "#22d3ee", "min": 0, "max": 100},
                {"key": "s3", "label": "EO°C", "color": "#ef4444", "min": 180, "max": 320},
            ],
            "chat_chips": [
                {"label": "SHOP & EO Status", "q": "Summarize Shell Geismar SHOP AO-4 & EO/MEG status in Markdown"},
                {"label": "AO-4 Skid", "q": "Inspect SHOP-AO4 oligomerization skid & cooling margin"},
                {"label": "AO-4 FLIR Cam", "q": "Open CAM-SH-AO4-IR thermal FLIR feed"},
                {"label": "12h Dock Outage", "q": "Run a 12-hour what-if setting DOCK-SHELL offline and summarize inventory impact"},
            ],
        }

    def build_profile(self, live_state: Dict[str, Any]) -> Dict[str, Any]:
        usda, _ = self.build_openusd(live_state)
        return {
            "site_id": self.site_id,
            "site_name": self.site_name,
            "short_name": self.short_name,
            "facility_type": self.facility_type,
            "location": self.location,
            "units": self.units,
            "edges": self.edges,
            "geospatial": self.geo,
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
        return usda, "shell_geismar_simready.usda"

    async def fetch_satellite_tile(self, cache_dir: Path) -> Tuple[bytes, bool]:
        return await fetch_shell_satellite_tile(cache_dir)

    def build_history_point(self, sim_h: float, plume: Dict[str, Any]) -> Dict[str, float]:
        zb = self.plant.last_zone_balances if self.plant else {}
        eo = (self.plant.last_fmu or {}).get("eo_reactor") if self.plant else {}
        s1 = float((zb.get("alpha_olefins") or {}).get("fill_pct", 56.0))
        s2 = float((zb.get("river_rail_export") or {}).get("fill_pct", 56.0))
        s3 = float((eo or {}).get("reactor_temp_c", 241.0))
        return {"sim_h": round(sim_h, 3), "s1": round(s1, 2), "s2": round(s2, 2), "s3": round(s3, 1), "plume_ppm": round(float(plume.get("max_conc_ppm", 0.0)), 1)}

    def _build_spatial_feeds(self, base: Dict[str, Any]) -> Dict[str, Any]:
        ao = (self.skids.last_snapshots.get("SHOP-AO4") or {}).get("summary") or {}
        eo = (self.skids.last_snapshots.get("EO-MEG-SHELL") or {}).get("summary") or {}
        dk = (self.skids.last_snapshots.get("DOCK-SHELL") or {}).get("summary") or {}
        by_u = {u["id"]: u for u in self.units}
        def pos3(uid: str, y: float = 6.0, dx: float = 1.6, dz: float = 1.2) -> List[float]:
            u = by_u.get(uid)
            if not u:
                return [dx, y, dz]
            return [round(u["scene_xy"][0] + dx, 2), y, round(u["scene_xy"][1] + dz, 2)]

        rx_t = float(ao.get("rx_temp_c", 96.0))
        eo_t = float(eo.get("reactor_temp_c", 241.0))
        flare_r = float(base["utilities"].get("flare_mscfh", 14.0))
        feeds = [
            {
                "id": "CAM-SH-AO4-IR", "name": "SHOP AO-4 Oligomerization FLIR", "kind": "camera_flir", "unit_id": "SHOP-AO4",
                "mount": "AO-4 Reactor Deck (EL +28m)", "stream_url": "rtsp://ot-nvr.shell-geismar.local/cam/ao4-flir",
                "video_url": "/media/cam-shell-ao4-ir.mp4", "poster_url": "/media/cam-shell-ao4-ir.jpg",
                "scene_pos": pos3("SHOP-AO4", 6.2), "render_mode": "flir_heater",
                "alarm": bool(ao.get("exotherm_alarm")),
                "alarm_reason": f"SHOP AO-4 Exotherm ({rx_t:.1f}°C)" if ao.get("exotherm_alarm") else "",
                "primary_metric": f"R-401 {rx_t:.1f}°C · {ao.get('rx_press_bar', 108)} bar",
                "flir_range": ["+28°C", f"+{max(160, int(rx_t + 30))}°C"],
                "hud_strip": f"R-401 {rx_t:.1f}°C · {ao.get('rx_press_bar', 108)} bar · AO-4 {base['utilities'].get('shop_lao_th', 155)} t/h",
                "telemetry": {"rx_temp_c": rx_t, "rx_press_bar": ao.get("rx_press_bar", 108.0)},
            },
            {
                "id": "CAM-SH-EO-IR", "name": "EO/MEG Reactor & Flare FLIR", "kind": "camera_flir", "unit_id": "EO-MEG-SHELL",
                "mount": "East Oxide Rack (EL +34m)", "stream_url": "rtsp://ot-nvr.shell-geismar.local/cam/eo-flir",
                "video_url": "/media/cam-shell-eo-ir.mp4", "poster_url": "/media/cam-shell-eo-ir.jpg",
                "scene_pos": pos3("EO-MEG-SHELL", 6.8), "render_mode": "flir_flare",
                "alarm": bool(eo.get("runaway_alarm")),
                "alarm_reason": f"EO Reactor Runaway ({eo_t:.1f}°C)" if eo.get("runaway_alarm") else "",
                "primary_metric": f"EO FMU {eo_t:.1f}°C · Flare {flare_r:.0f} MSCFH",
                "flir_range": ["+30°C", f"+{max(290, int(eo_t + 25))}°C"],
                "hud_strip": f"EO FMU {eo_t:.1f}°C · SEL {eo.get('selectivity_pct', 84)}% · FLARE {flare_r:.1f} MSCFH",
                "telemetry": {"reactor_temp_c": eo_t, "flare_mscfh": flare_r},
            },
            {
                "id": "CAM-SH-NEODOL", "name": "NEODOL Pipe Rack & Spheres CCTV", "kind": "camera_cctv", "unit_id": "NEODOL-1",
                "mount": "Central Pipeway Gantry (EL +16m)", "stream_url": "rtsp://ot-nvr.shell-geismar.local/cam/neodol-cctv",
                "video_url": "/media/cam-shell-neodol.mp4", "poster_url": "/media/cam-shell-neodol.jpg",
                "scene_pos": pos3("NEODOL-1", 5.0, -1.6, 1.4), "render_mode": "cctv_tank_walkway",
                "alarm": "NEODOL-1" in (base.get("offline_units") or []),
                "alarm_reason": "NEODOL-1 Offline" if "NEODOL-1" in (base.get("offline_units") or []) else "",
                "primary_metric": f"NEODOL {base['utilities'].get('neodol_th', 54)} t/h · 251 OSM Tanks",
                "hud_strip": f"NEODOL {base['utilities'].get('neodol_th', 54)} t/h · 251 OSM TANKS · COGEN {base['utilities'].get('cogen_mw', 112)} MW",
                "telemetry": {"neodol_th": base["utilities"].get("neodol_th", 54.0)},
            },
            {
                "id": "CAM-SH-DOCK", "name": "Mississippi River Chemical Dock CCTV", "kind": "camera_cctv", "unit_id": "DOCK-SHELL",
                "mount": "Hwy 75 Levee Marine Arm (EL +14m)", "stream_url": "rtsp://ot-nvr.shell-geismar.local/cam/river-dock",
                "video_url": "/media/cam-shell-dock.mp4", "poster_url": "/media/cam-shell-dock.jpg",
                "scene_pos": pos3("DOCK-SHELL", 4.8, 1.4, -1.2), "render_mode": "cctv_manifold",
                "alarm": bool(dk.get("esd_bypassed") or dk.get("vru_tripped")),
                "alarm_reason": "Marine ESD Bypass / VRU Trip" if (dk.get("esd_bypassed") or dk.get("vru_tripped")) else "",
                "primary_metric": f"Export {base['utilities'].get('export_th', 210)} t/h · VOC {dk.get('voc_ppm', 4)} ppm",
                "hud_strip": f"RIVER BARGE + RAIL {base['utilities'].get('export_th', 210)} t/h · VOC {dk.get('voc_ppm', 4)} ppm",
                "telemetry": {"export_th": base["utilities"].get("export_th", 210.0), "voc_ppm": dk.get("voc_ppm", 4.0)},
            },
        ]
        alarm_feeds = [f for f in feeds if f["alarm"]]
        return {
            "count": len(feeds),
            "alarm_count": len(alarm_feeds),
            "recommended_cue_feed": alarm_feeds[0]["id"] if alarm_feeds else "CAM-SH-AO4-IR",
            "feeds": feeds,
        }

    def _evaluate_site_ids_alerts(self, base: Dict[str, Any]) -> List[Dict[str, Any]]:
        alerts: List[Dict[str, Any]] = []
        ao = (self.skids.last_snapshots.get("SHOP-AO4") or {}).get("summary") or {}
        eo = (self.skids.last_snapshots.get("EO-MEG-SHELL") or {}).get("summary") or {}
        dk = (self.skids.last_snapshots.get("DOCK-SHELL") or {}).get("summary") or {}
        if ao.get("exotherm_alarm"):
            alerts.append({
                "id": "IDS-SH-AO4-001", "severity": "CRITICAL", "mitre_ics": "T0836",
                "title": f"SHOP-AO4 Oligomerization Exotherm ({ao.get('rx_temp_c')}°C / {ao.get('rx_press_bar')} bar)",
                "detail": "R-401 nickel-catalyst loop crossed 135 °C ceiling with E-401 cooling starved and PSV-401 lifting to flare.",
                "cue_feed": "CAM-SH-AO4-IR",
                "recommended_action": "Restore E-401 cooling water to 95%, cut FV-401 ethylene charge, and verify K-401 recycle.",
            })
        if eo.get("runaway_alarm"):
            alerts.append({
                "id": "IDS-SH-EO-002", "severity": "CRITICAL", "mitre_ics": "T0836",
                "title": f"Shell Geismar EO/MEG Reactor Runaway ({eo.get('reactor_temp_c')}°C >= 278°C)",
                "detail": "Compiled C EOReactorCSTR.fmu crossed exothermic runaway threshold under starved jacket coolant / high O₂.",
                "cue_feed": "CAM-SH-EO-IR",
                "recommended_action": "Activate QUENCH-501 N₂ quench, close XV-501 O₂ isolation, and restore FV-501 jacket coolant.",
            })
        if dk.get("esd_bypassed") or dk.get("vru_tripped"):
            alerts.append({
                "id": "IDS-SH-DOCK-003", "severity": "CRITICAL", "mitre_ics": "T0831",
                "title": "DOCK-SHELL River Barge ESD Bypass / VRU Trip",
                "detail": "Mississippi River chemical loading operating with SIL-3 ESD-701 bypassed or VRU-701 tripped.",
                "cue_feed": "CAM-SH-DOCK",
                "recommended_action": "Re-arm ESD-701, restart VRU-701, and close FV-701 barge header.",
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
            "facility_type": self.facility_type, "flow_unit": "t/h", "volume_unit": "m³",
            "clock": clock_dict,
            "weather": {
                **self.weather,
                "active_wind_mph": wind_override_mph if wind_override_mph is not None else self.weather.get("wind_mph", 9.0),
                "active_wind_dir_deg": wind_override_dir_deg if wind_override_dir_deg is not None else self.weather.get("wind_dir_deg", 150.0),
            },
            **snap, "plume": plume, "physicsnemo": physicsnemo, "history": history,
        }
        rel = float(self.skids.total_relief_flare_mscfh())
        if flare_override_mscfh is not None or rel > 0.0:
            bf = float(flare_override_mscfh) if flare_override_mscfh is not None else float(base["utilities"].get("flare_mscfh", 14.0))
            base["utilities"] = {**base["utilities"], "flare_mscfh": round(bf + rel, 1)}

        base["unit_skids"] = self.skids.last_snapshots
        base["fmu"] = {**(base.get("fmu") or {}), "shop_oligomer": self.last_shop_fmu}
        base["vps5_skid"] = self.skids.last_snapshots.get("SHOP-AO4") or {}
        base["sensor_feeds"] = self._build_spatial_feeds(base)
        base["site_ids_alerts"] = self._evaluate_site_ids_alerts(base)

        th = base.get("thermo") or {}
        ut = base.get("utilities") or {}
        zb = base.get("zone_balances") or {}
        ao = (self.skids.last_snapshots.get("SHOP-AO4") or {}).get("summary") or {}
        eo = (base.get("fmu") or {}).get("eo_reactor") or {}

        base["ui_cards"] = {
            "eos_cards": [
                {"k": "1-Hexene (SHOP) ρ", "v": f"{th.get('lao_density_kg_m3', 673)} kg/m³"},
                {"k": "NEODOL Alcohol ρ", "v": f"{th.get('neodol_density_kg_m3', 831)} kg/m³"},
                {"k": "42-Bar Steam (IAPWS)", "v": f"{th.get('steam_42bar_kj_kg', 3270)} kJ/kg"},
                {"k": "Shell Cogen Power", "v": f"{ut.get('cogen_mw', 112)} MW"},
            ],
            "physics_cards": [
                {"k": "SHOP AO-4 Reactor", "v": f"{ao.get('rx_temp_c', 96)}°C · {ao.get('rx_press_bar', 108)} bar"},
                {"k": "EO/MEG FMU Temp", "v": f"{eo.get('reactor_temp_c', 241)}°C · {eo.get('eo_prod_t_h', 36)} t/h"},
                {"k": "Total SHOP Output", "v": f"{ut.get('shop_mtyr', 1.35)} Mt/yr ({ut.get('shop_lao_th', 155)} t/h)"},
                {"k": "Mass Closure Err", "v": f"{ut.get('mass_closure_err_pct', 0)}%"},
                {"k": f"Plume ({plume.get('species', 'LAO')[:10]})", "v": f"{plume.get('max_conc_ppm', 0)} ppm · {plume.get('plume_extent_m', 0)}m"},
                {"k": "Warp Kernel", "v": f"{plume.get('kernel_us', 0)} µs"},
            ],
        }
        base["control_values"] = {
            "ethylene_feed_th": self.plant.ethylene_feed_th,
            "ao4_rate_th": self.plant.ao4_rate_th,
            "eo_feed_th": self.plant.eo_feed_th,
            "barge_rail_export_th": self.plant.barge_rail_export_th,
        }
        base["ot_manifest"] = {
            "site_id": self.site_id,
            "opcua_object_name": "ShellGeismarComplex",
            "coil_unit_map": ["SHOP-AO4", "EO-MEG-SHELL", "NEODOL-1", "SHELL-COGEN", "CW-SHELL", "DOCK-SHELL"],
            "primary_fdi_tag": "CrudeZoneFillPct",
            "primary_fdi_cue_feed": "CAM-SH-NEODOL",
            "primary_trip_cue_map": {"SHOP-AO4": "CAM-SH-AO4-IR", "EO-MEG-SHELL": "CAM-SH-EO-IR", "DOCK-SHELL": "CAM-SH-DOCK", "default": "CAM-SH-NEODOL"},
            "primary_rate_control": "ethylene_feed_th",
            "primary_quality_control": "cw_supply_c",
            "primary_unit_id": "SHOP-AO4",
            "secondary_unit_id": "DOCK-SHELL",
            "registers": {
                "SimTimeSec": float(clock_dict.get("sim_time_s", 0.0)),
                "SimSpeed": float(clock_dict.get("sim_speed", 0.0)),
                "CrudeChargeBPCD": float(ut.get("shop_lao_th", 155.0)),
                "CrudeAPI": float(self.plant.cw_supply_c),
                "CrudeRhoKgM3": float(th.get("lao_density_kg_m3", 673.0)),
                "CogenMW": float(ut.get("cogen_mw", 112.0)),
                "SteamEnthalpyKJkg": float(th.get("steam_42bar_kj_kg", 3270.0)),
                "FlareMSCFH": float(ut.get("flare_mscfh", 14.0)),
                "CrudeZoneFillPct": float((zb.get("alpha_olefins") or {}).get("fill_pct", 56.0)),
                "ExportZoneFillPct": float((zb.get("river_rail_export") or {}).get("fill_pct", 56.0)),
                "VPS5CoilOutF": float(ao.get("rx_temp_c", 96.0)),
                "VPS5TubeSkinF": float(eo.get("reactor_temp_c", 241.0)),
                "PlumeMaxPPM": float(plume.get("max_conc_ppm", 0.0)),
                "MassClosureErrPct": float(ut.get("mass_closure_err_pct", 0.0)),
            },
        }
        base["cyber_lab"] = {
            "active_drill": active_cyber_drill,
            "ids": cyber_ids.get("ids") or {},
            "audit_count": (cyber_ids.get("audit") or {}).get("count", 0),
            "audit_recent": (cyber_ids.get("audit") or {}).get("events", [])[-6:],
            "scenarios": SHELL_CYBER_SCENARIOS,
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
        return SHELL_CYBER_SCENARIOS

    async def execute_cyber_scenario(
        self, scenario_id: str, *, step_fn: Callable[[float, int, bool], Awaitable[None]],
        set_overrides_fn: Callable[[Optional[float], Optional[float], Optional[float]], None],
    ) -> Dict[str, Any]:
        assert self.plant is not None
        meta = next((s for s in SHELL_CYBER_SCENARIOS if s["id"] == scenario_id), None)
        if not meta:
            raise ValueError(f"Unknown Shell Geismar scenario_id '{scenario_id}'")
        sid = meta["id"]
        if sid == "shell_modbus_ao4_trip":
            await send_modbus_coil(0, False)
            await asyncio.sleep(0.6)
            self.plant.offline_units.add("SHOP-AO4")
            await step_fn(4.0 * 3600.0, 10, True)
        elif sid == "shell_fdi_tank_spoof":
            base_fill = round(float((self.plant.last_zone_balances.get("alpha_olefins") or {}).get("fill_pct", 56.0)), 2)
            await set_ot_spoof(active=True, tag="CrudeZoneFillPct", spoofed_value=base_fill, label=f"Shell Geismar LAO Tank Radar Freeze at {base_fill}%", mitre_ics="T0856 / T0831")
            self.plant.barge_rail_export_th = 0.0
            await step_fn(10.0 * 3600.0, 14, True)
        elif sid == "shell_ao4_oligomer_exotherm":
            self.skids.ao4.exotherm_fault = True
            self.skids.ao4.cw_flow_pct = 32.0
            self.skids.ao4.k401_recycle_pct = 55.0
            set_overrides_fn(11.0, 148.0, 130.0)
            await step_fn(600.0, 8, True)
        elif sid == "shell_eo_runaway_attack":
            self.skids.eo.coolant_flow_frac = 0.24
            self.skids.eo.o2_mol_pct = 9.1
            self.skids.eo.quench_active = False
            set_overrides_fn(10.0, 155.0, 145.0)
            await step_fn(900.0, 14, True)
        return meta

    async def restore_after_containment(self) -> None:
        if self.plant and "SHOP-AO4" in self.plant.offline_units:
            try:
                await send_modbus_coil(0, True)
                await asyncio.sleep(0.3)
            except Exception:
                pass
