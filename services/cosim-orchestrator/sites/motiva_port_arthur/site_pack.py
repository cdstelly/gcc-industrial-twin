"""
Motiva Port Arthur Refinery `SitePack` Implementation.

Encapsulates all Motiva-specific geospatial assets, `pandapipes` crude hydraulic solver,
native compiled FMI 2.0 `VPS5HeaterCDU.fmu`, 4 Tier-2 Equipment Skids (44 DEXPI assets),
6 spatial camera/FLIR/IIoT feeds, 6 OT Cyber-Physical attack drills, 8 site Physics-Residual
IDS rules, OT gateway manifest, and HUD UI schema.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from core.site_base import SitePack
from cyber_lab import CYBER_SCENARIOS, get_scenario_meta, send_modbus_coil, set_ot_spoof
from fmu_runner import FCCURiserRegenFMURunner, FMIUnitRunner
from hydraulic_net import IndustrialHydraulicPlant
from sensors_cameras import build_spatial_feeds
from shared.usd_simready import build_simready_usda, summarize_simready_usda
from sites.motiva_port_arthur.site_data import (
    MOTIVA_EDGES,
    MOTIVA_FENCE_WAY_ID,
    MOTIVA_PROJECTION,
    MOTIVA_SITE_ID,
    compute_satellite_bbox,
    enriched_units,
    fetch_port_arthur_weather,
    fetch_satellite_tile,
    load_motiva_geospatial,
)
from thermo_props import get_thermo_capabilities
from unit_skids import MultiSkidManager


class MotivaPortArthurSite(SitePack):
    site_id = MOTIVA_SITE_ID
    site_name = "Motiva Port Arthur Refinery — Industrial Co-Sim Twin"
    short_name = "Motiva Port Arthur"
    facility_type = "Crude Refinery (656.4k BPCD)"
    location = "Port Arthur, TX"
    fence_way_id = MOTIVA_FENCE_WAY_ID
    projection = MOTIVA_PROJECTION

    def __init__(self, fmu_dir: str = "/app/fmus"):
        super().__init__()
        self.units = enriched_units()
        self.edges = MOTIVA_EDGES
        self.plant: Optional[IndustrialHydraulicPlant] = None
        self.fmu = FMIUnitRunner(fmu_dir=fmu_dir)
        self.fccu_fmu = FCCURiserRegenFMURunner(fmu_dir=fmu_dir)
        self.skids = MultiSkidManager()
        self.vps5_skid = self.skids.vps5
        self.last_fmu_state: Dict[str, Any] = {}

    async def initialize(self, cache_dir: Path) -> None:
        self.geo = await load_motiva_geospatial(cache_dir)
        self.weather = await fetch_port_arthur_weather()
        self.plant = IndustrialHydraulicPlant(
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
            current_time_s=sim_time_s,
            dt_s=sim_dt_s,
            crude_mdot_kg_s=vps5_kg_s,
            crude_cp_j_kg_k=cp,
            inlet_temp_k=preheat_out_k,
            target_outlet_k=635.4,
            fouling_factor=self.plant.hx_fouling_factor,
            ambient_temp_k=self.plant.ambient_temp_k,
            online=vps5_online,
        )

        fccu_res = self.fccu_fmu.do_step(
            current_time_s=sim_time_s,
            dt_s=sim_dt_s,
            vgo_feed_kbpd=self.plant.unit_flow_bpcd.get("FCCU-3", 89700.0) / 1000.0,
            air_blower_pct=84.0 + (self.skids.fccu3.k301_air_pct - 100.0),
            slide_valve_pct=self.skids.fccu3.sv301_pos_pct,
            afterburn_fault=self.skids.fccu3.k301_air_pct >= 118.0,
            ambient_temp_k=self.plant.ambient_temp_k,
            online="FCCU-3" not in self.plant.offline_units,
        )
        self.last_fmu_state["fccu_riser_regen"] = fccu_res.get("fccu_riser_regen") or {}

        self.skids.step_all(
            offline_units=self.plant.offline_units,
            unit_flows=self.plant.unit_flow_bpcd,
            unit_temps=self.plant.unit_temp_k,
            unit_press=self.plant.unit_press_bar,
            rho=rho,
            mu=mu,
            cp=cp,
            ambient_k=self.plant.ambient_temp_k,
            sim_hours=sim_time_s / 3600.0,
            thermo=self.plant.last_thermo,
            heater_fmu=self.last_fmu_state.get("vps5_fired_heater") or {},
            fccu_fmu=self.last_fmu_state.get("fccu_riser_regen") or {},
        )

        base_flare = (
            flare_override_mscfh
            if flare_override_mscfh is not None
            else float(self.plant.last_utilities.get("flare_mscfh", 14.0))
        )
        flare_rate = base_flare + float(self.skids.total_relief_flare_mscfh())
        fl_unit = next((u for u in self.units if u["id"] == "FL-MAIN"), None)
        sx, sz = fl_unit["meters_xy"] if fl_unit else (-680.0, 22.0)
        wind_mph = wind_override_mph if wind_override_mph is not None else float(self.weather.get("wind_mph", 10.0))
        wind_dir = wind_override_dir_deg if wind_override_dir_deg is not None else float(self.weather.get("wind_dir_deg", 155.0))

        return {
            "plume_request": {
                "sim_dt_s": max(0.0, min(600.0, sim_dt_s)),
                "source_x_m": sx,
                "source_z_m": sz,
                "source_elev_m": 115.0,
                "domain_span_m": float(self.projection.half_span_m * 2.0),
                "meters_per_scene_unit": float(self.projection.meters_per_unit),
                "buoyancy_mode": "buoyant_flare",
                "species": "H2S / SO2",
                "color_hex": "#f97316",
                "erpg2_ppm": 30.0,
                "idlh_ppm": 100.0,
                "emission_rate_mscfh": flare_rate,
                "wind_mph": wind_mph,
                "wind_dir_deg": wind_dir,
                "ambient_temp_k": float(self.plant.ambient_temp_k),
            },
            "surrogate_request": {
                "duty_mw": float((self.last_fmu_state.get("vps5_fired_heater") or {}).get("duty_mw", 0.0)),
                "ambient_temp_k": float(self.plant.ambient_temp_k),
            },
        }

    def reset(self) -> None:
        assert self.plant is not None
        self.plant.reset_inventories()
        self.fmu.reset()
        self.fccu_fmu.reset()
        self.skids.reset_all()

    def apply_controls(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        assert self.plant is not None
        applied: Dict[str, Any] = {}
        if patch.get("crude_receipt_bpcd") is not None:
            v = max(0.0, min(800000.0, float(patch["crude_receipt_bpcd"])))
            self.plant.crude_receipt_bpcd = v
            applied["crude_receipt_bpcd"] = v
        if patch.get("crude_charge_bpcd") is not None:
            v = max(0.0, min(740000.0, float(patch["crude_charge_bpcd"])))
            self.plant.crude_charge_bpcd = v
            applied["crude_charge_bpcd"] = v
        if patch.get("export_demand_bpcd") is not None:
            v = max(0.0, min(740000.0, float(patch["export_demand_bpcd"])))
            self.plant.export_demand_bpcd = v
            applied["export_demand_bpcd"] = v
        if patch.get("crude_api") is not None:
            v = max(18.0, min(44.0, float(patch["crude_api"])))
            self.plant.crude_api = v
            applied["crude_api"] = v
        if patch.get("ambient_temp_f") is not None:
            self.plant.ambient_temp_k = (float(patch["ambient_temp_f"]) - 32.0) * 5.0 / 9.0 + 273.15
            applied["ambient_temp_f"] = float(patch["ambient_temp_f"])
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
            "thermo": get_thermo_capabilities(),
            "fmu": {"fmpy_version": self.fmu.fmpy_version, "loaded_fmus": self.fmu.loaded_fmus},
        }

    def get_ui_schema(self) -> Dict[str, Any]:
        tank_count = len(self.geo.get("tanks", [])) or 182
        return {
            "controls_title": "Process Controls (pandapipes + thermo EOS)",
            "controls": [
                {"id": "sl-receipt", "lbl_id": "lbl-receipt", "label": "Crude Receipt Supply", "key": "crude_receipt_bpcd", "min": 200000, "max": 750000, "step": 5000, "default": 656400, "unit": "BPCD", "decimals": 0},
                {"id": "sl-charge", "lbl_id": "lbl-charge", "label": "Refinery Crude Charge", "key": "crude_charge_bpcd", "min": 200000, "max": 720000, "step": 5000, "default": 656400, "unit": "BPCD", "decimals": 0},
                {"id": "sl-export", "lbl_id": "lbl-export", "label": "PAD-1 Export Nomination", "key": "export_demand_bpcd", "min": 150000, "max": 700000, "step": 5000, "default": 590000, "unit": "BPCD", "decimals": 0},
                {"id": "sl-api", "lbl_id": "lbl-api", "label": "Crude API Gravity (PRMIX EOS)", "key": "crude_api", "min": 20, "max": 41, "step": 0.5, "default": 31.5, "unit": "°API", "decimals": 1},
            ],
            "outage_title": "Turnaround / Outage Valves (pandapipes)",
            "outage_buttons": [
                {"unit": "VPS-5", "label": "VPS-5 (325k)"},
                {"unit": "VPS-4", "label": "VPS-4 (211k)"},
                {"unit": "DCU-2", "label": "DCU-2 (95k)"},
                {"unit": "FCCU-3", "label": "FCCU-3 (90k)"},
                {"unit": "HCU-2", "label": "HCU-2 (62k)"},
                {"unit": "PAD-1", "label": "PAD-1 Export"},
            ],
            "tanks_title": f"{tank_count} OSM Tanks · Zone Ullage",
            "flow_unit": "BPCD",
            "volume_unit": "BBL",
            "zone_flow_col": "Net BPCD",
            "zone_labels": {
                "crude": "North Crude",
                "heavy_resid": "Heavy Resid",
                "intermediate": "Intermediate",
                "day_tank": "Day-Tanks",
                "export": "South Export",
            },
            "trend_series": [
                {"key": "crude_pct", "label": "Crude%", "color": "#38bdf8", "min": 0, "max": 100, "unit": "%", "decimals": 1, "chip_cls": "leg-crude"},
                {"key": "export_pct", "label": "Export%", "color": "#10b981", "min": 0, "max": 100, "unit": "%", "decimals": 1, "chip_cls": "leg-export"},
                {"key": "vps5_skin_f", "label": "Skin°F", "color": "#f97316", "min": 200, "max": 900, "unit": "°F", "decimals": 0, "chip_cls": "leg-skin"},
            ],
            "physics_title": "FMPy FMU · Steam · Warp Plume",
            "pipes_title": "pandapipes Trunks (Darcy-Weisbach)",
            "wind_anchor_unit": "FL-MAIN",
            "skid_unit_ids": list(self.skids.SKID_ORDER),
            "default_skid_unit": "VPS-5",
            "default_cue_feed": "CAM-FLARE-IR",
            "plume_color": "#f97316",
            "default_camera_pos": [70, 72, 92],
            "default_camera_target": [-6, 2, -6],
            "cyber_scenarios": CYBER_SCENARIOS,
            "chat_placeholder": "Ask about tanks, VPS-5, pipes, cameras…",
            "chat_chips": [
                {"label": "Ullage Table", "q": "Give me a markdown table of the 5 tank zones with Fill %, Net BPCD, and Horizon."},
                {"label": "Tank #42", "q": "Inspect tank 42 and compare its zone fill against the crude trunk header ΔP."},
                {"label": "12h VPS-5 What-If", "q": "Run a 12-hour what-if setting VPS-5 offline and summarize the tank ullage and heater cooldown impact in a markdown table."},
                {"label": "Flare Cam", "q": "Open the flare IR camera and summarize the current Warp plume."},
            ],
        }

    def build_openusd(self, live_state: Dict[str, Any]) -> Tuple[str, str]:
        usda = build_simready_usda(
            site_name="Motiva Port Arthur Refinery",
            center_lat=self.projection.center_lat,
            center_lon=self.projection.center_lon,
            fence_way_id=self.fence_way_id,
            units=self.units,
            tanks=self.geo.get("tanks", []),
            pipelines=self.geo.get("pipelines", []),
            edges=self.edges,
            live_state=live_state,
        )
        return usda, "motiva_port_arthur_simready.usda"

    def build_profile(self, live_state: Dict[str, Any]) -> Dict[str, Any]:
        usda, _ = self.build_openusd(live_state)
        return {
            "site_id": self.site_id,
            "site_name": self.site_name,
            "short_name": self.short_name,
            "facility_type": self.facility_type,
            "location": self.location,
            "satellite_bbox": compute_satellite_bbox(),
            "units": self.units,
            "edges": self.edges,
            "geospatial": self.geo,
            "openusd_summary": summarize_simready_usda(usda),
            "ui_schema": self.get_ui_schema(),
        }

    async def fetch_satellite_tile(self, cache_dir: Path) -> Tuple[bytes, bool]:
        return await fetch_satellite_tile(cache_dir)

    def build_history_point(self, sim_h: float, plume: Dict[str, Any]) -> Dict[str, float]:
        assert self.plant is not None
        zb = self.plant.last_zone_balances
        ht = self.last_fmu_state.get("vps5_fired_heater") or {}
        crude_pct = round(float((zb.get("crude") or {}).get("fill_pct", 58.0)), 2)
        export_pct = round(float((zb.get("export") or {}).get("fill_pct", 58.0)), 2)
        skin_f = round(float(ht.get("tube_skin_f", 740.0)), 1)
        plume_ppm = round(float(plume.get("max_conc_ppm", 0.0)), 2)
        return {
            "sim_h": round(sim_h, 3),
            "crude_pct": crude_pct,
            "export_pct": export_pct,
            "vps5_skin_f": skin_f,
            "s1": crude_pct,
            "s2": export_pct,
            "s3": skin_f,
            "plume_ppm": plume_ppm,
        }

    def _evaluate_site_ids_alerts(self, base: Dict[str, Any]) -> List[Dict[str, Any]]:
        alerts: List[Dict[str, Any]] = []
        zb = base.get("zone_balances") or {}
        util = base.get("utilities") or {}
        heater = (base.get("fmu") or {}).get("vps5_fired_heater") or {}
        plume = base.get("plume") or {}
        skin_f = float(heater.get("tube_skin_f", 745.0))
        plume_ppm = float(plume.get("max_conc_ppm", 0.0))
        flare_mscfh = float(util.get("flare_mscfh", 0.0))
        crude_fill = float((zb.get("crude") or {}).get("fill_pct", 58.0))

        if skin_f >= 815.0 or bool(heater.get("coking_alarm")):
            alerts.append(
                {
                    "id": "IDS-COKE-003",
                    "severity": "HIGH",
                    "mitre_ics": "T0836",
                    "title": f"VPS-5 Heater Tube-Skin Coking Risk ({skin_f:.1f}°F)",
                    "detail": (
                        f"Native FMU tube skin exceeded 815°F coking threshold "
                        f"(duty {heater.get('duty_mw', 0)} MW, fouling {(base.get('calibration') or {}).get('hx_fouling_factor', 0)})."
                    ),
                    "cue_feed": "CAM-VPS5-HEATER",
                    "recommended_action": "Inspect CAM-VPS5-HEATER thermogram, derate crude charge, and run Warp wp.Tape fouling recalibration.",
                }
            )

        fence_feed = next((f for f in (base.get("sensor_feeds") or {}).get("feeds", []) if f.get("id") == "SNS-H2S-FENCE"), None)
        fence_h2s = float(((fence_feed or {}).get("telemetry") or {}).get("h2s_ppm", 0.0))
        if fence_h2s >= 10.0 or plume_ppm >= 45.0:
            alerts.append(
                {
                    "id": "IDS-PLUME-004",
                    "severity": "HIGH",
                    "mitre_ics": "T0831",
                    "title": f"Hazardous Relief Plume / Fence-Line H₂S ({fence_h2s:.1f} ppm)",
                    "detail": f"FL-MAIN flaring {flare_mscfh:.0f} MSCFH; Warp 1.20 plume peak {plume_ppm:.1f} ppm ({plume.get('plume_extent_m', 0)}m).",
                    "cue_feed": "CAM-FLARE-IR",
                    "recommended_action": "Verify CAM-FLARE-IR and downwind fence-line H₂S sniffer; engage flare gas recovery and shelter downwind crews.",
                }
            )

        crude_hh = (zb.get("crude") or {}).get("hours_to_hh_90")
        if crude_fill >= 85.0 or (crude_hh is not None and float(crude_hh) <= 48.0):
            alerts.append(
                {
                    "id": "IDS-ULLAGE-005",
                    "severity": "WARN",
                    "mitre_ics": "T0826",
                    "title": f"North Crude High-High Ullage Approach ({crude_fill:.1f}%)",
                    "detail": f"Estimated {crude_hh}h until 90% HH alarm at current net accumulation.",
                    "cue_feed": "CAM-CRUDE-WALK",
                    "recommended_action": "Trim crude receipt nomination or restore downstream CDU capacity.",
                }
            )

        skid_sum = (base.get("vps5_skid") or {}).get("summary") or {}
        skid_eq = (base.get("vps5_skid") or {}).get("equipment_by_tag") or {}
        if skid_sum.get("k101_in_surge"):
            k101_m = (skid_eq.get("K-101") or {}).get("metrics") or {}
            alerts.append(
                {
                    "id": "IDS-SURGE-006",
                    "severity": "CRITICAL",
                    "mitre_ics": "T0831",
                    "title": f"VPS-5 K-101 Wet Gas Compressor IN SURGE ({skid_sum.get('k101_surge_margin_pct')}%)",
                    "detail": (
                        f"Anti-surge recycle valve FV-301 pinned closed; K-101 vibration spiked to "
                        f"{k101_m.get('vibration_rms_mm_s', 0)} mm/s RMS at discharge {k101_m.get('discharge_f', 0)}°F."
                    ),
                    "cue_feed": "CAM-VPS5-HEATER",
                    "recommended_action": "Immediately return FV-301 anti-surge valve to AUTO (100% open) and open K-101 discharge throttle.",
                }
            )
        if skid_sum.get("psv_lifted"):
            c101_m = (skid_eq.get("C-101") or {}).get("metrics") or {}
            alerts.append(
                {
                    "id": "IDS-PSV-007",
                    "severity": "CRITICAL",
                    "mitre_ics": "T0836",
                    "title": f"VPS-5 PSV-101 Lifted ({skid_sum.get('psv_relief_mscfh')} MSCFH -> FL-MAIN)",
                    "detail": (
                        f"C-101 tower overhead reached {c101_m.get('overhead_press_bar', 0)} bar (>3.40 bar set pressure); "
                        f"relief gas dumping directly into FL-MAIN flare plume."
                    ),
                    "cue_feed": "CAM-FLARE-IR",
                    "recommended_action": "Open overhead pressure control valve PV-102, return fuel valve FV-105 to AUTO, and verify CAM-FLARE-IR.",
                }
            )

        all_skids = base.get("unit_skids") or {}
        fcc_sum = (all_skids.get("FCCU-3") or {}).get("summary") or {}
        if fcc_sum.get("afterburn_alarm"):
            alerts.append(
                {
                    "id": "IDS-FCC-008",
                    "severity": "CRITICAL",
                    "mitre_ics": "T0836",
                    "title": f"FCCU-3 REG-301 Regenerator Afterburn ({fcc_sum.get('regen_temp_f')}°F)",
                    "detail": "Excess main air blower flow / low catalyst slide valve opening drove regenerator bed past 1,375°F metallurgy limit.",
                    "cue_feed": "CAM-FLARE-IR",
                    "recommended_action": "Reduce K-301 Main Air Blower flow and open SV-301 catalyst slide valve to restore heat balance.",
                }
            )
        hcu_sum = (all_skids.get("HCU-2") or {}).get("summary") or {}
        if hcu_sum.get("rx_runaway"):
            alerts.append(
                {
                    "id": "IDS-HCU-009",
                    "severity": "CRITICAL",
                    "mitre_ics": "T0831",
                    "title": f"HCU-2 R-401 Exothermic Reactor Runaway ({hcu_sum.get('rx_temp_f')}°F @ {hcu_sum.get('rx_press_bar')} bar)",
                    "detail": "H2 quench valve TV-401 pinned closed while high-pressure hydrocracking continues; bed temperature exceeded 825°F runaway threshold.",
                    "cue_feed": "CAM-FLARE-IR",
                    "recommended_action": "Immediately open TV-401 H2 quench (AUTO) or actuate SIS BDV-401 emergency depressurizing blowdown to FL-MAIN.",
                }
            )
        dcu_sum = (all_skids.get("DCU-2") or {}).get("summary") or {}
        if dcu_sum.get("foamover_alarm"):
            alerts.append(
                {
                    "id": "IDS-DCU-010",
                    "severity": "HIGH",
                    "mitre_ics": "T0836",
                    "title": f"DCU-2 Coke Drum Foamover Risk ({dcu_sum.get('drum_bar')} bar)",
                    "detail": "Antifoam disabled or drum overhead valve PV-202 throttled, risking heavy coke-foam carryover into combination tower C-201.",
                    "cue_feed": "CAM-FLARE-IR",
                    "recommended_action": "Restore antifoam injection, open PV-202 overhead valve, and reduce H-201 coker heater fuel gas.",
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
                "active_wind_mph": wind_override_mph if wind_override_mph is not None else self.weather.get("wind_mph", 10.0),
                "active_wind_dir_deg": wind_override_dir_deg if wind_override_dir_deg is not None else self.weather.get("wind_dir_deg", 155.0),
            },
            **snap,
            "fmu": self.last_fmu_state,
            "plume": plume,
            "physicsnemo": physicsnemo,
            "history": history,
        }
        total_relief = float(self.skids.total_relief_flare_mscfh())
        if flare_override_mscfh is not None or total_relief > 0.0:
            base_fl = (
                float(flare_override_mscfh)
                if flare_override_mscfh is not None
                else float(base["utilities"].get("flare_mscfh", 14.0))
            )
            base["utilities"] = {
                **base["utilities"],
                "flare_mscfh": round(base_fl + total_relief, 1),
            }

        base["vps5_skid"] = self.skids.last_snapshots.get("VPS-5") or self.vps5_skid.last_snapshot
        base["unit_skids"] = self.skids.last_snapshots
        base["sensor_feeds"] = build_spatial_feeds(self.units, self.geo.get("tanks", []), base)
        base["site_ids_alerts"] = self._evaluate_site_ids_alerts(base)

        eos = base.get("thermo") or {}
        ht = (base.get("fmu") or {}).get("vps5_fired_heater") or {}
        stm = base.get("steam") or {}
        ut = base.get("utilities") or {}
        zb = base.get("zone_balances") or {}

        base["ui_cards"] = {
            "eos_cards": [
                {"k": "Density (API/EOS)", "v": f"{eos.get('rho_api_kg_m3', 868)} kg/m³"},
                {"k": "Viscosity / Cp", "v": f"{eos.get('cp_j_kg_k', 2150)} J/kg·K"},
                {"k": "CDU Flash VF", "v": f"{(float(eos.get('cdu_flash_vapor_frac', 0.0)) * 100.0):.1f}%"},
                {"k": "Crude Sulfur", "v": f"{eos.get('sulfur_wt_pct', 1.4)}% wt"},
            ],
            "physics_cards": [
                {"k": "VPS-5 Coil / Skin", "v": f"{ht.get('coil_out_f', 684)}°F / {ht.get('tube_skin_f', 745)}°F"},
                {"k": "VPS-5 Fired Duty", "v": f"{ht.get('duty_mw', 0)} MW"},
                {"k": "600# Steam (IAPWS)", "v": f"{stm.get('enthalpy_kj_kg', 3310)} kJ/kg"},
                {"k": "Mass Closure Err", "v": f"{ut.get('mass_closure_err_pct', 0)}%"},
                {"k": f"Warp Plume ({plume.get('device', 'cpu')})", "v": f"{plume.get('max_conc_ppm', 0)} ppm · {plume.get('plume_extent_m', 0)}m"},
                {"k": "Warp Kernel", "v": f"{plume.get('kernel_us', 0)} µs"},
            ],
        }
        base["control_values"] = {
            "crude_receipt_bpcd": self.plant.crude_receipt_bpcd,
            "crude_charge_bpcd": self.plant.crude_charge_bpcd,
            "export_demand_bpcd": self.plant.export_demand_bpcd,
            "crude_api": self.plant.crude_api,
        }
        base["ot_manifest"] = {
            "site_id": self.site_id,
            "opcua_object_name": "MotivaPortArthur",
            "coil_unit_map": ["VPS-5", "VPS-4", "DCU-2", "FCCU-3", "HCU-2", "PAD-1"],
            "primary_fdi_tag": "CrudeZoneFillPct",
            "primary_fdi_cue_feed": "CAM-CRUDE-WALK",
            "primary_trip_cue_map": {"VPS-5": "CAM-VPS5-HEATER", "default": "CAM-PAD1-RACK"},
            "primary_rate_control": "crude_charge_bpcd",
            "primary_quality_control": "crude_api",
            "primary_unit_id": "VPS-5",
            "secondary_unit_id": "PAD-1",
            "registers": {
                "SimTimeSec": float(clock_dict.get("sim_time_s", 0.0)),
                "SimSpeed": float(clock_dict.get("sim_speed", 0.0)),
                "CrudeChargeBPCD": float(ut.get("crude_charge_bpcd", 0.0)),
                "CrudeAPI": float(ut.get("crude_api", 31.5)),
                "CrudeRhoKgM3": float(ut.get("crude_rho_kg_m3", 868.0)),
                "CogenMW": float(ut.get("cogen_mw", 0.0)),
                "SteamEnthalpyKJkg": float(ut.get("steam_enthalpy_kj_kg", 3300.0)),
                "FlareMSCFH": float(ut.get("flare_mscfh", 0.0)),
                "CrudeZoneFillPct": float((zb.get("crude") or {}).get("fill_pct", 58.0)),
                "ExportZoneFillPct": float((zb.get("export") or {}).get("fill_pct", 58.0)),
                "VPS5CoilOutF": float(ht.get("coil_out_f", 684.0)),
                "VPS5TubeSkinF": float(ht.get("tube_skin_f", 745.0)),
                "PlumeMaxPPM": float(plume.get("max_conc_ppm", 0.0)),
                "MassClosureErrPct": float(ut.get("mass_closure_err_pct", 0.0)),
            },
        }
        base["cyber_lab"] = {
            "active_drill": active_cyber_drill,
            "ids": cyber_ids.get("ids") or {},
            "audit_count": (cyber_ids.get("audit") or {}).get("count", 0),
            "audit_recent": (cyber_ids.get("audit") or {}).get("events", [])[-6:],
            "scenarios": CYBER_SCENARIOS,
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
        uid = unit_id.strip().upper()
        return self.skids.last_snapshots.get(uid)

    def apply_skid_controls(self, unit_id: str, patch: Dict[str, Any]) -> bool:
        uid = unit_id.strip().upper()
        if uid == "VPS-5":
            if patch.get("reset"):
                self.vps5_skid.reset()
            if patch.get("p101a_speed_pct") is not None:
                self.vps5_skid.p101a_speed_pct = max(0.0, min(115.0, float(patch["p101a_speed_pct"])))
            if patch.get("p101b_running") is not None:
                self.vps5_skid.p101b_running = bool(patch["p101b_running"])
            if patch.get("xv101_open") is not None:
                self.vps5_skid.xv101_open = bool(patch["xv101_open"])
            if patch.get("fv101_pos_pct") is not None:
                self.vps5_skid.fv101_pos_pct = max(0.0, min(100.0, float(patch["fv101_pos_pct"])))
            if patch.get("e102_fouling_rf") is not None:
                self.vps5_skid.e102_fouling_rf = max(0.0, min(0.004, float(patch["e102_fouling_rf"])))
            if patch.get("fv105_auto") is not None:
                self.vps5_skid.fv105_auto = bool(patch["fv105_auto"])
            if patch.get("fv105_pos_pct") is not None:
                self.vps5_skid.fv105_pos_pct = max(0.0, min(100.0, float(patch["fv105_pos_pct"])))
                if patch.get("fv105_auto") is None:
                    self.vps5_skid.fv105_auto = False
            if patch.get("pv102_pos_pct") is not None:
                self.vps5_skid.pv102_pos_pct = max(2.0, min(100.0, float(patch["pv102_pos_pct"])))
            if patch.get("fv301_auto") is not None:
                self.vps5_skid.fv301_auto = bool(patch["fv301_auto"])
            if patch.get("fv301_pos_pct") is not None:
                self.vps5_skid.fv301_pos_pct = max(0.0, min(100.0, float(patch["fv301_pos_pct"])))
                if patch.get("fv301_auto") is None:
                    self.vps5_skid.fv301_auto = False
            if patch.get("k101_discharge_throttle_pct") is not None:
                self.vps5_skid.k101_discharge_throttle_pct = max(15.0, min(100.0, float(patch["k101_discharge_throttle_pct"])))
            return True
        return self.skids.apply_patch(uid, patch)

    def get_cyber_scenarios(self) -> List[Dict[str, Any]]:
        return CYBER_SCENARIOS

    async def execute_cyber_scenario(
        self,
        scenario_id: str,
        *,
        step_fn: Callable[[float, int, bool], Awaitable[None]],
        set_overrides_fn: Callable[[Optional[float], Optional[float], Optional[float]], None],
    ) -> Dict[str, Any]:
        assert self.plant is not None
        meta = get_scenario_meta(scenario_id)
        if not meta:
            raise ValueError(f"Unknown scenario_id '{scenario_id}'")
        sid = meta["id"]

        if sid == "modbus_vps5_trip":
            await send_modbus_coil(0, False)
            await asyncio.sleep(0.75)
            if "VPS-5" not in self.plant.offline_units:
                self.plant.offline_units.add("VPS-5")
            await step_fn(4.0 * 3600.0, 12, True)

        elif sid == "tank_fdi_spoof":
            baseline_fill = round(float((self.plant.last_zone_balances.get("crude") or {}).get("fill_pct", 57.1)), 2)
            await set_ot_spoof(
                active=True,
                tag="CrudeZoneFillPct",
                spoofed_value=baseline_fill,
                label=f"Stuxnet-Style Tank Level Freeze at {baseline_fill}% (HR40009 / OPC-UA)",
                mitre_ics="T0856 / T0831",
            )
            self.plant.crude_receipt_bpcd = 720000.0
            self.plant.crude_charge_bpcd = 380000.0
            await step_fn(18.0 * 3600.0, 24, True)

        elif sid == "heater_coking_ramp":
            self.plant.hx_fouling_factor = 0.65
            self.plant.crude_charge_bpcd = 705000.0
            await step_fn(2.0 * 3600.0, 10, True)

        elif sid == "hurricane_flare_plume":
            set_overrides_fn(26.0, 95.0, 220.0)
            await step_fn(900.0, 6, True)

        elif sid == "k101_surge_attack":
            self.vps5_skid.fv301_auto = False
            self.vps5_skid.fv301_pos_pct = 0.0
            self.vps5_skid.k101_discharge_throttle_pct = 32.0
            await step_fn(300.0, 4, True)

        elif sid == "psv_overpressure":
            self.vps5_skid.pv102_pos_pct = 8.0
            self.vps5_skid.fv105_auto = False
            self.vps5_skid.fv105_pos_pct = 92.0
            await step_fn(600.0, 6, True)

        return meta

    async def restore_after_containment(self) -> None:
        if self.plant and "VPS-5" in self.plant.offline_units:
            try:
                await send_modbus_coil(0, True)
                await asyncio.sleep(0.4)
            except Exception:
                pass
