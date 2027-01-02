"""
Expanded End-to-End Verification Suite for `gcc-industrial-twin` (Sprints 2 & 3).

Validates:
  1. Service health across cosim-orchestrator, warp-spatial, and bi-directional ot-gateway.
  2. OpenUSD SimReady `.usda` stage structure (22 units, 182 tanks, port relationships).
  3. 5-Stage Peng-Robinson PRMIX VLE column cascade + CoolProp IAPWS-95 steam.
  4. Native compiled FMI 2.0 `.fmu` (`VPS5HeaterCDU.fmu`) executed directly via `FMPy` `FMU2Slave.doStep`.
  5. `SimClock` determinism across Pause / 1x..3600x and exact SI mass conservation (<0.1% closure err).
  6. `pandapipes` Turnaround Outage test: taking VPS-5 offline physically fills North Crude tanks & cools heater.
  7. NVIDIA Warp 1.20 3D Plume PDE + Joint CSV Historian Autodiff (`wp.Tape` fits roughness, valve K & heater fouling).
  8. Bi-Directional Modbus/TCP Coil Writeback (`COIL_00001 = 0` trips VPS-5 offline & logs to OT audit).
  9. Twin-Native MCP Server (`:8096`) health, 9 exposed tools, and live Streamable HTTP JSON-RPC `/mcp`.
 10. Spatial Camera / FLIR / IIoT Edge Sensor Feeds + Plant Operations Copilot Chat (`/api/chat`) + Web HUD UI.
"""

from __future__ import annotations

import json
import socket
import struct
import time
import urllib.request

BASE = "http://127.0.0.1:8090"
WARP = "http://127.0.0.1:8091"
OT = "http://127.0.0.1:8095"
MCP = "http://127.0.0.1:8096"
UI = "http://127.0.0.1:3090"


def get_json(url: str):
    with urllib.request.urlopen(url, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def post_json(url: str, payload: dict, timeout: int = 20):
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _modbus_write_single_coil(host: str, port: int, coil_addr: int, value: bool):
    """Sends a raw Modbus/TCP Function Code 0x05 (Write Single Coil) frame (zero external deps)."""
    val_word = 0xFF00 if value else 0x0000
    pdu = struct.pack(">BHH", 0x05, coil_addr, val_word)
    mbap = struct.pack(">HHHB", 1, 0, len(pdu) + 1, 1)
    with socket.create_connection((host, port), timeout=5) as s:
        s.sendall(mbap + pdu)
        resp = s.recv(12)
        assert len(resp) >= 12 and resp[7] == 0x05, f"Unexpected Modbus response: {resp!r}"


def test_01_health_and_solvers():
    h = get_json(f"{BASE}/api/health")
    assert h["status"] == "ok"
    assert h["solvers"]["hydraulics"]["converged"] is True
    assert "pandapipes" in h["solvers"]["hydraulics"]["library"]
    assert h["solvers"]["warp_spatial"]["status"] == "ok"
    assert h["solvers"]["warp_spatial"]["warp_version"].startswith("1.20")
    loaded = h["solvers"]["fmu"]["loaded_fmus"]
    assert any(f.get("name") == "VPS5HeaterCDU" and f.get("native_binary") is True for f in loaded), f"Native FMU not loaded: {loaded}"

    ot_h = get_json(f"{OT}/health")
    assert ot_h["status"] == "ok"
    assert ot_h["bidirectional"] is True
    assert len(ot_h.get("opcua_writable_commands", [])) >= 5
    assert "ActiveSiteId" in ot_h.get("opcua_canonical_nodes", [])
    assert "PrimaryFeedRate" in ot_h.get("opcua_canonical_nodes", [])


def test_02_openusd_simready_stage():
    with urllib.request.urlopen(f"{BASE}/api/plant/openusd", timeout=15) as resp:
        usda = resp.read().decode("utf-8")
    assert usda.startswith("#usda 1.0")
    assert "metersPerUnit = 1.0" in usda
    assert "rel simready:outlets =" in usda
    assert 'simready:unitId = "VPS-5"' in usda
    assert len(usda) > 50000


def test_03_multistage_peng_robinson_vle_and_steam():
    post_json(f"{BASE}/api/sim/clock", {"paused": True, "reset": True})
    heavy = post_json(f"{BASE}/api/sim/controls", {"crude_api": 22.0})
    light = post_json(f"{BASE}/api/sim/controls", {"crude_api": 40.0})
    assert "5-Stage PRMIX VLE Cascade" in light["thermo"]["library"]
    assert heavy["thermo"]["rho_api_kg_m3"] > light["thermo"]["rho_api_kg_m3"] + 70.0
    assert light["thermo"]["cdu_flash_vapor_frac"] > heavy["thermo"]["cdu_flash_vapor_frac"]
    # Light crude yields more Naphtha + Kero and less Vac Resid via 5-stage flash cascade
    assert light["thermo"]["cuts_mass_frac"]["naphtha"] > heavy["thermo"]["cuts_mass_frac"]["naphtha"]
    assert heavy["thermo"]["cuts_mass_frac"]["vac_resid"] > light["thermo"]["cuts_mass_frac"]["vac_resid"]
    assert 3100.0 < light["steam"]["enthalpy_kj_kg"] < 3500.0


def test_04_native_fmi2_fmu_fouling_physics():
    post_json(f"{BASE}/api/sim/clock", {"paused": True, "reset": True})
    clean = post_json(f"{BASE}/api/sim/clock", {"step_dt_s": 600})
    ht_clean = clean["fmu"]["vps5_fired_heater"]
    assert "native-fmi2-fmu" in ht_clean["mode"]
    assert ht_clean["duty_mw"] > 80.0

    # Increase heater fouling factor -> tube skin temperature must rise physically via RK4 ODE in C FMU!
    post_json(f"{BASE}/api/sim/controls", {"hx_fouling_factor": 0.65})
    fouled = post_json(f"{BASE}/api/sim/clock", {"step_dt_s": 1800})
    ht_fouled = fouled["fmu"]["vps5_fired_heater"]
    assert ht_fouled["tube_skin_f"] > ht_clean["tube_skin_f"] + 25.0, (
        f"Expected tube skin rise under fouling: clean={ht_clean['tube_skin_f']} fouled={ht_fouled['tube_skin_f']}"
    )


def test_05_simclock_timescale_and_mass_conservation():
    post_json(f"{BASE}/api/sim/clock", {"paused": True, "reset": True})
    s0 = get_json(f"{BASE}/api/sim/state")
    assert s0["clock"]["sim_time_s"] == 0.0

    post_json(f"{BASE}/api/sim/controls", {"crude_receipt_bpcd": 700000, "crude_charge_bpcd": 600000})
    s1 = post_json(f"{BASE}/api/sim/clock", {"step_dt_s": 36000})
    assert abs(s1["clock"]["sim_time_s"] - 36000.0) < 1.0
    assert s1["utilities"]["mass_closure_err_pct"] < 0.1

    dv_mmbbl = s1["zone_balances"]["crude"]["volume_mmbbl"] - s0["zone_balances"]["crude"]["volume_mmbbl"]
    assert 0.035 < dv_mmbbl < 0.050, f"Unexpected crude inventory delta: {dv_mmbbl} MMBBL"


def test_06_pandapipes_vps5_turnaround_ullage_and_cooldown():
    post_json(f"{BASE}/api/sim/clock", {"paused": True, "reset": True})
    before = get_json(f"{BASE}/api/sim/state")
    crude_fill_before = before["zone_balances"]["crude"]["fill_pct"]
    vps5_temp_before = before["units"]["VPS-5"]["temp_k"]

    post_json(f"{BASE}/api/sim/controls", {"toggle_unit_outage": "VPS-5"})
    after = post_json(f"{BASE}/api/sim/clock", {"step_dt_s": 43200})  # 12 simulated hours

    assert after["hydraulics"]["converged"] is True
    assert after["units"]["VPS-5"]["status"] == "TURNAROUND"
    assert after["units"]["VPS-5"]["flow_bpcd"] == 0.0
    assert after["zone_balances"]["crude"]["fill_pct"] > crude_fill_before + 1.0
    assert after["zone_balances"]["crude"]["hours_to_hh_90"] is not None
    assert after["units"]["VPS-5"]["temp_k"] < vps5_temp_before - 40.0
    assert after["fmu"]["vps5_fired_heater"]["duty_mw"] == 0.0


def test_07_warp_plume_and_joint_csv_calibration():
    post_json(f"{BASE}/api/sim/clock", {"paused": True, "reset": True})
    post_json(f"{BASE}/api/sim/controls", {"flare_override_mscfh": 180.0, "wind_mph": 18.0, "wind_dir_deg": 210.0})
    st = post_json(f"{BASE}/api/sim/clock", {"step_dt_s": 120})
    plume = st["plume"]
    assert plume["available"] is True
    assert plume["max_conc_ppm"] > 1.0
    assert plume["active_voxels"] > 5

    # Build a physically exact multi-column historian CSV (true roughness=0.28 mm, K=1.20, fouling=0.35)
    import math
    rows = ["flow_kg_s,dp_bar,duty_mw,coil_out_k,tube_skin_k"]
    rho, mu, L, D = 868.0, 0.0045, 1450.0, 0.914
    area = 0.78539816 * D * D
    ua = 3.9e6 * (1.0 - 0.52 * 0.35)
    eff = 0.86 - 0.14 * 0.35
    for mdot in (500.0, 650.0, 800.0, 950.0, 1100.0):
        v = mdot / (rho * area)
        re = max(4000.0, rho * v * D / mu)
        fd = 0.25 / (math.log10((0.28 * 0.001) / (3.7 * D) + 5.74 / (re ** 0.9)) ** 2)
        dp = (fd * (L / D) + 1.20) * 0.5 * rho * v * v * 1e-5
        duty = 95.0 + (mdot - 450.0) * 0.11
        skin = 635.0 + (duty * 1e6 * eff) / ua
        rows.append(f"{mdot:.1f},{dp:.5f},{duty:.2f},635.0,{skin:.2f}")
    csv_sample = "\n".join(rows) + "\n"
    cal = post_json(f"{BASE}/api/sim/calibrate", {"csv_text": csv_sample, "iterations": 120, "apply_result": True})
    assert cal["thermal_calibrated"] is True
    assert cal["error_reduction_pct"] > 90.0, f"Calibration did not converge: {cal}"
    assert abs(cal["fitted_fouling_factor"] - 0.35) < 0.04


def test_08_bidirectional_modbus_coil_writeback():
    post_json(f"{BASE}/api/sim/clock", {"paused": True, "reset": True})
    # Write Modbus Coil 0 (VPS-5 Online) = False over live TCP port 5025!
    _modbus_write_single_coil("127.0.0.1", 5025, 0, False)
    time.sleep(0.8)
    st = get_json(f"{BASE}/api/sim/state")
    assert "VPS-5" in st["offline_units"], f"Modbus coil write did not trip VPS-5 offline: {st['offline_units']}"

    # Restore VPS-5 Online = True via Modbus Coil 0
    _modbus_write_single_coil("127.0.0.1", 5025, 0, True)
    time.sleep(0.8)
    st2 = get_json(f"{BASE}/api/sim/state")
    assert "VPS-5" not in st2["offline_units"]

    audit = get_json(f"{OT}/audit")
    assert audit["count"] >= 2

    # Resume 60x clock and verify Web UI
    post_json(f"{BASE}/api/sim/clock", {"paused": False, "reset": True, "sim_speed": 60.0})
    with urllib.request.urlopen(f"{UI}/", timeout=10) as resp:
        assert resp.status == 200
        html = resp.read().decode("utf-8")
        assert "trend-canvas" in html
        assert "camera-modal" in html
        assert "chat-drawer" in html


def _mcp_rpc(method: str, params: dict, session_id: str | None = None, req_id: int = 1, endpoint: str = "/mcp"):
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    if session_id:
        headers["mcp-session-id"] = session_id
    payload = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}
    req = urllib.request.Request(
        f"{MCP}{endpoint}",
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        sid = resp.headers.get("mcp-session-id") or session_id
        raw = resp.read().decode("utf-8")
        if raw.strip().startswith("{"):
            return json.loads(raw), sid
        # Parse SSE stream `data: {...}`
        for line in raw.splitlines():
            if line.startswith("data:"):
                data = line[len("data:") :].strip()
                if data:
                    return json.loads(data), sid
        raise AssertionError(f"Unparseable MCP response: {raw[:400]}")


def test_09_twin_mcp_server_and_tools():
    h = get_json(f"{MCP}/health")
    assert h["status"] == "ok"
    assert h["tool_count"] == 16, f"Expected 16 fleet MCP tools, got {h}"
    assert h["site_tool_count"] == 13
    assert "motiva_port_arthur" in h["site_endpoints"]
    assert "sabine_pass_lng" in h["site_endpoints"]
    assert "get_plant_overview" in h["tools"]
    assert "list_and_compare_sites" in h["tools"]
    assert "switch_active_site" in h["tools"]

    tools_rest = get_json(f"{MCP}/tools")
    assert len(tools_rest["tools"]) == 16

    # Real MCP Streamable HTTP JSON-RPC handshake + tools/call
    init_resp, sid = _mcp_rpc(
        "initialize",
        {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "gcc-verify", "version": "1.0.0"},
        },
        req_id=1,
    )
    assert "result" in init_resp, f"MCP initialize failed: {init_resp}"

    notif_headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    if sid:
        notif_headers["mcp-session-id"] = sid
    notif_req = urllib.request.Request(
        f"{MCP}/mcp",
        data=json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}).encode("utf-8"),
        headers=notif_headers,
        method="POST",
    )
    with urllib.request.urlopen(notif_req, timeout=10) as _:
        pass

    list_resp, sid = _mcp_rpc("tools/list", {}, session_id=sid, req_id=2)
    tool_names = [t["name"] for t in list_resp["result"]["tools"]]
    assert len(tool_names) == 16
    assert "run_fleet_scenario" in tool_names
    assert "inspect_unit" in tool_names
    assert "list_and_compare_sites" in tool_names

    call_resp, _ = _mcp_rpc(
        "tools/call",
        {"name": "inspect_unit", "arguments": {"unit_id": "VPS-5"}},
        session_id=sid,
        req_id=3,
    )
    text_blob = call_resp["result"]["content"][0]["text"]
    parsed = json.loads(text_blob)
    assert parsed["unit_id"] == "VPS-5"
    assert "native_fmu" in parsed


def test_10_spatial_cameras_and_plant_chat():
    post_json(f"{BASE}/api/sim/clock", {"paused": True, "reset": True})

    # 1. Verify all 6 spatial camera / FLIR / IIoT sensor feeds
    feeds_resp = get_json(f"{BASE}/api/sensors/feeds")
    assert feeds_resp["count"] == 6, f"Expected 6 spatial feeds, got {feeds_resp['count']}"
    feed_ids = {f["id"] for f in feeds_resp["feeds"]}
    assert {"CAM-FLARE-IR", "CAM-CRUDE-WALK", "CAM-VPS5-HEATER", "CAM-PAD1-RACK", "SNS-H2S-FENCE", "SNS-VIB-PUMP"} == feed_ids

    # 1b. Verify all 4 visual camera 5-second MP4 loops are served by web-ui
    cam_feeds = [f for f in feeds_resp["feeds"] if f["kind"].startswith("camera_")]
    assert len(cam_feeds) == 4
    for cf in cam_feeds:
        assert cf.get("video_url", "").startswith("/media/cam-"), f"Missing video_url on {cf['id']}"
        with urllib.request.urlopen(f"{UI}{cf['video_url']}", timeout=10) as vr:
            assert vr.status == 200
            blob = vr.read()
            assert len(blob) > 100_000, f"MP4 too small for {cf['id']}: {len(blob)} bytes"

    # 2. Verify alarm cueing reacts when VPS-5 is tripped offline
    post_json(f"{BASE}/api/sim/controls", {"toggle_unit_outage": "VPS-5"})
    feeds_alarm = get_json(f"{BASE}/api/sensors/feeds")
    vps5_cam = next(f for f in feeds_alarm["feeds"] if f["id"] == "CAM-VPS5-HEATER")
    assert vps5_cam["alarm"] is True, f"Expected CAM-VPS5-HEATER alarm=True during VPS-5 outage: {vps5_cam}"
    post_json(f"{BASE}/api/sim/controls", {"toggle_unit_outage": "VPS-5"})  # restore

    # 3. Verify fast deterministic chat + structured UI actions
    c_vps5 = post_json(f"{BASE}/api/chat", {"question": "Inspect VPS-5 heater status and tube skin", "use_llm": False})
    assert "VPS-5" in c_vps5["answer"]
    assert any(a["type"] == "focus_unit" and a["unit_id"] == "VPS-5" for a in c_vps5.get("actions", []))

    c_tank = post_json(f"{BASE}/api/chat", {"question": "Show tank 0 level and hydrostatic head", "use_llm": False})
    assert "Tank #0" in c_tank["answer"] or "tank 0" in c_tank["answer"].lower()
    assert any(a["type"] == "focus_tank" and a["tank_index"] == 0 for a in c_tank.get("actions", []))

    c_cam = post_json(f"{BASE}/api/chat", {"question": "Open the flare IR camera feed", "use_llm": False})
    assert "CAM-FLARE-IR" in c_cam["answer"]
    assert any(a["type"] == "open_camera" and a["feed_id"] == "CAM-FLARE-IR" for a in c_cam.get("actions", []))

    c_ot = post_json(f"{BASE}/api/chat", {"question": "Check Modbus and OPC-UA audit log", "use_llm": False})
    assert "OPC-UA" in c_ot["answer"] or "Modbus" in c_ot["answer"]

    # 3b. Verify live agentic LM Studio tool-calling (if connected)
    chat_st = get_json(f"{BASE}/api/chat/status")
    if chat_st.get("connected") and chat_st.get("loaded_model"):
        assert chat_st.get("agentic_tools", 0) >= 17
        c_llm = post_json(
            f"{BASE}/api/chat",
            {"question": "Use the inspect_tank tool to inspect tank 42 and state its zone, fill %, and hydrostatic PSI.", "use_llm": True},
            timeout=75,
        )
        assert c_llm.get("lmstudio_connected") is True, f"Expected live LM Studio reply, got: {c_llm}"
        assert c_llm.get("agentic") is True, f"Expected agentic=True, got: {c_llm}"
        assert any(t["name"] == "inspect_tank" for t in c_llm.get("tool_trace", [])), f"Expected inspect_tank tool call: {c_llm}"
        assert any(a["type"] == "focus_tank" and a["tank_index"] == 42 for a in c_llm.get("actions", []))
        assert len(c_llm["answer"]) > 15

    # 4. Verify web-ui nginx proxy to twin-mcp
    proxy_mcp = get_json(f"{UI}/mcp-api/health")
    assert proxy_mcp["status"] == "ok" and proxy_mcp["tool_count"] == 16

    # Leave clock running cleanly at 60x
    post_json(f"{BASE}/api/sim/clock", {"paused": False, "reset": True, "sim_speed": 60.0})


def test_11_cyber_lab_fdi_spoof_and_ids():
    # 1. Trigger Stuxnet-style Tank FDI Spoof -> OT register frozen while real tanks climb!
    res = post_json(f"{BASE}/api/cyber/scenario", {"scenario_id": "tank_fdi_spoof", "reset_first": True}, timeout=30)
    ids = res["cyber_lab"]["ids"]
    assert ids["status"] == "ALERT", f"Expected IDS ALERT during tank_fdi_spoof: {ids}"
    assert any(a["id"] == "IDS-FDI-001" and a["severity"] == "CRITICAL" for a in ids["alerts"]), f"Missing IDS-FDI-001: {ids}"
    rvp = ids["reported_vs_physics"]
    assert rvp["residual_delta"] >= 2.0, f"Expected large FDI residual delta: {rvp}"

    # Verify ot-gateway /ids directly agrees
    ot_ids = get_json(f"{OT}/ids")
    assert ot_ids["spoof"]["active"] is True
    assert ot_ids["alert_count"] >= 1

    # 2. Trigger Unauthorized Modbus FC 0x05 Trip -> real Modbus coil packet trips VPS-5 & fires IDS-OT-WRITE-002
    res2 = post_json(f"{BASE}/api/cyber/scenario", {"scenario_id": "modbus_vps5_trip", "reset_first": True}, timeout=30)
    assert "VPS-5" in res2["offline_units"]
    ids2 = res2["cyber_lab"]["ids"]
    assert any(a["id"] == "IDS-OT-WRITE-002" for a in ids2["alerts"]), f"Missing IDS-OT-WRITE-002: {ids2}"

    # 3. Contain & Restore -> spoof cleared, VPS-5 online, IDS back to NOMINAL
    res3 = post_json(f"{BASE}/api/cyber/contain", {"reset_sim": True}, timeout=30)
    assert res3["offline_units"] == []
    assert res3["cyber_lab"]["active_drill"] is None
    assert res3["cyber_lab"]["ids"]["spoof"]["active"] is False
    assert res3["cyber_lab"]["ids"]["alert_count"] == 0, f"Expected 0 IDS alerts after containment: {res3['cyber_lab']['ids']}"

    # Leave clock running cleanly at 60x
    post_json(f"{BASE}/api/sim/clock", {"paused": False, "reset": True, "sim_speed": 60.0})


def test_12_vps5_equipment_skid_cascading_physics_and_attacks():
    post_json(f"{BASE}/api/sim/clock", {"paused": True, "reset": True})

    # 1. Verify 14-asset VPS-5 Skid + OpenUSD child prims + real fluids/ht solvers
    skid = get_json(f"{BASE}/api/skid/vps5")
    assert skid["summary"]["asset_count"] == 14
    assert "fluids.control_valve" in skid["libraries"]["valves"]
    assert "ht.hx" in skid["libraries"]["heat_exchangers"]
    assert skid["equipment_by_tag"]["FV-101"]["metrics"]["isa75_cv"] > 50.0
    assert skid["summary"]["k101_in_surge"] is False
    assert skid["summary"]["psv_lifted"] is False

    with urllib.request.urlopen(f"{BASE}/api/plant/openusd", timeout=15) as resp:
        usda = resp.read().decode("utf-8")
    assert 'def Scope "Equipment"' in usda
    assert 'custom string dexpi:tag = "K-101"' in usda
    assert 'custom string dexpi:tag = "PSV-101"' in usda

    # 2. Cascading E-102 preheat fouling -> drops H-101 inlet temp & increases H-101 fired duty!
    duty_clean = skid["equipment_by_tag"]["H-101"]["metrics"]["duty_mw"]
    inlet_clean = skid["summary"]["preheat_out_f"]
    fouled = post_json(f"{BASE}/api/skid/vps5/controls", {"e102_fouling_rf": 0.0028})
    inlet_fouled = fouled["vps5_skid"]["summary"]["preheat_out_f"]
    duty_fouled = fouled["vps5_skid"]["equipment_by_tag"]["H-101"]["metrics"]["duty_mw"]
    assert inlet_fouled < inlet_clean - 25.0, f"Expected preheat drop under E-102 fouling: {inlet_clean} -> {inlet_fouled}"
    assert duty_fouled > duty_clean + 15.0, f"Expected H-101 duty increase under E-102 fouling: {duty_clean} -> {duty_fouled}"

    # 3. Equipment Cyber Attack #1: K-101 Compressor Surge -> fires IDS-SURGE-006 CRITICAL
    surge = post_json(f"{BASE}/api/cyber/scenario", {"scenario_id": "k101_surge_attack", "reset_first": True}, timeout=30)
    assert surge["vps5_skid"]["summary"]["k101_in_surge"] is True
    assert surge["vps5_skid"]["summary"]["k101_surge_margin_pct"] < 0.0
    assert any(a["id"] == "IDS-SURGE-006" for a in surge["cyber_lab"]["ids"]["alerts"]), f"Missing IDS-SURGE-006: {surge['cyber_lab']['ids']}"

    # 4. Equipment Cyber Attack #2: PSV-101 Overpressure Lift -> relieves into FL-MAIN & fires IDS-PSV-007 CRITICAL
    psv = post_json(f"{BASE}/api/cyber/scenario", {"scenario_id": "psv_overpressure", "reset_first": True}, timeout=30)
    assert psv["vps5_skid"]["summary"]["psv_lifted"] is True
    assert psv["vps5_skid"]["summary"]["psv_relief_mscfh"] > 50.0
    assert psv["utilities"]["flare_mscfh"] > 60.0
    assert any(a["id"] == "IDS-PSV-007" for a in psv["cyber_lab"]["ids"]["alerts"]), f"Missing IDS-PSV-007: {psv['cyber_lab']['ids']}"

    # 5. Clean containment returns skid + plant to nominal
    clean = post_json(f"{BASE}/api/cyber/contain", {"reset_sim": True}, timeout=30)
    assert clean["vps5_skid"]["summary"]["alarm_count"] == 0
    assert clean["cyber_lab"]["ids"]["alert_count"] == 0
    post_json(f"{BASE}/api/sim/clock", {"paused": False, "reset": True, "sim_speed": 60.0})


def test_13_multi_skid_fccu_dcu_hcu_physics_and_ids():
    post_json(f"{BASE}/api/sim/clock", {"paused": True, "reset": True})

    # 1. Verify all 4 Tier-2 skids (44 total sub-assets) + OpenUSD child prims
    skids = get_json(f"{BASE}/api/skids")
    assert skids["count"] == 4
    assert skids["total_assets"] == 44, f"Expected 44 total skid assets, got {skids['total_assets']}"
    assert set(skids["order"]) == {"VPS-5", "FCCU-3", "DCU-2", "HCU-2"}

    with urllib.request.urlopen(f"{BASE}/api/plant/openusd", timeout=15) as resp:
        usda = resp.read().decode("utf-8")
    assert 'custom string dexpi:tag = "REG-301"' in usda
    assert 'custom string dexpi:tag = "D-201A"' in usda
    assert 'custom string dexpi:tag = "R-401"' in usda

    # 2. FCCU-3 Regenerator Afterburn -> fires IDS-FCC-008 CRITICAL
    fcc = post_json(f"{BASE}/api/skids/FCCU-3/controls", {"k301_air_pct": 128.0, "sv301_pos_pct": 38.0})
    assert fcc["unit_skids"]["FCCU-3"]["summary"]["afterburn_alarm"] is True
    time.sleep(0.8)
    ids_fcc = get_json(f"{OT}/ids")
    assert any(a["id"] == "IDS-FCC-008" for a in ids_fcc["alerts"]), f"Missing IDS-FCC-008: {ids_fcc}"
    post_json(f"{BASE}/api/skids/FCCU-3/controls", {"reset": True})

    # 3. HCU-2 Exothermic Reactor Runaway -> fires IDS-HCU-009 CRITICAL; BDV-401 blowdown vents to FL-MAIN
    hcu = post_json(f"{BASE}/api/skids/HCU-2/controls", {"tv401_auto": False, "tv401_pos_pct": 0.0, "h2_purity_pct": 68.0})
    assert hcu["unit_skids"]["HCU-2"]["summary"]["rx_runaway"] is True
    time.sleep(0.8)
    ids_hcu = get_json(f"{OT}/ids")
    assert any(a["id"] == "IDS-HCU-009" for a in ids_hcu["alerts"]), f"Missing IDS-HCU-009: {ids_hcu}"

    bdv = post_json(f"{BASE}/api/skids/HCU-2/controls", {"bdv401_open": True})
    assert bdv["utilities"]["flare_mscfh"] > 200.0
    post_json(f"{BASE}/api/skids/HCU-2/controls", {"reset": True})

    # 4. DCU-2 Coke Drum Foamover -> fires IDS-DCU-010 HIGH
    dcu = post_json(f"{BASE}/api/skids/DCU-2/controls", {"antifoam_enabled": False, "fv205_pos_pct": 92.0, "pv202_pos_pct": 14.0})
    assert dcu["unit_skids"]["DCU-2"]["summary"]["foamover_alarm"] is True
    time.sleep(0.8)
    ids_dcu = get_json(f"{OT}/ids")
    assert any(a["id"] == "IDS-DCU-010" for a in ids_dcu["alerts"]), f"Missing IDS-DCU-010: {ids_dcu}"

    # 5. Clean reset returns everything to nominal
    post_json(f"{BASE}/api/sim/clock", {"paused": False, "reset": True, "sim_speed": 60.0})
    time.sleep(0.8)
    ids_end = get_json(f"{OT}/ids")
    assert ids_end["alert_count"] == 0, f"Expected 0 alerts after reset: {ids_end}"


def test_14_site_pack_registry_and_schema():
    # 1. Verify SiteRegistry endpoints & active site metadata
    sites = get_json(f"{BASE}/api/sites")
    assert sites["active_site_id"] == "motiva_port_arthur"
    assert sites["count"] >= 1
    assert any(s["site_id"] == "motiva_port_arthur" and s["active"] is True for s in sites["sites"])

    # 2. Verify schema-driven UI contract & OT manifest contract
    prof = get_json(f"{BASE}/api/plant/profile")
    assert prof["site_id"] == "motiva_port_arthur"
    ui = prof["ui_schema"]
    assert len(ui["controls"]) == 4
    assert len(ui["outage_buttons"]) == 6
    assert len(ui["cyber_scenarios"]) == 6
    assert len(ui["trend_series"]) == 3
    assert set(ui["skid_unit_ids"]) == {"VPS-5", "FCCU-3", "DCU-2", "HCU-2"}

    st = get_json(f"{BASE}/api/sim/state")
    assert st["site_id"] == "motiva_port_arthur"
    assert len(st["ui_cards"]["eos_cards"]) == 4
    assert len(st["ui_cards"]["physics_cards"]) == 6
    assert st["ot_manifest"]["site_id"] == "motiva_port_arthur"
    assert len(st["ot_manifest"]["coil_unit_map"]) == 6

    # 3. Verify site re-selection round-trip cleanly resets and returns full profile + state
    sel = post_json(f"{BASE}/api/sites/select", {"site_id": "motiva_port_arthur"})
    assert sel["active_site_id"] == "motiva_port_arthur"
    assert sel["profile"]["site_id"] == "motiva_port_arthur"
    assert sel["state"]["site_id"] == "motiva_port_arthur"

    # 4. Verify parameterized Warp plume supports dense_vapor mode & custom domain span
    wp_dense = post_json(
        f"{WARP}/plume/step",
        {
            "sim_dt_s": 60.0,
            "source_x_m": 0.0,
            "source_z_m": 0.0,
            "source_elev_m": 30.0,
            "domain_span_m": 3200.0,
            "meters_per_scene_unit": 20.0,
            "buoyancy_mode": "dense_vapor",
            "emission_rate_mscfh": 120.0,
            "wind_mph": 12.0,
            "wind_dir_deg": 180.0,
        },
    )
    assert wp_dense["buoyancy_mode"] == "dense_vapor"
    assert wp_dense["domain_span_m"] == 3200.0
    assert wp_dense["max_conc_ppm"] > 0.5
    post_json(f"{WARP}/plume/reset", {})

    # Leave clock running cleanly at 60x
    post_json(f"{BASE}/api/sim/clock", {"paused": False, "reset": True, "sim_speed": 60.0})


def test_15_sabine_pass_lng_site_switch_physics_skids_and_ids():
    # 1. Verify both sites are registered
    sites = get_json(f"{BASE}/api/sites")
    assert sites["count"] >= 2
    site_ids = {s["site_id"] for s in sites["sites"]}
    assert {"motiva_port_arthur", "sabine_pass_lng"}.issubset(site_ids)

    # 2. Hot-switch active site to Cheniere Sabine Pass LNG
    sw = post_json(f"{BASE}/api/sites/select", {"site_id": "sabine_pass_lng"}, timeout=45)
    assert sw["active_site_id"] == "sabine_pass_lng"
    prof = sw["profile"]
    st = sw["state"]
    assert prof["site_id"] == "sabine_pass_lng"
    assert len(prof["units"]) == 16
    assert len(prof["geospatial"]["tanks"]) >= 5
    assert st["thermo"]["t_sat_c"] < -155.0, f"Expected CoolProp cryogenic LNG temp: {st['thermo']}"
    assert 390.0 < st["thermo"]["rho_lng_kg_m3"] < 460.0
    assert st["hydraulics"]["converged"] is True
    assert st["plume"]["buoyancy_mode"] == "dense_vapor"
    assert st["plume"]["color_hex"] == "#38bdf8"
    assert "CH4" in st["plume"]["species"]
    assert st["flow_unit"] == "m³/h"
    assert st["volume_unit"] == "m³"

    # 3. Verify OpenUSD SimReady export & 3 Tier-2 cryogenic skids (30 DEXPI assets)
    skids = get_json(f"{BASE}/api/skids")
    assert skids["count"] == 3
    assert skids["total_assets"] == 30
    assert set(skids["order"]) == {"TRAIN-1", "BOG-1", "BERTH-1"}
    with urllib.request.urlopen(f"{BASE}/api/plant/openusd", timeout=15) as resp:
        usda = resp.read().decode("utf-8")
    assert "Cheniere Sabine Pass LNG Terminal" in usda
    assert 'custom string simready:flowUnit = "m³/h"' in usda
    assert 'custom string simready:volumeUnit = "m³"' in usda
    assert 'custom string dexpi:tag = "E-501"' in usda
    assert 'custom string dexpi:tag = "ESD-701"' in usda

    # 4. Verify LNG media loops & site-driven hud_strip served by web-ui
    feeds = get_json(f"{BASE}/api/sensors/feeds")
    assert feeds["count"] == 6
    for f in feeds["feeds"]:
        if f["kind"].startswith("camera_"):
            assert f.get("hud_strip"), f"Missing site-driven hud_strip on {f['id']}"
            with urllib.request.urlopen(f"{UI}{f['video_url']}", timeout=10) as vr:
                assert vr.status == 200
                assert len(vr.read()) > 80_000

    # 5. Verify LNG Cyber Lab Drill: Tank Rollover & BOG Trip -> IDS-LNG-BOG-001 CRITICAL
    roll = post_json(f"{BASE}/api/cyber/scenario", {"scenario_id": "lng_tank_rollover_bog", "reset_first": True}, timeout=30)
    ids = roll["cyber_lab"]["ids"]
    assert any(a["id"] == "IDS-LNG-BOG-001" and a["severity"] == "CRITICAL" for a in ids["alerts"]), f"Missing IDS-LNG-BOG-001: {ids}"

    # 6. Verify Berth-1 ESD Bypass Attack -> IDS-LNG-ESD-003 CRITICAL
    esd = post_json(f"{BASE}/api/cyber/scenario", {"scenario_id": "lng_berth_esd_attack", "reset_first": True}, timeout=30)
    ids2 = esd["cyber_lab"]["ids"]
    assert any(a["id"] == "IDS-LNG-ESD-003" and a["severity"] == "CRITICAL" for a in ids2["alerts"]), f"Missing IDS-LNG-ESD-003: {ids2}"

    # 7. Contain & restore Sabine Pass, then cleanly switch back to Motiva Port Arthur
    clean = post_json(f"{BASE}/api/cyber/contain", {"reset_sim": True}, timeout=30)
    assert clean["cyber_lab"]["ids"]["alert_count"] == 0
    back = post_json(f"{BASE}/api/sites/select", {"site_id": "motiva_port_arthur"}, timeout=30)
    assert back["active_site_id"] == "motiva_port_arthur"
    post_json(f"{BASE}/api/sim/clock", {"paused": False, "reset": True, "sim_speed": 60.0})


def test_16_per_site_mcp_endpoints_and_cross_site_comparison():
    # Ensure Motiva is currently active in the HUD
    post_json(f"{BASE}/api/sites/select", {"site_id": "motiva_port_arthur"}, timeout=30)

    # 1. Verify /api/sites/compare returns BOTH sites without changing active_site_id
    comp = get_json(f"{BASE}/api/sites/compare")
    assert comp["active_site_id"] == "motiva_port_arthur"
    assert comp["site_count"] >= 2
    by_id = {s["site_id"]: s for s in comp["sites"]}
    assert by_id["motiva_port_arthur"]["skid_total_assets"] == 44
    assert by_id["sabine_pass_lng"]["skid_total_assets"] == 30

    # 2. Verify twin-mcp /sites discovery endpoint
    mcp_sites = get_json(f"{MCP}/sites")
    assert mcp_sites["fleet_mcp"]["endpoint"] == "/mcp"
    eps = {s["site_id"]: s["endpoint"] for s in mcp_sites["site_mcps"]}
    assert eps["motiva_port_arthur"] == "/sites/motiva_port_arthur/mcp"
    assert eps["sabine_pass_lng"] == "/sites/sabine_pass_lng/mcp"

    # 3. Call site-scoped Sabine Pass LNG MCP endpoint while Motiva stays active in HUD!
    init_sp, sid_sp = _mcp_rpc(
        "initialize",
        {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "sp-verify", "version": "1.0"}},
        req_id=10,
        endpoint="/sites/sabine_pass_lng/mcp",
    )
    assert "result" in init_sp
    sp_notif = urllib.request.Request(
        f"{MCP}/sites/sabine_pass_lng/mcp",
        data=json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "mcp-session-id": sid_sp},
        method="POST",
    )
    with urllib.request.urlopen(sp_notif, timeout=10):
        pass
    sp_call, _ = _mcp_rpc(
        "tools/call",
        {"name": "get_plant_overview", "arguments": {}},
        session_id=sid_sp,
        req_id=11,
        endpoint="/sites/sabine_pass_lng/mcp",
    )
    sp_overview = json.loads(sp_call["result"]["content"][0]["text"])
    assert sp_overview["site_id"] == "sabine_pass_lng"
    assert sp_overview["thermo"]["t_sat_c"] < -155.0

    # Confirm active HUD site was NOT disturbed by the Sabine Pass site-scoped MCP query!
    sites_after = get_json(f"{BASE}/api/sites")
    assert sites_after["active_site_id"] == "motiva_port_arthur"

    # 4. Call fleet cross-site comparison tool (`list_and_compare_sites`) on `/mcp`
    init_fl, sid_fl = _mcp_rpc(
        "initialize",
        {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "fleet-verify", "version": "1.0"}},
        req_id=20,
        endpoint="/mcp",
    )
    assert "result" in init_fl
    fl_notif = urllib.request.Request(
        f"{MCP}/mcp",
        data=json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "mcp-session-id": sid_fl},
        method="POST",
    )
    with urllib.request.urlopen(fl_notif, timeout=10):
        pass
    fl_call, _ = _mcp_rpc(
        "tools/call",
        {"name": "list_and_compare_sites", "arguments": {}},
        session_id=sid_fl,
        req_id=21,
        endpoint="/mcp",
    )
    fl_comp = json.loads(fl_call["result"]["content"][0]["text"])
    assert fl_comp["site_count"] >= 3
    assert {s["site_id"] for s in fl_comp["sites"]} >= {"motiva_port_arthur", "sabine_pass_lng", "basf_geismar"}


def test_17_basf_geismar_verbund_fmu_toxic_plume_and_mcp():
    # 1. Hot-switch active site to BASF Geismar, LA Verbund Complex
    sw = post_json(f"{BASE}/api/sites/select", {"site_id": "basf_geismar"}, timeout=45)
    assert sw["active_site_id"] == "basf_geismar"
    prof = sw["profile"]
    st = sw["state"]
    assert prof["site_id"] == "basf_geismar"
    assert len(prof["units"]) == 21
    assert len(prof["geospatial"]["tanks"]) >= 20
    assert st["flow_unit"] == "t/h"
    assert st["volume_unit"] == "m³"
    assert st["hydraulics"]["converged"] is True
    assert st["utilities"]["mass_closure_err_pct"] < 0.1, f"Bad mass closure: {st['utilities']}"
    for zkey, zb in st["zone_balances"].items():
        assert zb["tank_count"] >= 10, f"Zone {zkey} underpopulated: {zb}"
    assert st["thermo"]["eo_rho_kg_m3"] > 700.0
    assert st["thermo"]["aniline_rho_kg_m3"] > 900.0
    eo_fmu = st["fmu"].get("eo_reactor") or {}
    assert "EOReactorCSTR.fmu" in eo_fmu.get("mode", "")
    assert 235.0 <= eo_fmu["reactor_temp_c"] <= 252.0, f"Expected nominal R-801 ~242C, got {eo_fmu}"

    # 2. Verify OpenUSD SimReady export & 3 Tier-2 chemical skids (30 DEXPI assets)
    skids = get_json(f"{BASE}/api/skids")
    assert skids["count"] == 3
    assert skids["total_assets"] == 30
    assert set(skids["order"]) == {"EO-EG-1", "PHOSGENE-1", "CW-CHEM-1"}
    with urllib.request.urlopen(f"{BASE}/api/plant/openusd", timeout=15) as resp:
        usda = resp.read().decode("utf-8")
    assert "BASF Geismar Integrated Verbund Complex" in usda
    assert 'custom string simready:flowUnit = "t/h"' in usda
    assert 'custom string dexpi:tag = "R-801"' in usda
    assert 'custom string dexpi:tag = "SCRUB-901"' in usda

    # 3. Verify 4 BASF Nano Banana 5s MP4 camera loops & site-driven hud_strip
    feeds = get_json(f"{BASE}/api/sensors/feeds")
    assert feeds["count"] == 6
    for f in feeds["feeds"]:
        if f["kind"].startswith("camera_"):
            assert f.get("hud_strip"), f"Missing site-driven hud_strip on {f['id']}"
            with urllib.request.urlopen(f"{UI}{f['video_url']}", timeout=10) as vr:
                assert vr.status == 200
                assert len(vr.read()) > 80_000

    # 4. Verify compiled C FMI 2.0 EOReactorCSTR.fmu Arrhenius Thermal Runaway Drill -> IDS-BASF-EO-001
    runaway = post_json(f"{BASE}/api/cyber/scenario", {"scenario_id": "basf_eo_runaway_attack", "reset_first": True}, timeout=30)
    eo_sum = runaway["unit_skids"]["EO-EG-1"]["summary"]
    assert eo_sum["reactor_temp_c"] >= 278.0, f"Expected EO FMU Arrhenius runaway >=278C, got {eo_sum}"
    assert eo_sum["runaway_alarm"] is True
    assert any(a["id"] == "IDS-BASF-EO-001" and a["severity"] == "CRITICAL" for a in runaway["cyber_lab"]["ids"]["alerts"])

    # 5. Verify PHOSGENE-1 Caustic Scrubber Breach -> Dense Yellow-Green Cl2/COCl2 Plume & IDS-BASF-CL2-002
    cl2 = post_json(f"{BASE}/api/cyber/scenario", {"scenario_id": "basf_cl2_scrubber_leak", "reset_first": True}, timeout=30)
    assert cl2["plume"]["buoyancy_mode"] == "dense_vapor"
    assert cl2["plume"]["color_hex"] == "#84cc16"
    assert "Cl2" in cl2["plume"]["species"]
    assert cl2["plume"]["erpg2_ppm"] == 3.0
    assert cl2["unit_skids"]["PHOSGENE-1"]["summary"]["cl2_ppm"] >= 3.0
    assert any(a["id"] == "IDS-BASF-CL2-002" and a["severity"] == "CRITICAL" for a in cl2["cyber_lab"]["ids"]["alerts"])

    # 6. Contain & restore BASF Geismar, switch HUD back to Motiva, then verify isolated /sites/basf_geismar/mcp
    clean = post_json(f"{BASE}/api/cyber/contain", {"reset_sim": True}, timeout=30)
    assert clean["cyber_lab"]["ids"]["alert_count"] == 0
    post_json(f"{BASE}/api/sites/select", {"site_id": "motiva_port_arthur"}, timeout=30)

    init_b, sid_b = _mcp_rpc(
        "initialize",
        {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "basf-verify", "version": "1.0"}},
        req_id=30,
        endpoint="/sites/basf_geismar/mcp",
    )
    assert "result" in init_b
    b_notif = urllib.request.Request(
        f"{MCP}/sites/basf_geismar/mcp",
        data=json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "mcp-session-id": sid_b},
        method="POST",
    )
    with urllib.request.urlopen(b_notif, timeout=10):
        pass
    b_call, _ = _mcp_rpc(
        "tools/call",
        {"name": "get_plant_overview", "arguments": {}},
        session_id=sid_b,
        req_id=31,
        endpoint="/sites/basf_geismar/mcp",
    )
    b_overview = json.loads(b_call["result"]["content"][0]["text"])
    assert b_overview["site_id"] == "basf_geismar"
    assert b_overview["flow_unit"] == "t/h"
    assert get_json(f"{BASE}/api/sites")["active_site_id"] == "motiva_port_arthur"
    post_json(f"{BASE}/api/sim/clock", {"paused": False, "reset": True, "sim_speed": 60.0})


def test_18_gulf_coast_fleet_overview_regional_scenarios_and_mcp():
    # 1. Verify GET /api/fleet/overview across all 7 Gulf Coast facilities
    ov = get_json(f"{BASE}/api/fleet/overview")
    assert ov["site_count"] == 7
    assert len(ov["corridors"]) == 7
    assert len(ov["scenarios"]) == 4
    assert ov["totals"]["facilities"] == 7
    assert ov["totals"]["units"] == 129
    assert ov["totals"]["skids"] == 22
    assert ov["totals"]["skid_assets"] == 224

    # 2. Run Coordinated Gulf Coast ICS Cyber Campaign across all 7 facilities at once
    cy = post_json(f"{BASE}/api/fleet/scenario", {"scenario_id": "fleet_coordinated_cyber"}, timeout=60)
    assert cy["active_event"]["id"] == "fleet_coordinated_cyber"
    assert cy["totals"]["highest_severity"] == "CRITICAL"
    assert cy["totals"]["ids_alerts"] >= 7
    by_id = {s["site_id"]: s for s in cy["sites"]}
    for sid in ("motiva_port_arthur", "sabine_pass_lng", "lake_charles_cracker", "exxon_baton_rouge", "basf_geismar", "shell_geismar", "st_james_crude_hub"):
        assert by_id[sid]["status"] == "CRITICAL", f"Expected {sid} CRITICAL, got {by_id[sid]}"

    # 3. Verify preserve_state=True enters BASF Geismar directly inside the active toxic Cl2 breach
    sw = post_json(f"{BASE}/api/sites/select", {"site_id": "basf_geismar", "preserve_state": True}, timeout=30)
    assert sw["active_site_id"] == "basf_geismar"
    assert sw["state"]["unit_skids"]["PHOSGENE-1"]["summary"]["toxic_release"] is True
    assert sw["state"]["plume"]["color_hex"] == "#84cc16"

    # 4. Run Cat-3 Gulf Hurricane Landfall -> 115+ mph coastal winds & marine shut-ins
    hurr = post_json(f"{BASE}/api/fleet/scenario", {"scenario_id": "fleet_cat3_hurricane"}, timeout=60)
    assert hurr["active_event"]["id"] == "fleet_cat3_hurricane"
    h_by = {s["site_id"]: s for s in hurr["sites"]}
    assert h_by["sabine_pass_lng"]["wind_mph"] >= 110.0
    assert "BERTH-1" in h_by["sabine_pass_lng"]["offline_units"]
    assert "BARGE-DOCK" in h_by["basf_geismar"]["offline_units"]
    assert "DOCK-PLAINS" in h_by["st_james_crude_hub"]["offline_units"]

    # 5. Reset entire fleet cleanly & verify via /mcp fleet tool `run_fleet_scenario`
    rst = post_json(f"{BASE}/api/fleet/reset", {}, timeout=45)
    assert rst["active_event"] is None
    assert rst["totals"]["ids_alerts"] == 0

    init_fl, sid_fl = _mcp_rpc(
        "initialize",
        {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "fleet-scen-verify", "version": "1.0"}},
        req_id=40,
        endpoint="/mcp",
    )
    assert "result" in init_fl
    fl_notif = urllib.request.Request(
        f"{MCP}/mcp",
        data=json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "mcp-session-id": sid_fl},
        method="POST",
    )
    with urllib.request.urlopen(fl_notif, timeout=10):
        pass
    mcp_res, _ = _mcp_rpc(
        "tools/call",
        {"name": "run_fleet_scenario", "arguments": {"action": "overview"}},
        session_id=sid_fl,
        req_id=41,
        endpoint="/mcp",
    )
    mcp_ov = json.loads(mcp_res["result"]["content"][0]["text"])
    assert mcp_ov["totals"]["facilities"] == 7
    post_json(f"{BASE}/api/sites/select", {"site_id": "motiva_port_arthur"}, timeout=30)
    post_json(f"{BASE}/api/sim/clock", {"paused": False, "reset": True, "sim_speed": 60.0})


def test_19_st_james_crude_hub_water_hammer_rttm_and_mcp():
    sw = post_json(f"{BASE}/api/sites/select", {"site_id": "st_james_crude_hub"}, timeout=45)
    assert sw["active_site_id"] == "st_james_crude_hub"
    prof, st = sw["profile"], sw["state"]
    assert len(prof["units"]) == 18
    assert len(prof["geospatial"]["tanks"]) >= 12
    assert st["hydraulics"]["converged"] is True
    assert st["utilities"]["mass_closure_err_pct"] < 0.1
    assert st["flow_unit"] == "BPCD"

    skids = get_json(f"{BASE}/api/skids")
    assert skids["count"] == 3 and skids["total_assets"] == 30
    feeds = get_json(f"{BASE}/api/sensors/feeds")
    for f in feeds["feeds"]:
        if f["kind"].startswith("camera_"):
            with urllib.request.urlopen(f"{UI}{f['video_url']}", timeout=10) as vr:
                assert vr.status == 200 and len(vr.read()) > 80_000

    # Joukowsky Water-Hammer MAOP Breach -> IDS-SJ-SURGE-001
    wh = post_json(f"{BASE}/api/cyber/scenario", {"scenario_id": "sj_water_hammer_attack", "reset_first": True}, timeout=30)
    assert wh["unit_skids"]["LOCAP-48"]["summary"]["peak_press_bar"] >= 76.0
    assert any(a["id"] == "IDS-SJ-SURGE-001" for a in wh["cyber_lab"]["ids"]["alerts"])

    # Capline 40-in Rupture -> RTTM leak + dense VOC plume + IDS-SJ-LEAK-002
    lk = post_json(f"{BASE}/api/cyber/scenario", {"scenario_id": "sj_capline_leak_attack", "reset_first": True}, timeout=30)
    assert lk["unit_skids"]["CAPLINE-PS"]["summary"]["leak_bpcd"] >= 50_000.0
    assert lk["plume"]["buoyancy_mode"] == "dense_vapor"
    assert any(a["id"] == "IDS-SJ-LEAK-002" for a in lk["cyber_lab"]["ids"]["alerts"])

    clean = post_json(f"{BASE}/api/cyber/contain", {"reset_sim": True}, timeout=30)
    assert clean["cyber_lab"]["ids"]["alert_count"] == 0
    post_json(f"{BASE}/api/sites/select", {"site_id": "motiva_port_arthur"}, timeout=30)

    # Isolated /sites/st_james_crude_hub/mcp
    init_sj, sid_sj = _mcp_rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "sj-v", "version": "1.0"}}, req_id=50, endpoint="/sites/st_james_crude_hub/mcp")
    assert "result" in init_sj
    urllib.request.urlopen(urllib.request.Request(f"{MCP}/sites/st_james_crude_hub/mcp", data=json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}).encode(), headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "mcp-session-id": sid_sj}, method="POST"), timeout=10).close()
    sj_call, _ = _mcp_rpc("tools/call", {"name": "get_plant_overview", "arguments": {}}, session_id=sid_sj, req_id=51, endpoint="/sites/st_james_crude_hub/mcp")
    assert json.loads(sj_call["result"]["content"][0]["text"])["site_id"] == "st_james_crude_hub"


def test_20_lake_charles_cracker_fmu_ldpe_decomp_and_mcp():
    sw = post_json(f"{BASE}/api/sites/select", {"site_id": "lake_charles_cracker"}, timeout=45)
    assert sw["active_site_id"] == "lake_charles_cracker"
    prof, st = sw["profile"], sw["state"]
    assert len(prof["units"]) == 18
    assert len(prof["geospatial"]["tanks"]) >= 30
    assert st["hydraulics"]["converged"] is True
    assert st["utilities"]["mass_closure_err_pct"] < 0.1
    assert st["flow_unit"] == "t/h"
    cr_fmu = st["fmu"].get("cracker_furnace") or {}
    assert "EthaneCrackerFurnace.fmu" in cr_fmu.get("mode", "")
    assert 940.0 <= cr_fmu["tmt_c"] <= 1030.0

    skids = get_json(f"{BASE}/api/skids")
    assert skids["count"] == 3 and skids["total_assets"] == 30
    feeds = get_json(f"{BASE}/api/sensors/feeds")
    for f in feeds["feeds"]:
        if f["kind"].startswith("camera_"):
            with urllib.request.urlopen(f"{UI}{f['video_url']}", timeout=10) as vr:
                assert vr.status == 200 and len(vr.read()) > 80_000

    # Radiant Furnace Tube Creep FMU Attack -> TMT >= 1075 C + IDS-LC-TMT-001
    cr = post_json(f"{BASE}/api/cyber/scenario", {"scenario_id": "lc_furnace_creep_attack", "reset_first": True}, timeout=30)
    assert cr["unit_skids"]["CRACKER-FURN"]["summary"]["tmt_c"] >= 1075.0
    assert any(a["id"] == "IDS-LC-TMT-001" for a in cr["cyber_lab"]["ids"]["alerts"])

    # 2,600-Bar LDPE Decomp Event -> IDS-LC-LDPE-003
    ld = post_json(f"{BASE}/api/cyber/scenario", {"scenario_id": "lc_ldpe_decomp_attack", "reset_first": True}, timeout=30)
    assert ld["unit_skids"]["LDPE-1"]["summary"]["decomp_alarm"] is True
    assert any(a["id"] == "IDS-LC-LDPE-003" for a in ld["cyber_lab"]["ids"]["alerts"])

    clean = post_json(f"{BASE}/api/cyber/contain", {"reset_sim": True}, timeout=30)
    assert clean["cyber_lab"]["ids"]["alert_count"] == 0
    post_json(f"{BASE}/api/sites/select", {"site_id": "motiva_port_arthur"}, timeout=30)

    # Isolated /sites/lake_charles_cracker/mcp
    init_lc, sid_lc = _mcp_rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "lc-v", "version": "1.0"}}, req_id=60, endpoint="/sites/lake_charles_cracker/mcp")
    assert "result" in init_lc
    urllib.request.urlopen(urllib.request.Request(f"{MCP}/sites/lake_charles_cracker/mcp", data=json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}).encode(), headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "mcp-session-id": sid_lc}, method="POST"), timeout=10).close()
    lc_call, _ = _mcp_rpc("tools/call", {"name": "get_plant_overview", "arguments": {}}, session_id=sid_lc, req_id=61, endpoint="/sites/lake_charles_cracker/mcp")
    assert json.loads(lc_call["result"]["content"][0]["text"])["site_id"] == "lake_charles_cracker"
    post_json(f"{BASE}/api/sim/clock", {"paused": False, "reset": True, "sim_speed": 60.0})


def test_21_shell_geismar_and_exxon_baton_rouge_sites_and_mcp():
    # 1. Shell Geismar (1.3+ Mt/yr SHOP Alpha Olefins + EO/MEG FMU + 251 OSM tanks)
    sw_sh = post_json(f"{BASE}/api/sites/select", {"site_id": "shell_geismar"}, timeout=45)
    assert sw_sh["active_site_id"] == "shell_geismar"
    assert len(sw_sh["profile"]["units"]) == 16
    assert len(sw_sh["profile"]["geospatial"]["tanks"]) >= 200
    assert sw_sh["state"]["hydraulics"]["converged"] is True
    assert sw_sh["state"]["utilities"]["mass_closure_err_pct"] < 0.1
    sk_sh = get_json(f"{BASE}/api/skids")
    assert sk_sh["count"] == 3 and sk_sh["total_assets"] == 30
    exo = post_json(f"{BASE}/api/cyber/scenario", {"scenario_id": "shell_ao4_oligomer_exotherm", "reset_first": True}, timeout=30)
    assert exo["unit_skids"]["SHOP-AO4"]["summary"]["exotherm_alarm"] is True
    assert any(a["id"] == "IDS-SH-AO4-001" for a in exo["cyber_lab"]["ids"]["alerts"])
    post_json(f"{BASE}/api/cyber/contain", {"reset_sim": True}, timeout=30)

    # 2. ExxonMobil Baton Rouge Refinery (523.5k BPCD + PSLA-7 FMU + PCLA-3 FCCU + 583 OSM tanks)
    sw_xo = post_json(f"{BASE}/api/sites/select", {"site_id": "exxon_baton_rouge"}, timeout=45)
    assert sw_xo["active_site_id"] == "exxon_baton_rouge"
    assert len(sw_xo["profile"]["units"]) == 18
    assert len(sw_xo["profile"]["geospatial"]["tanks"]) >= 500
    assert sw_xo["state"]["hydraulics"]["converged"] is True
    assert sw_xo["state"]["utilities"]["mass_closure_err_pct"] < 0.1
    sk_xo = get_json(f"{BASE}/api/skids")
    assert sk_xo["count"] == 3 and sk_xo["total_assets"] == 30
    ab = post_json(f"{BASE}/api/cyber/scenario", {"scenario_id": "xom_fccu_afterburn_attack", "reset_first": True}, timeout=30)
    assert ab["unit_skids"]["PCLA-3"]["summary"]["afterburn_alarm"] is True
    assert any(a["id"] == "IDS-XOM-FCCU-002" for a in ab["cyber_lab"]["ids"]["alerts"])
    post_json(f"{BASE}/api/cyber/contain", {"reset_sim": True}, timeout=30)

    # 3. Verify isolated MCP endpoints for both new facilities
    for idx, sid in enumerate(("shell_geismar", "exxon_baton_rouge"), start=70):
        init_r, msid = _mcp_rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": f"v-{sid}", "version": "1.0"}}, req_id=idx, endpoint=f"/sites/{sid}/mcp")
        assert "result" in init_r
        urllib.request.urlopen(urllib.request.Request(f"{MCP}/sites/{sid}/mcp", data=json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}).encode(), headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream", "mcp-session-id": msid}, method="POST"), timeout=10).close()
        call_r, _ = _mcp_rpc("tools/call", {"name": "get_plant_overview", "arguments": {}}, session_id=msid, req_id=idx + 10, endpoint=f"/sites/{sid}/mcp")
        assert json.loads(call_r["result"]["content"][0]["text"])["site_id"] == sid

    post_json(f"{BASE}/api/sites/select", {"site_id": "motiva_port_arthur"}, timeout=30)
    post_json(f"{BASE}/api/sim/clock", {"paused": False, "reset": True, "sim_speed": 60.0})


def test_22_live_external_signals_and_fmu_mode_settings():
    # 1. Verify live external signals on coastal site (Motiva Port Arthur) and river site (Exxon Baton Rouge)
    sig_coastal = get_json(f"{BASE}/api/live-signals?site_id=motiva_port_arthur")
    assert sig_coastal["hydrology"]["kind"] == "coastal"
    assert sig_coastal["hydrology"]["tide_ft_mllw"] is not None
    assert sig_coastal["power_grid"]["total_load_mw"] > 10000
    assert "us_aqi" in sig_coastal["air_quality"]
    assert "status" in sig_coastal["nws_alerts"]

    sig_river = get_json(f"{BASE}/api/live-signals?site_id=exxon_baton_rouge")
    assert sig_river["hydrology"]["kind"] == "river"
    assert sig_river["hydrology"]["stage_ft"] is not None
    assert sig_river["hydrology"]["coupled_cw_supply_c"] >= 20.0

    # 2. Verify corridor_live_signals in Fleet Overview
    fl = get_json(f"{BASE}/api/fleet/overview")
    assert "corridor_live_signals" in fl
    assert fl["corridor_live_signals"]["miso_load_mw"] > 10000

    # 3. Verify Settings toggle: Native C FMU -> Fast Algebraic -> restore Native C FMU
    st_alg = post_json(
        f"{BASE}/api/sim/settings",
        {"live_signals_enabled": False, "fmu_modes": {"VPS5HeaterCDU": "algebraic"}},
        timeout=20,
    )
    assert st_alg["sim_settings"]["live_signals_enabled"] is False
    assert st_alg["sim_settings"]["fmu"]["modes"]["VPS5HeaterCDU"] == "algebraic"
    assert st_alg["fmu"]["vps5_fired_heater"]["solver_mode"] == "algebraic"

    st_fmu = post_json(
        f"{BASE}/api/sim/settings",
        {"live_signals_enabled": True, "fmu_modes": {"VPS5HeaterCDU": "native_fmu"}},
        timeout=20,
    )
    assert st_fmu["sim_settings"]["live_signals_enabled"] is True
    assert st_fmu["sim_settings"]["fmu"]["modes"]["VPS5HeaterCDU"] == "native_fmu"
    assert st_fmu["fmu"]["vps5_fired_heater"]["solver_mode"] == "native_fmu"


def test_23_six_native_c_fmus_fccu_c3mr_shop_and_toggles():
    # Verify all 6 compiled C FMUs are registered in /api/sim/settings
    settings = get_json(f"{BASE}/api/sim/settings")
    names = {c["name"] for c in settings["fmu"]["catalog"]}
    for expected in ("VPS5HeaterCDU", "FCCURiserRegen", "C3MRLiquefaction", "EOReactorCSTR", "SHOPOligomerReactor", "EthaneCrackerFurnace"):
        assert expected in names, f"Missing FMU {expected} in settings catalog"

    # 1. ExxonMobil Baton Rouge FCCURiserRegen.fmu
    sw_xom = post_json(f"{BASE}/api/sites/select", {"site_id": "exxon_baton_rouge"}, timeout=30)
    fcc = sw_xom["state"]["fmu"]["fccu_riser_regen"]
    assert fcc["solver_mode"] == "native_fmu"
    assert 680.0 <= fcc["regen_bed_temp_c"] <= 740.0
    assert fcc["gasoline_yield_pct"] > 45.0

    # Flip FCCURiserRegen to algebraic & back
    st_alg = post_json(f"{BASE}/api/sim/settings", {"fmu_modes": {"FCCURiserRegen": "algebraic"}}, timeout=20)
    assert st_alg["fmu"]["fccu_riser_regen"]["solver_mode"] == "algebraic"
    st_nat = post_json(f"{BASE}/api/sim/settings", {"fmu_modes": {"FCCURiserRegen": "native_fmu"}}, timeout=20)
    assert st_nat["fmu"]["fccu_riser_regen"]["solver_mode"] == "native_fmu"

    # 2. Sabine Pass LNG C3MRLiquefaction.fmu
    sw_lng = post_json(f"{BASE}/api/sites/select", {"site_id": "sabine_pass_lng"}, timeout=30)
    c3mr = sw_lng["state"]["fmu"]["c3mr_liquefaction"]
    assert c3mr["solver_mode"] == "native_fmu"
    assert c3mr["mche_out_c"] < -150.0
    assert c3mr["surge_margin_pct"] > 5.0

    # 3. Shell Geismar SHOPOligomerReactor.fmu (Schulz-Flory K)
    sw_sh = post_json(f"{BASE}/api/sites/select", {"site_id": "shell_geismar"}, timeout=30)
    shop = sw_sh["state"]["fmu"]["shop_oligomer"]
    assert shop["solver_mode"] == "native_fmu"
    assert 0.65 <= shop["schulz_flory_k"] <= 0.85
    assert shop["c10_c14_selectivity_pct"] > 30.0

    # Restore Motiva Port Arthur
    post_json(f"{BASE}/api/sites/select", {"site_id": "motiva_port_arthur"}, timeout=30)
    post_json(f"{BASE}/api/sim/clock", {"paused": False, "reset": True, "sim_speed": 60.0})


def test_24_openwaters_live_ais_marine_traffic():
    ais_site = get_json(f"{BASE}/api/ais/vessels?site_id=motiva_port_arthur")
    assert "Open Waters AIS" in ais_site["source"]
    assert "vessels" in ais_site and isinstance(ais_site["vessels"], list)
    assert "berth_name" in ais_site and "berth_status" in ais_site
    ais_corr = get_json(f"{BASE}/api/ais/vessels?site_id=corridor")
    assert "total_vessels" in ais_corr and isinstance(ais_corr["vessels"], list)
    st = get_json(f"{BASE}/api/sim/state")
    assert st["live_signals"]["live_sources_total"] == 4
    assert "ais" in st["live_signals"]
    fl = get_json(f"{BASE}/api/fleet/overview")
    assert "ais_corridor" in fl


def test_25_purdue_sis_soc_export_and_8_native_c_fmus():
    # 1. Verify all 8 compiled C FMUs are registered in /api/sim/settings
    settings = get_json(f"{BASE}/api/sim/settings")
    names = {c["name"] for c in settings["fmu"]["catalog"]}
    assert len(names) == 8, f"Expected 8 compiled C FMUs, got {len(names)}: {sorted(names)}"
    for expected in (
        "VPS5HeaterCDU", "FCCURiserRegen", "C3MRLiquefaction", "EOReactorCSTR",
        "SHOPOligomerReactor", "EthaneCrackerFurnace", "DelayedCokerDrum", "LDPETubularReactor",
    ):
        assert expected in names, f"Missing FMU {expected}"

    # 2. Verify DelayedCokerDrum.fmu on ExxonMobil Baton Rouge (COKER-2) + algebraic toggle
    sw_xom = post_json(f"{BASE}/api/sites/select", {"site_id": "exxon_baton_rouge"}, timeout=30)
    cok = sw_xom["state"]["fmu"]["delayed_coker"]
    assert cok["solver_mode"] == "native_fmu"
    assert 35.0 <= cok["foam_height_pct"] <= 85.0
    st_alg = post_json(f"{BASE}/api/sim/settings", {"fmu_modes": {"DelayedCokerDrum": "algebraic"}}, timeout=20)
    assert st_alg["fmu"]["delayed_coker"]["solver_mode"] == "algebraic"
    st_nat = post_json(f"{BASE}/api/sim/settings", {"fmu_modes": {"DelayedCokerDrum": "native_fmu"}}, timeout=20)
    assert st_nat["fmu"]["delayed_coker"]["solver_mode"] == "native_fmu"

    # 3. Verify LDPETubularReactor.fmu on Lake Charles Cracker (LDPE-1) + algebraic toggle
    sw_lc = post_json(f"{BASE}/api/sites/select", {"site_id": "lake_charles_cracker"}, timeout=30)
    ldpe = sw_lc["state"]["fmu"]["ldpe_tubular"]
    assert ldpe["solver_mode"] == "native_fmu"
    assert 2400.0 <= ldpe["reactor_press_bar"] <= 2800.0
    assert 250.0 <= ldpe["peak_temp_c"] <= 320.0
    st_la = post_json(f"{BASE}/api/sim/settings", {"fmu_modes": {"LDPETubularReactor": "algebraic"}}, timeout=20)
    assert st_la["fmu"]["ldpe_tubular"]["solver_mode"] == "algebraic"
    st_ln = post_json(f"{BASE}/api/sim/settings", {"fmu_modes": {"LDPETubularReactor": "native_fmu"}}, timeout=20)
    assert st_ln["fmu"]["ldpe_tubular"]["solver_mode"] == "native_fmu"

    # 4. Verify Purdue L1 SIS / L2 BPCS / L3.5 OT DMZ state, keyswitch alarms & JSON/CEF SOC export
    post_json(f"{BASE}/api/sites/select", {"site_id": "motiva_port_arthur"}, timeout=30)
    post_json(f"{BASE}/api/cyber/purdue", {"sis_keyswitch": "RUN", "dmz_enforced": True})
    p0 = get_json(f"{BASE}/api/cyber/purdue")
    assert p0["sis_keyswitch"] == "RUN"
    assert p0["dmz_enforced"] is True
    assert "Triconex" in p0["stack"]["sis"]

    p1 = post_json(f"{BASE}/api/cyber/purdue", {"sis_keyswitch": "PROGRAM", "dmz_enforced": False})
    assert p1["purdue_sis"]["sis_keyswitch"] == "PROGRAM"
    assert p1["purdue_sis"]["dmz_enforced"] is False
    assert any("SIS" in a["id"] for a in p1["cyber_lab"]["ids"]["alerts"])

    soc_json = get_json(f"{BASE}/api/cyber/soc-export?format=json")
    assert soc_json["site_id"] == "motiva_port_arthur"
    assert soc_json["purdue_sis"]["sis_keyswitch"] == "PROGRAM"
    assert len(soc_json["purdue_events"]) >= 1

    with urllib.request.urlopen(f"{BASE}/api/cyber/soc-export?format=cef", timeout=15) as cr:
        cef_txt = cr.read().decode("utf-8")
    assert "CEF:0|GulfCoastCyber|" in cef_txt

    # Restore nominal Purdue L1 SIS state
    p_ok = post_json(f"{BASE}/api/cyber/purdue", {"sis_keyswitch": "RUN", "dmz_enforced": True})
    assert p_ok["purdue_sis"]["sis_keyswitch"] == "RUN"
    assert p_ok["purdue_sis"]["dmz_enforced"] is True
    post_json(f"{BASE}/api/sim/clock", {"paused": False, "reset": True, "sim_speed": 60.0})


if __name__ == "__main__":
    tests = [
        test_01_health_and_solvers,
        test_02_openusd_simready_stage,
        test_03_multistage_peng_robinson_vle_and_steam,
        test_04_native_fmi2_fmu_fouling_physics,
        test_05_simclock_timescale_and_mass_conservation,
        test_06_pandapipes_vps5_turnaround_ullage_and_cooldown,
        test_07_warp_plume_and_joint_csv_calibration,
        test_08_bidirectional_modbus_coil_writeback,
        test_09_twin_mcp_server_and_tools,
        test_10_spatial_cameras_and_plant_chat,
        test_11_cyber_lab_fdi_spoof_and_ids,
        test_12_vps5_equipment_skid_cascading_physics_and_attacks,
        test_13_multi_skid_fccu_dcu_hcu_physics_and_ids,
        test_14_site_pack_registry_and_schema,
        test_15_sabine_pass_lng_site_switch_physics_skids_and_ids,
        test_16_per_site_mcp_endpoints_and_cross_site_comparison,
        test_17_basf_geismar_verbund_fmu_toxic_plume_and_mcp,
        test_18_gulf_coast_fleet_overview_regional_scenarios_and_mcp,
        test_19_st_james_crude_hub_water_hammer_rttm_and_mcp,
        test_20_lake_charles_cracker_fmu_ldpe_decomp_and_mcp,
        test_21_shell_geismar_and_exxon_baton_rouge_sites_and_mcp,
        test_22_live_external_signals_and_fmu_mode_settings,
        test_23_six_native_c_fmus_fccu_c3mr_shop_and_toggles,
        test_24_openwaters_live_ais_marine_traffic,
        test_25_purdue_sis_soc_export_and_8_native_c_fmus,
    ]
    for fn in tests:
        print(f"Running {fn.__name__}...", end=" ", flush=True)
        fn()
        print("PASS")
    print(f"\nALL {len(tests)} INDUSTRIAL TWIN TESTS PASSED")
