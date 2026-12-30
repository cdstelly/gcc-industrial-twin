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

LMSTUDIO_URL = os.getenv("LMSTUDIO_BASE_URL", "http://host.docker.internal:1234/v1")


async def _try_lmstudio(question: str, context_json: str) -> Optional[Tuple[str, str]]:
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            r = await client.get(f"{LMSTUDIO_URL.rstrip('/v1')}/api/v0/models")
            if r.status_code != 200:
                return None
            models = r.json().get("data") or []
            loaded = [
                m["id"]
                for m in models
                if m.get("state") == "loaded" and "embed" not in m.get("id", "").lower()
            ]
            if not loaded:
                return None
            model_id = loaded[0]
        async with httpx.AsyncClient(timeout=18.0) as client:
            resp = await client.post(
                f"{LMSTUDIO_URL}/chat/completions",
                json={
                    "model": model_id,
                    "temperature": 0.15,
                    "max_tokens": 360,
                    "messages": [
                        {
                            "role": "system",
                            "content": (
                                "You are the Gulf Coast Cyber Industrial Digital Twin Operations Copilot for "
                                "Motiva Port Arthur Refinery. Answer concisely using ONLY the live JSON telemetry "
                                "below (pandapipes hydraulics, 5-stage Peng-Robinson EOS, CoolProp steam, native "
                                "VPS5HeaterCDU FMU, NVIDIA Warp 1.20 plume, OPC-UA/Modbus audit, and camera feeds)."
                            ),
                        },
                        {"role": "user", "content": f"LIVE TELEMETRY:\n{context_json}\n\nQUESTION: {question}"},
                    ],
                },
            )
            if resp.status_code == 200:
                txt = resp.json()["choices"][0]["message"]["content"].strip()
                return txt, f"local-lmstudio ({model_id})"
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
) -> Dict[str, Any]:
    det_text, actions = _deterministic_answer(question, state, profile, feeds_bundle, ot_audit)

    # Compact live telemetry digest for optional local LM Studio enrichment
    compact_ctx = json.dumps(
        {
            "clock": state.get("clock"),
            "offline_units": state.get("offline_units"),
            "utilities": state.get("utilities"),
            "zone_balances": state.get("zone_balances"),
            "vps5_fmu": (state.get("fmu") or {}).get("vps5_fired_heater"),
            "plume": {k: (state.get("plume") or {}).get(k) for k in ("max_conc_ppm", "plume_extent_m", "wind_ms", "wind_dir_deg")},
            "feeds": [{"id": f["id"], "mount": f["mount"], "metric": f["primary_metric"], "alarm": f["alarm"]} for f in feeds_bundle.get("feeds", [])],
            "ot_audit_count": ot_audit.get("count", 0),
        }
    )
    llm_res = await _try_lmstudio(question, compact_ctx)
    if llm_res:
        txt, engine = llm_res
        return {"answer": txt, "engine": engine, "actions": actions}
    return {"answer": det_text, "engine": "deterministic-live-telemetry", "actions": actions}
