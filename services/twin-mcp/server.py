"""
Gulf Coast Cyber — Twin-Native Model Context Protocol (MCP) Server.

Exposes live digital twin telemetry, 182 OSM storage tanks, pandapipes hydraulics,
FMPy native FMU heater state, NVIDIA Warp 1.20 3D plume & calibration, OT gateway
audit logs, spatial camera/sensor feeds, and safe what-if simulation lookaheads
as standard MCP tools over Streamable HTTP (`/mcp`) AND REST introspection (`/health`, `/tools`).

Compatible with Antigravity, Claude Desktop, Cursor, or any air-gapped local agent.
"""

import contextlib
import json
import os
from typing import Any, Dict, Optional

import httpx
import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from mcp.server.fastmcp import FastMCP

COSIM_URL = os.getenv("COSIM_URL", "http://cosim-orchestrator:8090")
OT_URL = os.getenv("OT_URL", "http://ot-gateway:8095")
PORT = int(os.getenv("PORT", "8096"))

mcp = FastMCP(
    "gcc-industrial-twin",
    instructions=(
        "Query live Gulf Coast Cyber industrial digital twin telemetry across the active facility "
        "(units, OSM storage tanks, pandapipes Darcy-Weisbach hydraulics, thermo/CoolProp EOS, "
        "Tier-2 equipment skids, NVIDIA Warp 1.20 3D plume, OPC-UA/Modbus OT audit & Physics-Residual IDS, "
        "and spatial camera/FLIR feeds) and run safe SimClock what-if simulations."
    ),
)


async def _get(url: str) -> Dict[str, Any]:
    async with httpx.AsyncClient(timeout=10.0) as client:
        r = await client.get(url)
        r.raise_for_status()
        return r.json()


async def _post(url: str, body: Dict[str, Any]) -> Dict[str, Any]:
    async with httpx.AsyncClient(timeout=20.0) as client:
        r = await client.post(url, json=body)
        r.raise_for_status()
        return r.json()


@mcp.tool()
async def get_plant_overview() -> str:
    """Return high-level live refinery status: SimClock, crude slate EOS, steam, flare, plume, and offline units."""
    st = await _get(f"{COSIM_URL}/api/sim/state")
    return json.dumps(
        {
            "site_id": st.get("site_id"),
            "site_name": st.get("site_name"),
            "facility_type": st.get("facility_type"),
            "clock": st.get("clock"),
            "offline_units": st.get("offline_units"),
            "utilities": st.get("utilities"),
            "ui_cards": st.get("ui_cards"),
            "products_bpcd": st.get("products_bpcd"),
            "thermo": st.get("thermo"),
            "steam": st.get("steam"),
            "vps5_fmu": (st.get("fmu") or {}).get("vps5_fired_heater"),
            "plume_summary": {
                k: (st.get("plume") or {}).get(k)
                for k in ("solver", "device", "max_conc_ppm", "plume_extent_m", "wind_ms", "wind_dir_deg")
            },
        },
        indent=2,
    )


@mcp.tool()
async def get_tank_ullage_horizons(zone: str = "all") -> str:
    """Return 182 OSM storage tank zone balances, fill %, net BPCD flow, and hours to High-High (90%) / Low-Low (15%)."""
    st = await _get(f"{COSIM_URL}/api/sim/state")
    zb = st.get("zone_balances") or {}
    if zone and zone.lower() != "all":
        key = zone.lower()
        matches = {k: v for k, v in zb.items() if key in k.lower()}
        return json.dumps({"clock": st.get("clock"), "zone_balances": matches or zb}, indent=2)
    return json.dumps({"clock": st.get("clock"), "zone_balances": zb}, indent=2)


@mcp.tool()
async def inspect_tank(tank_index: int) -> str:
    """Inspect one specific OSM storage tank (0..181) by index: OSM ID, zone, dimensions, live fill %, BBL, hydrostatic PSI, and net flow."""
    prof = await _get(f"{COSIM_URL}/api/plant/profile")
    st = await _get(f"{COSIM_URL}/api/sim/state")
    tanks_meta = (prof.get("geospatial") or {}).get("tanks") or []
    tanks_live = st.get("tanks") or {}
    if tank_index < 0 or tank_index >= len(tanks_meta):
        return json.dumps({"error": f"tank_index {tank_index} out of range (0..{len(tanks_meta)-1})"})
    t = tanks_meta[tank_index]
    return json.dumps(
        {
            "tank_index": tank_index,
            "osm_id": t.get("osm_id"),
            "zone": t.get("zone"),
            "zone_key": t.get("zone_key"),
            "gps": [t.get("lat"), t.get("lon")],
            "diam_m": t.get("diam_m"),
            "height_m": t.get("height_m"),
            "capacity_bbl": t.get("cap_bbl"),
            "live_fill_pct": tanks_live["levels_pct"][tank_index],
            "live_volume_bbl": tanks_live["vol_bbl"][tank_index],
            "hydrostatic_psi": tanks_live["hydro_psi"][tank_index],
            "net_flow_bpcd": tanks_live["net_bpcd"][tank_index],
        },
        indent=2,
    )


@mcp.tool()
async def inspect_unit(unit_id: str) -> str:
    """Inspect one of the 22 Motiva process units (e.g., VPS-5, DCU-2, FCCU-3, HCU-2, PAD-1, COGEN-1, FL-MAIN)."""
    uid = unit_id.strip().upper()
    st = await _get(f"{COSIM_URL}/api/sim/state")
    prof = await _get(f"{COSIM_URL}/api/plant/profile")
    meta = next((u for u in (prof.get("units") or []) if u["id"].upper() == uid), None)
    live = (st.get("units") or {}).get(uid)
    if not live:
        return json.dumps({"error": f"Unknown unit '{unit_id}'", "available_units": sorted((st.get("units") or {}).keys())})
    branch_pipe = next((p for p in (st.get("pipes") or []) if p.get("unit") == uid), None)
    out = {"unit_id": uid, "metadata": meta, "live": live, "pandapipes_branch": branch_pipe}
    if uid == "VPS-5":
        out["native_fmu"] = (st.get("fmu") or {}).get("vps5_fired_heater")
    return json.dumps(out, indent=2)


@mcp.tool()
async def get_pipe_hydraulics(kind: str = "trunk") -> str:
    """Return live pandapipes Darcy-Weisbach pressure drops (bar), mass flows (kg/s), velocities (m/s), and Reynolds numbers."""
    st = await _get(f"{COSIM_URL}/api/sim/state")
    pipes = st.get("pipes") or []
    if kind in ("trunk", "branch"):
        pipes = [p for p in pipes if p.get("kind") == kind]
    return json.dumps({"hydraulics": st.get("hydraulics"), "pipes": pipes}, indent=2)


@mcp.tool()
async def get_process_history(limit: int = 30) -> str:
    """Return recent rolling simulation history (sim hours, North Crude fill %, Export fill %, VPS-5 tube skin F, plume max ppm)."""
    st = await _get(f"{COSIM_URL}/api/sim/state")
    hist = (st.get("history") or [])[-max(1, min(120, limit)) :]
    return json.dumps({"clock": st.get("clock"), "samples": len(hist), "history": hist}, indent=2)


@mcp.tool()
async def get_ot_protocol_audit() -> str:
    """Return live OPC-UA & Modbus/TCP gateway status, writable tags, mass-closure residual, and recent OT write audit events."""
    ot_health = await _get(f"{OT_URL}/health")
    ot_audit = await _get(f"{OT_URL}/audit")
    return json.dumps({"gateway": ot_health, "audit": ot_audit}, indent=2)


@mcp.tool()
async def get_camera_and_sensor_feeds(unit_id: str = "") -> str:
    """List clickable 3D plant camera, FLIR thermal IR, and IIoT edge-sensor feeds (optionally filtered by unit_id)."""
    feeds = await _get(f"{COSIM_URL}/api/sensors/feeds")
    if unit_id:
        u = unit_id.strip().upper()
        items = [f for f in feeds.get("feeds", []) if f.get("unit_id", "").upper() == u or u in f.get("id", "").upper()]
        return json.dumps({"count": len(items), "feeds": items}, indent=2)
    return json.dumps(feeds, indent=2)


@mcp.tool()
async def run_whatif_simulation(
    step_hours: float = 4.0,
    toggle_outage: str = "",
    crude_charge_bpcd: Optional[float] = None,
    crude_api: Optional[float] = None,
) -> str:
    """Apply optional what-if controls (unit outage, crude charge, API gravity) and step SimClock forward by `step_hours`."""
    before = await _get(f"{COSIM_URL}/api/sim/state")
    ctrl: Dict[str, Any] = {}
    if toggle_outage:
        ctrl["toggle_unit_outage"] = toggle_outage.strip().upper()
    if crude_charge_bpcd is not None and crude_charge_bpcd > 0:
        ctrl["crude_charge_bpcd"] = float(crude_charge_bpcd)
    if crude_api is not None and crude_api > 0:
        ctrl["crude_api"] = float(crude_api)
    if ctrl:
        await _post(f"{COSIM_URL}/api/sim/controls", ctrl)

    dt_s = max(0.0, min(72.0, float(step_hours))) * 3600.0
    after = await _post(f"{COSIM_URL}/api/sim/clock", {"step_dt_s": dt_s}) if dt_s > 0 else await _get(f"{COSIM_URL}/api/sim/state")
    return json.dumps(
        {
            "applied_controls": ctrl,
            "stepped_hours": step_hours,
            "before_crude_fill_pct": (before.get("zone_balances") or {}).get("crude", {}).get("fill_pct"),
            "after_crude_fill_pct": (after.get("zone_balances") or {}).get("crude", {}).get("fill_pct"),
            "after_crude_horizon": (after.get("zone_balances") or {}).get("crude", {}).get("hours_to_hh_90"),
            "after_export_fill_pct": (after.get("zone_balances") or {}).get("export", {}).get("fill_pct"),
            "after_vps5_fmu": (after.get("fmu") or {}).get("vps5_fired_heater"),
            "after_plume_max_ppm": (after.get("plume") or {}).get("max_conc_ppm"),
            "offline_units": after.get("offline_units"),
        },
        indent=2,
    )


@mcp.tool()
async def get_cyber_ids_status() -> str:
    """Return live Physics-Residual IDS alerts (MITRE ATT&CK for ICS), FDI spoof reported-vs-physics delta, active Cyber Lab drill, and OT audit."""
    res = await _get(f"{COSIM_URL}/api/cyber/status")
    return json.dumps(res, indent=2)


@mcp.tool()
async def run_or_contain_cyber_drill(action: str = "contain", scenario_id: str = "") -> str:
    """Trigger one of the 6 live Cyber Lab drills ('modbus_vps5_trip', 'tank_fdi_spoof', 'heater_coking_ramp', 'hurricane_flare_plume', 'k101_surge_attack', 'psv_overpressure') or 'contain' to restore nominal state."""
    if action.strip().lower() == "contain":
        res = await _post(f"{COSIM_URL}/api/cyber/contain", {"reset_sim": True})
        return json.dumps({"contained": True, "cyber_lab": res.get("cyber_lab")}, indent=2)
    res = await _post(f"{COSIM_URL}/api/cyber/scenario", {"scenario_id": scenario_id.strip(), "reset_first": True})
    return json.dumps({"triggered": scenario_id, "cyber_lab": res.get("cyber_lab")}, indent=2)


@mcp.tool()
async def inspect_vps5_skid(tag: str = "", unit_id: str = "") -> str:
    """Inspect any Tier-2 Unit Equipment Skid on the active site (defaults to the site's primary skid, e.g., 'VPS-5')."""
    uid = (unit_id or "").strip().upper()
    if not uid:
        skids = await _get(f"{COSIM_URL}/api/skids")
        uid = (skids.get("order") or ["VPS-5"])[0]
    skid = await _get(f"{COSIM_URL}/api/skids/{uid}")
    if tag:
        u = tag.strip().upper()
        eq = (skid.get("equipment_by_tag") or {}).get(u)
        if not eq:
            return json.dumps({"error": f"Unknown tag '{tag}' in {uid}", "tags": list((skid.get("equipment_by_tag") or {}).keys())})
        return json.dumps({"unit_id": uid, "tag": u, "equipment": eq, "summary": skid.get("summary")}, indent=2)
    return json.dumps(skid, indent=2)


@mcp.tool()
async def control_vps5_equipment(
    unit_id: str = "VPS-5",
    fv101_pos_pct: Optional[float] = None,
    xv101_open: Optional[bool] = None,
    e102_fouling_rf: Optional[float] = None,
    pv102_pos_pct: Optional[float] = None,
    fv301_auto: Optional[bool] = None,
    fv301_pos_pct: Optional[float] = None,
    k101_discharge_throttle_pct: Optional[float] = None,
    sv301_pos_pct: Optional[float] = None,
    k301_air_pct: Optional[float] = None,
    tv401_auto: Optional[bool] = None,
    tv401_pos_pct: Optional[float] = None,
    bdv401_open: Optional[bool] = None,
    antifoam_enabled: Optional[bool] = None,
    reset: Optional[bool] = None,
) -> str:
    """Adjust individual equipment controls on any Tier-2 skid ('VPS-5', 'FCCU-3', 'DCU-2', or 'HCU-2') and return updated skid summary."""
    uid = (unit_id or "VPS-5").strip().upper()
    body = {
        k: v
        for k, v in {
            "fv101_pos_pct": fv101_pos_pct,
            "xv101_open": xv101_open,
            "e102_fouling_rf": e102_fouling_rf,
            "pv102_pos_pct": pv102_pos_pct,
            "fv301_auto": fv301_auto,
            "fv301_pos_pct": fv301_pos_pct,
            "k101_discharge_throttle_pct": k101_discharge_throttle_pct,
            "sv301_pos_pct": sv301_pos_pct,
            "k301_air_pct": k301_air_pct,
            "tv401_auto": tv401_auto,
            "tv401_pos_pct": tv401_pos_pct,
            "bdv401_open": bdv401_open,
            "antifoam_enabled": antifoam_enabled,
            "reset": reset,
        }.items()
        if v is not None
    }
    res = await _post(f"{COSIM_URL}/api/skids/{uid}/controls", body)
    sk = (res.get("unit_skids") or {}).get(uid) or res["vps5_skid"]
    return json.dumps({"unit_id": uid, "skid_summary": sk["summary"], "alarms": sk["alarms"]}, indent=2)


mcp_app = mcp.streamable_http_app()


@contextlib.asynccontextmanager
async def lifespan(_app: FastAPI):
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="Gulf Coast Cyber — Twin-Native MCP Server", version="1.0.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


@app.get("/health")
async def health():
    tools = await mcp.list_tools()
    return {
        "status": "ok",
        "server": "gcc-industrial-twin-mcp",
        "mcp_endpoint": "/mcp",
        "tool_count": len(tools),
        "tools": [t.name for t in tools],
    }


@app.get("/tools")
async def list_tools_rest():
    tools = await mcp.list_tools()
    return {"tools": [{"name": t.name, "description": t.description} for t in tools]}


app.mount("/", mcp_app)

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=PORT, log_level="warning")
