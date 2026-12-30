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
from typing import Any, Deque, Dict, List

import httpx
import uvicorn
from asyncua import Server
from fastapi import FastAPI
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
}

app = FastAPI(title="Gulf Coast Cyber — Bi-Directional Industrial OT Gateway")


@app.get("/health")
def health():
    return gateway_status


@app.get("/audit")
def get_audit():
    return {"count": len(audit_log), "events": list(audit_log)}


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

                        for k, v in vals.items():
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
                                _u16(vals["SimTimeSec"] % 65535.0, 1.0),
                                _u16(vals["SimSpeed"], 1.0),
                                _u16(vals["CrudeChargeBPCD"] / 100.0, 1.0),
                                _u16(vals["CrudeAPI"], 10.0),
                                _u16(vals["CrudeRhoKgM3"], 10.0),
                                _u16(vals["CogenMW"], 10.0),
                                _u16(vals["SteamEnthalpyKJkg"], 10.0),
                                _u16(vals["FlareMSCFH"], 10.0),
                                _u16(vals["CrudeZoneFillPct"], 10.0),
                                _u16(vals["ExportZoneFillPct"], 10.0),
                                _u16(vals["VPS5CoilOutF"], 10.0),
                                _u16(vals["VPS5TubeSkinF"], 10.0),
                                _u16(vals["PlumeMaxPPM"], 10.0),
                                _u16(vals["MassClosureErrPct"], 100.0),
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

                        gateway_status["synced_ticks"] += 1
                        gateway_status["latest_registers"] = vals
                        gateway_status["mass_closure_err_pct"] = vals["MassClosureErrPct"]
                        gateway_status["residual_alarm"] = vals["MassClosureErrPct"] > 1.0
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
