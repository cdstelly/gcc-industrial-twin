"""
Gulf Coast Regional Fleet Command & Multi-Site Disruption Orchestrator (`fleet_manager.py`).

Aggregates live telemetry across all registered `SitePack` facilities (Motiva Port Arthur
Refinery, Cheniere Sabine Pass LNG Terminal, BASF Geismar Verbund Complex) and executes
synchronized regional multi-site disruptions (Hurricane Landfall, Interstate Pipeline Cut,
Coordinated ICS Cyber Campaign, Heat Dome & Grid Brownout).
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from core.ais_tracker import ais_tracker
from core.live_signals import fetch_corridor_live_summary, Optional


FLEET_CORRIDORS: List[Dict[str, Any]] = [
    {
        "id": "corridor_sabine_neches",
        "from_site": "motiva_port_arthur",
        "to_site": "sabine_pass_lng",
        "label": "Sabine-Neches Waterway",
        "distance_km": 28,
        "commodities": "Marine Export Channel · Feed Gas",
        "color": "#38bdf8",
    },
    {
        "id": "corridor_bayou_bridge_w",
        "from_site": "motiva_port_arthur",
        "to_site": "lake_charles_cracker",
        "label": "Bayou Bridge Ph1 & Ethane",
        "distance_km": 78,
        "commodities": "24-in Crude · Mont Belvieu Ethane",
        "color": "#f59e0b",
    },
    {
        "id": "corridor_tx_la_gas",
        "from_site": "lake_charles_cracker",
        "to_site": "exxon_baton_rouge",
        "label": "Gulf Coast Ethylene & Crude Spine",
        "distance_km": 205,
        "commodities": "Merchant Ethylene · Colonial/Refinery Feed",
        "color": "#a855f7",
    },
    {
        "id": "corridor_br_geismar",
        "from_site": "exxon_baton_rouge",
        "to_site": "basf_geismar",
        "label": "Mississippi River Corridor North",
        "distance_km": 34,
        "commodities": "River Barges · Chemical & Fuel Pipelines",
        "color": "#38bdf8",
    },
    {
        "id": "corridor_geismar_link",
        "from_site": "basf_geismar",
        "to_site": "shell_geismar",
        "label": "Geismar Hwy 75 Spine",
        "distance_km": 3,
        "commodities": "Ethylene · Steam · Industrial Gas",
        "color": "#f97316",
    },
    {
        "id": "corridor_giww_barge",
        "from_site": "lake_charles_cracker",
        "to_site": "st_james_crude_hub",
        "label": "Bayou Bridge 24-in Crude Mainline",
        "distance_km": 240,
        "commodities": "480k bpd Crude · GIWW Barges",
        "color": "#10b981",
    },
    {
        "id": "corridor_mississippi",
        "from_site": "shell_geismar",
        "to_site": "st_james_crude_hub",
        "label": "Mississippi River Corridor South",
        "distance_km": 24,
        "commodities": "Deepwater Tankers & Chemical Barges",
        "color": "#22d3ee",
    },
]


FLEET_SCENARIOS: List[Dict[str, Any]] = [
    {
        "id": "fleet_cat3_hurricane",
        "name": "Category 3 Gulf Hurricane Landfall",
        "short_label": "🌀 Cat-3 Hurricane",
        "category": "Weather / Marine",
        "severity": "CRITICAL",
        "summary": (
            "Sustained 115–118 mph ESE coastal winds hit Port Arthur & Sabine Pass (95–108 mph inland at Lake Charles, Geismar & St. James). "
            "All marine berths, tanker docks & river barge docks shut in while inland process units run down, compressing tank ullage across all 5 facilities."
        ),
        "briefing_prompt": (
            "A Category 3 Gulf Hurricane just hit Texas & Louisiana! Call `compare_sites` to inspect all 5 Gulf Coast facilities "
            "and produce an executive Markdown Fleet Risk & Ullage Briefing highlighting which site hits High-High tank ullage first."
        ),
    },
    {
        "id": "fleet_pipeline_cut",
        "name": "Interstate Gas & Ethylene Pipeline Cut",
        "short_label": "⛽ Pipeline Cut",
        "category": "Supply Chain",
        "severity": "HIGH",
        "summary": (
            "Simultaneous Gulf Coast interstate gas, ethane & Bayou Bridge crude pipeline rupture curtails Sabine Pass to 1,800 MMscfd, "
            "Lake Charles Cracker to 115 t/h, BASF Geismar to 16 t/h + Syngas offline, St. James Bayou Bridge offline, and Motiva to 420k BPCD."
        ),
        "briefing_prompt": (
            "An interstate Gulf Coast gas, ethane & crude pipeline cut just hit our 5 facilities! Call `compare_sites` "
            "and deliver a concise Markdown Supply-Chain Impact Table across all 5 sites."
        ),
    },
    {
        "id": "fleet_coordinated_cyber",
        "name": "Coordinated Gulf Coast ICS Cyber Campaign",
        "short_label": "⚡ Coordinated ICS",
        "category": "Cyber-Physical",
        "severity": "CRITICAL",
        "summary": (
            "Synchronized nation-state OT campaign across all 5 facilities: Motiva VPS-5 K-101 surge, Sabine Pass BERTH-1 SIL-3 ESD bypass, "
            "Lake Charles Cracker FMU tube creep (>1,075°C), BASF PHOSGENE-1 toxic Cl₂ scrubber breach, and St. James LOCAP-48 water-hammer (>76 bar MAOP)."
        ),
        "briefing_prompt": (
            "CRITICAL: Coordinated OT cyber campaign across all 5 Gulf Coast facilities! Call `compare_sites`, "
            "rank all 5 sites by immediate life-safety & physical risk in a Markdown table, and recommend prioritized SOC containment order."
        ),
    },
    {
        "id": "fleet_heat_dome",
        "name": "Gulf Coast 106°F Heat Dome & Grid Trip",
        "short_label": "🌡 Heat Dome + Trip",
        "category": "Utilities / Grid",
        "severity": "CRITICAL",
        "summary": (
            "41 °C (106 °F) regional heat dome strains all 5 facilities: BASF cogen trip & EO_Reactor.fmu heat-up, Sabine Pass BOG rollover, "
            "Lake Charles C2-Splitter refrig trip, St. James marine VRU trip, and elevated Motiva exchanger fouling."
        ),
        "briefing_prompt": (
            "A 106°F Gulf Coast Heat Dome & utility trip is straining all 5 facilities! Call `compare_sites` "
            "and give a concise Markdown thermal/utility triage across the corridor."
        ),
    },
]


def _severity_rank(sev: str) -> int:
    s = (sev or "").upper()
    if s == "CRITICAL":
        return 3
    if s == "HIGH":
        return 2
    if s in ("WARN", "WARNING", "ELEVATED"):
        return 1
    return 0


def _compute_min_horizon(zone_balances: Dict[str, Any]) -> Dict[str, Any]:
    best_h: Optional[float] = None
    best_type: Optional[str] = None
    best_zone: Optional[str] = None
    for zkey, zb in (zone_balances or {}).items():
        hh = zb.get("hours_to_hh_90")
        ll = zb.get("hours_to_ll_15")
        if hh is not None and (best_h is None or float(hh) < best_h):
            best_h = float(hh)
            best_type = "HH 90%"
            best_zone = zb.get("label") or zkey
        if ll is not None and (best_h is None or float(ll) < best_h):
            best_h = float(ll)
            best_type = "LL 15%"
            best_zone = zb.get("label") or zkey
    return {
        "hours": round(best_h, 1) if best_h is not None else None,
        "bound": best_type,
        "zone": best_zone,
    }


def _site_headline_metrics(site_id: str, st: Dict[str, Any]) -> Dict[str, Any]:
    ut = st.get("utilities") or {}
    fmu = st.get("fmu") or {}
    skids = st.get("unit_skids") or {}

    if site_id == "motiva_port_arthur":
        heater = fmu.get("vps5_fired_heater") or {}
        return {
            "primary_kpi_label": "Crude Charge",
            "primary_kpi_value": f"{int(ut.get('crude_charge_bpcd', 620000)):,} BPCD",
            "secondary_kpi_label": "VPS-5 FMU Skin",
            "secondary_kpi_value": f"{heater.get('tube_skin_f', 750)} °F",
            "accent_color": "#f59e0b",
        }
    if site_id == "sabine_pass_lng":
        tr1 = (skids.get("TRAIN-1") or {}).get("summary") or {}
        bog = (skids.get("BOG-1") or {}).get("summary") or {}
        return {
            "primary_kpi_label": "LNG Output",
            "primary_kpi_value": f"{ut.get('lng_production_mtpa', 28.0)} MTPA · {float(ut.get('feed_gas_mmscfd') or 4400)/1000:.1f} Bcfd",
            "secondary_kpi_label": "MCHE / Tank P",
            "secondary_kpi_value": f"{tr1.get('mche_out_c', -161)}°C · {bog.get('tank_press_bar', 1.16)}b",
            "accent_color": "#22d3ee",
        }
    if site_id == "basf_geismar":
        eo = fmu.get("eo_reactor") or (skids.get("EO-EG-1") or {}).get("summary") or {}
        ph = (skids.get("PHOSGENE-1") or {}).get("summary") or {}
        return {
            "primary_kpi_label": "Verbund Output",
            "primary_kpi_value": f"{ut.get('total_verbund_prod_th', 160.0)} t/h · MDI {ut.get('mdi_prod_th', 68.5)}",
            "secondary_kpi_label": "EO FMU / Cl₂",
            "secondary_kpi_value": f"{eo.get('reactor_temp_c', 241)}°C · {ph.get('cl2_ppm', 0.04)} ppm",
            "accent_color": "#84cc16",
        }
    if site_id == "st_james_crude_hub":
        loc = (skids.get("LOCAP-48") or {}).get("summary") or {}
        cap = (skids.get("CAPLINE-PS") or {}).get("summary") or {}
        return {
            "primary_kpi_label": "Hub Receipt",
            "primary_kpi_value": f"{float(ut.get('total_receipt_bpcd') or 1900000)/1_000_000:.2f} MMBPD",
            "secondary_kpi_label": "LOCAP P / RTTM",
            "secondary_kpi_value": f"{loc.get('peak_press_bar', 44)} bar · Δ{int(cap.get('leak_bpcd', 0)):,}",
            "accent_color": "#10b981",
        }
    if site_id == "lake_charles_cracker":
        cr = fmu.get("cracker_furnace") or (skids.get("CRACKER-FURN") or {}).get("summary") or {}
        ld = (skids.get("LDPE-1") or {}).get("summary") or {}
        return {
            "primary_kpi_label": "Ethylene Output",
            "primary_kpi_value": f"{ut.get('ethylene_mtyr', 1.54)} Mt/yr · {ut.get('ethylene_prod_th', 176)} t/h",
            "secondary_kpi_label": "FMU TMT / LDPE",
            "secondary_kpi_value": f"{cr.get('tmt_c', 982)}°C · {int(ld.get('press_bar', 2600)):,}b",
            "accent_color": "#c084fc",
        }
    if site_id == "shell_geismar":
        ao = (skids.get("SHOP-AO4") or {}).get("summary") or {}
        eo = fmu.get("eo_reactor") or {}
        return {
            "primary_kpi_label": "SHOP Alpha Olefins",
            "primary_kpi_value": f"{ut.get('shop_mtyr', 1.35)} Mt/yr · {ut.get('shop_lao_th', 155)} t/h",
            "secondary_kpi_label": "AO-4 / EO FMU",
            "secondary_kpi_value": f"{ao.get('rx_temp_c', 96)}°C · {eo.get('reactor_temp_c', 241)}°C",
            "accent_color": "#f97316",
        }
    if site_id == "exxon_baton_rouge":
        p7 = fmu.get("psla7_fired_heater") or {}
        fcc = (skids.get("PCLA-3") or {}).get("summary") or {}
        return {
            "primary_kpi_label": "Crude Charge",
            "primary_kpi_value": f"{int(ut.get('crude_charge_bpcd', 523500)):,} BPCD",
            "secondary_kpi_label": "PSLA-7 / PCLA-3",
            "secondary_kpi_value": f"{p7.get('tube_skin_f', 745)}°F · {fcc.get('regen_temp_c', 704)}°C",
            "accent_color": "#ef4444",
        }
    return {
        "primary_kpi_label": "Throughput",
        "primary_kpi_value": "Nominal",
        "secondary_kpi_label": "Status",
        "secondary_kpi_value": "Online",
        "accent_color": "#38bdf8",
    }


async def build_fleet_overview(rt: Any, cache_dir: Path) -> Dict[str, Any]:
    """Assemble live regional Gulf Coast Fleet overview across all registered SitePacks."""
    sites_out: List[Dict[str, Any]] = []
    total_units = 0
    total_offline = 0
    total_tanks = 0
    total_skids = 0
    total_assets = 0
    total_cogen_mw = 0.0
    total_alerts = 0
    highest_sev = "OK"

    for meta in rt.registry.list_sites():
        sid = meta["site_id"]
        site, st = await rt.get_site_snapshot(sid)
        skids_b = site.list_skids()
        skid_alarms = sum(int((s.get("summary") or {}).get("alarm_count", 0)) for s in (skids_b.get("skids") or {}).values())
        ot_alerts = list((st.get("cyber_lab") or {}).get("ids", {}).get("alerts") or [])
        if sid == rt.registry.active_site_id and getattr(rt, "last_cyber_ids", None):
            ot_alerts.extend((rt.last_cyber_ids or {}).get("alerts") or [])
        site_alerts = st.get("site_ids_alerts") or []
        seen_ids = set()
        ids_alerts = []
        for a in list(site_alerts) + list(ot_alerts):
            aid = a.get("id") or a.get("title")
            if aid not in seen_ids:
                seen_ids.add(aid)
                ids_alerts.append(a)
        site_sev = "OK"
        for a in ids_alerts:
            if _severity_rank(a.get("severity", "OK")) > _severity_rank(site_sev):
                site_sev = str(a.get("severity", "HIGH")).upper()
        if site_sev == "OK" and (skid_alarms > 0 or len(st.get("offline_units") or []) > 0):
            site_sev = "ELEVATED"

        if _severity_rank(site_sev) > _severity_rank(highest_sev):
            highest_sev = site_sev

        ut = st.get("utilities") or {}
        weather = st.get("weather") or {}
        plume = st.get("plume") or {}
        zb = st.get("zone_balances") or {}
        min_hor = _compute_min_horizon(zb)
        headline = _site_headline_metrics(sid, st)

        unit_count = len(site.units)
        offline_units = list(st.get("offline_units") or [])
        tank_count = len(site.geo.get("tanks", []))
        skid_count = int(skids_b.get("count", 0))
        asset_count = int(skids_b.get("total_assets", 0))
        cogen_mw = float(ut.get("cogen_mw", 0.0))

        total_units += unit_count
        total_offline += len(offline_units)
        total_tanks += tank_count
        total_skids += skid_count
        total_assets += asset_count
        total_cogen_mw += cogen_mw
        total_alerts += len(ids_alerts)

        sites_out.append(
            {
                "site_id": sid,
                "site_name": site.site_name,
                "short_name": site.short_name,
                "facility_type": site.facility_type,
                "location": site.location,
                "lat": site.projection.center_lat,
                "lon": site.projection.center_lon,
                "active_in_hud": sid == rt.registry.active_site_id,
                "status": site_sev,
                "flow_unit": st.get("flow_unit", "BPCD"),
                "volume_unit": st.get("volume_unit", "bbl"),
                "unit_count": unit_count,
                "offline_units": offline_units,
                "tank_count": tank_count,
                "skid_count": skid_count,
                "skid_total_assets": asset_count,
                "skid_alarm_count": skid_alarms,
                "ids_alert_count": len(ids_alerts),
                "top_alert": ids_alerts[0] if ids_alerts else None,
                "alerts": ids_alerts[:4],
                "cogen_mw": round(cogen_mw, 1),
                "flare_mscfh": round(float(ut.get("flare_mscfh", 0.0)), 1),
                "mass_closure_err_pct": float(ut.get("mass_closure_err_pct", 0.0)),
                "min_horizon": min_hor,
                "zone_balances": zb,
                "zone_labels": (site.get_ui_schema() or {}).get("zone_labels") or {},
                "wind_mph": round(float(weather.get("active_wind_mph", weather.get("wind_mph", 10.0))), 1),
                "wind_dir_deg": round(float(weather.get("active_wind_dir_deg", weather.get("wind_dir_deg", 155.0))), 0),
                "ambient_temp_c": round(float(weather.get("ambient_temp_k", 296.0)) - 273.15, 1),
                "plume_max_ppm": round(float(plume.get("max_conc_ppm", 0.0)), 1),
                "plume_species": plume.get("species", "Process Vent"),
                "plume_color_hex": plume.get("color_hex", "#f97316"),
                "mcp_endpoint": f"/sites/{sid}/mcp",
                **headline,
            }
        )

    corridor_live = await fetch_corridor_live_summary()
    ais_corridor = ais_tracker.get_corridor_snapshot(limit=80)
    corridor_live["ais_vessels_total"] = ais_corridor.get("total_vessels", 0)
    corridor_live["ais_live"] = ais_corridor.get("live", False)
    return {
        "active_site_id": rt.registry.active_site_id,
        "site_count": len(sites_out),
        "fleet_mcp_endpoint": "/mcp",
        "active_event": rt.active_fleet_event,
        "scenarios": FLEET_SCENARIOS,
        "corridors": FLEET_CORRIDORS,
        "corridor_live_signals": corridor_live,
        "ais_corridor": ais_corridor,
        "totals": {
            "facilities": len(sites_out),
            "units": total_units,
            "offline_units": total_offline,
            "tanks": total_tanks,
            "skids": total_skids,
            "skid_assets": total_assets,
            "cogen_mw": round(total_cogen_mw, 1),
            "ids_alerts": total_alerts,
            "highest_severity": highest_sev,
        },
        "sites": sites_out,
    }


async def execute_fleet_scenario(rt: Any, cache_dir: Path, scenario_id: str) -> Dict[str, Any]:
    """Execute a synchronized Gulf Coast regional disruption across all 3 facilities."""
    meta = next((s for s in FLEET_SCENARIOS if s["id"] == scenario_id.strip()), None)
    if not meta:
        raise ValueError(f"Unknown fleet scenario_id '{scenario_id}'. Valid: {[s['id'] for s in FLEET_SCENARIOS]}")

    # Ensure all sites are initialized first
    sites_map: Dict[str, Any] = {}
    for spec in rt.registry.list_sites():
        sid = spec["site_id"]
        sites_map[sid] = await rt.registry.ensure_initialized(sid, cache_dir)

    async with rt.lock:
        # Start from clean baseline across all sites so scenario effects are deterministic
        for sid, s in sites_map.items():
            s.reset()
        rt.site_overrides.clear()
        rt.active_cyber_drill = None

        motiva = sites_map.get("motiva_port_arthur")
        sabine = sites_map.get("sabine_pass_lng")
        cracker = sites_map.get("lake_charles_cracker")
        basf = sites_map.get("basf_geismar")
        stjames = sites_map.get("st_james_crude_hub")
        shell = sites_map.get("shell_geismar")
        exxon = sites_map.get("exxon_baton_rouge")

        if scenario_id == "fleet_cat3_hurricane":
            if motiva:
                motiva.apply_controls({"set_unit_offline": {"PAD-1": True, "VPS-4": True}, "crude_charge_bpcd": 540000, "export_demand_bpcd": 150000})
                rt.site_overrides["motiva_port_arthur"] = {"wind_mph": 115.0, "wind_dir_deg": 120.0, "flare_mscfh": 110.0}
                motiva.step(8.0 * 3600.0, 12, 8.0 * 3600.0, 115.0, 120.0, 110.0)
            if sabine:
                sabine.apply_controls({"set_unit_offline": {"BERTH-1": True, "BERTH-2": True}, "berth_loading_m3h": 0.0})
                rt.site_overrides["sabine_pass_lng"] = {"wind_mph": 118.0, "wind_dir_deg": 115.0, "flare_mscfh": 95.0}
                sabine.step(8.0 * 3600.0, 12, 8.0 * 3600.0, 118.0, 115.0, 95.0)
            if cracker:
                cracker.apply_controls({"set_unit_offline": {"RAIL-EXPORT-LC": True}, "ethane_feed_th": 155.0})
                rt.site_overrides["lake_charles_cracker"] = {"wind_mph": 108.0, "wind_dir_deg": 125.0, "flare_mscfh": 85.0}
                cracker.step(8.0 * 3600.0, 12, 8.0 * 3600.0, 108.0, 125.0, 85.0)
            if basf:
                basf.apply_controls({"set_unit_offline": {"BARGE-DOCK": True}, "barge_rail_export_th": 45.0})
                rt.site_overrides["basf_geismar"] = {"wind_mph": 95.0, "wind_dir_deg": 130.0, "flare_mscfh": 75.0}
                basf.step(8.0 * 3600.0, 12, 8.0 * 3600.0, 95.0, 130.0, 75.0)
            if stjames:
                stjames.apply_controls({"set_unit_offline": {"DOCK-PLAINS": True, "DOCK-NUSTAR-1": True}, "marine_dispatch_bpcd": 600000})
                rt.site_overrides["st_james_crude_hub"] = {"wind_mph": 98.0, "wind_dir_deg": 135.0, "flare_mscfh": 65.0}
                stjames.step(8.0 * 3600.0, 12, 8.0 * 3600.0, 98.0, 135.0, 65.0)
            if shell:
                shell.apply_controls({"set_unit_offline": {"DOCK-SHELL": True}, "barge_rail_export_th": 60.0})
                rt.site_overrides["shell_geismar"] = {"wind_mph": 95.0, "wind_dir_deg": 132.0, "flare_mscfh": 72.0}
                shell.step(8.0 * 3600.0, 12, 8.0 * 3600.0, 95.0, 132.0, 72.0)
            if exxon:
                exxon.apply_controls({"set_unit_offline": {"DOCK-XOM": True}, "colonial_export_bpcd": 220000})
                rt.site_overrides["exxon_baton_rouge"] = {"wind_mph": 88.0, "wind_dir_deg": 138.0, "flare_mscfh": 82.0}
                exxon.step(8.0 * 3600.0, 12, 8.0 * 3600.0, 88.0, 138.0, 82.0)

        elif scenario_id == "fleet_pipeline_cut":
            if motiva:
                motiva.apply_controls({"crude_charge_bpcd": 420000})
                motiva.step(6.0 * 3600.0, 10, 6.0 * 3600.0, None, None, None)
            if sabine:
                sabine.apply_controls({"feed_gas_mmscfd": 1800.0, "set_offline": "TRAIN-5"})
                sabine.step(6.0 * 3600.0, 10, 6.0 * 3600.0, None, None, None)
            if cracker:
                cracker.apply_controls({"ethane_feed_th": 115.0, "set_offline": "LDPE-1"})
                cracker.step(6.0 * 3600.0, 10, 6.0 * 3600.0, None, None, None)
            if basf:
                basf.apply_controls({"ethylene_feed_th": 16.0, "set_offline": "SYNGAS-AL"})
                basf.step(6.0 * 3600.0, 10, 6.0 * 3600.0, None, None, None)
            if stjames:
                stjames.apply_controls({"set_offline": "BAYOU-BRIDGE", "bayou_bridge_bpcd": 0.0})
                stjames.step(6.0 * 3600.0, 10, 6.0 * 3600.0, None, None, None)
            if shell:
                shell.apply_controls({"ethylene_feed_th": 110.0, "set_unit_offline": {"SHOP-AO3": True}})
                shell.step(6.0 * 3600.0, 10, 6.0 * 3600.0, None, None, None)
            if exxon:
                exxon.apply_controls({"refinery_charge_bpcd": 360000, "set_unit_offline": {"COLONIAL-OUT": True}})
                exxon.step(6.0 * 3600.0, 10, 6.0 * 3600.0, None, None, None)

        elif scenario_id == "fleet_coordinated_cyber":
            if motiva:
                motiva.apply_skid_controls(
                    "VPS-5",
                    {
                        "fv301_auto": False,
                        "fv301_pos_pct": 0.0,
                        "k101_discharge_throttle_pct": 20.0,
                        "pv102_pos_pct": 12.0,
                        "e102_fouling_rf": 0.0032,
                    },
                )
                rt.site_overrides["motiva_port_arthur"] = {"wind_mph": 14.0, "wind_dir_deg": 150.0, "flare_mscfh": 135.0}
                motiva.step(900.0, 6, 900.0, 14.0, 150.0, 135.0)
            if sabine:
                sabine.apply_skid_controls("BERTH-1", {"esd701_armed": False, "surge_hammer_bar": 4.8, "fv701_pos_pct": 96.0})
                rt.site_overrides["sabine_pass_lng"] = {"wind_mph": 16.0, "wind_dir_deg": 160.0, "flare_mscfh": 90.0}
                sabine.step(600.0, 6, 600.0, 16.0, 160.0, 90.0)
            if cracker:
                cracker.apply_skid_controls("CRACKER-FURN", {"fv1401_steam_ratio": 0.12, "fv1402_cot_sp_c": 892.0, "coke_factor": 0.45})
                rt.site_overrides["lake_charles_cracker"] = {"wind_mph": 12.0, "wind_dir_deg": 155.0, "flare_mscfh": 140.0}
                cracker.step(360.0, 10, 360.0, 12.0, 155.0, 140.0)
            if basf:
                basf.apply_skid_controls("PHOSGENE-1", {"p901a_naoh_running": False, "p901b_naoh_standby": False, "scrubber_leak_active": True})
                rt.site_overrides["basf_geismar"] = {"wind_mph": 11.0, "wind_dir_deg": 145.0, "flare_mscfh": 120.0}
                basf.step(480.0, 8, 480.0, 11.0, 145.0, 120.0)
            if stjames:
                stjames.apply_skid_controls("LOCAP-48", {"surge_relief_auto": False, "rapid_slam_active": True, "mov1101_pos_pct": 8.0, "p1101_speed_pct": 104.0})
                rt.site_overrides["st_james_crude_hub"] = {"wind_mph": 11.0, "wind_dir_deg": 150.0, "flare_mscfh": 95.0}
                stjames.step(300.0, 6, 300.0, 11.0, 150.0, 95.0)
            if shell:
                shell.apply_skid_controls("SHOP-AO4", {"exotherm_fault": True, "cw_flow_pct": 32.0, "k401_recycle_pct": 55.0})
                rt.site_overrides["shell_geismar"] = {"wind_mph": 11.0, "wind_dir_deg": 148.0, "flare_mscfh": 115.0}
                shell.step(480.0, 8, 480.0, 11.0, 148.0, 115.0)
            if exxon:
                exxon.apply_skid_controls("PCLA-3", {"afterburn_fault": True, "air_blower_pct": 102.0})
                rt.site_overrides["exxon_baton_rouge"] = {"wind_mph": 10.0, "wind_dir_deg": 155.0, "flare_mscfh": 125.0}
                exxon.step(480.0, 8, 480.0, 10.0, 155.0, 125.0)

        elif scenario_id == "fleet_heat_dome":
            if motiva and motiva.plant is not None:
                motiva.plant.ambient_temp_k = 314.15
                motiva.weather["ambient_temp_k"] = 314.15
                motiva.apply_controls({"hx_fouling_factor": 0.42})
                motiva.step(3600.0, 8, 3600.0, None, None, None)
            if sabine and sabine.plant is not None:
                sabine.plant.ambient_temp_k = 314.15
                sabine.weather["ambient_temp_k"] = 314.15
                sabine.apply_skid_controls("BOG-1", {"k601a_running": False, "rollover_active": True, "pv601_pos_pct": 18.0})
                rt.site_overrides["sabine_pass_lng"] = {"wind_mph": 8.0, "wind_dir_deg": 175.0, "flare_mscfh": 125.0}
                sabine.step(900.0, 6, 900.0, 8.0, 175.0, 125.0)
            if cracker and cracker.plant is not None:
                cracker.plant.ambient_temp_k = 314.15
                cracker.weather["ambient_temp_k"] = 314.15
                cracker.apply_skid_controls("C2-SPLITTER", {"k1501_c2_refrig_run": False})
                cracker.step(600.0, 6, 600.0, None, None, None)
            if basf and basf.plant is not None:
                basf.plant.ambient_temp_k = 314.15
                basf.weather["ambient_temp_k"] = 314.15
                basf.apply_controls({"cw_supply_temp_c": 36.0, "set_offline": "COGEN-BASF"})
                basf.apply_skid_controls("CW-CHEM-1", {"p1001a_running": False, "pv1001_pos_pct": 18.0})
                basf.apply_skid_controls("EO-EG-1", {"tv801_coolant_pos_pct": 22.0, "fv801_o2_mol_pct": 9.8})
                basf.step(600.0, 12, 600.0, None, None, None)
            if stjames and stjames.plant is not None:
                stjames.plant.ambient_temp_k = 314.15
                stjames.weather["ambient_temp_k"] = 314.15
                stjames.apply_skid_controls("DOCK-PLAINS", {"vru1301_running": False})
                stjames.step(600.0, 6, 600.0, None, None, None)
            if shell and shell.plant is not None:
                shell.plant.ambient_temp_k = 314.15
                shell.weather["ambient_temp_k"] = 314.15
                shell.apply_controls({"cw_supply_c": 36.5, "set_unit_offline": {"SHELL-COGEN": True}})
                shell.apply_skid_controls("EO-MEG-SHELL", {"coolant_flow_frac": 0.28, "o2_mol_pct": 8.9})
                shell.step(600.0, 10, 600.0, None, None, None)
            if exxon and exxon.plant is not None:
                exxon.plant.ambient_temp_k = 314.15
                exxon.weather["ambient_temp_k"] = 314.15
                exxon.apply_controls({"hx_fouling_factor": 0.45})
                exxon.apply_skid_controls("PSLA-7", {"target_coil_k": 690.0, "extra_fouling": 0.45})
                exxon.step(600.0, 8, 600.0, None, None, None)

        # Sync active HUD site's overrides & Warp plume so the 3D scene matches immediately
        act_ov = rt.site_overrides.get(rt.registry.active_site_id) or {}
        rt.wind_override_mph = act_ov.get("wind_mph")
        rt.wind_override_dir_deg = act_ov.get("wind_dir_deg")
        rt.flare_override_mscfh = act_ov.get("flare_mscfh")
        await rt.execute_step(10.0, n_sub=1, commit=False)

        rt.active_fleet_event = {
            **meta,
            "started_at": datetime.now(timezone.utc).isoformat(),
        }
        payload = rt.build_state_payload()

    if rt.ws_clients:
        await rt._broadcast_ws(payload)

    return await build_fleet_overview(rt, cache_dir)


async def reset_fleet(rt: Any, cache_dir: Path) -> Dict[str, Any]:
    """Restore all 3 Gulf Coast facilities to clean nominal operating baselines."""
    async with rt.lock:
        for spec in rt.registry.list_sites():
            sid = spec["site_id"]
            s = rt.registry.get(sid)
            if s is not None and s.initialized:
                s.reset()
                if getattr(s, "plant", None) is not None:
                    s.plant.ambient_temp_k = 295.37
                if isinstance(getattr(s, "weather", None), dict):
                    s.weather["ambient_temp_k"] = 295.37
                s.step(1.0, 1, 0.0, None, None, None)
        rt.site_overrides.clear()
        rt.active_fleet_event = None
        rt.active_cyber_drill = None
        rt.last_cyber_ids = {
            "ids": {
                "status": "NOMINAL",
                "alert_count": 0,
                "highest_severity": "OK",
                "spoof": {"active": False},
                "reported_vs_physics": {},
                "alerts": [],
            },
            "audit": rt.last_cyber_ids.get("audit") or {"count": 0, "events": []},
        }
        await rt._reset_active_site_internal()
        payload = rt.build_state_payload()

    if rt.ws_clients:
        await rt._broadcast_ws(payload)

    return await build_fleet_overview(rt, cache_dir)
