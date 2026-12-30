"""
Gulf Coast Cyber — Cyber-Physical OT Incident & Attack Lab (`cyber_lab.py`).

Executes realistic, physics-grounded OT cyber-physical drills against the live
industrial digital twin (real Modbus/TCP FC 0x05 packets, real FDI register
spoofing on `ot-gateway`, native FMI 2.0 heater coking, and Warp 1.20 plume
dispersion), returning structured scenario timelines and IDS verification data.
"""

from __future__ import annotations

import asyncio
import os
import socket
import struct
import time
from typing import Any, Dict, List

import httpx

OT_GATEWAY_URL = os.getenv("OT_GATEWAY_URL", "http://ot-gateway:8095")
OT_MODBUS_HOST = os.getenv("OT_MODBUS_HOST", "ot-gateway")
OT_MODBUS_PORT = int(os.getenv("OT_MODBUS_PORT", "5025"))

CYBER_SCENARIOS: List[Dict[str, Any]] = [
    {
        "id": "modbus_vps5_trip",
        "name": "Unauthorized Modbus PLC Trip",
        "short_label": "⚡ Modbus Trip",
        "mitre_ics": "T0855",
        "severity": "HIGH",
        "cue_feed": "CAM-VPS5-HEATER",
        "summary": "Sends a live Modbus/TCP FC 0x05 Write Single Coil packet (COIL_00001 = 0) over :5025 to trip VPS-5 offline, spiking pump vibration, cooling the firebox FMU, and driving North Crude ullage upward.",
        "triage_prompt": (
            "An unauthorized Modbus PLC trip alert just fired. Call `get_cyber_ids_status`, `get_ot_protocol_audit`, "
            "and `inspect_unit` on VPS-5, then deliver a concise OT-SOC triage report (Markdown table + containment steps)."
        ),
    },
    {
        "id": "tank_fdi_spoof",
        "name": "Tank Sensor Spoofing (Stuxnet FDI)",
        "short_label": "🎭 Tank FDI Spoof",
        "mitre_ics": "T0856 / T0831",
        "severity": "CRITICAL",
        "cue_feed": "CAM-CRUDE-WALK",
        "summary": "Freezes Modbus HR40009 & OPC-UA CrudeZoneFillPct at ~57.1% while covertly derating crude charge so real pandapipes tanks accumulate +4–5% unobserved — caught by the independent SI Mass-Balance Residual IDS.",
        "triage_prompt": (
            "A CRITICAL False-Data Injection (FDI) sensor spoof alert fired on our tank farm! Call `get_cyber_ids_status` "
            "and `get_tank_ullage_horizons`, then summarize Reported vs. True Physics, hours to High-High, and containment actions in Markdown."
        ),
    },
    {
        "id": "heater_coking_ramp",
        "name": "Fired-Heater Fouling & Coking Attack",
        "short_label": "🔥 Heater Coking",
        "mitre_ics": "T0836",
        "severity": "HIGH",
        "cue_feed": "CAM-VPS5-HEATER",
        "summary": "Injects severe radiant-tube fouling (0.65) + elevated crude charge (705k BPCD) into the native C VPS5HeaterCDU.fmu, driving tube skin past 825°F coking limits and cueing CAM-VPS5-HEATER FLIR.",
        "triage_prompt": (
            "A VPS-5 heater tube-skin coking alarm just triggered. Call `get_cyber_ids_status` and `inspect_unit` on VPS-5, "
            "and recommend immediate charge derating and Warp wp.Tape fouling recalibration steps in Markdown."
        ),
    },
    {
        "id": "hurricane_flare_plume",
        "name": "Squall Wind Shift & Relief Flare Surge",
        "short_label": "🌀 Squall + Flare",
        "mitre_ics": "T0831 / Safety",
        "severity": "HIGH",
        "cue_feed": "CAM-FLARE-IR",
        "summary": "Swings Gulf Coast squall winds toward the west perimeter (26 mph @ 95°) while spiking FL-MAIN relief flaring to 220 MSCFH, driving the Warp 1.20 3D plume across the fence-line H₂S sniffer (>10 ppm OSHA PEL).",
        "triage_prompt": (
            "A hazardous relief flare & fence-line H₂S alert fired. Call `get_cyber_ids_status`, `get_camera_and_sensor_feeds`, "
            "and `open_camera_view` for CAM-FLARE-IR, then deliver a safety & operations response briefing in Markdown."
        ),
    },
    {
        "id": "k101_surge_attack",
        "name": "Compressor Surge Attack (FV-301 Closed)",
        "short_label": "💥 K-101 Surge",
        "mitre_ics": "T0831 / T0836",
        "severity": "CRITICAL",
        "cue_feed": "CAM-VPS5-HEATER",
        "summary": "Overrides anti-surge recycle valve FV-301 to MANUAL 0% CLOSED while throttling K-101 wet gas compressor discharge to 32%, plunging K-101 past its surge line (negative surge margin, >14 mm/s vibration).",
        "triage_prompt": (
            "CRITICAL compressor surge alert on VPS-5 K-101! Call `get_cyber_ids_status` and `inspect_vps5_skid`, "
            "summarize K-101 surge margin, vibration, and FV-301 anti-surge valve state in a Markdown table, and give immediate recovery steps."
        ),
    },
    {
        "id": "psv_overpressure",
        "name": "PSV-101 Overpressure Relief Cascade",
        "short_label": "🚨 PSV-101 Lift",
        "mitre_ics": "T0836 / T0831",
        "severity": "CRITICAL",
        "cue_feed": "CAM-FLARE-IR",
        "summary": "Pins tower overhead pressure valve PV-102 closed (8%) while manually overfiring fuel-gas valve FV-105 (92%), driving C-101 past 3.40 bar so PSV-101 lifts directly into FL-MAIN & the Warp 3D plume.",
        "triage_prompt": (
            "CRITICAL PSV-101 safety relief valve lift on VPS-5! Call `get_cyber_ids_status` and `inspect_vps5_skid`, "
            "explain how PV-102 & FV-105 drove C-101 past 3.40 bar into FL-MAIN, and give immediate stabilization steps in Markdown."
        ),
    },
]


def _send_modbus_coil_sync(host: str, port: int, coil_addr: int, value: bool) -> bool:
    """Send a genuine Modbus/TCP FC 0x05 (Write Single Coil) packet to ot-gateway."""
    val_word = 0xFF00 if value else 0x0000
    pdu = struct.pack(">BHH", 0x05, coil_addr, val_word)
    mbap = struct.pack(">HHHB", 1, 0, len(pdu) + 1, 1)
    with socket.create_connection((host, port), timeout=4.0) as s:
        s.sendall(mbap + pdu)
        resp = s.recv(12)
        return len(resp) >= 12 and resp[7] == 0x05


async def send_modbus_coil(coil_addr: int, value: bool) -> bool:
    return await asyncio.to_thread(_send_modbus_coil_sync, OT_MODBUS_HOST, OT_MODBUS_PORT, coil_addr, value)


async def fetch_ot_ids_and_audit() -> Dict[str, Any]:
    ids_data: Dict[str, Any] = {
        "status": "NOMINAL",
        "alert_count": 0,
        "highest_severity": "OK",
        "spoof": {"active": False},
        "reported_vs_physics": {},
        "alerts": [],
    }
    audit_data: Dict[str, Any] = {"count": 0, "events": []}
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            r_ids = await client.get(f"{OT_GATEWAY_URL}/ids")
            if r_ids.status_code == 200:
                ids_data = r_ids.json()
            r_aud = await client.get(f"{OT_GATEWAY_URL}/audit")
            if r_aud.status_code == 200:
                audit_data = r_aud.json()
    except Exception:
        pass
    return {"ids": ids_data, "audit": audit_data}


async def set_ot_spoof(
    active: bool,
    tag: str = "CrudeZoneFillPct",
    spoofed_value: float | None = None,
    label: str = "",
    mitre_ics: str = "T0856",
) -> Dict[str, Any]:
    async with httpx.AsyncClient(timeout=4.0) as client:
        r = await client.post(
            f"{OT_GATEWAY_URL}/spoof",
            json={
                "active": active,
                "tag": tag,
                "spoofed_value": spoofed_value,
                "label": label,
                "mitre_ics": mitre_ics,
            },
        )
        r.raise_for_status()
        return r.json()


def get_scenario_meta(scenario_id: str) -> Dict[str, Any] | None:
    return next((s for s in CYBER_SCENARIOS if s["id"] == scenario_id), None)
