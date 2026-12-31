"""
Bi-Directional Industrial OT Protocol Gateway:
  - Live OPC-UA Server (`asyncua`) on port 4840 (`opc.tcp://0.0.0.0:4840/gcc/industrial-twin`)
      * Read-only telemetry nodes: SimTimeSec, SimSpeed, CrudeChargeBPCD, CrudeAPI, ...
      * Writable command nodes: Cmd_CrudeChargeBPCD, Cmd_CrudeAPI, Cmd_VPS5_Online,
        Cmd_PAD1_Online, Cmd_SimSpeed -> forwards writes to cosim-orchestrator!
  - Live Modbus/TCP Server (`pymodbus`) on port 5025
      * Read-only HR40001..HR40014 telemetry registers
      * Writable Coils 00001..00006 -> Unit Isolation Valves (VPS-5, VPS-4, DCU-2, FCCU-3, HCU-2, PAD-1)
      * Writable Holding Registers HR40101 (Charge / 100 BPCD), HR40102 (API * 10), HR40103 (SimSpeed)
  - SI Mass-Balance Residual Observer & OT Write Audit HTTP Endpoint on port 8095
"""

from __future__ import annotations

import asyncio
import os
import time
from collections import deque
from typing import Any, Deque, Dict, List, Optional

import httpx
import uvicorn
from asyncua import Server
from fastapi import FastAPI
from pydantic import BaseModel
from pymodbus.datastore import ModbusSequentialDataBlock, ModbusServerContext, ModbusSlaveContext
from pymodbus.server import StartAsyncTcpServer

COSIM_URL = os.getenv("COSIM_URL", "http://cosim-orchestrator:8090")
OPCUA_PORT = int(os.getenv("OPCUA_PORT", "4840"))
MODBUS_PORT = int(os.getenv("MODBUS_PORT", "5025"))
HTTP_PORT = int(os.getenv("HTTP_PORT", "8095"))

COIL_UNIT_MAP = ["VPS-5", "VPS-4", "DCU-2", "FCCU-3", "HCU-2", "PAD-1"]
write_queue: asyncio.Queue = asyncio.Queue()
audit_log: Deque[Dict[str, Any]] = deque(maxlen=100)


class CommandDataBlock(ModbusSequentialDataBlock):
    def __init__(self, kind: str, address: int, values: List[int]):
        super().__init__(address, values)
        self.kind = kind
        self._internal = False

    def set_internal(self, address: int, values: List[int]):
        self._internal = True
        try:
            super().setValues(address, values)
        finally:
            self._internal = False

    def setValues(self, address: int, values: List[int]):
        super().setValues(address, values)
        if self._internal:
            return
        try:
            loop = asyncio.get_running_loop()
            loop.call_soon_threadsafe(
                write_queue.put_nowait,
                {"protocol": "modbus", "kind": self.kind, "address": address, "values": list(values), "ts": time.time()},
            )
        except RuntimeError:
            pass


coils_block = CommandDataBlock("coil", 0, [1] * 16)
hr_block = CommandDataBlock("hr", 0, [0] * 128)
store = ModbusSlaveContext(
    di=ModbusSequentialDataBlock(0, [0] * 16),
    co=coils_block,
    hr=hr_block,
    ir=ModbusSequentialDataBlock(0, [0] * 16),
)
modbus_ctx = ModbusServerContext(slaves=store, single=True)

spoof_state: Dict[str, Any] = {
    "active": False,
    "tag": None,
    "spoofed_value": None,
    "label": "",
    "mitre_ics": "",
    "started_ts": None,
}

ids_state: Dict[str, Any] = {
    "status": "NOMINAL",
    "alert_count": 0,
    "highest_severity": "OK",
    "spoof": spoof_state,
    "reported_vs_physics": {},
    "alerts": [],
    "updated_ts": 0.0,
}

gateway_status: Dict[str, Any] = {
    "status": "starting",
    "opcua_endpoint": f"opc.tcp://0.0.0.0:{OPCUA_PORT}/gcc/industrial-twin",
    "modbus_port": MODBUS_PORT,
    "bidirectional": True,
    "synced_ticks": 0,
    "ot_write_count": 0,
    "latest_registers": {},
    "mass_closure_err_pct": 0.0,
    "residual_alarm": False,
    "spoof_active": False,
    "ids_alert_count": 0,
}

app = FastAPI(title="Gulf Coast Cyber — Bi-Directional Industrial OT Gateway")


class SpoofPatch(BaseModel):
    active: bool
    tag: Optional[str] = "CrudeZoneFillPct"
    spoofed_value: Optional[float] = None
    label: Optional[str] = "Modbus/OPC-UA Sensor Spoofing (FDI)"
    mitre_ics: Optional[str] = "T0856"


@app.get("/health")
def health():
    return gateway_status


@app.get("/audit")
def get_audit():
    return {"count": len(audit_log), "events": list(audit_log)}


@app.get("/ids")
def get_ids():
    return ids_state


@app.post("/spoof")
def set_spoof(req: SpoofPatch):
    if not req.active:
        was_active = bool(spoof_state.get("active"))
        spoof_state.update(
            {
                "active": False,
                "tag": None,
                "spoofed_value": None,
                "label": "",
                "mitre_ics": "",
                "started_ts": None,
            }
        )
        gateway_status["spoof_active"] = False
        if was_active:
            audit_log.append(
                {
                    "ts": round(time.time(), 3),
                    "protocol": "ids",
                    "applied": True,
                    "detail": "FDI sensor spoof cleared — OT registers restored to true physics",
                    "controls_patch": {},
                    "clock_patch": {},
                }
            )
        return {"ok": True, "spoof": spoof_state}

    tag = req.tag or "CrudeZoneFillPct"
    cur_val = float((gateway_status.get("latest_registers") or {}).get(tag, 57.1))
    val = float(req.spoofed_value) if req.spoofed_value is not None else round(cur_val, 2)
    spoof_state.update(
        {
            "active": True,
            "tag": tag,
            "spoofed_value": val,
            "label": req.label or f"Spoofed {tag} frozen at {val}",
            "mitre_ics": req.mitre_ics or "T0856",
            "started_ts": round(time.time(), 3),
        }
    )
    gateway_status["spoof_active"] = True
    audit_log.append(
        {
            "ts": round(time.time(), 3),
            "protocol": "fdi_spoof",
            "applied": True,
            "detail": f"FDI Spoof injected on {tag} -> frozen at {val} (MITRE {spoof_state['mitre_ics']})",
            "controls_patch": {},
            "clock_patch": {},
        }
    )
    return {"ok": True, "spoof": spoof_state}


def _u16(val: float, scale: float = 10.0) -> int:
    return int(max(0, min(65535, round(val * scale))))


async def dispatch_ot_writes():
    async with httpx.AsyncClient(timeout=4.0) as client:
        while True:
            ev = await write_queue.get()
            controls_patch: Dict[str, Any] = {}
            clock_patch: Dict[str, Any] = {}
            detail = ""

            if ev["protocol"] == "modbus":
                kind = ev["kind"]
                base = ev["address"] - 1
                if kind == "coil":
                    unit_map: Dict[str, bool] = {}
                    for off, raw in enumerate(ev["values"]):
                        idx = base + off
                        if 0 <= idx < len(COIL_UNIT_MAP):
                            uid = COIL_UNIT_MAP[idx]
                            unit_map[uid] = not bool(raw)  # coil=1 online -> offline=False
                    if unit_map:
                        controls_patch["set_unit_offline"] = unit_map
                        detail = f"Modbus Coil write -> {unit_map}"
                elif kind == "hr":
                    for off, raw in enumerate(ev["values"]):
                        idx = base + off
                        if idx == 100:  # HR40101 -> Crude Charge (100 BPCD units)
                            controls_patch["crude_charge_bpcd"] = float(raw) * 100.0
                            detail = f"Modbus HR40101 -> crude_charge_bpcd={raw * 100.0}"
                        elif idx == 101:  # HR40102 -> Crude API * 10
                            controls_patch["crude_api"] = float(raw) / 10.0
                            detail = f"Modbus HR40102 -> crude_api={raw / 10.0}"
                        elif idx == 102:  # HR40103 -> SimSpeed
                            clock_patch["sim_speed"] = float(raw)
                            detail = f"Modbus HR40103 -> sim_speed={raw}"
            elif ev["protocol"] == "opcua":
                controls_patch = ev.get("controls_patch") or {}
                clock_patch = ev.get("clock_patch") or {}
                detail = ev.get("detail", "OPC-UA command write")

            ok = False
            try:
                if controls_patch:
                    r = await client.post(f"{COSIM_URL}/api/sim/controls", json=controls_patch)
                    ok = r.status_code == 200
                if clock_patch:
                    r = await client.post(f"{COSIM_URL}/api/sim/clock", json=clock_patch)
                    ok = r.status_code == 200
            except Exception as exc:
                detail = f"{detail} (error: {exc})"

            if controls_patch or clock_patch:
                gateway_status["ot_write_count"] += 1
                audit_log.append(
                    {
                        "ts": round(ev["ts"], 3),
                        "protocol": ev["protocol"],
                        "applied": ok,
                        "detail": detail,
                        "controls_patch": controls_patch,
                        "clock_patch": clock_patch,
                    }
                )


async def run_gateway():
    opc_server = Server()
    await opc_server.init()
    opc_server.set_endpoint(f"opc.tcp://0.0.0.0:{OPCUA_PORT}/gcc/industrial-twin")
    opc_server.set_server_name("Gulf Coast Cyber Industrial Twin OPC-UA")
    idx = await opc_server.register_namespace("urn:gulfcoastcyber:motiva:industrial-twin")
    plant_obj = await opc_server.nodes.objects.add_object(idx, "MotivaPortArthur")
    cmd_obj = await plant_obj.add_object(idx, "Commands")

    nodes = {
        "SimTimeSec": await plant_obj.add_variable(idx, "SimTimeSec", 0.0),
        "SimSpeed": await plant_obj.add_variable(idx, "SimSpeed", 60.0),
        "CrudeChargeBPCD": await plant_obj.add_variable(idx, "CrudeChargeBPCD", 656400.0),
        "CrudeAPI": await plant_obj.add_variable(idx, "CrudeAPI", 31.5),
        "CrudeRhoKgM3": await plant_obj.add_variable(idx, "CrudeRhoKgM3", 868.0),
        "CogenMW": await plant_obj.add_variable(idx, "CogenMW", 183.0),
        "SteamEnthalpyKJkg": await plant_obj.add_variable(idx, "SteamEnthalpyKJkg", 3310.0),
        "FlareMSCFH": await plant_obj.add_variable(idx, "FlareMSCFH", 14.0),
        "CrudeZoneFillPct": await plant_obj.add_variable(idx, "CrudeZoneFillPct", 58.0),
        "ExportZoneFillPct": await plant_obj.add_variable(idx, "ExportZoneFillPct", 58.0),
        "VPS5CoilOutF": await plant_obj.add_variable(idx, "VPS5CoilOutF", 684.0),
        "VPS5TubeSkinF": await plant_obj.add_variable(idx, "VPS5TubeSkinF", 745.0),
        "PlumeMaxPPM": await plant_obj.add_variable(idx, "PlumeMaxPPM", 0.0),
        "MassClosureErrPct": await plant_obj.add_variable(idx, "MassClosureErrPct", 0.0),
    }

    cmd_nodes = {
        "Cmd_CrudeChargeBPCD": await cmd_obj.add_variable(idx, "Cmd_CrudeChargeBPCD", 656400.0),
        "Cmd_CrudeAPI": await cmd_obj.add_variable(idx, "Cmd_CrudeAPI", 31.5),
        "Cmd_VPS5_Online": await cmd_obj.add_variable(idx, "Cmd_VPS5_Online", True),
        "Cmd_PAD1_Online": await cmd_obj.add_variable(idx, "Cmd_PAD1_Online", True),
        "Cmd_SimSpeed": await cmd_obj.add_variable(idx, "Cmd_SimSpeed", 60.0),
    }
    for n in cmd_nodes.values():
        await n.set_writable()

    last_cmd_vals = {
        "Cmd_CrudeChargeBPCD": 656400.0,
        "Cmd_CrudeAPI": 31.5,
        "Cmd_VPS5_Online": True,
        "Cmd_PAD1_Online": True,
        "Cmd_SimSpeed": 60.0,
    }

    async with opc_server:
        gateway_status["status"] = "ok"
        gateway_status["opcua_nodes"] = list(nodes.keys())
        gateway_status["opcua_writable_commands"] = list(cmd_nodes.keys())
        gateway_status["modbus_coils"] = {f"COIL_{i+1:05d}": u for i, u in enumerate(COIL_UNIT_MAP)}

        async with httpx.AsyncClient(timeout=3.0) as client:
            while True:
                try:
                    # 1. Detect external writes on OPC-UA writable command nodes
                    cur_charge = float(await cmd_nodes["Cmd_CrudeChargeBPCD"].read_value())
                    cur_api = float(await cmd_nodes["Cmd_CrudeAPI"].read_value())
                    cur_vps5 = bool(await cmd_nodes["Cmd_VPS5_Online"].read_value())
                    cur_pad1 = bool(await cmd_nodes["Cmd_PAD1_Online"].read_value())
                    cur_spd = float(await cmd_nodes["Cmd_SimSpeed"].read_value())

                    opc_ctrl: Dict[str, Any] = {}
                    opc_clk: Dict[str, Any] = {}
                    if abs(cur_charge - last_cmd_vals["Cmd_CrudeChargeBPCD"]) > 10.0:
                        opc_ctrl["crude_charge_bpcd"] = cur_charge
                    if abs(cur_api - last_cmd_vals["Cmd_CrudeAPI"]) > 0.05:
                        opc_ctrl["crude_api"] = cur_api
                    if cur_vps5 != last_cmd_vals["Cmd_VPS5_Online"]:
                        opc_ctrl.setdefault("set_unit_offline", {})["VPS-5"] = not cur_vps5
                    if cur_pad1 != last_cmd_vals["Cmd_PAD1_Online"]:
                        opc_ctrl.setdefault("set_unit_offline", {})["PAD-1"] = not cur_pad1
                    if abs(cur_spd - last_cmd_vals["Cmd_SimSpeed"]) > 0.05:
                        opc_clk["sim_speed"] = cur_spd

                    if opc_ctrl or opc_clk:
                        await write_queue.put(
                            {
                                "protocol": "opcua",
                                "ts": time.time(),
                                "controls_patch": opc_ctrl,
                                "clock_patch": opc_clk,
                                "detail": f"OPC-UA write ctrl={opc_ctrl} clk={opc_clk}",
                            }
                        )

                    # 2. Fetch live state from cosim-orchestrator and sync back to OPC-UA & Modbus
                    r = await client.get(f"{COSIM_URL}/api/sim/state")
                    if r.status_code == 200:
                        st = r.json()
                        clk = st.get("clock") or {}
                        util = st.get("utilities") or {}
                        zb = st.get("zone_balances") or {}
                        heater = (st.get("fmu") or {}).get("vps5_fired_heater") or {}
                        plume = st.get("plume") or {}
                        off_set = set(st.get("offline_units") or [])

                        vals = {
                            "SimTimeSec": float(clk.get("sim_time_s", 0.0)),
                            "SimSpeed": float(clk.get("sim_speed", 0.0)),
                            "CrudeChargeBPCD": float(util.get("crude_charge_bpcd", 0.0)),
                            "CrudeAPI": float(util.get("crude_api", 31.5)),
                            "CrudeRhoKgM3": float(util.get("crude_rho_kg_m3", 868.0)),
                            "CogenMW": float(util.get("cogen_mw", 0.0)),
                            "SteamEnthalpyKJkg": float(util.get("steam_enthalpy_kj_kg", 3300.0)),
                            "FlareMSCFH": float(util.get("flare_mscfh", 0.0)),
                            "CrudeZoneFillPct": float((zb.get("crude") or {}).get("fill_pct", 58.0)),
                            "ExportZoneFillPct": float((zb.get("export") or {}).get("fill_pct", 58.0)),
                            "VPS5CoilOutF": float(heater.get("coil_out_f", 684.0)),
                            "VPS5TubeSkinF": float(heater.get("tube_skin_f", 745.0)),
                            "PlumeMaxPPM": float(plume.get("max_conc_ppm", 0.0)),
                            "MassClosureErrPct": float(util.get("mass_closure_err_pct", 0.0)),
                        }

                        # Apply active FDI sensor spoofing ONLY to OT-broadcasted registers (OPC-UA + Modbus),
                        # keeping `vals` as the independent physics ground truth for the Residual IDS!
                        ot_vals = dict(vals)
                        reported_vs_physics: Dict[str, Any] = {}
                        if spoof_state["active"] and spoof_state["tag"] in ot_vals and spoof_state["spoofed_value"] is not None:
                            stag = spoof_state["tag"]
                            sval = float(spoof_state["spoofed_value"])
                            ot_vals[stag] = sval
                            reported_vs_physics = {
                                "tag": stag,
                                "ot_reported": round(sval, 2),
                                "physics_actual": round(vals[stag], 2),
                                "residual_delta": round(abs(vals[stag] - sval), 2),
                            }

                        for k, v in ot_vals.items():
                            await nodes[k].write_value(v)

                        # Keep command mirror synchronized when no external OPC-UA write occurred this cycle
                        if not opc_ctrl and not opc_clk:
                            last_cmd_vals["Cmd_CrudeChargeBPCD"] = vals["CrudeChargeBPCD"]
                            last_cmd_vals["Cmd_CrudeAPI"] = vals["CrudeAPI"]
                            last_cmd_vals["Cmd_VPS5_Online"] = "VPS-5" not in off_set
                            last_cmd_vals["Cmd_PAD1_Online"] = "PAD-1" not in off_set
                            last_cmd_vals["Cmd_SimSpeed"] = vals["SimSpeed"]
                            for ck, cv in last_cmd_vals.items():
                                await cmd_nodes[ck].write_value(cv)
                        else:
                            last_cmd_vals["Cmd_CrudeChargeBPCD"] = cur_charge
                            last_cmd_vals["Cmd_CrudeAPI"] = cur_api
                            last_cmd_vals["Cmd_VPS5_Online"] = cur_vps5
                            last_cmd_vals["Cmd_PAD1_Online"] = cur_pad1
                            last_cmd_vals["Cmd_SimSpeed"] = cur_spd

                        coils_block.set_internal(1, [0 if u in off_set else 1 for u in COIL_UNIT_MAP])
                        hr_block.set_internal(
                            1,
                            [
                                _u16(ot_vals["SimTimeSec"] % 65535.0, 1.0),
                                _u16(ot_vals["SimSpeed"], 1.0),
                                _u16(ot_vals["CrudeChargeBPCD"] / 100.0, 1.0),
                                _u16(ot_vals["CrudeAPI"], 10.0),
                                _u16(ot_vals["CrudeRhoKgM3"], 10.0),
                                _u16(ot_vals["CogenMW"], 10.0),
                                _u16(ot_vals["SteamEnthalpyKJkg"], 10.0),
                                _u16(ot_vals["FlareMSCFH"], 10.0),
                                _u16(ot_vals["CrudeZoneFillPct"], 10.0),
                                _u16(ot_vals["ExportZoneFillPct"], 10.0),
                                _u16(ot_vals["VPS5CoilOutF"], 10.0),
                                _u16(ot_vals["VPS5TubeSkinF"], 10.0),
                                _u16(ot_vals["PlumeMaxPPM"], 10.0),
                                _u16(ot_vals["MassClosureErrPct"], 100.0),
                            ],
                        )
                        hr_block.set_internal(
                            101,
                            [
                                _u16(vals["CrudeChargeBPCD"] / 100.0, 1.0),
                                _u16(vals["CrudeAPI"], 10.0),
                                _u16(vals["SimSpeed"], 1.0),
                            ],
                        )

                        # Independent Cyber-Physical Residual IDS Evaluation
                        alerts: List[Dict[str, Any]] = []
                        if reported_vs_physics and reported_vs_physics["residual_delta"] >= 1.2:
                            alerts.append(
                                {
                                    "id": "IDS-FDI-001",
                                    "severity": "CRITICAL",
                                    "mitre_ics": spoof_state.get("mitre_ics") or "T0856",
                                    "title": f"Sensor Spoofing Detected on {reported_vs_physics['tag']}",
                                    "detail": (
                                        f"OT Modbus/OPC-UA reports {reported_vs_physics['ot_reported']}% "
                                        f"while independent SI mass-balance physics measures "
                                        f"{reported_vs_physics['physics_actual']}% "
                                        f"(Δ {reported_vs_physics['residual_delta']}%)."
                                    ),
                                    "cue_feed": "CAM-CRUDE-WALK",
                                    "recommended_action": "Isolate compromised PLC gateway, verify tank radar gauges visually via CAM-CRUDE-WALK, and restore nominal crude balance.",
                                }
                            )

                        # Check if a critical unit is currently offline after an external OT write
                        recent_ot_trips = [
                            e for e in list(audit_log)[-15:]
                            if e.get("protocol") in ("modbus", "opcua")
                            and any(v is True for v in (e.get("controls_patch") or {}).get("set_unit_offline", {}).values())
                        ]
                        if off_set and recent_ot_trips:
                            last_trip = recent_ot_trips[-1]
                            alerts.append(
                                {
                                    "id": "IDS-OT-WRITE-002",
                                    "severity": "HIGH",
                                    "mitre_ics": "T0855",
                                    "title": f"Unauthorized {last_trip['protocol'].upper()} Unit Trip ({', '.join(sorted(off_set))})",
                                    "detail": f"{last_trip['detail']}; North Crude net flow {(zb.get('crude') or {}).get('net_flow_bpcd', 0):+,.0f} BPCD.",
                                    "cue_feed": "CAM-VPS5-HEATER" if "VPS-5" in off_set else "CAM-PAD1-RACK",
                                    "recommended_action": "Verify MOC authorization for OT write, inspect VPS-5 firebox FLIR cam, and restore unit coil if unauthorized.",
                                }
                            )

                        if vals["VPS5TubeSkinF"] >= 815.0 or bool(heater.get("coking_alarm")):
                            alerts.append(
                                {
                                    "id": "IDS-COKE-003",
                                    "severity": "HIGH",
                                    "mitre_ics": "T0836",
                                    "title": f"VPS-5 Heater Tube-Skin Coking Risk ({vals['VPS5TubeSkinF']:.1f}°F)",
                                    "detail": (
                                        f"Native FMU tube skin exceeded 815°F coking threshold "
                                        f"(duty {heater.get('duty_mw', 0)} MW, fouling {(st.get('calibration') or {}).get('hx_fouling_factor', 0)})."
                                    ),
                                    "cue_feed": "CAM-VPS5-HEATER",
                                    "recommended_action": "Inspect CAM-VPS5-HEATER thermogram, derate crude charge, and run Warp wp.Tape fouling recalibration.",
                                }
                            )

                        fence_feed = next((f for f in (st.get("sensor_feeds") or {}).get("feeds", []) if f.get("id") == "SNS-H2S-FENCE"), None)
                        fence_h2s = float(((fence_feed or {}).get("telemetry") or {}).get("h2s_ppm", 0.0))
                        if fence_h2s >= 10.0 or vals["PlumeMaxPPM"] >= 45.0:
                            alerts.append(
                                {
                                    "id": "IDS-PLUME-004",
                                    "severity": "HIGH",
                                    "mitre_ics": "T0831",
                                    "title": f"Hazardous Relief Plume / Fence-Line H₂S ({fence_h2s:.1f} ppm)",
                                    "detail": f"FL-MAIN flaring {vals['FlareMSCFH']:.0f} MSCFH; Warp 1.20 plume peak {vals['PlumeMaxPPM']:.1f} ppm ({plume.get('plume_extent_m', 0)}m).",
                                    "cue_feed": "CAM-FLARE-IR",
                                    "recommended_action": "Verify CAM-FLARE-IR and downwind fence-line H₂S sniffer; engage flare gas recovery and shelter downwind crews.",
                                }
                            )

                        crude_hh = (zb.get("crude") or {}).get("hours_to_hh_90")
                        if vals["CrudeZoneFillPct"] >= 85.0 or (crude_hh is not None and float(crude_hh) <= 48.0):
                            alerts.append(
                                {
                                    "id": "IDS-ULLAGE-005",
                                    "severity": "WARN",
                                    "mitre_ics": "T0826",
                                    "title": f"North Crude High-High Ullage Approach ({vals['CrudeZoneFillPct']:.1f}%)",
                                    "detail": f"Estimated {crude_hh}h until 90% HH alarm at current net accumulation.",
                                    "cue_feed": "CAM-CRUDE-WALK",
                                    "recommended_action": "Trim crude receipt nomination or restore downstream CDU capacity.",
                                }
                            )

                        # Tier-2 VPS-5 Equipment Skid Alerts (Compressor Surge & PSV Relief Lift)
                        skid_sum = (st.get("vps5_skid") or {}).get("summary") or {}
                        skid_eq = (st.get("vps5_skid") or {}).get("equipment_by_tag") or {}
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

                        # Additional Tier-2 Skids (FCCU-3, DCU-2, HCU-2) Physics-Residual IDS Alerts
                        all_skids = st.get("unit_skids") or {}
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

                        sev_rank = {"CRITICAL": 3, "HIGH": 2, "WARN": 1, "OK": 0}
                        alerts.sort(key=lambda a: sev_rank.get(a.get("severity", "OK"), 0), reverse=True)
                        highest = alerts[0]["severity"] if alerts else "OK"
                        ids_state.update(
                            {
                                "status": "ALERT" if alerts else "NOMINAL",
                                "alert_count": len(alerts),
                                "highest_severity": highest,
                                "spoof": dict(spoof_state),
                                "reported_vs_physics": reported_vs_physics,
                                "alerts": alerts,
                                "updated_ts": round(time.time(), 3),
                            }
                        )

                        gateway_status["synced_ticks"] += 1
                        gateway_status["latest_registers"] = ot_vals
                        gateway_status["physics_registers"] = vals
                        gateway_status["mass_closure_err_pct"] = vals["MassClosureErrPct"]
                        gateway_status["residual_alarm"] = bool(alerts) or vals["MassClosureErrPct"] > 1.0
                        gateway_status["spoof_active"] = bool(spoof_state["active"])
                        gateway_status["ids_alert_count"] = len(alerts)
                except Exception as exc:
                    gateway_status["last_error"] = str(exc)
                await asyncio.sleep(0.5)


async def main():
    gw_task = asyncio.create_task(run_gateway())
    wr_task = asyncio.create_task(dispatch_ot_writes())
    mb_task = asyncio.create_task(StartAsyncTcpServer(context=modbus_ctx, address=("0.0.0.0", MODBUS_PORT)))
    cfg = uvicorn.Config(app, host="0.0.0.0", port=HTTP_PORT, log_level="warning")
    api_task = asyncio.create_task(uvicorn.Server(cfg).serve())
    await asyncio.gather(gw_task, wr_task, mb_task, api_task)


if __name__ == "__main__":
    asyncio.run(main())
