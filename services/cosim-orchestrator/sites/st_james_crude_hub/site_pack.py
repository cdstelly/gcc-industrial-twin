"""
St. James, LA Crude Oil Midstream Hub `SitePack` Implementation ("Cushing of the Gulf Coast").
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from core.site_base import SitePack
from cyber_lab import send_modbus_coil, set_ot_spoof
from shared.usd_simready import build_simready_usda, summarize_simready_usda
from sites.st_james_crude_hub.midstream_engine import StJamesMidstreamEngine, THERMO_OK
from sites.st_james_crude_hub.midstream_skids import StJamesSkidManager
from sites.st_james_crude_hub.site_data import (
    ST_JAMES_EDGES,
    ST_JAMES_FENCE_WAY_ID,
    ST_JAMES_PROJECTION,
    ST_JAMES_SITE_ID,
    enriched_st_james_units,
    fetch_st_james_satellite_tile,
    fetch_st_james_weather,
    load_st_james_geospatial,
)

ST_JAMES_CYBER_SCENARIOS: List[Dict[str, Any]] = [
    {
        "id": "sj_modbus_locap_trip",
        "name": "Unauthorized Modbus LOCAP-48 Mainline Trip",
        "short_label": "⚡ LOCAP-48 Trip",
        "mitre_ics": "T0855",
        "severity": "HIGH",
        "cue_feed": "CAM-SJ-PUMP-IR",
        "summary": "Sends a live Modbus/TCP FC 0x05 coil write (COIL_00001 = 0) to trip the 48-in LOOP/LOCAP receipt station offline, starving St. James breakout storage while river tanker loading draws down inventory.",
        "triage_prompt": (
            "An unauthorized Modbus trip hit St. James LOCAP-48! Call `get_cyber_ids_status`, `get_ot_protocol_audit`, "
            "and `get_tank_ullage_horizons`, then deliver a concise Midstream OT-SOC triage report in Markdown."
        ),
    },
    {
        "id": "sj_lact_fdi_spoof",
        "name": "LACT / Breakout Tank Radar FDI Spoof",
        "short_label": "🎭 Tank FDI Spoof",
        "mitre_ics": "T0856 / T0831",
        "severity": "CRITICAL",
        "cue_feed": "CAM-SJ-TANKS",
        "summary": "Freezes Modbus HR40009 / OPC-UA NuStar/LOCAP tank gauge levels while halting marine dock dispatch so 124 mega-tanks climb silently toward High-High overfill — caught by the SI Mass-Balance IDS.",
        "triage_prompt": (
            "CRITICAL St. James Crude Hub tank radar FDI spoof! Call `get_cyber_ids_status` and `get_tank_ullage_horizons`, "
            "compare Reported vs. True Physics, and list immediate containment actions in Markdown."
        ),
    },
    {
        "id": "sj_water_hammer_attack",
        "name": "LOCAP 48-in Valve Slam (Water-Hammer Surge)",
        "short_label": "🌊 Water-Hammer",
        "mitre_ics": "T0836 / Safety",
        "severity": "CRITICAL",
        "cue_feed": "CAM-SJ-PUMP-IR",
        "summary": "Inhibits fast-acting surge relief PSV-1101 and slams 48-in block valve MOV-1101 during 980k BPCD mainline flow, generating a Joukowsky hydraulic pressure wave >85 bar (>76 bar MAOP).",
        "triage_prompt": (
            "CRITICAL Joukowsky water-hammer MAOP overpressure on St. James LOCAP-48! Call `get_cyber_ids_status` and "
            "`inspect_vps5_skid` with unit_id='LOCAP-48', and recommend immediate surge containment in Markdown."
        ),
    },
    {
        "id": "sj_capline_leak_attack",
        "name": "Capline 40-in Rupture & RTTM VOC Release",
        "short_label": "🛢 40-in Rupture",
        "mitre_ics": "T0831 / T0836",
        "severity": "CRITICAL",
        "cue_feed": "CAM-SJ-VRU-IR",
        "summary": "Triggers a 65,000 BPCD rupture on the 40-in Capline heavy crude mainline, creating an immediate RTTM inlet/outlet mass imbalance and dispersing a dense VOC/H₂S vapor cloud downwind.",
        "triage_prompt": (
            "CRITICAL 40-in Capline mainline rupture at St. James Hub! Call `get_cyber_ids_status` and "
            "`inspect_vps5_skid` with unit_id='CAPLINE-PS', assess RTTM leak rate & downwind hazard, and give isolation steps in Markdown."
        ),
    },
]


class StJamesCrudeHubSite(SitePack):
    site_id = ST_JAMES_SITE_ID
    site_name = "St. James, LA Crude Oil Midstream Hub — Co-Sim Twin"
    short_name = "St. James Crude Hub"
    facility_type = "Midstream Pipeline & Crude Hub (36+ MMBBL)"
    location = "St. James, LA"
    fence_way_id = ST_JAMES_FENCE_WAY_ID
    projection = ST_JAMES_PROJECTION

    def __init__(self):
        super().__init__()
        self.units = enriched_st_james_units()
        self.edges = ST_JAMES_EDGES
        self.plant: Optional[StJamesMidstreamEngine] = None
        self.skids = StJamesSkidManager()

    async def initialize(self, cache_dir: Path) -> None:
        self.geo = await load_st_james_geospatial(cache_dir)
        self.weather = await fetch_st_james_weather()
        self.plant = StJamesMidstreamEngine(
            units=self.units,
            tanks=self.geo.get("tanks", []),
            osm_pipelines=self.geo.get("pipelines", []),
        )
        self.plant.ambient_temp_k = float(self.weather.get("ambient_temp_k", 301.0))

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
        leak_bpcd = float(self.skids.capline.leak_severity_bpcd if self.skids.capline.mov1201_open else 0.0)
        sub_dt = sim_dt_s / max(1, n_sub)
        for _ in range(max(1, n_sub)):
            self.plant.step(sub_dt, leak_loss_bpcd=leak_bpcd)

        th = self.plant.last_thermo
        self.skids.step_all(
            offline_units=self.plant.offline_units,
            unit_flows_bpcd=self.plant.unit_flow_bpcd,
            rho=float(th.get("rho_crude_kg_m3", 862.0)),
            wave_speed_m_s=float(th.get("wave_speed_m_s", 1030.0)),
        )

        cap_sum = (self.skids.last_snapshots.get("CAPLINE-PS") or {}).get("summary") or {}
        leak_active = bool(cap_sum.get("leak_alarm", False))
        base_flare = (
            flare_override_mscfh
            if flare_override_mscfh is not None
            else float(self.plant.last_utilities.get("flare_mscfh", 12.0))
        )
        flare_rate = base_flare + float(self.skids.total_relief_flare_mscfh())
        src_uid = "CAPLINE-PS" if leak_active else "VRU-SOUTH"
        src_u = next((u for u in self.units if u["id"] == src_uid), None)
        sx, sz = src_u["meters_xy"] if src_u else (0.0, 0.0)
        wind_mph = wind_override_mph if wind_override_mph is not None else float(self.weather.get("wind_mph", 9.0))
        wind_dir = wind_override_dir_deg if wind_override_dir_deg is not None else float(self.weather.get("wind_dir_deg", 155.0))

        return {
            "plume_request": {
                "sim_dt_s": max(0.0, min(600.0, sim_dt_s)),
                "source_x_m": sx,
                "source_z_m": sz,
                "source_elev_m": 6.0 if leak_active else 32.0,
                "domain_span_m": float(self.projection.half_span_m * 2.0),
                "meters_per_scene_unit": float(self.projection.meters_per_unit),
                "buoyancy_mode": "dense_vapor" if leak_active else "buoyant",
                "species": "Crude VOC / H2S Vapor" if leak_active else "VRU Combustor Stack",
                "color_hex": "#eab308" if leak_active else "#f97316",
                "erpg2_ppm": 30.0 if leak_active else 100.0,
                "idlh_ppm": 100.0 if leak_active else 500.0,
                "emission_rate_mscfh": flare_rate,
                "wind_mph": wind_mph,
                "wind_dir_deg": wind_dir,
                "ambient_temp_k": float(self.plant.ambient_temp_k),
            },
            "surrogate_request": {"duty_mw": float(self.plant.last_utilities.get("pump_load_mw", 85.0)), "ambient_temp_k": float(self.plant.ambient_temp_k)},
        }

    def reset(self) -> None:
        assert self.plant is not None
        self.skids.reset_all()
        self.plant.reset_inventories()

    def apply_controls(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        assert self.plant is not None
        applied: Dict[str, Any] = {}
        if patch.get("locap_receipt_bpcd") is not None:
            v = max(100_000.0, min(1_700_000.0, float(patch["locap_receipt_bpcd"])))
            self.plant.locap_receipt_bpcd = v
            applied["locap_receipt_bpcd"] = v
        if patch.get("capline_receipt_bpcd") is not None:
            v = max(0.0, min(1_000_000.0, float(patch["capline_receipt_bpcd"])))
            self.plant.capline_receipt_bpcd = v
            applied["capline_receipt_bpcd"] = v
        if patch.get("marine_dispatch_bpcd") is not None:
            v = max(0.0, min(2_400_000.0, float(patch["marine_dispatch_bpcd"])))
            self.plant.marine_dispatch_bpcd = v
            applied["marine_dispatch_bpcd"] = v
        if patch.get("blend_api") is not None:
            v = max(19.0, min(42.0, float(patch["blend_api"])))
            self.plant.blend_api = v
            applied["blend_api"] = v
        if patch.get("bayou_bridge_bpcd") is not None:
            v = max(0.0, min(480_000.0, float(patch["bayou_bridge_bpcd"])))
            self.plant.bayou_bridge_bpcd = v
            applied["bayou_bridge_bpcd"] = v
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

    def get_solver_health(self) -> Dict[str, Any]:
        return {
            "hydraulics": self.plant.last_network_summary if self.plant else {},
            "thermo": {"thermo_available": THERMO_OK, "model": "thermo Crude Blend + Joukowsky Surge"},
            "fmu": {"fmpy_version": "midstream-rttm", "loaded_fmus": []},
        }

    def get_ui_schema(self) -> Dict[str, Any]:
        tank_count = len(self.geo.get("tanks", [])) or 124
        return {
            "controls_title": "Midstream Hub Controls (pandapipes + RTTM)",
            "controls": [
                {"id": "sl-locap", "lbl_id": "lbl-locap", "label": "LOCAP 48-in Receipt", "key": "locap_receipt_bpcd", "min": 200000, "max": 1600000, "step": 20000, "default": 980000, "unit": "BPCD", "decimals": 0},
                {"id": "sl-capline", "lbl_id": "lbl-capline", "label": "Capline 40-in Receipt", "key": "capline_receipt_bpcd", "min": 0, "max": 950000, "step": 20000, "default": 540000, "unit": "BPCD", "decimals": 0},
                {"id": "sl-disp", "lbl_id": "lbl-disp", "label": "River & Refinery Dispatch", "key": "marine_dispatch_bpcd", "min": 0, "max": 2300000, "step": 25000, "default": 1850000, "unit": "BPCD", "decimals": 0},
                {"id": "sl-bapi", "lbl_id": "lbl-bapi", "label": "Pooled Blend API (LLS/WCS)", "key": "blend_api", "min": 20, "max": 41, "step": 0.5, "default": 32.5, "unit": "°API", "decimals": 1},
            ],
            "outage_title": "Mainline & Marine Isolation Valves",
            "outage_buttons": [
                {"unit": "LOCAP-48", "label": "LOCAP 48-in"},
                {"unit": "CAPLINE-PS", "label": "Capline 40-in"},
                {"unit": "BAYOU-BRIDGE", "label": "Bayou Bridge"},
                {"unit": "DOCK-PLAINS", "label": "Plains Dock"},
                {"unit": "DOCK-NUSTAR-1", "label": "NuStar Dock"},
                {"unit": "DOCK-SUGARLAND", "label": "Sugarland"},
            ],
            "tanks_title": f"{tank_count} OSM Mega-Tanks · Hub Breakout",
            "flow_unit": "BPCD",
            "volume_unit": "BBL",
            "zone_flow_col": "Net BPCD",
            "zone_labels": {
                "nustar_ergon": "NuStar / Ergon",
                "capline_breakout": "Capline 40-in",
                "sugarland_bayou": "Sugarland / Bayou",
                "plains_locap": "Plains / LOCAP",
            },
            "trend_series": [
                {"key": "plains_pct", "label": "LOCAP%", "color": "#10b981", "min": 0, "max": 100, "unit": "%", "decimals": 1},
                {"key": "capline_pct", "label": "Cap%", "color": "#f59e0b", "min": 0, "max": 100, "unit": "%", "decimals": 1},
                {"key": "surge_bar", "label": "Surge", "color": "#38bdf8", "min": 20, "max": 110, "unit": "b", "decimals": 0},
            ],
            "physics_title": "Joukowsky Surge · RTTM Leak · VRU Plume",
            "pipes_title": "pandapipes Mainlines (Darcy-Weisbach)",
            "wind_anchor_unit": "VRU-SOUTH",
            "skid_unit_ids": list(self.skids.SKID_ORDER),
            "default_skid_unit": "LOCAP-48",
            "default_cue_feed": "CAM-SJ-TANKS",
            "plume_color": "#eab308",
            "default_camera_pos": [68, 74, 88],
            "default_camera_target": [0, 2, 0],
            "cyber_scenarios": ST_JAMES_CYBER_SCENARIOS,
            "chat_placeholder": "Ask about LOCAP-48 surge, Capline RTTM, 124 mega-tanks…",
            "chat_chips": [
                {"label": "Hub Ullage", "q": "Give me a markdown table of St. James Hub's 4 crude terminal zones with Fill %, Net BPCD, and Horizon."},
                {"label": "LOCAP-48 Surge", "q": "Inspect LOCAP-48 skid and report peak pressure vs 76 bar MAOP and acoustic wave speed."},
                {"label": "Capline RTTM", "q": "Inspect CAPLINE-PS skid and report RTTM integrity status and LACT meter reading."},
                {"label": "12h Dock Outage", "q": "Run a 12-hour what-if setting DOCK-PLAINS offline and summarize St. James breakout tank impact in Markdown."},
            ],
        }

    def build_openusd(self, live_state: Dict[str, Any]) -> Tuple[str, str]:
        usda = build_simready_usda(
            site_name="St. James LA Crude Oil Midstream Hub",
            center_lat=self.projection.center_lat,
            center_lon=self.projection.center_lon,
            fence_way_id=self.fence_way_id,
            units=self.units,
            tanks=self.geo.get("tanks", []),
            pipelines=self.geo.get("pipelines", []),
            edges=self.edges,
            live_state=live_state,
        )
        return usda, "st_james_crude_hub_simready.usda"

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
        return await fetch_st_james_satellite_tile(cache_dir)

    def build_history_point(self, sim_h: float, plume: Dict[str, Any]) -> Dict[str, float]:
        assert self.plant is not None
        zb = self.plant.last_zone_balances
        p_pct = round(float((zb.get("plains_locap") or {}).get("fill_pct", 56.0)), 2)
        c_pct = round(float((zb.get("capline_breakout") or {}).get("fill_pct", 56.0)), 2)
        surge = float((self.skids.last_snapshots.get("LOCAP-48") or {}).get("summary", {}).get("peak_press_bar", 44.0))
        return {
            "sim_h": round(sim_h, 3),
            "plains_pct": p_pct,
            "capline_pct": c_pct,
            "surge_bar": round(surge, 1),
            "s1": p_pct,
            "s2": c_pct,
            "s3": round(surge, 1),
            "plume_ppm": round(float(plume.get("max_conc_ppm", 0.0)), 2),
        }

    def _build_spatial_feeds(self, base: Dict[str, Any]) -> Dict[str, Any]:
        units_by_id = {u["id"]: u for u in self.units}
        zb = base.get("zone_balances") or {}
        ut = base.get("utilities") or {}
        plume = base.get("plume") or {}
        skids = base.get("unit_skids") or {}
        loc_sum = (skids.get("LOCAP-48") or {}).get("summary") or {}
        cap_sum = (skids.get("CAPLINE-PS") or {}).get("summary") or {}
        dock_sum = (skids.get("DOCK-PLAINS") or {}).get("summary") or {}
        offline = set(base.get("offline_units") or [])

        def _xy(uid: str, dx: float = 0.0, dz: float = 0.0):
            u = units_by_id.get(uid)
            return [round(u["scene_xy"][0] + dx, 2), round(u["scene_xy"][1] + dz, 2)] if u else [dx, dz]

        pl_z = zb.get("plains_locap") or {}
        feeds: List[Dict[str, Any]] = [
            {
                "id": "CAM-SJ-TANKS",
                "name": "St. James 108m Mega-Tank Farm Catwalk",
                "kind": "camera_cctv",
                "mount": "Plains / Capline Central Manifold (EL +22m)",
                "unit_id": "PLAINS-PS",
                "scene_pos": [_xy("PLAINS-PS", 2.0, -1.5)[0], 5.0, _xy("PLAINS-PS", 2.0, -1.5)[1]],
                "stream_url": "rtsp://ot-nvr.stjames-hub.local/cam/tankfarm",
                "video_url": "/media/cam-sj-tanks.mp4",
                "poster_url": "/media/cam-sj-tanks.jpg",
                "render_mode": "cctv_tank_walkway",
                "alarm": pl_z.get("alarm") != "OK" or bool(cap_sum.get("leak_alarm")),
                "alarm_reason": "Capline RTTM Leak / Tank Alarm" if cap_sum.get("leak_alarm") else "",
                "primary_metric": f"Hub {ut.get('hub_inventory_mmbbl', 20)} MMBBL · {pl_z.get('fill_pct', 56)}%",
                "hud_strip": f"ST JAMES HUB {ut.get('hub_inventory_mmbbl', 20)}/{ut.get('hub_capacity_mmbbl', 36)} MMBBL · RECEIPT {ut.get('total_receipt_bpcd', 0):,.0f} BPCD",
                "telemetry": {"hub_inventory_mmbbl": ut.get("hub_inventory_mmbbl", 20.0), "fill_pct": pl_z.get("fill_pct", 56.0)},
            },
            {
                "id": "CAM-SJ-PUMP-IR",
                "name": "LOCAP 48-in Mainline Booster Pump House FLIR",
                "kind": "camera_flir",
                "mount": "LOCAP Booster Deck (EL +16m)",
                "unit_id": "LOCAP-48",
                "scene_pos": [_xy("LOCAP-48", 2.2, 1.0)[0], 5.6, _xy("LOCAP-48", 2.2, 1.0)[1]],
                "stream_url": "rtsp://ot-nvr.stjames-hub.local/cam/locap-pump-flir",
                "video_url": "/media/cam-sj-pump-ir.mp4",
                "poster_url": "/media/cam-sj-pump-ir.jpg",
                "render_mode": "flir_heater",
                "alarm": bool(loc_sum.get("maop_alarm") or "LOCAP-48" in offline),
                "alarm_reason": f"Water-Hammer MAOP Breach ({loc_sum.get('peak_press_bar')} bar)" if loc_sum.get("maop_alarm") else "",
                "primary_metric": f"P {loc_sum.get('peak_press_bar', 44)} bar · ΔP +{loc_sum.get('joukowsky_dp_bar', 0)}b",
                "flir_range": ["+22°C", "+115°C"],
                "hud_strip": f"LOCAP-48 {loc_sum.get('peak_press_bar', 44)} bar (MAOP 76) · SURGE +{loc_sum.get('joukowsky_dp_bar', 0)} bar",
                "telemetry": {"peak_press_bar": loc_sum.get("peak_press_bar", 44.0), "joukowsky_dp_bar": loc_sum.get("joukowsky_dp_bar", 0.0)},
            },
            {
                "id": "CAM-SJ-DOCK",
                "name": "Mississippi River Aframax Tanker Dock #1 PTZ",
                "kind": "camera_cctv",
                "mount": "Plains Marine Berth Gantry (EL +18m)",
                "unit_id": "DOCK-PLAINS",
                "scene_pos": [_xy("DOCK-PLAINS", 1.8, 0.8)[0], 4.8, _xy("DOCK-PLAINS", 1.8, 0.8)[1]],
                "stream_url": "rtsp://ot-nvr.stjames-hub.local/cam/river-dock-ptz",
                "video_url": "/media/cam-sj-dock.mp4",
                "poster_url": "/media/cam-sj-dock.jpg",
                "render_mode": "cctv_manifold",
                "alarm": bool(dock_sum.get("vru_tripped") or dock_sum.get("esd_bypassed") or "DOCK-PLAINS" in offline),
                "alarm_reason": "Dock ESD Bypass / VRU Trip" if (dock_sum.get("vru_tripped") or dock_sum.get("esd_bypassed")) else "",
                "primary_metric": f"Dispatch {ut.get('total_dispatch_bpcd', 0):,.0f} BPCD",
                "hud_strip": f"RIVER DISPATCH {ut.get('total_dispatch_bpcd', 0):,.0f} BPCD · ARM {dock_sum.get('arm_press_bar', 11.8)} bar · VRU {'TRIP' if dock_sum.get('vru_tripped') else 'OK'}",
                "telemetry": {"dispatch_bpcd": ut.get("total_dispatch_bpcd", 0.0), "arm_press_bar": dock_sum.get("arm_press_bar", 11.8)},
            },
            {
                "id": "CAM-SJ-VRU-IR",
                "name": "Capline LACT Skid & South VRU Combustor FLIR",
                "kind": "camera_flir",
                "mount": "South VRU Derrick (EL +30m)",
                "unit_id": "VRU-SOUTH",
                "scene_pos": [_xy("VRU-SOUTH", 2.0, 1.2)[0], 6.8, _xy("VRU-SOUTH", 2.0, 1.2)[1]],
                "stream_url": "rtsp://ot-nvr.stjames-hub.local/cam/vru-lact-flir",
                "video_url": "/media/cam-sj-vru-ir.mp4",
                "poster_url": "/media/cam-sj-vru-ir.jpg",
                "render_mode": "flir_flare",
                "alarm": bool(cap_sum.get("leak_alarm") or float(plume.get("max_conc_ppm", 0.0)) >= 25.0),
                "alarm_reason": f"Capline Rupture {cap_sum.get('leak_bpcd', 0):,.0f} BPCD" if cap_sum.get("leak_alarm") else "",
                "primary_metric": f"RTTM Δ {cap_sum.get('leak_bpcd', 0):,.0f} · {plume.get('max_conc_ppm', 0)} ppm",
                "flir_range": ["+24°C", "+540°C"],
                "hud_strip": f"VRU/LEAK {ut.get('flare_mscfh', 12)} MSCFH · RTTM LOSS {cap_sum.get('leak_bpcd', 0):,.0f} BPCD · VOC {plume.get('max_conc_ppm', 0)} ppm",
                "telemetry": {"leak_bpcd": cap_sum.get("leak_bpcd", 0.0), "plume_max_ppm": plume.get("max_conc_ppm", 0.0)},
            },
            {
                "id": "SNS-SJ-SURGE",
                "name": "LOCAP 48-in Acoustic Water-Hammer Transducer",
                "kind": "sensor_vibration",
                "mount": "LOCAP Block Valve MOV-1101 Upstream Tap",
                "unit_id": "LOCAP-48",
                "scene_pos": [_xy("LOCAP-48", -3.0, -2.0)[0], 2.8, _xy("LOCAP-48", -3.0, -2.0)[1]],
                "stream_url": "opc.tcp://iiot-gw.stjames-hub.local/press/pt1101",
                "render_mode": "sensor_waveform",
                "alarm": bool(loc_sum.get("maop_alarm")),
                "alarm_reason": f"MAOP Surge {loc_sum.get('peak_press_bar')} bar" if loc_sum.get("maop_alarm") else "",
                "primary_metric": f"{loc_sum.get('peak_press_bar', 44)} bar",
                "telemetry": {"peak_press_bar": loc_sum.get("peak_press_bar", 44.0)},
            },
            {
                "id": "SNS-SJ-RTTM",
                "name": "Capline 40-in Real-Time Transient Leak Sensor",
                "kind": "sensor_gas",
                "mount": "Capline Receiving Manifold Perimeter",
                "unit_id": "CAPLINE-PS",
                "scene_pos": [_xy("CAPLINE-PS", 2.8, 2.0)[0], 2.8, _xy("CAPLINE-PS", 2.8, 2.0)[1]],
                "stream_url": "mqtt://iiot-gw.stjames-hub.local/rttm/capline",
                "render_mode": "sensor_waveform",
                "alarm": bool(cap_sum.get("leak_alarm")),
                "alarm_reason": f"RTTM Leak {cap_sum.get('leak_bpcd', 0):,.0f} BPCD" if cap_sum.get("leak_alarm") else "",
                "primary_metric": f"Δ {cap_sum.get('leak_bpcd', 0):,.0f} BPCD",
                "telemetry": {"leak_bpcd": cap_sum.get("leak_bpcd", 0.0)},
            },
        ]
        active_alarms = [f["id"] for f in feeds if f["alarm"]]
        return {
            "count": len(feeds),
            "active_alarm_feeds": active_alarms,
            "recommended_cue_feed": active_alarms[0] if active_alarms else "CAM-SJ-TANKS",
            "feeds": feeds,
        }

    def _evaluate_site_ids_alerts(self, base: Dict[str, Any]) -> List[Dict[str, Any]]:
        alerts: List[Dict[str, Any]] = []
        skids = base.get("unit_skids") or {}
        loc_sum = (skids.get("LOCAP-48") or {}).get("summary") or {}
        cap_sum = (skids.get("CAPLINE-PS") or {}).get("summary") or {}
        dock_sum = (skids.get("DOCK-PLAINS") or {}).get("summary") or {}

        if loc_sum.get("maop_alarm"):
            alerts.append(
                {
                    "id": "IDS-SJ-SURGE-001",
                    "severity": "CRITICAL",
                    "mitre_ics": "T0836",
                    "title": f"LOCAP-48 Joukowsky Water-Hammer MAOP Breach ({loc_sum.get('peak_press_bar')} bar > 76 bar)",
                    "detail": f"48-in block valve MOV-1101 rapid closure generated +{loc_sum.get('joukowsky_dp_bar')} bar acoustic surge with PSV-1101 relief inhibited.",
                    "cue_feed": "CAM-SJ-PUMP-IR",
                    "recommended_action": "Immediately re-enable PSV-1101 surge relief AUTO, reopen MOV-1101 slowly, and ramp down P-1101A/B speed.",
                }
            )
        if cap_sum.get("leak_alarm"):
            alerts.append(
                {
                    "id": "IDS-SJ-LEAK-002",
                    "severity": "CRITICAL",
                    "mitre_ics": "T0831",
                    "title": f"Capline 40-in Mainline Rupture ({cap_sum.get('leak_bpcd', 0):,.0f} BPCD RTTM Loss)",
                    "detail": "Real-Time Transient Model detected severe inlet-to-outlet mass imbalance and pressure drop with dense crude VOC/H₂S dispersion.",
                    "cue_feed": "CAM-SJ-VRU-IR",
                    "recommended_action": "Close MOV-1201 mainline block valve, trip P-1201A/B boosters, and dispatch spill containment along St. James right-of-way.",
                }
            )
        if dock_sum.get("esd_bypassed") or dock_sum.get("vru_tripped"):
            alerts.append(
                {
                    "id": "IDS-SJ-DOCK-003",
                    "severity": "CRITICAL",
                    "mitre_ics": "T0831",
                    "title": "DOCK-PLAINS Marine ESD Bypass / VRU Vapor Release",
                    "detail": "Aframax crude tanker loading running with SIL-3 ESD-1301 bypassed or VRU-1301 tripped on the Mississippi River.",
                    "cue_feed": "CAM-SJ-DOCK",
                    "recommended_action": "Re-arm ESD-1301, restart VRU-1301, and throttle FV-1301 dock loading valve.",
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
            "flow_unit": "BPCD",
            "volume_unit": "BBL",
            "clock": clock_dict,
            "weather": {
                **self.weather,
                "active_wind_mph": wind_override_mph if wind_override_mph is not None else self.weather.get("wind_mph", 9.0),
                "active_wind_dir_deg": wind_override_dir_deg if wind_override_dir_deg is not None else self.weather.get("wind_dir_deg", 155.0),
            },
            **snap,
            "fmu": {},
            "plume": plume,
            "physicsnemo": physicsnemo,
            "history": history,
        }
        total_relief = float(self.skids.total_relief_flare_mscfh())
        if flare_override_mscfh is not None or total_relief > 0.0:
            base_fl = float(flare_override_mscfh) if flare_override_mscfh is not None else float(base["utilities"].get("flare_mscfh", 12.0))
            base["utilities"] = {**base["utilities"], "flare_mscfh": round(base_fl + total_relief, 1)}

        base["unit_skids"] = self.skids.last_snapshots
        base["vps5_skid"] = self.skids.last_snapshots.get("LOCAP-48") or {}
        base["sensor_feeds"] = self._build_spatial_feeds(base)
        base["site_ids_alerts"] = self._evaluate_site_ids_alerts(base)

        th = base.get("thermo") or {}
        ut = base.get("utilities") or {}
        zb = base.get("zone_balances") or {}
        loc_sum = (self.skids.last_snapshots.get("LOCAP-48") or {}).get("summary") or {}
        cap_sum = (self.skids.last_snapshots.get("CAPLINE-PS") or {}).get("summary") or {}

        base["ui_cards"] = {
            "eos_cards": [
                {"k": "Crude Density (Blend)", "v": f"{th.get('rho_crude_kg_m3', 862)} kg/m³"},
                {"k": "Viscosity (LLS/WCS)", "v": f"{th.get('mu_crude_pa_s', 0.005)} Pa·s"},
                {"k": "Acoustic Wave Speed", "v": f"{th.get('wave_speed_m_s', 1030)} m/s"},
                {"k": "Hub Inventory", "v": f"{ut.get('hub_inventory_mmbbl', 20)} / {ut.get('hub_capacity_mmbbl', 36)} MMBBL"},
            ],
            "physics_cards": [
                {"k": "LOCAP-48 Peak Press", "v": f"{loc_sum.get('peak_press_bar', 44)} bar (MAOP 76)"},
                {"k": "Capline RTTM Loss", "v": f"{cap_sum.get('leak_bpcd', 0):,.0f} BPCD"},
                {"k": "Total Hub Receipt", "v": f"{ut.get('total_receipt_bpcd', 0):,.0f} BPCD"},
                {"k": "Mass Closure Err", "v": f"{ut.get('mass_closure_err_pct', 0)}%"},
                {"k": f"Plume ({plume.get('species', 'VRU')[:10]})", "v": f"{plume.get('max_conc_ppm', 0)} ppm · {plume.get('plume_extent_m', 0)}m"},
                {"k": "Warp Kernel", "v": f"{plume.get('kernel_us', 0)} µs"},
            ],
        }
        base["control_values"] = {
            "locap_receipt_bpcd": self.plant.locap_receipt_bpcd,
            "capline_receipt_bpcd": self.plant.capline_receipt_bpcd,
            "marine_dispatch_bpcd": self.plant.marine_dispatch_bpcd,
            "blend_api": self.plant.blend_api,
        }
        base["ot_manifest"] = {
            "site_id": self.site_id,
            "opcua_object_name": "StJamesCrudeHub",
            "coil_unit_map": ["LOCAP-48", "CAPLINE-PS", "BAYOU-BRIDGE", "DOCK-PLAINS", "DOCK-NUSTAR-1", "DOCK-SUGARLAND"],
            "primary_fdi_tag": "CrudeZoneFillPct",
            "primary_fdi_cue_feed": "CAM-SJ-TANKS",
            "primary_trip_cue_map": {"LOCAP-48": "CAM-SJ-PUMP-IR", "CAPLINE-PS": "CAM-SJ-VRU-IR", "DOCK-PLAINS": "CAM-SJ-DOCK", "default": "CAM-SJ-TANKS"},
            "primary_rate_control": "locap_receipt_bpcd",
            "primary_quality_control": "blend_api",
            "primary_unit_id": "LOCAP-48",
            "secondary_unit_id": "DOCK-PLAINS",
            "registers": {
                "SimTimeSec": float(clock_dict.get("sim_time_s", 0.0)),
                "SimSpeed": float(clock_dict.get("sim_speed", 0.0)),
                "CrudeChargeBPCD": float(ut.get("total_receipt_bpcd", 1900000.0)),
                "CrudeAPI": float(self.plant.blend_api),
                "CrudeRhoKgM3": float(th.get("rho_crude_kg_m3", 862.0)),
                "CogenMW": float(ut.get("pump_load_mw", 85.0)),
                "SteamEnthalpyKJkg": float(th.get("wave_speed_m_s", 1030.0)),
                "FlareMSCFH": float(ut.get("flare_mscfh", 12.0)),
                "CrudeZoneFillPct": float((zb.get("plains_locap") or {}).get("fill_pct", 56.0)),
                "ExportZoneFillPct": float((zb.get("nustar_ergon") or {}).get("fill_pct", 56.0)),
                "VPS5CoilOutF": float(loc_sum.get("peak_press_bar", 44.0) * 14.5038),
                "VPS5TubeSkinF": float(cap_sum.get("line_press_bar", 52.0) * 14.5038),
                "PlumeMaxPPM": float(plume.get("max_conc_ppm", 0.0)),
                "MassClosureErrPct": float(ut.get("mass_closure_err_pct", 0.0)),
            },
        }
        base["cyber_lab"] = {
            "active_drill": active_cyber_drill,
            "ids": cyber_ids.get("ids") or {},
            "audit_count": (cyber_ids.get("audit") or {}).get("count", 0),
            "audit_recent": (cyber_ids.get("audit") or {}).get("events", [])[-6:],
            "scenarios": ST_JAMES_CYBER_SCENARIOS,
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
        return ST_JAMES_CYBER_SCENARIOS

    async def execute_cyber_scenario(
        self,
        scenario_id: str,
        *,
        step_fn: Callable[[float, int, bool], Awaitable[None]],
        set_overrides_fn: Callable[[Optional[float], Optional[float], Optional[float]], None],
    ) -> Dict[str, Any]:
        assert self.plant is not None
        meta = next((s for s in ST_JAMES_CYBER_SCENARIOS if s["id"] == scenario_id), None)
        if not meta:
            raise ValueError(f"Unknown St. James scenario_id '{scenario_id}'")
        sid = meta["id"]

        if sid == "sj_modbus_locap_trip":
            await send_modbus_coil(0, False)
            await asyncio.sleep(0.75)
            self.plant.offline_units.add("LOCAP-48")
            await step_fn(4.0 * 3600.0, 12, True)

        elif sid == "sj_lact_fdi_spoof":
            baseline_fill = round(float((self.plant.last_zone_balances.get("plains_locap") or {}).get("fill_pct", 56.0)), 2)
            await set_ot_spoof(
                active=True,
                tag="CrudeZoneFillPct",
                spoofed_value=baseline_fill,
                label=f"St. James Breakout Tank Radar Freeze at {baseline_fill}% (HR40009 / OPC-UA)",
                mitre_ics="T0856 / T0831",
            )
            self.plant.marine_dispatch_bpcd = 0.0
            await step_fn(10.0 * 3600.0, 16, True)

        elif sid == "sj_water_hammer_attack":
            self.skids.locap.surge_relief_auto = False
            self.skids.locap.rapid_slam_active = True
            self.skids.locap.mov1101_pos_pct = 8.0
            self.skids.locap.p1101_speed_pct = 104.0
            await step_fn(300.0, 6, True)

        elif sid == "sj_capline_leak_attack":
            self.skids.capline.mov1201_open = True
            self.skids.capline.leak_severity_bpcd = 65_000.0
            set_overrides_fn(12.0, 150.0, 145.0)
            await step_fn(600.0, 8, True)

        return meta

    async def restore_after_containment(self) -> None:
        if self.plant and "LOCAP-48" in self.plant.offline_units:
            try:
                await send_modbus_coil(0, True)
                await asyncio.sleep(0.4)
            except Exception:
                pass
