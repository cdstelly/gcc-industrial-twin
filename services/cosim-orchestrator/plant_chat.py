"""
Agentic Conversational Plant Operations AI (`plant_chat.py`, Spinoff #7).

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
GEMINI_API_KEY = (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()
LLM_API_KEY = (os.getenv("LLM_API_KEY") or GEMINI_API_KEY or "").strip()
LLM_BASE_URL = (
    os.getenv("LLM_BASE_URL")
    or ("https://generativelanguage.googleapis.com/v1beta/openai" if GEMINI_API_KEY else "")
).strip().rstrip("/")
LLM_MODEL = (
    os.getenv("LLM_MODEL")
    or os.getenv("GEMINI_MODEL")
    or ("gemini-flash-latest" if GEMINI_API_KEY else "")
).strip()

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
            "description": "Get live overview of the active facility: SimClock, thermodynamics/EOS, utilities, KPI cards, Warp 1.20 plume, and offline units.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_tank_ullage_horizons",
            "description": "Get live fill %, volume, net flow, and hours to High-High (90%) or Low-Low (15%) across all OSM storage tank zones on the active site.",
            "parameters": {
                "type": "object",
                "properties": {
                    "zone": {
                        "type": "string",
                        "description": "Zone filter (e.g., 'all', 'crude', 'export', 'lng_storage', etc.). Defaults to 'all'.",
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
            "description": "Inspect one specific OSM storage tank by zero-based index: OSM ID, zone, dimensions, live fill %, hydrostatic head PSI, and net flow. Highlights the tank in the 3D inspector.",
            "parameters": {
                "type": "object",
                "properties": {
                    "tank_index": {"type": "integer", "description": "Zero-based tank index."}
                },
                "required": ["tank_index"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_unit",
            "description": "Inspect one process unit on the active facility (e.g., VPS-5, FCCU-3, TRAIN-1, BOG-1, BERTH-1): live status, throughput, temp/pressure, and pandapipes branch hydraulics.",
            "parameters": {
                "type": "object",
                "properties": {
                    "unit_id": {"type": "string", "description": "Unit ID on the active site."}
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
            "description": "Get recent rolling SimClock history samples for the active facility.",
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
            "description": "List all clickable 3D plant cameras (FLIR thermal IR & CCTV) and IIoT edge sensors on the active site with live metrics and active alarms.",
            "parameters": {
                "type": "object",
                "properties": {
                    "unit_id": {"type": "string", "description": "Optional unit ID filter."}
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
                        "description": "Feed ID from get_camera_and_sensor_feeds.",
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
            "description": "Run a live what-if simulation on the active site: optionally trip/restore a unit outage, adjust site process rates/quality, or restore all units online, and advance SimClock forward by `step_hours`.",
            "parameters": {
                "type": "object",
                "properties": {
                    "step_hours": {"type": "number", "description": "Simulated hours to step forward (0..48). Defaults to 4.0."},
                    "toggle_outage": {"type": "string", "description": "Optional unit ID to toggle offline/online."},
                    "set_offline": {"type": "string", "description": "Optional unit ID to explicitly set OFFLINE."},
                    "restore_all_online": {"type": "boolean", "description": "If true, restores all offline units back online before stepping."},
                    "crude_charge_bpcd": {"type": "number", "description": "Refinery crude charge rate (BPCD)."},
                    "crude_api": {"type": "number", "description": "Refinery crude API gravity."},
                    "feed_gas_mmscfd": {"type": "number", "description": "LNG feed gas rate (MMscfd)."},
                    "berth_loading_m3h": {"type": "number", "description": "LNG marine berth loading rate (m³/h)."},
                    "flare_override_mscfh": {"type": "number", "description": "Optional relief/flare override (MSCFH)."},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_live_external_signals",
            "description": "Get live real-time external signals for the active facility and Gulf Coast corridor: NOAA River Gauge / Coastal Tide & water temp, Open Waters Live AIS vessels nearby (MMSI, type, speed, distance), MISO Bulk Power Grid load/fuel mix, NOAA NWS weather advisories, and GPS-pinned ambient Air Quality (US AQI, PM2.5, SO2).",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_cyber_ids_status",
            "description": "Get live Cyber-Physical Physics-Residual IDS alerts (MITRE ATT&CK for ICS IDs, FDI spoof delta, unauthorized OT writes, and site-specific process/skid alarms) plus active Cyber Lab drill metadata.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "trigger_or_contain_cyber_drill",
            "description": "Launch one of the active site's Cyber Lab drills OR contain & restore the plant ('contain'). Call ONLY when the operator explicitly asks to run or contain a cyber drill.",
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
            "description": "Inspect any Tier-2 Unit Equipment Skid on the active facility (e.g., VPS-5/FCCU-3/DCU-2/HCU-2 or TRAIN-1/BOG-1/BERTH-1).",
            "parameters": {
                "type": "object",
                "properties": {
                    "unit_id": {"type": "string", "description": "Skid unit ID (defaults to active site's primary skid)."},
                    "tag": {"type": "string", "description": "Optional specific equipment tag inside the skid."}
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "control_vps5_equipment",
            "description": "Adjust individual equipment controls on any Tier-2 skid on the active facility using `controls_json` (e.g. '{\"e501_fouling_rf\": 0.002}' or '{\"reset\": true}').",
            "parameters": {
                "type": "object",
                "properties": {
                    "unit_id": {"type": "string", "description": "Skid unit ID on the active site."},
                    "controls_json": {"type": "string", "description": "JSON-encoded key-value map of skid control parameters from inspect_vps5_skid's controls_schema."},
                    "reset": {"type": "boolean", "description": "Reset skid to nominal controls."},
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
            "description": "Switch the active facility rendered in the 3D HUD & OT gateway ('motiva_port_arthur', 'sabine_pass_lng', 'lake_charles_cracker', 'exxon_baton_rouge', 'basf_geismar', 'shell_geismar', or 'st_james_crude_hub'). Call ONLY when the operator explicitly asks to switch plants.",
            "parameters": {
                "type": "object",
                "properties": {
                    "site_id": {"type": "string", "description": "One of: motiva_port_arthur, sabine_pass_lng, lake_charles_cracker, exxon_baton_rouge, basf_geismar, shell_geismar, st_james_crude_hub."}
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


def _cloud_llm_config() -> Optional[Dict[str, Any]]:
    """Return configured cloud OpenAI-compatible provider (e.g., Gemini API) if set."""
    api_key = (os.getenv("LLM_API_KEY") or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()
    base_url = (
        os.getenv("LLM_BASE_URL")
        or ("https://generativelanguage.googleapis.com/v1beta/openai" if api_key else "")
    ).strip().rstrip("/")
    if not (api_key and base_url):
        return None
    is_gemini = "generativelanguage.googleapis.com" in base_url
    model = (
        os.getenv("LLM_MODEL")
        or os.getenv("GEMINI_MODEL")
        or ("gemini-flash-latest" if is_gemini else "gpt-4o-mini")
    ).strip()
    avail = [model]
    if is_gemini:
        for extra in ("gemini-flash-latest", "gemini-2.5-pro"):
            if extra not in avail:
                avail.append(extra)
    return {
        "provider": "Gemini API" if is_gemini else "Cloud LLM",
        "base_url": base_url,
        "api_key": api_key,
        "model": model,
        "available_models": avail,
    }


def _auth_headers(api_key: Optional[str]) -> Dict[str, str]:
    if api_key:
        return {"Authorization": f"Bearer {api_key}"}
    return {}


async def get_lmstudio_status() -> Dict[str, Any]:
    """Return cloud LLM status (Gemini API if configured) or probe local LM Studio."""
    global _CACHED_BASE_URL
    cloud = _cloud_llm_config()
    if cloud:
        return {
            "connected": True,
            "provider": cloud["provider"],
            "base_url": cloud["base_url"],
            "loaded_model": cloud["model"],
            "loaded_models": [cloud["model"]],
            "available_models": cloud["available_models"],
            "agentic_tools": len(AGENTIC_TOOLS),
        }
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
                        "provider": "LM Studio",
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
                        "provider": "LM Studio",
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
        "provider": None,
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
    provider = status.get("provider") or "LM Studio"
    cloud = _cloud_llm_config()
    headers = _auth_headers(cloud["api_key"] if cloud else None)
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
                f"You are the Gulf Coast Cyber Industrial Digital Twin Agentic Operations AI "
                f"for **{site_name}** ({fac_type}). You have live tools connected directly "
                f"to the real physics solvers (pandapipes hydraulics, thermo/CoolProp EOS, 8 native C FMUs, "
                f"Tier-2 equipment skids [{skid_ids}], tank zones [{zone_ids}], NVIDIA Warp 1.20 3D plume, "
                f"4 live external feeds [NOAA Hydrology/Tides, Open Waters AIS vessels, MISO Power Grid, NWS/AQI], "
                f"Purdue L1 SIS vs L2 BPCS & Physics-Residual IDS, and spatial feeds [{feed_ids}]).\n"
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
                    "max_tokens": 2048,
                    "messages": messages,
                }
                # Offer tools on rounds 0..MAX-2; on the final round force a text synthesis
                if round_idx < MAX_TOOL_ROUNDS - 1:
                    payload["tools"] = AGENTIC_TOOLS
                    payload["tool_choice"] = "auto"

                resp = await client.post(f"{base_url}/chat/completions", json=payload, headers=headers)
                if resp.status_code != 200:
                    print(f"[plant_chat] agentic round {round_idx} HTTP {resp.status_code}: {resp.text[:300]}", flush=True)
                    return None
                choice = resp.json()["choices"][0]
                msg = choice.get("message") or {}
                tcalls = msg.get("tool_calls") or []

                if tcalls and round_idx < MAX_TOOL_ROUNDS - 1:
                    assistant_msg: Dict[str, Any] = {
                        "role": "assistant",
                        "content": msg.get("content"),
                        "tool_calls": tcalls,
                    }
                    if "extra_content" in msg:
                        assistant_msg["extra_content"] = msg["extra_content"]
                    messages.append(assistant_msg)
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
                    return txt, f"{provider} · {model_id}{suffix}", model_id, _dedupe_actions(collected_actions), tool_trace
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
    provider = status.get("provider") or "LM Studio"
    cloud = _cloud_llm_config()
    headers = _auth_headers(cloud["api_key"] if cloud else None)
    model_id = (
        preferred_model
        if (preferred_model and preferred_model in status.get("available_models", []))
        else status["loaded_model"]
    )
    messages: List[Dict[str, str]] = [
        {
            "role": "system",
            "content": (
                "You are the Gulf Coast Cyber Industrial Digital Twin Operations AI. "
                "Answer concisely in Markdown using ONLY the live telemetry:\n\n"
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
                headers=headers,
            )
            if resp.status_code == 200:
                raw = (resp.json()["choices"][0]["message"].get("content") or "").strip()
                txt = _clean_llm_output(raw)
                if txt:
                    return txt, f"{provider} · {model_id}", model_id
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
    feeds = feeds_bundle.get("feeds") or []
    site_name = state.get("site_name") or profile.get("site_name") or "Industrial Facility"
    flow_unit = state.get("flow_unit") or "BPCD"
    vol_unit = state.get("volume_unit") or "BBL"

    # 1. Specific tank lookup
    m_tank = re.search(r"\btank\s*#?\s*(\d+)\b", ql)
    if m_tank:
        idx = int(m_tank.group(1))
        tanks_meta = (profile.get("geospatial") or {}).get("tanks") or []
        tl = state.get("tanks") or {}
        if 0 <= idx < len(tanks_meta):
            t = tanks_meta[idx]
            actions.append({"type": "focus_tank", "tank_index": idx})
            cap_v = t.get("cap_m3", t["cap_bbl"]) if vol_unit == "m³" else t["cap_bbl"]
            vol_v = (tl.get("vol_m3") or tl["vol_bbl"])[idx] if vol_unit == "m³" else tl["vol_bbl"][idx]
            return (
                f"**Tank #{idx} (OSM {t['osm_id']})** is in **{t['zone']}**:\n"
                f"- Geometry: `{t['diam_m']} m` Ø × `{t['height_m']} m` H (`{cap_v:,.0f} {vol_unit}` capacity)\n"
                f"- Live Fill: **{tl['levels_pct'][idx]}%** (`{vol_v:,.0f} {vol_unit}`) · Hydrostatic Head: **{tl['hydro_psi'][idx]} PSI**\n"
                f"- Net Flow: `{tl['net_bpcd'][idx]:+.1f} {flow_unit}` (from `pandapipes` zone balance)",
                actions,
            )

    # 2. Camera / FLIR / sensor feed lookup
    if any(k in ql for k in ("camera", "cam", "flir", "video", "cctv", "feed", "sensor", "h2s", "ch4", "vibration", "walkway")):
        matched = None
        for f in feeds:
            if f["id"].lower() in ql or f["unit_id"].lower() in ql or any(w in ql for w in f["name"].lower().split() if len(w) > 3):
                matched = f
                break
        if matched is None:
            cue_id = feeds_bundle.get("recommended_cue_feed")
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
            temp_str = f"**{u['temp_c']}°C** (`{u['temp_k']} K`)" if (u.get("temp_c") is not None and flow_unit != "BPCD") else f"**{u['temp_f']}°F** (`{u['temp_k']} K`)"
            return (
                f"**{uid}** is currently **{u['status']}** (SimTime `{clk.get('sim_hours', 0):.2f} h`):\n"
                f"- Throughput: **{u.get('flow_rate', u.get('flow_bpcd', 0)):,.1f} {flow_unit}**\n"
                f"- Temp / Pressure: {temp_str} · **{u['press_bar']} bar**"
                + extra,
                actions,
            )

    # 4. Ullage / tank farm horizons
    if any(k in ql for k in ("ullage", "tank", "horizon", "fill", "inventory", "high-high", "hh")):
        lines = [f"| Zone | Fill % | Net {flow_unit} | Horizon |", "| --- | --- | --- | --- |"]
        for zk, z in zb.items():
            h_str = f"HH {z['hours_to_hh_90']}h" if z.get("hours_to_hh_90") is not None else (f"LL {z['hours_to_ll_15']}h" if z.get("hours_to_ll_15") is not None else "Balanced")
            lines.append(f"| **{z.get('label', zk)}** ({z['tank_count']}) | `{z['fill_pct']}%` | `{z['net_flow_bpcd']:+,.1f}` | {h_str} |")
        t_cnt = (state.get("tanks") or {}).get("count", 0)
        return f"**{t_cnt} OSM Storage Tanks — Live Zone Ullage (Mass Closure Err `{util.get('mass_closure_err_pct')}%`):**\n\n" + "\n".join(lines), actions

    # 5. Pipes / hydraulics
    if any(k in ql for k in ("pipe", "hydraulic", "pressure", "dp", "valve", "pandapipes", "roughness")):
        trunks = [p for p in pipes if p.get("kind") == "trunk"]
        lines = [f"- `{p['id']}`: ΔP `{p['dp_bar']} bar`, flow `{p['mdot_kg_s']} kg/s`, v `{p['velocity_m_s']} m/s`" for p in trunks]
        hyd = state.get("hydraulics") or {}
        return (
            f"**`pandapipes` Darcy-Weisbach Network** (converged={hyd.get('converged')}, roughness `{hyd.get('roughness_mm', hyd.get('pipe_roughness_mm'))} mm`):\n"
            + "\n".join(lines),
            actions,
        )

    # 5b. Live External Signals (NOAA River/Tide, MISO Power Grid, NWS Alerts, Air Quality & Open Waters AIS)
    if any(k in ql for k in ("ais", "ship", "vessel", "tanker", "barge", "tug", "mmsi", "marine traffic", "river", "tide", "miso", "grid", "aqi", "air quality", "nws", "advisory", "live signal", "external signal", "water temp")):
        ls = state.get("live_signals") or {}
        hy = ls.get("hydrology") or {}
        pg = ls.get("power_grid") or {}
        aq = ls.get("air_quality") or {}
        nw = ls.get("nws_alerts") or {}
        ais = ls.get("ais") or {}
        hydro_line = (
            f"**{hy.get('waterway', 'River')}** (`{hy.get('gauge_id')}`): Stage `{hy.get('stage_ft')} ft`"
            + (f" · Flow `{hy.get('flow_kcfs')} kcfs`" if hy.get("flow_kcfs") else "")
            + f" · Water `{hy.get('water_temp_c')}°C` → CW Intake `{hy.get('coupled_cw_supply_c')}°C` · **{hy.get('marine_status')}**"
            if hy.get("kind") == "river"
            else f"**{hy.get('waterway', 'Channel')}** (`NOAA {hy.get('station_id')}`): Tide `{hy.get('tide_ft_mllw')} ft MLLW` · Water `{hy.get('water_temp_c')}°C` → CW `{hy.get('coupled_cw_supply_c')}°C` · **{hy.get('marine_status')}**"
        )
        top_v = (ais.get("vessels") or [])[:3]
        v_str = ", ".join(f"`{v['name']}` ({v['ship_type']}, {v['sog_kn']} kn, {v['dist_km']} km)" for v in top_v) if top_v else "Listening for transponders"
        return (
            f"**Live External Signals (`{ls.get('live_sources_ok', 0)}/{ls.get('live_sources_total', 4)}` Live · Coupling `{'ON' if ls.get('coupled') else 'OFF'}`):**\n"
            f"- **NOAA Hydrology / Marine:** {hydro_line}\n"
            f"- **Open Waters Live AIS (CC0-1.0):** `{ais.get('nearby_count', 0)}` vessels within `{ais.get('radius_km', 22)} km` (`{ais.get('corridor_total', 0)}` across TX–LA corridor, `{ais.get('moored_count', 0)}` moored) — Closest: {v_str}\n"
            f"- **MISO Bulk Power Grid:** `{pg.get('total_load_mw', 0):,.0f} MW` total load · Natural Gas `{pg.get('natural_gas_pct', 0)}%` · Renewables `{pg.get('renewables_pct', 0)}%` · Stress **{pg.get('grid_stress', 'NORMAL')}** (`{pg.get('cogen_posture', 'BALANCED')}`)\n"
            f"- **Ambient Air & NWS:** US AQI `{aq.get('us_aqi')}` ({aq.get('aqi_category')}) · PM2.5 `{aq.get('pm2_5_ug_m3')} µg/m³` · SO₂ `{aq.get('so2_ug_m3')} µg/m³` · Combined Fenceline `{ls.get('combined_fenceline_ppm', 0)} ppm` · NWS: **{nw.get('status', 'No Active Advisories')}**",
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
        return "**Physics-Residual IDS Status: NOMINAL** — 0 active spoofing, unauthorized write, or process safety alerts.", actions

    if any(k in ql for k in ("modbus", "opc", "audit", "tag", "plc", "dcs", "coil", "write")):
        evs = (ot_audit.get("events") or [])[-5:]
        ev_lines = [f"- `{e['protocol'].upper()}` ({'OK' if e['applied'] else 'ERR'}): {e['detail']}" for e in evs] or ["- No external OT writes recorded yet."]
        return (
            f"**Bi-Directional OT Gateway (`OPC-UA :4840` / `Modbus :5025`)** — `{ot_audit.get('count', 0)}` total writes audited:\n"
            + "\n".join(ev_lines),
            actions,
        )

    # 7. Plume / flare / wind / Warp
    if any(k in ql for k in ("plume", "flare", "wind", "warp", "dispersion", "emission", "vapor")):
        return (
            f"**NVIDIA Warp 1.20 3D Advection-Diffusion Plume ({plume.get('device', 'cpu')}, `{plume.get('kernel_us')} µs`):**\n"
            f"- Species / Mode: `{plume.get('species', 'H2S / SO2')}` (`{plume.get('buoyancy_mode', 'buoyant_flare')}`)\n"
            f"- Relief / Emission Rate: `{util.get('flare_mscfh')} MSCFH`\n"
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
                f"- Primary Series (`s1`): `{a.get('s1', a.get('crude_pct'))} → {b.get('s1', b.get('crude_pct'))}`\n"
                f"- Secondary Series (`s2`): `{a.get('s2', a.get('export_pct'))} → {b.get('s2', b.get('export_pct'))}`\n"
                f"- Thermal Series (`s3`): `{a.get('s3', a.get('vps5_skin_f'))} → {b.get('s3', b.get('vps5_skin_f'))}` · Plume Peak: `{b.get('plume_ppm', 0)} ppm`",
                actions,
            )
        return "History buffer is accumulating — advance `SimClock` (`60x`/`600x` or `+1h`) to record trend deltas.", actions

    # 9. Site-agnostic default briefing driven by `ui_cards`
    cards = (state.get("ui_cards") or {}).get("eos_cards", []) + (state.get("ui_cards") or {}).get("physics_cards", [])
    card_lines = [f"- **{c['k']}**: `{c['v']}`" for c in cards[:6]]
    return (
        f"**{site_name} Live Briefing** (SimTime `{clk.get('sim_hours', 0):.2f} h` @ `{clk.get('sim_speed')}x`, offline: `{state.get('offline_units') or 'none'}`):\n"
        + "\n".join(card_lines),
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
    pl = state.get("plume") or {}
    flow_unit = state.get("flow_unit") or "BPCD"
    cards = (state.get("ui_cards") or {}).get("eos_cards", []) + (state.get("ui_cards") or {}).get("physics_cards", [])
    card_str = "; ".join(f"{c['k']}={c['v']}" for c in cards)
    zone_lines = "; ".join(
        f"{zk}={z.get('fill_pct')}% ({z.get('net_flow_bpcd'):+.0f} {flow_unit}, HH={z.get('hours_to_hh_90')}h, LL={z.get('hours_to_ll_15')}h)"
        for zk, z in zb.items()
    )
    feed_lines = "; ".join(f"{f['id']}: {f['primary_metric']}" for f in feeds_bundle.get("feeds", []))
    ls = state.get("live_signals") or {}
    hy = ls.get("hydrology") or {}
    ais = ls.get("ais") or {}
    pg = ls.get("power_grid") or {}
    aq = ls.get("air_quality") or {}
    ps = state.get("purdue_sis") or {}
    ps_stack = ps.get("stack") or {}
    return "\n".join(
        [
            f"SITE: {state.get('site_name')} ({state.get('facility_type')})",
            f"CLOCK: sim_h={clk.get('sim_hours', 0):.2f}h speed={clk.get('sim_speed')}x offline={state.get('offline_units') or 'none'}",
            f"KPIS: {card_str}",
            f"TANKS: {zone_lines}",
            f"PLUME: species={pl.get('species', 'H2S/SO2')} mode={pl.get('buoyancy_mode')} flare={util.get('flare_mscfh')} MSCFH max={pl.get('max_conc_ppm')} ppm",
            f"LIVE_SIGNALS: NOAA={hy.get('waterway')} stage={hy.get('stage_ft')}ft tide={hy.get('tide_ft_mllw')}ft water_temp={hy.get('water_temp_c')}C cw_supply={hy.get('coupled_cw_supply_c')}C; AIS={ais.get('berth_name')}:{ais.get('berth_status')} nearby={ais.get('nearby_count')} corridor={ais.get('corridor_total')}; MISO={pg.get('total_load_mw')}MW gas={pg.get('natural_gas_pct')}% stress={pg.get('grid_stress')}; AQI={aq.get('us_aqi')} ({aq.get('aqi_category')})",
            f"PURDUE_SIS: posture={ps.get('posture')} keyswitch={ps.get('sis_keyswitch')} dmz_enforced={ps.get('dmz_enforced')} L2={ps_stack.get('bpcs')} L1={ps_stack.get('sis')}",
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
