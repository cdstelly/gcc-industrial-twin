"""
Agentic Conversational Plant Operations Copilot (`plant_chat.py`, Spinoff #7).

Powers the Web HUD chat drawer with true OpenAI-compatible native tool calling
against local LM Studio (e.g., `google/gemma-4-31b-qat` via `host.lima.internal:1234/v1`),
backed by 10 live digital-twin tools (mirroring `twin-mcp` + live HUD camera/focus actions):
  1. get_plant_overview
  2. get_tank_ullage_horizons
  3. inspect_tank
  4. inspect_unit
  5. get_pipe_hydraulics
  6. get_process_history
  7. get_ot_protocol_audit
  8. get_camera_and_sensor_feeds
  9. open_camera_view
 10. run_whatif_simulation

Degrades gracefully:
  - Native LM Studio tool-calling loop (up to 4 tool rounds)
  - Snapshot-grounded LM Studio chat if a loaded model lacks tool-calling templates
  - Instant (<5 ms) deterministic live-telemetry query engine when LM Studio is offline
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

import httpx

LMSTUDIO_ENV_URL = os.getenv("LMSTUDIO_BASE_URL", "http://host.lima.internal:1234/v1")

_CANDIDATE_BASES = [
    LMSTUDIO_ENV_URL,
    "http://host.lima.internal:1234/v1",
    "http://host.docker.internal:1234/v1",
    "http://192.168.5.2:1234/v1",
    "http://127.0.0.1:1234/v1",
]
_CACHED_BASE_URL: Optional[str] = None
MAX_TOOL_ROUNDS = 4

ToolExecutor = Callable[[str, Dict[str, Any]], Awaitable[Tuple[Dict[str, Any], List[Dict[str, Any]], str]]]

AGENTIC_TOOLS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_plant_overview",
            "description": "Get live Motiva Port Arthur plant summary: SimClock, crude charge, API gravity, 5-stage PRMIX cuts, CoolProp steam, VPS-5 FMU heater, Warp 1.20 plume, and offline units.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_tank_ullage_horizons",
            "description": "Get live fill %, volume (MMBBL), net flow (BPCD), and hours to High-High (90%) or Low-Low (15%) across the 5 OSM storage tank zones (182 tanks total).",
            "parameters": {
                "type": "object",
                "properties": {
                    "zone": {
                        "type": "string",
                        "description": "Zone filter: 'all', 'crude', 'heavy_resid', 'intermediate', 'day_tank', or 'export'. Defaults to 'all'.",
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_tank",
            "description": "Inspect one specific OSM storage tank (index 0..181): OSM ID, zone, diameter/height/capacity, live fill %, BBL, hydrostatic head PSI, and net flow BPCD. Also highlights the tank in the 3D inspector.",
            "parameters": {
                "type": "object",
                "properties": {
                    "tank_index": {"type": "integer", "description": "Zero-based tank index from 0 to 181."}
                },
                "required": ["tank_index"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_unit",
            "description": "Inspect one of the 22 Motiva process units (e.g., VPS-5, VPS-4, DCU-2, FCCU-3, HCU-2, PAD-1, COGEN-1, FL-MAIN): live status, throughput BPCD, temp/pressure, pandapipes branch hydraulics, and native FMU for VPS-5.",
            "parameters": {
                "type": "object",
                "properties": {
                    "unit_id": {"type": "string", "description": "Unit ID such as 'VPS-5', 'DCU-2', 'FCCU-3', 'PAD-1', 'FL-MAIN'."}
                },
                "required": ["unit_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_pipe_hydraulics",
            "description": "Get live pandapipes Darcy-Weisbach pipeline pressure drops (bar), mass flows (kg/s), velocities (m/s), valve counts, and calibrated roughness.",
            "parameters": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "description": "'trunk', 'branch', or 'all'. Defaults to 'trunk'."}
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_process_history",
            "description": "Get recent rolling SimClock history samples (sim hours, North Crude %, South Export %, VPS-5 tube skin °F, Warp plume ppm).",
            "parameters": {
                "type": "object",
                "properties": {
                    "limit": {"type": "integer", "description": "Number of recent samples (1..60). Defaults to 20."}
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_ot_protocol_audit",
            "description": "Get bi-directional OPC-UA (:4840) and Modbus/TCP (:5025) OT gateway status and recent external write audit events.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_camera_and_sensor_feeds",
            "description": "List the 6 clickable 3D plant cameras (FLIR thermal IR & CCTV) and IIoT edge sensors with live metrics and active alarms.",
            "parameters": {
                "type": "object",
                "properties": {
                    "unit_id": {"type": "string", "description": "Optional unit filter (e.g., 'VPS-5', 'FL-MAIN')."}
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_camera_view",
            "description": "Open a specific live camera, FLIR thermal IR, or IIoT sensor pop-over in the operator's 3D HUD. Call ONLY when the operator asks to view/open a camera or live feed.",
            "parameters": {
                "type": "object",
                "properties": {
                    "feed_id": {
                        "type": "string",
                        "description": "Feed ID: 'CAM-FLARE-IR', 'CAM-CRUDE-WALK', 'CAM-VPS5-HEATER', 'CAM-PAD1-RACK', 'SNS-H2S-FENCE', or 'SNS-VIB-PUMP'.",
                    }
                },
                "required": ["feed_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_whatif_simulation",
            "description": "Run a live what-if simulation on the digital twin: optionally trip/restore a unit outage, adjust crude charge/API/flare, or restore all units online, and advance SimClock forward by `step_hours`. Updates the live 3D twin and returns exact before/after ullage, FMU heater, and plume deltas.",
            "parameters": {
                "type": "object",
                "properties": {
                    "step_hours": {"type": "number", "description": "Simulated hours to step forward (0..48). Defaults to 4.0."},
                    "toggle_outage": {"type": "string", "description": "Optional unit ID to toggle offline/online (e.g. 'VPS-5', 'VPS-4', 'DCU-2', 'PAD-1')."},
                    "set_offline": {"type": "string", "description": "Optional unit ID to explicitly set OFFLINE (turnaround/trip)."},
                    "restore_all_online": {"type": "boolean", "description": "If true, restores all offline units back online before stepping."},
                    "crude_charge_bpcd": {"type": "number", "description": "Optional new crude charge rate in BPCD (200000..720000)."},
                    "crude_api": {"type": "number", "description": "Optional new crude API gravity (18..44)."},
                    "flare_override_mscfh": {"type": "number", "description": "Optional flare rate override in MSCFH."},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_cyber_ids_status",
            "description": "Get live Cyber-Physical Physics-Residual IDS alerts (MITRE ATT&CK for ICS IDs, FDI spoof reported-vs-physics delta, unauthorized OT writes, heater coking, and flare plume safety alerts) plus active Cyber Lab drill metadata.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "trigger_or_contain_cyber_drill",
            "description": "Launch one of the 6 Cyber Lab drills ('modbus_vps5_trip', 'tank_fdi_spoof', 'heater_coking_ramp', 'hurricane_flare_plume', 'k101_surge_attack', 'psv_overpressure') OR contain & restore the plant ('contain'). Call ONLY when the operator explicitly asks to run or contain a cyber drill.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "'trigger' or 'contain'."},
                    "scenario_id": {"type": "string", "description": "Scenario ID when action='trigger'."},
                    "reset_sim": {"type": "boolean", "description": "When action='contain', whether to reset SimClock & inventories (default true)."},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_vps5_skid",
            "description": "Inspect any Tier-2 Unit Equipment Skid (`VPS-5` Mega-CDU 14 assets, `FCCU-3` Cat Cracker 10 assets, `DCU-2` Delayed Coker 10 assets, or `HCU-2` 149-bar Hydrocracker 10 assets; defaults to `VPS-5`).",
            "parameters": {
                "type": "object",
                "properties": {
                    "unit_id": {"type": "string", "description": "Skid unit ID: 'VPS-5', 'FCCU-3', 'DCU-2', or 'HCU-2' (default 'VPS-5')."},
                    "tag": {"type": "string", "description": "Optional specific equipment tag (e.g. 'K-101', 'REG-301', 'D-201A', 'R-401', 'PSV-101')."}
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "control_vps5_equipment",
            "description": "Adjust individual equipment controls on any Tier-2 skid (`VPS-5`, `FCCU-3`, `DCU-2`, or `HCU-2`), e.g. valves, exchanger fouling, quench/blowdown, or reset.",
            "parameters": {
                "type": "object",
                "properties": {
                    "unit_id": {"type": "string", "description": "'VPS-5', 'FCCU-3', 'DCU-2', or 'HCU-2' (default 'VPS-5')."},
                    "fv101_pos_pct": {"type": "number"},
                    "xv101_open": {"type": "boolean"},
                    "e102_fouling_rf": {"type": "number"},
                    "pv102_pos_pct": {"type": "number"},
                    "fv301_auto": {"type": "boolean"},
                    "fv301_pos_pct": {"type": "number"},
                    "k101_discharge_throttle_pct": {"type": "number"},
                    "sv301_pos_pct": {"type": "number"},
                    "k301_air_pct": {"type": "number"},
                    "tv401_auto": {"type": "boolean"},
                    "tv401_pos_pct": {"type": "number"},
                    "bdv401_open": {"type": "boolean"},
                    "antifoam_enabled": {"type": "boolean"},
                    "k502_mr_speed_pct": {"type": "number"},
                    "e501_fouling_rf": {"type": "number"},
                    "rollover_active": {"type": "boolean"},
                    "esd701_armed": {"type": "boolean"},
                    "reset": {"type": "boolean"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "compare_sites",
            "description": "Compare ALL registered Gulf Coast Cyber facilities side-by-side (Motiva Port Arthur Refinery vs. Cheniere Sabine Pass LNG): units, storage ullage, Tier-2 skids, active alarms, and solver KPIs without changing the active viewport.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "switch_active_site",
            "description": "Switch the active facility rendered in the 3D HUD & OT gateway ('motiva_port_arthur' or 'sabine_pass_lng'). Call ONLY when the operator explicitly asks to switch plants.",
            "parameters": {
                "type": "object",
                "properties": {
                    "site_id": {"type": "string", "description": "'motiva_port_arthur' or 'sabine_pass_lng'."}
                },
                "required": ["site_id"],
            },
        },
    },
]


def _strip_v1(url: str) -> str:
    u = url.rstrip("/")
    return u[:-3] if u.endswith("/v1") else u


def _candidate_urls() -> List[str]:
    seen = set()
    out: List[str] = []
    if _CACHED_BASE_URL:
        seen.add(_CACHED_BASE_URL)
        out.append(_CACHED_BASE_URL)
    for u in _CANDIDATE_BASES:
        norm = u.rstrip("/")
        if norm and norm not in seen:
            seen.add(norm)
            out.append(norm)
    return out


async def get_lmstudio_status() -> Dict[str, Any]:
    """Probe local LM Studio server across Rancher Desktop / Docker Desktop host bridges."""
    global _CACHED_BASE_URL
    for base in _candidate_urls():
        root = _strip_v1(base)
        try:
            async with httpx.AsyncClient(timeout=2.0) as client:
                r0 = await client.get(f"{root}/api/v0/models")
                if r0.status_code == 200:
                    data = r0.json().get("data") or []
                    chat_models = [m for m in data if "embed" not in m.get("id", "").lower()]
                    loaded = [m["id"] for m in chat_models if m.get("state") == "loaded"]
                    avail = [m["id"] for m in chat_models]
                    _CACHED_BASE_URL = f"{root}/v1"
                    return {
                        "connected": True,
                        "base_url": _CACHED_BASE_URL,
                        "loaded_model": loaded[0] if loaded else (avail[0] if avail else None),
                        "loaded_models": loaded,
                        "available_models": avail,
                        "agentic_tools": len(AGENTIC_TOOLS),
                    }
                r1 = await client.get(f"{root}/v1/models")
                if r1.status_code == 200:
                    data = r1.json().get("data") or []
                    avail = [m["id"] for m in data if "embed" not in m.get("id", "").lower()]
                    _CACHED_BASE_URL = f"{root}/v1"
                    return {
                        "connected": True,
                        "base_url": _CACHED_BASE_URL,
                        "loaded_model": avail[0] if avail else None,
                        "loaded_models": avail[:1],
                        "available_models": avail,
                        "agentic_tools": len(AGENTIC_TOOLS),
                    }
        except Exception:
            continue
    return {
        "connected": False,
        "base_url": None,
        "loaded_model": None,
        "loaded_models": [],
        "available_models": [],
        "agentic_tools": len(AGENTIC_TOOLS),
    }


def _clean_llm_output(text: str) -> str:
    cleaned = re.sub(r"<think>.*?</think>\s*", "", text, flags=re.DOTALL | re.IGNORECASE).strip()
    return cleaned or text.strip()


def _dedupe_actions(actions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen = set()
    out: List[Dict[str, Any]] = []
    for a in actions:
        key = json.dumps(a, sort_keys=True)
        if key not in seen:
            seen.add(key)
            out.append(a)
    return out


async def _try_lmstudio_agentic(
    question: str,
    tool_executor: ToolExecutor,
    history: Optional[List[Dict[str, str]]] = None,
    preferred_model: Optional[str] = None,
    site_context: Optional[Dict[str, Any]] = None,
) -> Optional[Tuple[str, str, str, List[Dict[str, Any]], List[Dict[str, Any]]]]:
    """
    Runs a native OpenAI tool-calling loop against LM Studio.
    Returns (answer_md, engine_label, model_id, ui_actions, tool_trace) or None on fallback.
    """
    status = await get_lmstudio_status()
    if not status.get("connected") or not status.get("loaded_model"):
        return None
    base_url = status["base_url"]
    model_id = (
        preferred_model
        if (preferred_model and preferred_model in status.get("available_models", []))
        else status["loaded_model"]
    )

    sc = site_context or {}
    site_name = sc.get("site_name") or "Gulf Coast Cyber Industrial Facility"
    fac_type = sc.get("facility_type") or "Industrial Facility"
    skid_ids = ", ".join(sc.get("skid_ids") or []) or "none"
    zone_ids = ", ".join(sc.get("zone_ids") or []) or "storage"
    feed_ids = ", ".join(sc.get("feed_ids") or []) or "cameras"

    messages: List[Dict[str, Any]] = [
        {
            "role": "system",
            "content": (
                f"You are the Gulf Coast Cyber Industrial Digital Twin Agentic Operations Copilot "
                f"for **{site_name}** ({fac_type}). You have live tools connected directly "
                f"to the real physics solvers (pandapipes hydraulics, thermo/CoolProp EOS, FMPy FMUs, "
                f"Tier-2 equipment skids [{skid_ids}], tank zones [{zone_ids}], NVIDIA Warp 1.20 3D plume, "
                f"bi-directional OPC-UA/Modbus audit & Physics-Residual IDS, and spatial feeds [{feed_ids}]).\n"
                "Rules:\n"
                "- ALWAYS call the appropriate live tool(s) before answering numeric/status questions — never guess numbers. When multiple tools are needed, call them together in ONE parallel turn.\n"
                "- Call `open_camera_view` ONLY when the operator explicitly asks to open/show a camera or live feed.\n"
                "- Call `run_whatif_simulation` when the operator asks to run a what-if, trip/restore a unit, or advance SimClock.\n"
                "- Format answers cleanly in GitHub-Flavored Markdown (tables, bold metrics, short bullets). Use plain Unicode symbols (Δ, °F, °C, µs) instead of LaTeX $...$ notation."
            ),
        }
    ]
    for turn in (history or [])[-8:]:
        role = turn.get("role")
        content = (turn.get("content") or "").strip()
        if role in ("user", "assistant") and content:
            messages.append({"role": role, "content": content[:1200]})
    messages.append({"role": "user", "content": question})

    collected_actions: List[Dict[str, Any]] = []
    tool_trace: List[Dict[str, Any]] = []

    try:
        async with httpx.AsyncClient(timeout=90.0) as client:
            for round_idx in range(MAX_TOOL_ROUNDS):
                payload: Dict[str, Any] = {
                    "model": model_id,
                    "temperature": 0.15,
                    "max_tokens": 1200,
                    "messages": messages,
                }
                # Offer tools on rounds 0..MAX-2; on the final round force a text synthesis
                if round_idx < MAX_TOOL_ROUNDS - 1:
                    payload["tools"] = AGENTIC_TOOLS
                    payload["tool_choice"] = "auto"

                resp = await client.post(f"{base_url}/chat/completions", json=payload)
                if resp.status_code != 200:
                    return None
                choice = resp.json()["choices"][0]
                msg = choice.get("message") or {}
                tcalls = msg.get("tool_calls") or []

                if tcalls and round_idx < MAX_TOOL_ROUNDS - 1:
                    messages.append(
                        {
                            "role": "assistant",
                            "content": msg.get("content") or "",
                            "tool_calls": tcalls,
                        }
                    )
                    for tc in tcalls[:4]:
                        fn = tc.get("function") or {}
                        fn_name = fn.get("name", "")
                        raw_args = fn.get("arguments") or "{}"
                        try:
                            args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                        except Exception:
                            args = {}
                        result_obj, acts, summary = await tool_executor(fn_name, args)
                        collected_actions.extend(acts)
                        tool_trace.append({"name": fn_name, "arguments": args, "summary": summary})
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc.get("id") or f"call_{round_idx}_{fn_name}",
                                "name": fn_name,
                                "content": json.dumps(result_obj),
                            }
                        )
                    continue

                raw = (msg.get("content") or "").strip()
                txt = _clean_llm_output(raw)
                if txt:
                    n = len(tool_trace)
                    suffix = f" · {n} tool{'s' if n != 1 else ''}" if n else ""
                    return txt, f"LM Studio · {model_id}{suffix}", model_id, _dedupe_actions(collected_actions), tool_trace
                return None
    except Exception:
        return None
    return None


async def _try_lmstudio_snapshot(
    question: str,
    context_text: str,
    history: Optional[List[Dict[str, str]]] = None,
    preferred_model: Optional[str] = None,
) -> Optional[Tuple[str, str, str]]:
    """Fallback snapshot-grounded LM Studio call for models without tool-calling support."""
    status = await get_lmstudio_status()
    if not status.get("connected") or not status.get("loaded_model"):
        return None
    base_url = status["base_url"]
    model_id = (
        preferred_model
        if (preferred_model and preferred_model in status.get("available_models", []))
        else status["loaded_model"]
    )
    messages: List[Dict[str, str]] = [
        {
            "role": "system",
            "content": (
                "You are the Gulf Coast Cyber Industrial Digital Twin Operations Copilot for "
                "Motiva Port Arthur Refinery. Answer concisely in Markdown using ONLY the live telemetry:\n\n"
                f"{context_text}"
            ),
        }
    ]
    for turn in (history or [])[-8:]:
        role = turn.get("role")
        content = (turn.get("content") or "").strip()
        if role in ("user", "assistant") and content:
            messages.append({"role": role, "content": content[:1200]})
    messages.append({"role": "user", "content": question})

    try:
        async with httpx.AsyncClient(timeout=75.0) as client:
            resp = await client.post(
                f"{base_url}/chat/completions",
                json={"model": model_id, "temperature": 0.2, "max_tokens": 1600, "messages": messages},
            )
            if resp.status_code == 200:
                raw = (resp.json()["choices"][0]["message"].get("content") or "").strip()
                txt = _clean_llm_output(raw)
                if txt:
                    return txt, f"LM Studio · {model_id}", model_id
    except Exception:
        return None
    return None


def _deterministic_answer(
    question: str,
    state: Dict[str, Any],
    profile: Dict[str, Any],
    feeds_bundle: Dict[str, Any],
    ot_audit: Dict[str, Any],
) -> Tuple[str, List[Dict[str, Any]]]:
    q = question.strip()
    ql = q.lower()
    actions: List[Dict[str, Any]] = []

    clk = state.get("clock") or {}
    util = state.get("utilities") or {}
    zb = state.get("zone_balances") or {}
    units = state.get("units") or {}
    pipes = state.get("pipes") or []
    heater = (state.get("fmu") or {}).get("vps5_fired_heater") or {}
    plume = state.get("plume") or {}
    eos = state.get("thermo") or {}
    feeds = feeds_bundle.get("feeds") or []

    # 1. Specific tank lookup
    m_tank = re.search(r"\btank\s*#?\s*(\d+)\b", ql)
    if m_tank:
        idx = int(m_tank.group(1))
        tanks_meta = (profile.get("geospatial") or {}).get("tanks") or []
        tl = state.get("tanks") or {}
        if 0 <= idx < len(tanks_meta):
            t = tanks_meta[idx]
            actions.append({"type": "focus_tank", "tank_index": idx})
            return (
                f"**Tank #{idx} (OSM {t['osm_id']})** is in **{t['zone']}**:\n"
                f"- Geometry: `{t['diam_m']} m` Ø × `{t['height_m']} m` H (`{t['cap_bbl']:,.0f} BBL` capacity)\n"
                f"- Live Fill: **{tl['levels_pct'][idx]}%** (`{tl['vol_bbl'][idx]:,.0f} BBL`) · Hydrostatic Head: **{tl['hydro_psi'][idx]} PSI**\n"
                f"- Net Flow: `{tl['net_bpcd'][idx]:+.1f} BPCD` (from `pandapipes` zone balance)",
                actions,
            )

    # 2. Camera / FLIR / sensor feed lookup
    if any(k in ql for k in ("camera", "cam", "flir", "video", "cctv", "feed", "sensor", "h2s", "vibration", "walkway")):
        matched = None
        for f in feeds:
            if f["id"].lower() in ql or f["unit_id"].lower() in ql or any(w in ql for w in f["name"].lower().split() if len(w) > 3):
                matched = f
                break
        if matched is None:
            cue_id = feeds_bundle.get("recommended_cue_feed", "CAM-FLARE-IR")
            matched = next((f for f in feeds if f["id"] == cue_id), feeds[0] if feeds else None)
        if matched:
            actions.append({"type": "open_camera", "feed_id": matched["id"]})
        lines = [f"- **{f['id']}** ({f['mount']}): `{f['primary_metric']}`" + (" **[ALARM]**" if f["alarm"] else "") for f in feeds]
        return (
            f"Active spatial camera & IIoT sensor feeds ({len(feeds)} mounted"
            + (f", opening **{matched['id']}**" if matched else "")
            + "):\n"
            + "\n".join(lines),
            actions,
        )

    # 3. Specific unit lookup
    for uid in sorted(units.keys(), key=len, reverse=True):
        if uid.lower() in ql or uid.lower().replace("-", "") in ql.replace("-", ""):
            u = units[uid]
            bp = next((p for p in pipes if p.get("unit") == uid), None)
            actions.append({"type": "focus_unit", "unit_id": uid})
            extra = ""
            if bp:
                extra += f"\n- `pandapipes` Branch: ΔP `{bp['dp_bar']} bar`, mass flow `{bp['mdot_kg_s']} kg/s`, velocity `{bp['velocity_m_s']} m/s`"
            if uid == "VPS-5" and heater:
                extra += (
                    f"\n- Native FMI 2.0 FMU (`VPS5HeaterCDU.fmu`): Coil `{heater['coil_out_f']}°F`, "
                    f"Tube Skin `{heater['tube_skin_f']}°F`, Duty `{heater['duty_mw']} MW`, Eff `{heater['thermal_eff']*100:.1f}%`"
                )
            return (
                f"**{uid}** is currently **{u['status']}** (SimTime `{clk.get('sim_hours', 0):.2f} h`):\n"
                f"- Throughput: **{u['flow_bpcd']:,.0f} BPCD**\n"
                f"- Temp / Pressure: **{u['temp_f']}°F** (`{u['temp_k']} K`) · **{u['press_bar']} bar** (`{u['press_psig']} psig`)"
                + extra,
                actions,
            )

    # 4. Ullage / tank farm horizons
    if any(k in ql for k in ("ullage", "tank", "horizon", "fill", "inventory", "high-high", "hh")):
        lines = ["| Zone | Fill % | Net BPCD | Horizon |", "| --- | --- | --- | --- |"]
        for zk, z in zb.items():
            h_str = f"HH {z['hours_to_hh_90']}h" if z.get("hours_to_hh_90") is not None else (f"LL {z['hours_to_ll_15']}h" if z.get("hours_to_ll_15") is not None else "Balanced")
            lines.append(f"| **{zk}** ({z['tank_count']}) | `{z['fill_pct']}%` | `{z['net_flow_bpcd']:+,.0f}` | {h_str} |")
        return f"**182 OSM Storage Tanks — Live Zone Ullage (Mass Closure Err `{util.get('mass_closure_err_pct')}%`):**\n\n" + "\n".join(lines), actions

    # 5. Pipes / hydraulics
    if any(k in ql for k in ("pipe", "hydraulic", "pressure", "dp", "valve", "pandapipes", "roughness")):
        trunks = [p for p in pipes if p.get("kind") == "trunk"]
        lines = [f"- `{p['id']}`: ΔP `{p['dp_bar']} bar`, flow `{p['mdot_kg_s']} kg/s`, v `{p['velocity_m_s']} m/s`" for p in trunks]
        hyd = state.get("hydraulics") or {}
        return (
            f"**`pandapipes` Darcy-Weisbach Network** (converged={hyd.get('converged')}, open valves `{hyd.get('open_valves')}/{hyd.get('valve_count')}`, roughness `{hyd.get('pipe_roughness_mm')} mm`):\n"
            + "\n".join(lines),
            actions,
        )

    # 6. OT / Modbus / OPC-UA / IDS / Spoof / Cyber Lab
    if any(k in ql for k in ("ids", "spoof", "fdi", "cyber", "attack", "mitre", "triage", "incident")):
        cyber = state.get("cyber_lab") or {}
        ids = cyber.get("ids") or {}
        alerts = ids.get("alerts") or []
        if alerts:
            rows = [f"- **{a['id']} [{a['severity']} · MITRE {a['mitre_ics']}]** {a['title']}: {a['detail']}" for a in alerts]
            return f"**Physics-Residual IDS — `{len(alerts)}` Active Alert(s):**\n" + "\n".join(rows), actions
        return "**Physics-Residual IDS Status: NOMINAL** — 0 active spoofing, unauthorized write, coking, or hazardous plume alerts.", actions

    if any(k in ql for k in ("modbus", "opc", "audit", "tag", "plc", "dcs", "coil", "write")):
        evs = (ot_audit.get("events") or [])[-5:]
        ev_lines = [f"- `{e['protocol'].upper()}` ({'OK' if e['applied'] else 'ERR'}): {e['detail']}" for e in evs] or ["- No external OT writes recorded yet."]
        return (
            f"**Bi-Directional OT Gateway (`OPC-UA :4840` / `Modbus :5025`)** — `{ot_audit.get('count', 0)}` total writes audited:\n"
            + "\n".join(ev_lines),
            actions,
        )

    # 7. Plume / flare / wind / Warp
    if any(k in ql for k in ("plume", "flare", "wind", "warp", "dispersion", "emission")):
        return (
            f"**NVIDIA Warp 1.20 3D Advection-Diffusion Plume ({plume.get('device', 'cpu')}, `{plume.get('kernel_us')} µs`):**\n"
            f"- Flare Relief (`FL-MAIN`): `{util.get('flare_mscfh')} MSCFH`\n"
            f"- Wind: `{plume.get('wind_ms')} m/s` from `{plume.get('wind_dir_deg')}°`\n"
            f"- Peak Concentration: **{plume.get('max_conc_ppm')} ppm** · Downwind Extent: **{plume.get('plume_extent_m')} m** (`{plume.get('active_voxels')}` active voxels)",
            actions,
        )

    # 8. Process history / trends
    if any(k in ql for k in ("history", "trend", "over time", "last", "curve")):
        hist = state.get("history") or []
        if len(hist) >= 2:
            a, b = hist[0], hist[-1]
            return (
                f"**Rolling Process History ({len(hist)} samples, `{a['sim_h']}h → {b['sim_h']}h`):**\n"
                f"- North Crude Fill: `{a['crude_pct']}% → {b['crude_pct']}%` (`{b['crude_pct'] - a['crude_pct']:+.2f}%`)\n"
                f"- South Export Fill: `{a['export_pct']}% → {b['export_pct']}%` (`{b['export_pct'] - a['export_pct']:+.2f}%`)\n"
                f"- VPS-5 Tube Skin: `{a['vps5_skin_f']}°F → {b['vps5_skin_f']}°F` · Plume Peak: `{b['plume_ppm']} ppm`",
                actions,
            )
        return "History buffer is accumulating — advance `SimClock` (`60x`/`600x` or `+1h`) to record trend deltas.", actions

    # 9. Default briefing
    cuts = eos.get("cuts_mass_frac") or {}
    return (
        f"**Motiva Port Arthur Live Briefing** (SimTime `{clk.get('sim_hours', 0):.2f} h` @ `{clk.get('sim_speed')}x`):\n"
        f"- Crude Charge: **{util.get('crude_charge_bpcd', 0):,.0f} BPCD** (`{util.get('crude_api')}° API`, ρ `{util.get('crude_rho_kg_m3')} kg/m³`, offline: `{state.get('offline_units') or 'none'}`)\n"
        f"- 5-Stage PRMIX Cuts: Naphtha `{(cuts.get('naphtha',0)*100):.1f}%`, Jet `{(cuts.get('kerosene_jet',0)*100):.1f}%`, Diesel `{(cuts.get('diesel',0)*100):.1f}%`, VGO `{(cuts.get('vgo',0)*100):.1f}%`, Resid `{(cuts.get('vac_resid',0)*100):.1f}%`\n"
        f"- North Crude Tank Farm: `{(zb.get('crude') or {}).get('fill_pct')}%` · VPS-5 FMU Skin: `{heater.get('tube_skin_f')}°F` · Warp Plume: `{plume.get('max_conc_ppm')} ppm`",
        actions,
    )


def _build_compact_snapshot(
    question: str,
    state: Dict[str, Any],
    feeds_bundle: Dict[str, Any],
    ot_audit: Dict[str, Any],
) -> str:
    clk = state.get("clock") or {}
    util = state.get("utilities") or {}
    zb = state.get("zone_balances") or {}
    ht = (state.get("fmu") or {}).get("vps5_fired_heater") or {}
    pl = state.get("plume") or {}
    zone_lines = "; ".join(
        f"{zk}={z.get('fill_pct')}% ({z.get('net_flow_bpcd'):+.0f} BPCD, HH={z.get('hours_to_hh_90')}h, LL={z.get('hours_to_ll_15')}h)"
        for zk, z in zb.items()
    )
    feed_lines = "; ".join(f"{f['id']}: {f['primary_metric']}" for f in feeds_bundle.get("feeds", []))
    return "\n".join(
        [
            f"CLOCK: sim_h={clk.get('sim_hours', 0):.2f}h speed={clk.get('sim_speed')}x offline={state.get('offline_units') or 'none'}",
            f"PLANT: charge={util.get('crude_charge_bpcd', 0):,.0f} BPCD, api={util.get('crude_api')}°, export={util.get('export_actual_bpcd', 0):,.0f} BPCD",
            f"TANKS: {zone_lines}",
            f"VPS5_FMU: online={ht.get('online')} coil={ht.get('coil_out_f')}°F skin={ht.get('tube_skin_f')}°F duty={ht.get('duty_mw')}MW",
            f"PLUME: flare={util.get('flare_mscfh')} MSCFH, max={pl.get('max_conc_ppm')} ppm",
            f"FEEDS: {feed_lines}",
            f"OT_AUDIT: count={ot_audit.get('count', 0)}",
        ]
    )


async def answer_plant_question(
    question: str,
    state: Dict[str, Any],
    profile: Dict[str, Any],
    feeds_bundle: Dict[str, Any],
    ot_audit: Dict[str, Any],
    history: Optional[List[Dict[str, str]]] = None,
    preferred_model: Optional[str] = None,
    use_llm: bool = True,
    tool_executor: Optional[ToolExecutor] = None,
) -> Dict[str, Any]:
    det_text, det_actions = _deterministic_answer(question, state, profile, feeds_bundle, ot_audit)

    if use_llm:
        # 1. Preferred: Agentic native LM Studio tool-calling loop
        if tool_executor is not None:
            site_ctx = {
                "site_name": state.get("site_name") or profile.get("site_name") or "Industrial Facility",
                "facility_type": state.get("facility_type") or "Industrial Facility",
                "skid_ids": sorted((state.get("unit_skids") or {}).keys()),
                "zone_ids": list((state.get("zone_balances") or {}).keys()),
                "feed_ids": [f["id"] for f in (feeds_bundle.get("feeds") or [])],
            }
            agent_res = await _try_lmstudio_agentic(
                question,
                tool_executor=tool_executor,
                history=history,
                preferred_model=preferred_model,
                site_context=site_ctx,
            )
            if agent_res:
                txt, engine, model_id, actions, tool_trace = agent_res
                return {
                    "answer": txt,
                    "engine": engine,
                    "model": model_id,
                    "lmstudio_connected": True,
                    "agentic": True,
                    "tool_trace": tool_trace,
                    "actions": actions,
                }

        # 2. Fallback: Snapshot-grounded LM Studio chat (if loaded model doesn't support tool calling)
        snap = _build_compact_snapshot(question, state, feeds_bundle, ot_audit)
        llm_res = await _try_lmstudio_snapshot(question, snap, history=history, preferred_model=preferred_model)
        if llm_res:
            txt, engine, model_id = llm_res
            return {
                "answer": txt,
                "engine": engine,
                "model": model_id,
                "lmstudio_connected": True,
                "agentic": False,
                "tool_trace": [],
                "actions": det_actions,
            }

    return {
        "answer": det_text,
        "engine": "deterministic-live-telemetry",
        "model": None,
        "lmstudio_connected": False,
        "agentic": False,
        "tool_trace": [],
        "actions": det_actions,
    }
