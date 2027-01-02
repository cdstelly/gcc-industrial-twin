"""
Gulf Coast Cyber — Multi-Site Twin-Native Model Context Protocol (MCP) Server.

Provides BOTH:
  1. **Site-Scoped MCP Servers** (strictly isolated per facility):
       - `/sites/motiva_port_arthur/mcp` — Motiva Port Arthur Refinery (22 units, 182 tanks, 4 skids / 44 assets)
       - `/sites/sabine_pass_lng/mcp`    — Cheniere Sabine Pass LNG (16 units, 11 cryo tanks, 3 skids / 30 assets)
     Each site-scoped MCP server queries ONLY its own facility via `/api/sites/{site_id}/*`
     without disturbing the user's active 3D viewport!
  2. **Fleet / Cross-Site Comparison MCP Server** (`/mcp`):
     Exposes all plant/skid/cyber tools (with optional `site_id` scoping) PLUS:
       - `list_and_compare_sites` — side-by-side multi-facility comparison across all registered sites
       - `switch_active_site`     — explicitly switch the live 3D HUD & OT gateway active facility

Compatible with Antigravity, Claude Desktop, Cursor, or any air-gapped local agent.
"""

import contextlib
import json
import os
from typing import Any, Dict, List, Optional

import httpx
import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from mcp.server.fastmcp import FastMCP
from shared.site_catalog import SITE_CATALOG

COSIM_URL = os.getenv("COSIM_URL", "http://cosim-orchestrator:8090")
OT_URL = os.getenv("OT_URL", "http://ot-gateway:8095")
PORT = int(os.getenv("PORT", "8096"))


async def _get(url: str) -> Dict[str, Any]:
    async with httpx.AsyncClient(timeout=15.0) as client:
        r = await client.get(url)
        r.raise_for_status()
        return r.json()


async def _post(url: str, body: Dict[str, Any]) -> Dict[str, Any]:
    async with httpx.AsyncClient(timeout=25.0) as client:
        r = await client.post(url, json=body)
        r.raise_for_status()
        return r.json()


def _site_prefix(site_id: Optional[str]) -> str:
    return f"{COSIM_URL}/api/sites/{site_id}" if site_id else f"{COSIM_URL}/api"


async def _fetch_state(site_id: Optional[str]) -> Dict[str, Any]:
    if site_id:
        return await _get(f"{COSIM_URL}/api/sites/{site_id}/state")
    return await _get(f"{COSIM_URL}/api/sim/state")


async def _fetch_profile(site_id: Optional[str]) -> Dict[str, Any]:
    if site_id:
        return await _get(f"{COSIM_URL}/api/sites/{site_id}/profile")
    return await _get(f"{COSIM_URL}/api/plant/profile")


async def _fetch_skids(site_id: Optional[str]) -> Dict[str, Any]:
    if site_id:
        return await _get(f"{COSIM_URL}/api/sites/{site_id}/skids")
    return await _get(f"{COSIM_URL}/api/skids")


async def _fetch_skid(site_id: Optional[str], uid: str) -> Dict[str, Any]:
    if site_id:
        return await _get(f"{COSIM_URL}/api/sites/{site_id}/skids/{uid}")
    return await _get(f"{COSIM_URL}/api/skids/{uid}")


async def _fetch_feeds(site_id: Optional[str]) -> Dict[str, Any]:
    if site_id:
        return await _get(f"{COSIM_URL}/api/sites/{site_id}/sensors/feeds")
    return await _get(f"{COSIM_URL}/api/sensors/feeds")


def _register_core_tools(server: FastMCP, pinned_site_id: Optional[str] = None, default_skid_fallback: str = "VPS-5"):
    """Registers the 13 core industrial twin tools on either a site-pinned or fleet MCP server."""

    def _resolve_site(site_id: str = "") -> Optional[str]:
        if pinned_site_id:
            return pinned_site_id
        s = (site_id or "").strip()
        return s or None

    @server.tool()
    async def get_plant_overview(site_id: str = "") -> str:
        """Return live facility overview: SimClock, thermodynamics/EOS, utilities, KPI cards, plume, and offline units."""
        sid = _resolve_site(site_id)
        st = await _fetch_state(sid)
        return json.dumps(
            {
                "site_id": st.get("site_id"),
                "site_name": st.get("site_name"),
                "facility_type": st.get("facility_type"),
                "flow_unit": st.get("flow_unit", "BPCD"),
                "volume_unit": st.get("volume_unit", "bbl"),
                "clock": st.get("clock"),
                "offline_units": st.get("offline_units"),
                "utilities": st.get("utilities"),
                "ui_cards": st.get("ui_cards"),
                "products_bpcd": st.get("products_bpcd"),
                "thermo": st.get("thermo"),
                "steam": st.get("steam"),
                "fmu": st.get("fmu"),
                "vps5_fmu": (st.get("fmu") or {}).get("vps5_fired_heater"),
                "live_signals": st.get("live_signals"),
                "sim_settings": st.get("sim_settings"),
                "plume_summary": {
                    k: (st.get("plume") or {}).get(k)
                    for k in ("solver", "device", "buoyancy_mode", "species", "color_hex", "erpg2_ppm", "max_conc_ppm", "plume_extent_m", "wind_ms", "wind_dir_deg")
                },
            },
            indent=2,
        )

    @server.tool()
    async def get_tank_ullage_horizons(zone: str = "all", site_id: str = "") -> str:
        """Return OSM storage tank zone balances, fill %, net flow, and hours to High-High (90%) / Low-Low (15%)."""
        sid = _resolve_site(site_id)
        st = await _fetch_state(sid)
        zb = st.get("zone_balances") or {}
        if zone and zone.lower() != "all":
            key = zone.lower()
            matches = {k: v for k, v in zb.items() if key in k.lower()}
            return json.dumps({"site_id": st.get("site_id"), "clock": st.get("clock"), "zone_balances": matches or zb}, indent=2)
        return json.dumps({"site_id": st.get("site_id"), "clock": st.get("clock"), "zone_balances": zb}, indent=2)

    @server.tool()
    async def inspect_tank(tank_index: int, site_id: str = "") -> str:
        """Inspect one specific OSM storage tank by zero-based index: OSM ID, zone, dimensions, live fill %, hydrostatic PSI, and net flow."""
        sid = _resolve_site(site_id)
        prof = await _fetch_profile(sid)
        st = await _fetch_state(sid)
        tanks_meta = (prof.get("geospatial") or {}).get("tanks") or []
        tanks_live = st.get("tanks") or {}
        if tank_index < 0 or tank_index >= len(tanks_meta):
            return json.dumps({"error": f"tank_index {tank_index} out of range (0..{len(tanks_meta)-1})"})
        t = tanks_meta[tank_index]
        vol_unit = st.get("volume_unit") or "BBL"
        flow_unit = st.get("flow_unit") or "BPCD"
        cap_val = t.get("cap_m3", t.get("cap_bbl")) if vol_unit == "m³" else t.get("cap_bbl")
        vol_val = (tanks_live.get("vol_m3") or tanks_live["vol_bbl"])[tank_index] if vol_unit == "m³" else tanks_live["vol_bbl"][tank_index]
        return json.dumps(
            {
                "site_id": st.get("site_id"),
                "tank_index": tank_index,
                "osm_id": t.get("osm_id"),
                "zone": t.get("zone"),
                "zone_key": t.get("zone_key"),
                "gps": [t.get("lat"), t.get("lon")],
                "diam_m": t.get("diam_m"),
                "height_m": t.get("height_m"),
                "volume_unit": vol_unit,
                "flow_unit": flow_unit,
                "capacity": cap_val,
                "live_fill_pct": tanks_live["levels_pct"][tank_index],
                "live_volume": vol_val,
                "hydrostatic_psi": tanks_live["hydro_psi"][tank_index],
                "net_flow": tanks_live["net_bpcd"][tank_index],
            },
            indent=2,
        )

    @server.tool()
    async def inspect_unit(unit_id: str, site_id: str = "") -> str:
        """Inspect one process unit by ID (e.g., VPS-5, FCCU-3, TRAIN-1, BOG-1, BERTH-1): status, throughput, temp/pressure, and pandapipes branch."""
        sid = _resolve_site(site_id)
        uid = unit_id.strip().upper()
        st = await _fetch_state(sid)
        prof = await _fetch_profile(sid)
        meta = next((u for u in (prof.get("units") or []) if u["id"].upper() == uid), None)
        live = (st.get("units") or {}).get(uid)
        if not live:
            return json.dumps({"error": f"Unknown unit '{unit_id}' in {st.get('site_id')}", "available_units": sorted((st.get("units") or {}).keys())})
        branch_pipe = next((p for p in (st.get("pipes") or []) if p.get("unit") == uid), None)
        out: Dict[str, Any] = {"site_id": st.get("site_id"), "unit_id": uid, "metadata": meta, "live": live, "pandapipes_branch": branch_pipe}
        if uid == "VPS-5" and (st.get("fmu") or {}).get("vps5_fired_heater"):
            out["native_fmu"] = st["fmu"]["vps5_fired_heater"]
        return json.dumps(out, indent=2)

    @server.tool()
    async def get_pipe_hydraulics(kind: str = "trunk", site_id: str = "") -> str:
        """Return live pandapipes Darcy-Weisbach pressure drops (bar), mass flows (kg/s), and velocities (m/s)."""
        sid = _resolve_site(site_id)
        st = await _fetch_state(sid)
        pipes = st.get("pipes") or []
        if kind in ("trunk", "branch"):
            pipes = [p for p in pipes if p.get("kind") == kind]
        return json.dumps({"site_id": st.get("site_id"), "hydraulics": st.get("hydraulics"), "pipes": pipes}, indent=2)

    @server.tool()
    async def get_process_history(limit: int = 30, site_id: str = "") -> str:
        """Return recent rolling simulation history samples for the facility."""
        sid = _resolve_site(site_id)
        st = await _fetch_state(sid)
        hist = (st.get("history") or [])[-max(1, min(120, limit)) :]
        return json.dumps({"site_id": st.get("site_id"), "clock": st.get("clock"), "samples": len(hist), "history": hist}, indent=2)

    @server.tool()
    async def get_ot_protocol_audit() -> str:
        """Return live OPC-UA & Modbus/TCP gateway status, active site bindings, mass-closure residual, and recent OT write audit events."""
        ot_health = await _get(f"{OT_URL}/health")
        ot_audit = await _get(f"{OT_URL}/audit")
        return json.dumps({"gateway": ot_health, "audit": ot_audit}, indent=2)

    @server.tool()
    async def get_camera_and_sensor_feeds(unit_id: str = "", site_id: str = "") -> str:
        """List clickable 3D plant camera, FLIR thermal IR, and IIoT edge-sensor feeds (optionally filtered by unit_id)."""
        sid = _resolve_site(site_id)
        feeds = await _fetch_feeds(sid)
        if unit_id:
            u = unit_id.strip().upper()
            items = [f for f in feeds.get("feeds", []) if f.get("unit_id", "").upper() == u or u in f.get("id", "").upper()]
            return json.dumps({"site_id": sid or "active", "count": len(items), "feeds": items}, indent=2)
        return json.dumps(feeds, indent=2)

    @server.tool()
    async def run_whatif_simulation(
        step_hours: float = 4.0,
        toggle_outage: str = "",
        crude_charge_bpcd: Optional[float] = None,
        crude_api: Optional[float] = None,
        feed_gas_mmscfd: Optional[float] = None,
        berth_loading_m3h: Optional[float] = None,
        site_id: str = "",
    ) -> str:
        """Apply optional what-if controls (unit outage, throughput, quality) and step simulation forward by `step_hours`."""
        sid = _resolve_site(site_id)
        before = await _fetch_state(sid)
        ctrl: Dict[str, Any] = {}
        if toggle_outage:
            ctrl["toggle_unit_outage"] = toggle_outage.strip().upper()
        if crude_charge_bpcd is not None and crude_charge_bpcd > 0:
            ctrl["crude_charge_bpcd"] = float(crude_charge_bpcd)
        if crude_api is not None and crude_api > 0:
            ctrl["crude_api"] = float(crude_api)
        if feed_gas_mmscfd is not None and feed_gas_mmscfd > 0:
            ctrl["feed_gas_mmscfd"] = float(feed_gas_mmscfd)
        if berth_loading_m3h is not None and berth_loading_m3h >= 0:
            ctrl["berth_loading_m3h"] = float(berth_loading_m3h)

        dt_s = max(0.0, min(72.0, float(step_hours))) * 3600.0
        if sid:
            after = await _post(f"{COSIM_URL}/api/sites/{sid}/controls", {**ctrl, "step_dt_s": dt_s})
        else:
            if ctrl:
                await _post(f"{COSIM_URL}/api/sim/controls", ctrl)
            after = await _post(f"{COSIM_URL}/api/sim/clock", {"step_dt_s": dt_s}) if dt_s > 0 else await _get(f"{COSIM_URL}/api/sim/state")
        return json.dumps(
            {
                "site_id": after.get("site_id"),
                "applied_controls": ctrl,
                "stepped_hours": step_hours,
                "before_zones": before.get("zone_balances"),
                "after_zones": after.get("zone_balances"),
                "after_vps5_fmu": (after.get("fmu") or {}).get("vps5_fired_heater"),
                "after_plume_max_ppm": (after.get("plume") or {}).get("max_conc_ppm"),
                "offline_units": after.get("offline_units"),
            },
            indent=2,
        )

    @server.tool()
    async def get_cyber_ids_status(site_id: str = "") -> str:
        """Return live Physics-Residual IDS alerts (MITRE ATT&CK for ICS), FDI spoof residual, active Cyber Lab drill, and OT audit."""
        sid = _resolve_site(site_id)
        if sid:
            st = await _fetch_state(sid)
            return json.dumps({"site_id": sid, "cyber_lab": st.get("cyber_lab")}, indent=2)
        res = await _get(f"{COSIM_URL}/api/cyber/status")
        return json.dumps(res, indent=2)

    @server.tool()
    async def run_or_contain_cyber_drill(action: str = "contain", scenario_id: str = "") -> str:
        """Trigger a live Cyber Lab drill on the active site or 'contain' to restore nominal state."""
        if pinned_site_id:
            # Ensure pinned site is active before running live Modbus/FDI cyber drills
            sites = await _get(f"{COSIM_URL}/api/sites")
            if sites.get("active_site_id") != pinned_site_id:
                await _post(f"{COSIM_URL}/api/sites/select", {"site_id": pinned_site_id})
        if action.strip().lower() == "contain":
            res = await _post(f"{COSIM_URL}/api/cyber/contain", {"reset_sim": True})
            return json.dumps({"contained": True, "site_id": res.get("site_id"), "cyber_lab": res.get("cyber_lab")}, indent=2)
        res = await _post(f"{COSIM_URL}/api/cyber/scenario", {"scenario_id": scenario_id.strip(), "reset_first": True})
        return json.dumps({"triggered": scenario_id, "site_id": res.get("site_id"), "cyber_lab": res.get("cyber_lab")}, indent=2)

    @server.tool()
    async def inspect_vps5_skid(tag: str = "", unit_id: str = "", site_id: str = "") -> str:
        """Inspect any Tier-2 Unit Equipment Skid on the site (e.g., VPS-5/FCCU-3/DCU-2/HCU-2 or TRAIN-1/BOG-1/BERTH-1)."""
        sid = _resolve_site(site_id)
        uid = (unit_id or "").strip().upper()
        if not uid:
            skids = await _fetch_skids(sid)
            uid = (skids.get("order") or [default_skid_fallback])[0]
        skid = await _fetch_skid(sid, uid)
        if tag:
            u = tag.strip().upper()
            eq = (skid.get("equipment_by_tag") or {}).get(u)
            if not eq:
                return json.dumps({"error": f"Unknown tag '{tag}' in {uid}", "tags": list((skid.get("equipment_by_tag") or {}).keys())})
            return json.dumps({"site_id": sid or "active", "unit_id": uid, "tag": u, "equipment": eq, "summary": skid.get("summary")}, indent=2)
        return json.dumps(skid, indent=2)

    @server.tool()
    async def control_vps5_equipment(
        unit_id: str = "",
        site_id: str = "",
        controls: Optional[Dict[str, Any]] = None,
        reset: Optional[bool] = None,
    ) -> str:
        """Adjust individual equipment controls on any Tier-2 skid across any site via `controls` dict (from inspect_vps5_skid controls_schema) or `reset=True`."""
        sid = _resolve_site(site_id)
        uid = (unit_id or "").strip().upper()
        if not uid:
            skids = await _fetch_skids(sid)
            uid = (skids.get("order") or [default_skid_fallback])[0]
        body: Dict[str, Any] = dict(controls or {})
        if reset is not None:
            body["reset"] = reset
        url = f"{COSIM_URL}/api/sites/{sid}/skids/{uid}/controls" if sid else f"{COSIM_URL}/api/skids/{uid}/controls"
        res = await _post(url, body)
        sk = (res.get("unit_skids") or {}).get(uid) or res.get("vps5_skid") or {}
        return json.dumps({"site_id": res.get("site_id"), "unit_id": uid, "skid_summary": sk.get("summary"), "alarms": sk.get("alarms")}, indent=2)


# 1. Fleet / Cross-Site MCP Server (`/mcp`)
fleet_mcp = FastMCP(
    "gcc-industrial-twin",
    instructions=(
        "Fleet & Cross-Site Industrial Digital Twin MCP Server covering ALL registered Gulf Coast Cyber "
        "facilities (`motiva_port_arthur` Refinery, `sabine_pass_lng` LNG Terminal, `basf_geismar` Verbund Complex). "
        "Use `list_and_compare_sites` for side-by-side cross-facility comparisons without disturbing the live HUD, "
        "use `run_fleet_scenario` to run or reset Gulf Coast regional multi-site disruptions, "
        "pass `site_id` to inspect a specific site directly, or call `switch_active_site` to switch the live 3D HUD & OT gateway."
    ),
)
_register_core_tools(fleet_mcp, pinned_site_id=None, default_skid_fallback="VPS-5")


@fleet_mcp.tool()
async def list_and_compare_sites() -> str:
    """List all registered industrial facilities and return Gulf Coast Fleet Command KPIs, ullage horizons, Tier-2 skids, corridors, and active IDS alarms."""
    comp = await _get(f"{COSIM_URL}/api/fleet/overview")
    return json.dumps(comp, indent=2)


@fleet_mcp.tool()
async def run_fleet_scenario(action: str = "overview", scenario_id: str = "") -> str:
    """Run or reset a regional Gulf Coast multi-site disruption scenario across all 3 facilities.
    action: 'overview' (read fleet status), 'run' (requires scenario_id: 'fleet_cat3_hurricane', 'fleet_pipeline_cut', 'fleet_coordinated_cyber', 'fleet_heat_dome'), or 'reset' (restore all 3 sites).
    """
    act = (action or "overview").strip().lower()
    if act == "reset":
        res = await _post(f"{COSIM_URL}/api/fleet/reset", {})
        return json.dumps({"action": "reset", "totals": res.get("totals"), "active_event": res.get("active_event")}, indent=2)
    if act == "run" and scenario_id.strip():
        res = await _post(f"{COSIM_URL}/api/fleet/scenario", {"scenario_id": scenario_id.strip()})
        return json.dumps(
            {
                "action": "run",
                "active_event": res.get("active_event"),
                "totals": res.get("totals"),
                "sites": [
                    {
                        "site_id": s["site_id"],
                        "status": s["status"],
                        "ids_alert_count": s["ids_alert_count"],
                        "primary_kpi_value": s["primary_kpi_value"],
                        "secondary_kpi_value": s["secondary_kpi_value"],
                        "min_horizon": s["min_horizon"],
                    }
                    for s in res.get("sites", [])
                ],
            },
            indent=2,
        )
    res = await _get(f"{COSIM_URL}/api/fleet/overview")
    return json.dumps(res, indent=2)


@fleet_mcp.tool()
async def switch_active_site(site_id: str, preserve_state: bool = False) -> str:
    """Switch the active facility rendered in the 3D HUD & bound to OPC-UA/Modbus ('motiva_port_arthur', 'sabine_pass_lng', or 'basf_geismar')."""
    res = await _post(f"{COSIM_URL}/api/sites/select", {"site_id": site_id.strip(), "preserve_state": bool(preserve_state)})
    return json.dumps(
        {
            "active_site_id": res.get("active_site_id"),
            "site_name": (res.get("state") or {}).get("site_name"),
            "facility_type": (res.get("state") or {}).get("facility_type"),
            "ui_cards": (res.get("state") or {}).get("ui_cards"),
        },
        indent=2,
    )


# 2. Dedicated Per-Site MCP Servers (`/sites/<site_id>/mcp`)
site_mcps: Dict[str, FastMCP] = {}
for spec in SITE_CATALOG:
    s_mcp = FastMCP(
        spec["mcp_name"],
        instructions=(
            f"Site-scoped MCP server pinned exclusively to {spec['label']}. "
            "All telemetry, storage tanks, Tier-2 equipment skids, and camera feeds are isolated to this facility."
        ),
    )
    _register_core_tools(s_mcp, pinned_site_id=spec["site_id"], default_skid_fallback=spec["default_skid"])
    site_mcps[spec["site_id"]] = s_mcp

fleet_app = fleet_mcp.streamable_http_app()
site_apps = {sid: sm.streamable_http_app() for sid, sm in site_mcps.items()}


@contextlib.asynccontextmanager
async def lifespan(_app: FastAPI):
    async with contextlib.AsyncExitStack() as stack:
        await stack.enter_async_context(fleet_mcp.session_manager.run())
        for sm in site_mcps.values():
            await stack.enter_async_context(sm.session_manager.run())
        yield


app = FastAPI(title="Gulf Coast Cyber — Multi-Site Twin-Native MCP Server", version="2.0.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


@app.get("/health")
async def health():
    tools = await fleet_mcp.list_tools()
    return {
        "status": "ok",
        "server": "gcc-industrial-twin-mcp",
        "mcp_endpoint": "/mcp",
        "fleet_endpoint": "/mcp",
        "site_endpoints": {sid: f"/sites/{sid}/mcp" for sid in site_mcps},
        "tool_count": len(tools),
        "site_tool_count": 13,
        "tools": [t.name for t in tools],
    }


@app.get("/sites")
async def list_mcp_sites():
    return {
        "fleet_mcp": {"name": "gcc-industrial-twin", "endpoint": "/mcp", "role": "Cross-site comparison & fleet orchestration"},
        "site_mcps": [
            {
                "site_id": spec["site_id"],
                "name": spec["mcp_name"],
                "label": spec["label"],
                "endpoint": f"/sites/{spec['site_id']}/mcp",
                "tool_count": 13,
            }
            for spec in SITE_CATALOG
        ],
    }


@app.get("/tools")
async def list_tools_rest():
    tools = await fleet_mcp.list_tools()
    return {"tools": [{"name": t.name, "description": t.description} for t in tools]}


for sid, s_app in site_apps.items():
    app.mount(f"/sites/{sid}", s_app)

app.mount("/", fleet_app)

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=PORT, log_level="warning")
