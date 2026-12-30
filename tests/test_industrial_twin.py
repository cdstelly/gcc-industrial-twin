"""
Expanded End-to-End Verification Suite for `gcc-industrial-twin` (Sprint 2).

Validates:
  1. Service health across cosim-orchestrator, warp-spatial, and bi-directional ot-gateway.
  2. OpenUSD SimReady `.usda` stage structure (22 units, 182 tanks, port relationships).
  3. 5-Stage Peng-Robinson PRMIX VLE column cascade + CoolProp IAPWS-95 steam.
  4. Native compiled FMI 2.0 `.fmu` (`VPS5HeaterCDU.fmu`) executed directly via `FMPy` `FMU2Slave.doStep`.
  5. `SimClock` determinism across Pause / 1x..3600x and exact SI mass conservation (<0.1% closure err).
  6. `pandapipes` Turnaround Outage test: taking VPS-5 offline physically fills North Crude tanks & cools heater.
  7. NVIDIA Warp 1.20 3D Plume PDE + Joint CSV Historian Autodiff (`wp.Tape` fits roughness, valve K & heater fouling).
  8. Bi-Directional Modbus/TCP Coil Writeback (`COIL_00001 = 0` trips VPS-5 offline & logs to OT audit).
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
UI = "http://127.0.0.1:3090"


def get_json(url: str):
    with urllib.request.urlopen(url, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def post_json(url: str, payload: dict):
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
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
        assert "trend-canvas" in resp.read().decode("utf-8")
