"""
Conversational Plant Operations Copilot (`plant_chat.py`, Spinoff #7).

Answers natural-language questions about live tanks, valves, pipelines, ISA/OPC-UA/Modbus
tags, native FMU heater state, process history, and camera/sensor feeds — AND returns
structured UI actions (`open_camera`, `focus_unit`, `focus_tank`) so chat directly drives
the 3D viewport!

Runs 100% air-gapped:
  - Uses local LM Studio (`http://host.docker.internal:1234/v1`) when a chat model is loaded.
  - Falls back instantly (<5 ms) to a deterministic engineering query engine grounded in
    live `pandapipes` / `thermo` / `FMPy` / `Warp` / `ot-gateway` telemetry when offline.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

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
                # 1. Prefer LM Studio native /api/v0/models to know which model is actively loaded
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
                    }
                # 2. Fallback to OpenAI-compatible /v1/models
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
                    }
        except Exception:
            continue
    return {
        "connected": False,
        "base_url": None,
        "loaded_model": None,
        "loaded_models": [],
        "available_models": [],
    }


def _clean_llm_output(text: str) -> str:
    # Strip optional <think>...</think> reasoning traces if emitted by reasoning models
    cleaned = re.sub(r"<think>.*?</think>\s*", "", text, flags=re.DOTALL | re.IGNORECASE).strip()
    return cleaned or text.strip()


async def _try_lmstudio(
    question: str,
    context_json: str,
    history: Optional[List[Dict[str, str]]] = None,
    preferred_model: Optional[str] = None,
) -> Optional[Tuple[str, str, str]]:
    status = await get_lmstudio_status()
    if not status.get("connected") or not status.get("loaded_model"):
        return None
    base_url = status["base_url"]
    model_id = preferred_model if (preferred_model and preferred_model in status.get("available_models", [])) else status["loaded_model"]

    messages: List[Dict[str, str]] = [
        {
            "role": "system",
            "content": (
                "You are the Gulf Coast Cyber Industrial Digital Twin Operations Copilot for "
                "Motiva Port Arthur Refinery (656,400 BPCD). Answer concisely, accurately, and like "
                "an experienced refinery control-room engineer using ONLY the live physics telemetry "
                "snapshot provided (pandapipes Darcy-Weisbach hydraulics, 5-stage Peng-Robinson PRMIX VLE, "
                "CoolProp IAPWS-95 steam, native FMPy VPS5HeaterCDU FMU, NVIDIA Warp 1.20 3D flare plume, "
                "OPC-UA/Modbus OT audit, and live spatial camera/FLIR/edge-sensor feeds). "
                "Always cite exact numbers and units from the snapshot. Keep replies crisp (3-8 bullet points "
                "or a short paragraph) unless the operator asks for deep detail.\n\n"
                f"LIVE PLANT TELEMETRY SNAPSHOT:\n{context_json}"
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
        async with httpx.AsyncClient(timeout=65.0) as client:
            resp = await client.post(
                f"{base_url}/chat/completions",
                json={
                    "model": model_id,
                    "temperature": 0.2,
                    "max_tokens": 900,
                    "messages": messages,
                },
            )
            if resp.status_code == 200:
                msg = resp.json()["choices"][0]["message"]
                raw = (msg.get("content") or "").strip()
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

    # 1. Specific tank lookup ("tank 12", "tank #0", "osm ...")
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

    # 3. Specific unit lookup (VPS-5, DCU-2, FCCU-3, etc.)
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
                actions.append({"type": "open_camera", "feed_id": "CAM-VPS5-HEATER"})
            return (
                f"**{uid}** is currently **{u['status']}** (SimTime `{clk.get('sim_hours', 0):.2f} h`):\n"
                f"- Throughput: **{u['flow_bpcd']:,.0f} BPCD**\n"
                f"- Temp / Pressure: **{u['temp_f']}°F** (`{u['temp_k']} K`) · **{u['press_bar']} bar** (`{u['press_psig']} psig`)"
                + extra,
                actions,
            )

    # 4. Ullage / tank farm horizons
    if any(k in ql for k in ("ullage", "tank", "horizon", "fill", "inventory", "high-high", "hh")):
        lines = []
        for zk, z in zb.items():
            h_str = f"HH in **{z['hours_to_hh_90']}h**" if z.get("hours_to_hh_90") is not None else (f"LL in **{z['hours_to_ll_15']}h**" if z.get("hours_to_ll_15") is not None else "Balanced")
            lines.append(f"- **{zk}** ({z['tank_count']} tanks): `{z['fill_pct']}%` (`{z['volume_mmbbl']} / {z['capacity_mmbbl']} MMBBL`), net `{z['net_flow_bpcd']:+,.0f} BPCD` → {h_str}")
        actions.append({"type": "open_camera", "feed_id": "CAM-CRUDE-WALK"})
        return f"**182 OSM Storage Tanks — Live Zone Ullage (Mass Closure Err `{util.get('mass_closure_err_pct')}%`):**\n" + "\n".join(lines), actions

    # 5. Pipes / hydraulics / valves / pressure drop
    if any(k in ql for k in ("pipe", "hydraulic", "pressure", "dp", "valve", "pandapipes", "roughness")):
        trunks = [p for p in pipes if p.get("kind") == "trunk"]
        lines = [f"- `{p['id']}`: ΔP `{p['dp_bar']} bar`, flow `{p['mdot_kg_s']} kg/s`, v `{p['velocity_m_s']} m/s`" for p in trunks]
        hyd = state.get("hydraulics") or {}
        return (
            f"**`pandapipes` Darcy-Weisbach Network** (converged={hyd.get('converged')}, open valves `{hyd.get('open_valves')}/{hyd.get('valve_count')}`, roughness `{hyd.get('pipe_roughness_mm')} mm`):\n"
            + "\n".join(lines),
            actions,
        )

    # 6. OT / Modbus / OPC-UA / audit / tags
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
        actions.append({"type": "open_camera", "feed_id": "CAM-FLARE-IR"})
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
        return "History buffer is accumulating — advance `SimClock` (`60x`/`600x` or `+1h Step`) to record trend deltas.", actions

    # 9. Default full plant briefing
    cuts = eos.get("cuts_mass_frac") or {}
    return (
        f"**Motiva Port Arthur Live Briefing** (SimTime `{clk.get('sim_hours', 0):.2f} h` @ `{clk.get('sim_speed')}x`):\n"
        f"- Crude Charge: **{util.get('crude_charge_bpcd', 0):,.0f} BPCD** (`{util.get('crude_api')}° API`, ρ `{util.get('crude_rho_kg_m3')} kg/m³`, offline: `{state.get('offline_units') or 'none'}`)\n"
        f"- 5-Stage PRMIX Cuts: Naphtha `{(cuts.get('naphtha',0)*100):.1f}%`, Jet `{(cuts.get('kerosene_jet',0)*100):.1f}%`, Diesel `{(cuts.get('diesel',0)*100):.1f}%`, VGO `{(cuts.get('vgo',0)*100):.1f}%`, Resid `{(cuts.get('vac_resid',0)*100):.1f}%`\n"
        f"- North Crude Tank Farm: `{(zb.get('crude') or {}).get('fill_pct')}%` · VPS-5 FMU Skin: `{heater.get('tube_skin_f')}°F` · Warp Plume: `{plume.get('max_conc_ppm')} ppm`\n"
        f"_Try asking about `VPS-5`, `tank 0`, `ullage horizons`, `pipes`, `modbus audit`, `flare plume`, `history`, or `cameras`._",
        actions,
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
) -> Dict[str, Any]:
    det_text, actions = _deterministic_answer(question, state, profile, feeds_bundle, ot_audit)

    # Also detect if a specific tank index was mentioned so the LLM gets exact per-tank telemetry
    specific_tank = None
    m_tank = re.search(r"\btank\s*#?\s*(\d+)\b", question.lower())
    if m_tank:
        idx = int(m_tank.group(1))
        tanks_meta = (profile.get("geospatial") or {}).get("tanks") or []
        tl = state.get("tanks") or {}
        if 0 <= idx < len(tanks_meta):
            t = tanks_meta[idx]
            specific_tank = {
                "tank_index": idx,
                "osm_id": t["osm_id"],
                "zone": t["zone"],
                "diam_m": t["diam_m"],
                "height_m": t["height_m"],
                "cap_bbl": t["cap_bbl"],
                "fill_pct": tl["levels_pct"][idx],
                "vol_bbl": tl["vol_bbl"][idx],
                "hydro_psi": tl["hydro_psi"][idx],
                "net_bpcd": tl["net_bpcd"][idx],
            }

    # Compact plain-text engineering digest (~350 tokens) for fast local LLM prefill & answers
    clk = state.get("clock") or {}
    util = state.get("utilities") or {}
    zb = state.get("zone_balances") or {}
    cuts = (state.get("thermo") or {}).get("cuts_mass_frac") or {}
    stm = state.get("steam") or {}
    ht = (state.get("fmu") or {}).get("vps5_fired_heater") or {}
    pl = state.get("plume") or {}
    units = state.get("units") or {}

    zone_lines = "; ".join(
        f"{zk}={z.get('fill_pct')}% ({z.get('net_flow_bpcd'):+.0f} BPCD, HH={z.get('hours_to_hh_90')}h, LL={z.get('hours_to_ll_15')}h)"
        for zk, z in zb.items()
    )
    trunk_lines = "; ".join(
        f"{p['id']}: dP={p['dp_bar']}bar, m={p['mdot_kg_s']}kg/s, v={p['velocity_m_s']}m/s"
        for p in (state.get("pipes") or [])
        if p.get("kind") == "trunk"
    )
    feed_lines = "; ".join(
        f"{f['id']}({f['unit_id']}): {f['primary_metric']}" + (f" [ALARM:{f['alarm_reason']}]" if f.get("alarm") else "")
        for f in feeds_bundle.get("feeds", [])
    )
    # Include details for any explicitly named unit(s) or key units
    mentioned_units = [uid for uid in units if uid.lower() in question.lower()]
    focus_uids = list(dict.fromkeys(mentioned_units + ["VPS-5", "VPS-4", "DCU-2", "FCCU-3", "PAD-1", "FL-MAIN"]))
    unit_lines = "; ".join(
        f"{uid}={units[uid]['status']} {units[uid]['flow_bpcd']:,.0f}BPCD {units[uid]['temp_f']}F {units[uid]['press_bar']}bar"
        for uid in focus_uids
        if uid in units
    )

    lines = [
        f"CLOCK: sim_h={clk.get('sim_hours', 0):.2f}h speed={clk.get('sim_speed')}x paused={clk.get('paused')} offline={state.get('offline_units') or 'none'}",
        f"PLANT: charge={util.get('crude_charge_bpcd', 0):,.0f} BPCD, api={util.get('crude_api')}°, rho={util.get('crude_rho_kg_m3')} kg/m3, export={util.get('export_actual_bpcd', 0):,.0f} BPCD, mass_err={util.get('mass_closure_err_pct')}%",
        f"PRMIX_CUTS: naphtha={cuts.get('naphtha',0)*100:.1f}%, jet={cuts.get('kerosene_jet',0)*100:.1f}%, diesel={cuts.get('diesel',0)*100:.1f}%, vgo={cuts.get('vgo',0)*100:.1f}%, resid={cuts.get('vac_resid',0)*100:.1f}% | STEAM_600#: h={stm.get('enthalpy_kj_kg')} kJ/kg",
        f"TANKS: {zone_lines}",
        f"VPS5_FMU: online={ht.get('online')} coil={ht.get('coil_out_f')}°F skin={ht.get('tube_skin_f')}°F duty={ht.get('duty_mw')}MW eff={ht.get('thermal_eff')} coking_alarm={ht.get('coking_alarm')}",
        f"UNITS: {unit_lines}",
        f"TRUNKS: {trunk_lines}",
        f"PLUME(Warp): flare={util.get('flare_mscfh')} MSCFH, max={pl.get('max_conc_ppm')} ppm, extent={pl.get('plume_extent_m')}m, wind={pl.get('wind_ms')}m/s@{pl.get('wind_dir_deg')}°",
        f"CAMERAS_SENSORS: {feed_lines}",
        f"OT_AUDIT: count={ot_audit.get('count', 0)}, recent={(ot_audit.get('events') or [])[-3:]}",
    ]
    if specific_tank:
        lines.append(f"REQUESTED_TANK: {json.dumps(specific_tank)}")
    compact_ctx = "\n".join(lines)

    if use_llm:
        llm_res = await _try_lmstudio(question, compact_ctx, history=history, preferred_model=preferred_model)
        if llm_res:
            txt, engine, model_id = llm_res
            return {
                "answer": txt,
                "engine": engine,
                "model": model_id,
                "lmstudio_connected": True,
                "actions": actions,
            }
    return {
        "answer": det_text,
        "engine": "deterministic-live-telemetry",
        "model": None,
        "lmstudio_connected": False,
        "actions": actions,
    }
