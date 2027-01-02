"""
Tier-2 Multi-Unit Equipment Skids (`unit_skids.py`):
  - `VPS-5`  : Mega-CDU / Vacuum Distillation Skid (14 assets, via `vps5_skid.py`)
  - `FCCU-3` : Fluid Catalytic Cracker Skid (10 assets — Riser, Slide Valve SV-301, Regenerator afterburn, Air Blower K-301, Fractionator, PSV-301)
  - `DCU-2`  : 4-Drum Delayed Coker Skid (10 assets — Coker Heater H-201, Switch Valve XV-201, Coke Drums D-201A/B foamover, K-201, PSV-201)
  - `HCU-2`  : High-Pressure Hydrocracker Skid (10 assets — 149-bar Charge Pump, Exothermic Reactor R-401 runaway, H2 Quench TV-401, Recycle Comp K-401, BDV-401)

Every skid uses external open-source physics libraries (`fluids.control_valve` ISA-75.01
and `ht.hx.effectiveness_from_NTU`), contributes relief gas directly to `FL-MAIN` Warp 3D
plume, exports OpenUSD `/Equipment/*` child prims, and ships its own data-driven SVG P&ID
layout and interactive control schema for the unified Web HUD Skid Drawer.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional

from fluids.control_valve import Kv_to_Cv, size_control_valve_g, size_control_valve_l

try:
    from ht.hx import effectiveness_from_NTU

    HT_AVAILABLE = True
except Exception:
    HT_AVAILABLE = False

from vps5_skid import VPS5EquipmentSkid


def _ntu_eff(ntu: float, cr: float) -> float:
    ntu_c = max(0.01, min(15.0, float(ntu)))
    cr_c = max(0.01, min(0.999, float(cr)))
    if HT_AVAILABLE:
        try:
            return float(effectiveness_from_NTU(NTU=ntu_c, Cr=cr_c, subtype="S&T"))
        except Exception:
            pass
    exp_t = math.exp(-ntu_c * (1.0 - cr_c))
    return (1.0 - exp_t) / max(1e-6, 1.0 - cr_c * exp_t)


def _safe_gas_cv(T: float, MW: float, P1: float, P2: float, Q: float, d: float = 0.20) -> float:
    if Q <= 1e-3 or P1 <= P2 + 5e3:
        return 0.0
    try:
        kv = float(
            size_control_valve_g(
                T=T, MW=MW, mu=1.2e-5, gamma=1.26, Z=0.97,
                P1=P1, P2=P2, Q=Q, D1=d * 1.3, D2=d * 1.3, d=d, FL=0.85, Fd=0.46, xT=0.72,
            )
        )
        return round(float(Kv_to_Cv(kv)), 1)
    except Exception:
        return 0.0


def _safe_liq_cv(rho: float, mu: float, P1: float, P2: float, Q: float, d: float = 0.25) -> float:
    if Q <= 1e-4 or P1 <= P2 + 5e3:
        return 0.0
    try:
        kv = float(
            size_control_valve_l(
                rho=rho, Psat=5.0e4, Pc=2.8e6, mu=max(1e-4, mu),
                P1=P1, P2=P2, Q=Q, D1=d * 1.25, D2=d * 1.25, d=d, FL=0.85, Fd=0.46,
            )
        )
        return round(float(Kv_to_Cv(kv)), 1)
    except Exception:
        return 0.0


def attach_vps5_ui_metadata(snap: Dict[str, Any]) -> Dict[str, Any]:
    """Enrich VPS-5 skid snapshot with data-driven SVG P&ID layout & controls schema."""
    sum_d = snap.get("summary") or {}
    psv_lifted = bool(sum_d.get("psv_lifted"))
    k101_surge = bool(sum_d.get("k101_in_surge"))
    snap["short_name"] = "VPS-5 CDU"
    snap["default_tag"] = "K-101"
    snap["pid_layout"] = {
        "viewBox": "0 0 680 238",
        "pipes": [
            {"d": "M 88 144 L 106 144 M 88 194 L 98 194 L 98 144", "color": "#38bdf8"},
            {"d": "M 176 144 L 192 144 M 272 144 L 288 144 M 368 144 L 384 144", "color": "#f59e0b"},
            {"d": "M 466 144 L 482 144 M 566 144 L 582 144", "color": "#f97316"},
            {"d": "M 524 190 L 524 170", "color": "#fbbf24", "dashed": "3 2"},
            {"d": "M 626 112 L 626 92 L 368 92 L 368 62", "color": "#22d3ee"},
            {"d": "M 412 40 L 434 40 M 516 40 L 538 40", "color": "#22d3ee"},
            {"d": "M 604 18 L 604 6 L 475 6 L 475 18", "color": "#ef4444" if k101_surge else "#10b981", "width": 2.5 if k101_surge else 1.7, "dashed": "4 2"},
            {"d": "M 626 92 L 244 92 L 244 62 M 192 40 L 118 40", "color": "#ef4444" if psv_lifted else "#64748b", "width": 2.8 if psv_lifted else 1.5, "dashed": "5 2" if psv_lifted else "2 3"},
        ],
        "labels": [
            {"x": 10, "y": 43, "text": "🔥 FL-MAIN RELIEVING!" if psv_lifted else "→ FL-MAIN Flare", "color": "#fca5a5" if psv_lifted else "#64748b", "bold": True},
            {"x": 10, "y": 114, "text": "North Crude Feed", "color": "#64748b"},
        ],
        "nodes": [
            {"tag": "P-101A", "x": 8, "y": 122, "w": 80, "h": 44, "sub": "Pump A"},
            {"tag": "P-101B", "x": 8, "y": 174, "w": 80, "h": 42, "sub": "Pump B"},
            {"tag": "XV-101", "x": 106, "y": 122, "w": 70, "h": 44, "sub": "SIS ESDV"},
            {"tag": "FV-101", "x": 192, "y": 122, "w": 80, "h": 44, "sub": "ISA-75 Cv"},
            {"tag": "E-101", "x": 288, "y": 122, "w": 80, "h": 44, "sub": "Cold HX"},
            {"tag": "E-102", "x": 384, "y": 122, "w": 82, "h": 44, "sub": "Hot HX"},
            {"tag": "H-101", "x": 482, "y": 120, "w": 84, "h": 48, "sub": "FMU Heater"},
            {"tag": "FV-105", "x": 480, "y": 186, "w": 88, "h": 42, "sub": "Fuel Gas"},
            {"tag": "C-101", "x": 582, "y": 112, "w": 90, "h": 66, "sub": "Crude Tower"},
            {"tag": "PSV-101", "x": 192, "y": 18, "w": 104, "h": 44, "sub": "Relief 3.4b"},
            {"tag": "E-104", "x": 324, "y": 18, "w": 88, "h": 44, "sub": "Condenser"},
            {"tag": "PV-102", "x": 434, "y": 18, "w": 82, "h": 44, "sub": "Ovhd Press"},
            {"tag": "K-101", "x": 538, "y": 18, "w": 134, "h": 44, "sub": "Wet Gas Comp"},
            {"tag": "FV-301", "x": 428, "y": 68, "w": 94, "h": 40, "sub": "Anti-Surge"},
        ],
    }
    snap["controls_schema"] = [
        {"key": "fv101_pos_pct", "label": "FV-101 Charge Valve", "type": "range", "min": 0, "max": 100, "step": 2, "unit": "%"},
        {"key": "e102_fouling_rf", "label": "E-102 HX Fouling Rf", "type": "range", "min": 0.0001, "max": 0.0030, "step": 0.0001, "unit": ""},
        {"key": "pv102_pos_pct", "label": "PV-102 Ovhd Press Valve", "type": "range", "min": 5, "max": 100, "step": 1, "unit": "%"},
        {"key": "fv301_pos_pct", "label": "FV-301 Anti-Surge", "type": "range", "min": 0, "max": 100, "step": 2, "unit": "%"},
        {"key": "k101_discharge_throttle_pct", "label": "K-101 Disch Throttle", "type": "range", "min": 20, "max": 100, "step": 2, "unit": "%"},
        {"key": "xv101_open", "label": "XV-101 ESDV", "type": "toggle", "on_label": "OPEN", "off_label": "TRIPPED"},
        {"key": "fv301_auto", "label": "FV-301 Mode", "type": "toggle", "on_label": "AUTO", "off_label": "MANUAL"},
    ]
    snap["quick_faults"] = [
        {"label": "💥 Surge", "title": "Trigger K-101 Compressor Surge Attack", "scenario_id": "k101_surge_attack"},
        {"label": "🚨 PSV Lift", "title": "Trigger PSV-101 Overpressure Relief Lift", "scenario_id": "psv_overpressure"},
    ]
    return snap


class FCCU3EquipmentSkid:
    """Tier-2 10-asset Fluid Catalytic Cracker (FCCU-3 · 89,700 BPCD VGO Conversion)."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.sv301_pos_pct: float = 64.0  # Regenerated catalyst slide valve (%)
        self.k301_air_pct: float = 100.0  # Main Air Blower speed/flow (%)
        self.fv302_auto: bool = True  # Air blower anti-surge vent valve
        self.fv302_pos_pct: float = 16.0
        self.e301_fouling_rf: float = 0.0003
        self.pv302_pos_pct: float = 60.0  # Flue gas / main frac pressure control (%)
        self.last_psv_flare_mscfh: float = 0.0
        self.last_snapshot: Dict[str, Any] = {}

    def apply_patch(self, patch: Dict[str, Any]):
        if patch.get("reset"):
            self.reset()
        if patch.get("sv301_pos_pct") is not None:
            self.sv301_pos_pct = max(0.0, min(100.0, float(patch["sv301_pos_pct"])))
        if patch.get("k301_air_pct") is not None:
            self.k301_air_pct = max(25.0, min(135.0, float(patch["k301_air_pct"])))
        if patch.get("fv302_auto") is not None:
            self.fv302_auto = bool(patch["fv302_auto"])
        if patch.get("fv302_pos_pct") is not None:
            self.fv302_pos_pct = max(0.0, min(100.0, float(patch["fv302_pos_pct"])))
            if patch.get("fv302_auto") is None:
                self.fv302_auto = False
        if patch.get("e301_fouling_rf") is not None:
            self.e301_fouling_rf = max(0.0, min(0.0035, float(patch["e301_fouling_rf"])))
        if patch.get("pv302_pos_pct") is not None:
            self.pv302_pos_pct = max(5.0, min(100.0, float(patch["pv302_pos_pct"])))

    def step(self, online: bool, flow_bpcd: float, ambient_k: float, fccu_fmu: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        q_ratio = min(1.3, flow_bpcd / 89700.0) if online else 0.0
        q_m3_s = flow_bpcd * 0.158987294928 / 86400.0 if online else 0.0
        rho_vgo = 905.0
        mdot = q_m3_s * rho_vgo

        # E-301 VGO Feed Preheat HX (`ht.hx`)
        u_eff = 1.0 / (1.0 / 520.0 + max(0.0, self.e301_fouling_rf))
        c_cold = max(1e4, mdot * 2350.0) if mdot > 0.5 else 1e5
        eps = _ntu_eff((u_eff * 1150.0) / c_cold, 0.85) if mdot > 0.5 else 0.0
        t_in_k = max(ambient_k + 45.0, 355.0)
        t_preheat_k = t_in_k + eps * (605.0 - t_in_k) if mdot > 0.5 else t_in_k
        e301_mw = round((mdot * 2350.0 * (t_preheat_k - t_in_k)) / 1e6, 1)

        # Slide Valve SV-301 & Riser Reactor R-301 + Regenerator REG-301 (Afterburn physics!)
        cat_circ_t_min = round(58.0 * (self.sv301_pos_pct / 64.0) * max(0.25, q_ratio), 1) if online else 0.0
        riser_temp_f = round(925.0 + (self.sv301_pos_pct - 50.0) * 3.6 + (t_preheat_k - 470.0) * 0.35, 1) if online else 110.0
        air_excess = (self.k301_air_pct - 100.0) * 4.8 + max(0.0, (55.0 - self.sv301_pos_pct) * 3.2)
        regen_temp_f = round(1285.0 + air_excess, 1) if online else 120.0
        afterburn_alarm = online and regen_temp_f >= 1375.0
        cat_reversal = online and self.sv301_pos_pct < 18.0 and self.pv302_pos_pct < 30.0

        # Main Air Blower K-301 + Anti-Surge FV-302
        if self.fv302_auto:
            self.fv302_pos_pct = round(max(12.0, min(90.0, 14.0 + max(0.0, (85.0 - self.k301_air_pct) * 1.1))), 1)
        blower_acfm = round((self.k301_air_pct / 100.0) * 78000.0 + (self.fv302_pos_pct / 100.0) * 18000.0, 0) if online else 0.0
        surge_margin = round(((blower_acfm - 58000.0) / 58000.0) * 100.0, 1) if online else 100.0
        k301_surge = online and surge_margin < 0.0
        k301_vib = round((2.0 + (11.2 if k301_surge else 0.0) + max(0.0, (self.k301_air_pct - 110.0) * 0.14)) if online else 0.1, 1)

        # Fractionator C-301, PV-302, Wet Gas Comp K-302 & Relief PSV-301 -> FL-MAIN
        pv_frac = max(0.05, self.pv302_pos_pct / 100.0)
        frac_bar = round(max(1.2, 2.35 + (0.65 / pv_frac - 1.08) + (0.45 if afterburn_alarm else 0.0)), 2) if online else 1.05
        psv_set = 3.80
        psv_lifted = online and frac_bar >= psv_set
        psv_mscfh = round(max(0.0, (frac_bar - psv_set + 0.35) * 180.0), 1) if psv_lifted else 0.0
        self.last_psv_flare_mscfh = psv_mscfh
        cv_pv302 = _safe_gas_cv(350.0, 32.0, frac_bar * 1e5, 1.2e5, 16.0 * q_ratio * pv_frac) if online else 0.0
        cv_p301 = _safe_liq_cv(rho_vgo, 0.008, 14.0e5, 9.5e5, q_m3_s) if online else 0.0
        exp_mw = round(11.4 * (self.k301_air_pct / 100.0) * (1.0 if online else 0.0), 1)

        t_preheat_f = round((t_preheat_k - 273.15) * 9.0 / 5.0 + 32.0, 0)
        fmu_d = fccu_fmu or {}
        fmu_mode = fmu_d.get("mode", "Riser/Regen Heat-Balance")
        coke_wt = fmu_d.get("coke_on_cat_wt_pct", 0.18)
        cyc_c = fmu_d.get("cyclone_temp_c", 711.0)
        gaso_pct = fmu_d.get("gasoline_yield_pct", 54.2)
        equipment = [
            {"tag": "P-301", "name": "VGO Charge Pump", "dexpi_class": "CentrifugalPump", "status": "RUN" if online else "STOP", "alarm": False, "alarm_reason": "", "primary": f"{flow_bpcd/1000:.0f}k · 14b", "metrics": {"flow_bpcd": round(flow_bpcd, 0), "discharge_bar": 14.0 if online else 1.0, "isa75_cv": cv_p301}},
            {"tag": "E-301", "name": "VGO Feed Preheat HX", "dexpi_class": "ShellAndTubeHeatExchanger", "status": "ALARM" if self.e301_fouling_rf >= 0.0015 else ("RUN" if online else "IDLE"), "alarm": self.e301_fouling_rf >= 0.0015, "alarm_reason": "VGO Preheat Fouling" if self.e301_fouling_rf >= 0.0015 else "", "primary": f"{t_preheat_f:.0f}°F · {e301_mw:.0f}MW", "metrics": {"t_out_f": t_preheat_f, "duty_mw": e301_mw, "u_eff_w_m2k": round(u_eff, 1), "fouling_rf": round(self.e301_fouling_rf, 5), "solver": "ht.hx.effectiveness_from_NTU"}},
            {"tag": "SV-301", "name": "Regen Catalyst Slide Valve", "dexpi_class": "SlideValve", "status": "ALARM" if cat_reversal else ("RUN" if online else "CLOSED"), "alarm": cat_reversal, "alarm_reason": "Low Catalyst ΔP / Reversal Risk!" if cat_reversal else "", "primary": f"{self.sv301_pos_pct:.0f}% · {cat_circ_t_min}t/m", "metrics": {"position_pct": self.sv301_pos_pct, "cat_circ_t_min": cat_circ_t_min, "cat_reversal_alarm": cat_reversal}},
            {"tag": "R-301", "name": "FCC Riser Reactor", "dexpi_class": "CatalyticReactor", "status": "ALARM" if riser_temp_f >= 1030 else ("RUN" if online else "HOLD"), "alarm": riser_temp_f >= 1030, "alarm_reason": f"High Riser Temp ({riser_temp_f}°F)" if riser_temp_f >= 1030 else "", "primary": f"{riser_temp_f:.0f}°F · {frac_bar:.2f}b", "metrics": {"riser_out_f": riser_temp_f, "pressure_bar": frac_bar, "gasoline_yield_pct": gaso_pct, "conversion_pct": round(74.5 + (riser_temp_f - 975.0) * 0.06, 1) if online else 0.0}},
            {"tag": "REG-301", "name": "Catalyst Regenerator (C FMU)", "dexpi_class": "FluidizedBedRegenerator", "status": "AFTERBURN!" if afterburn_alarm else ("RUN" if online else "HOLD"), "alarm": afterburn_alarm, "alarm_reason": f"REGENERATOR AFTERBURN ({regen_temp_f}°F > 1375°F)!" if afterburn_alarm else "", "primary": f"{regen_temp_f:.0f}°F", "metrics": {"dense_bed_f": regen_temp_f, "cyclone_c": cyc_c, "coke_wt_pct": coke_wt, "flue_o2_pct": round(max(0.2, 2.1 + (self.k301_air_pct - 100.0) * 0.08), 2), "afterburn": afterburn_alarm, "solver": fmu_mode}},
            {"tag": "K-301", "name": "Main Air Blower", "dexpi_class": "CentrifugalCompressor", "status": "SURGE!" if k301_surge else ("RUN" if online else "STOP"), "alarm": k301_surge, "alarm_reason": f"Air Blower Surge ({surge_margin}%)" if k301_surge else "", "primary": f"{self.k301_air_pct:.0f}% · {k301_vib}mm/s", "metrics": {"speed_pct": self.k301_air_pct, "air_acfm": blower_acfm, "surge_margin_pct": surge_margin, "vibration_mm_s": k301_vib}},
            {"tag": "FV-302", "name": "Air Blower Snort/Anti-Surge", "dexpi_class": "ControlValve", "status": "AUTO" if self.fv302_auto else "MANUAL", "alarm": (not self.fv302_auto and self.fv302_pos_pct < 5.0 and k301_surge), "alarm_reason": "Snort Valve Pinned Closed" if (not self.fv302_auto and self.fv302_pos_pct < 5.0 and k301_surge) else "", "primary": f"{self.fv302_pos_pct:.0f}% ({'A' if self.fv302_auto else 'M'})", "metrics": {"position_pct": self.fv302_pos_pct, "mode": "AUTO" if self.fv302_auto else "MANUAL"}},
            {"tag": "EX-301", "name": "Flue Gas Power Recovery Expander", "dexpi_class": "GasExpander", "status": "RUN" if online else "STOP", "alarm": False, "alarm_reason": "", "primary": f"+{exp_mw} MW", "metrics": {"recovered_mw": exp_mw, "inlet_f": regen_temp_f}},
            {"tag": "C-301", "name": "FCC Main Fractionator", "dexpi_class": "DistillationColumn", "status": "ALARM" if psv_lifted else ("RUN" if online else "HOLD"), "alarm": psv_lifted, "alarm_reason": f"Overpressure ({frac_bar} bar)" if psv_lifted else "", "primary": f"{frac_bar:.2f}b · Cv{cv_pv302:.0f}", "metrics": {"pressure_bar": frac_bar, "pv302_pos_pct": self.pv302_pos_pct, "pv302_isa75_cv": cv_pv302}},
            {"tag": "PSV-301", "name": "FCCU Safety Relief -> FL-MAIN", "dexpi_class": "PressureSafetyValve", "status": "LIFTED" if psv_lifted else "SEATED", "alarm": psv_lifted, "alarm_reason": f"RELIEVING {psv_mscfh} MSCFH TO FL-MAIN!" if psv_lifted else "", "primary": f"LIFT {psv_mscfh:.0f}" if psv_lifted else "SEATED (<3.8b)", "metrics": {"set_press_bar": psv_set, "upstream_bar": frac_bar, "lifted": psv_lifted, "relief_mscfh": psv_mscfh}},
        ]
        alarms = [{"tag": e["tag"], "name": e["name"], "reason": e["alarm_reason"]} for e in equipment if e["alarm"]]
        self.last_snapshot = {
            "unit_id": "FCCU-3",
            "short_name": "FCCU-3 Cat",
            "skid_name": "FCCU-3 Fluid Cat Cracker Skid (10 Assets)",
            "default_tag": "REG-301",
            "online": online,
            "libraries": {"valves": "fluids.control_valve (ISA-75.01)", "heat_exchangers": "ht.hx.effectiveness_from_NTU", "reactor": fmu_mode},
            "controls": {
                "sv301_pos_pct": self.sv301_pos_pct,
                "k301_air_pct": self.k301_air_pct,
                "fv302_auto": self.fv302_auto,
                "fv302_pos_pct": self.fv302_pos_pct,
                "e301_fouling_rf": self.e301_fouling_rf,
                "pv302_pos_pct": self.pv302_pos_pct,
            },
            "summary": {
                "asset_count": len(equipment),
                "alarm_count": len(alarms),
                "regen_temp_f": regen_temp_f,
                "afterburn_alarm": afterburn_alarm,
                "k301_surge": k301_surge,
                "psv_lifted": psv_lifted,
                "psv_relief_mscfh": psv_mscfh,
            },
            "alarms": alarms,
            "equipment": equipment,
            "equipment_by_tag": {e["tag"]: e for e in equipment},
            "pid_layout": {
                "viewBox": "0 0 680 238",
                "pipes": [
                    {"d": "M 96 144 L 122 144 M 212 144 L 244 144 M 338 144 L 368 144", "color": "#f59e0b"},
                    {"d": "M 290 120 L 290 66 M 290 168 L 290 184", "color": "#ef4444" if afterburn_alarm else "#f97316", "width": 2.4},
                    {"d": "M 186 44 L 244 44 M 142 66 L 142 84", "color": "#38bdf8"},
                    {"d": "M 338 44 L 372 44", "color": "#fbbf24", "dashed": "3 2"},
                    {"d": "M 464 144 L 502 144", "color": "#22d3ee"},
                    {"d": "M 548 112 L 548 64 M 548 40 L 604 40", "color": "#ef4444" if psv_lifted else "#64748b", "width": 2.6 if psv_lifted else 1.5, "dashed": "5 2" if psv_lifted else "2 3"},
                ],
                "labels": [
                    {"x": 608, "y": 43, "text": "🔥 FL-MAIN!" if psv_lifted else "→ FL-MAIN", "color": "#fca5a5" if psv_lifted else "#64748b", "bold": True},
                    {"x": 14, "y": 114, "text": "VGO Feed", "color": "#64748b"},
                ],
                "nodes": [
                    {"tag": "P-301", "x": 12, "y": 122, "w": 84, "h": 44, "sub": "VGO Pump"},
                    {"tag": "E-301", "x": 122, "y": 122, "w": 90, "h": 44, "sub": "Preheat HX"},
                    {"tag": "R-301", "x": 244, "y": 120, "w": 94, "h": 48, "sub": "Riser Rx"},
                    {"tag": "SV-301", "x": 242, "y": 184, "w": 98, "h": 42, "sub": "Slide Valve"},
                    {"tag": "REG-301", "x": 244, "y": 20, "w": 94, "h": 46, "sub": "Regenerator"},
                    {"tag": "K-301", "x": 86, "y": 20, "w": 100, "h": 46, "sub": "Air Blower"},
                    {"tag": "FV-302", "x": 92, "y": 76, "w": 90, "h": 36, "sub": "Snort Valve"},
                    {"tag": "EX-301", "x": 372, "y": 20, "w": 94, "h": 46, "sub": "Flue Expander"},
                    {"tag": "C-301", "x": 368, "y": 112, "w": 96, "h": 64, "sub": "Main Frac"},
                    {"tag": "PSV-301", "x": 496, "y": 20, "w": 104, "h": 44, "sub": "Relief 3.8b"},
                ],
            },
            "controls_schema": [
                {"key": "sv301_pos_pct", "label": "SV-301 Catalyst Slide Valve", "type": "range", "min": 5, "max": 100, "step": 2, "unit": "%"},
                {"key": "k301_air_pct", "label": "K-301 Main Air Blower", "type": "range", "min": 35, "max": 135, "step": 2, "unit": "%"},
                {"key": "pv302_pos_pct", "label": "PV-302 Main Frac Press", "type": "range", "min": 5, "max": 100, "step": 2, "unit": "%"},
                {"key": "e301_fouling_rf", "label": "E-301 VGO HX Fouling Rf", "type": "range", "min": 0.0001, "max": 0.0030, "step": 0.0001, "unit": ""},
                {"key": "fv302_auto", "label": "FV-302 Snort Mode", "type": "toggle", "on_label": "AUTO", "off_label": "MANUAL"},
            ],
            "quick_faults": [
                {"label": "🔥 Afterburn", "title": "Trigger REG-301 Regenerator Afterburn (>1375°F)", "patch": {"k301_air_pct": 128.0, "sv301_pos_pct": 38.0}},
                {"label": "💥 Air Surge", "title": "Pin FV-302 closed & drop K-301 air blower into surge", "patch": {"fv302_auto": False, "fv302_pos_pct": 0.0, "k301_air_pct": 52.0}},
            ],
        }
        return self.last_snapshot


class DCU2EquipmentSkid:
    """Tier-2 10-asset 4-Drum Delayed Coker (DCU-2 · 95,000 BPCD Resid Conversion)."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.xv201_drum_pair: str = "A/B"  # Active filling pair ("A/B" or "C/D")
        self.fv205_pos_pct: float = 65.0  # Coker furnace fuel gas (%)
        self.pv202_pos_pct: float = 62.0  # Coke drum overhead pressure valve (%)
        self.antifoam_enabled: bool = True
        self.quench_water_pct: float = 60.0
        self.last_psv_flare_mscfh: float = 0.0
        self.last_snapshot: Dict[str, Any] = {}

    def apply_patch(self, patch: Dict[str, Any]):
        if patch.get("reset"):
            self.reset()
        if patch.get("xv201_drum_pair") in ("A/B", "C/D"):
            self.xv201_drum_pair = str(patch["xv201_drum_pair"])
        if patch.get("switch_drums"):
            self.xv201_drum_pair = "C/D" if self.xv201_drum_pair == "A/B" else "A/B"
        if patch.get("fv205_pos_pct") is not None:
            self.fv205_pos_pct = max(0.0, min(100.0, float(patch["fv205_pos_pct"])))
        if patch.get("pv202_pos_pct") is not None:
            self.pv202_pos_pct = max(5.0, min(100.0, float(patch["pv202_pos_pct"])))
        if patch.get("antifoam_enabled") is not None:
            self.antifoam_enabled = bool(patch["antifoam_enabled"])
        if patch.get("quench_water_pct") is not None:
            self.quench_water_pct = max(0.0, min(100.0, float(patch["quench_water_pct"])))

    def step(self, online: bool, flow_bpcd: float, sim_hours: float) -> Dict[str, Any]:
        q_ratio = min(1.3, flow_bpcd / 95000.0) if online else 0.0
        q_m3_s = flow_bpcd * 0.158987294928 / 86400.0 if online else 0.0
        # 18-hour realistic drum fill cycle
        cycle_pct = round(18.0 + ((sim_hours % 18.0) / 18.0) * 62.0, 1) if online else 15.0
        cot_f = round(840.0 + self.fv205_pos_pct * 1.45, 1) if online else 110.0
        skin_f = round(cot_f + 135.0 + max(0.0, (self.fv205_pos_pct - 75.0) * 3.8), 1) if online else 105.0
        h201_coking = online and skin_f >= 1110.0

        pv_frac = max(0.05, self.pv202_pos_pct / 100.0)
        drum_bar = round(max(1.2, 2.2 + (0.68 / pv_frac - 1.1) + (0.55 if not self.antifoam_enabled else 0.0)), 2) if online else 1.05
        foam_pct = round(min(99.0, cycle_pct + (22.0 if not self.antifoam_enabled else 4.0) + max(0.0, (cot_f - 945.0) * 0.45)), 1) if online else 0.0
        foamover_alarm = online and (foam_pct >= 88.0 or (not self.antifoam_enabled and drum_bar >= 3.2))
        psv_set = 4.10
        psv_lifted = online and drum_bar >= psv_set
        psv_mscfh = round(max(0.0, (drum_bar - psv_set + 0.4) * 165.0), 1) if psv_lifted else 0.0
        self.last_psv_flare_mscfh = psv_mscfh
        cv_pv202 = _safe_gas_cv(420.0, 29.0, drum_bar * 1e5, 1.3e5, 12.5 * q_ratio * pv_frac) if online else 0.0
        cv_p201 = _safe_liq_cv(985.0, 0.025, 22.0e5, 14.0e5, q_m3_s) if online else 0.0

        equipment = [
            {"tag": "P-201", "name": "Vac Resid Charge Pump", "dexpi_class": "CentrifugalPump", "status": "RUN" if online else "STOP", "alarm": False, "alarm_reason": "", "primary": f"{flow_bpcd/1000:.0f}k · 22b", "metrics": {"flow_bpcd": round(flow_bpcd, 0), "discharge_bar": 22.0 if online else 1.0, "isa75_cv": cv_p201}},
            {"tag": "H-201", "name": "Coker Fired Heater", "dexpi_class": "FiredHeater", "status": "COKING!" if h201_coking else ("RUN" if online else "STOP"), "alarm": h201_coking, "alarm_reason": f"Tube Coking Risk ({skin_f}°F)" if h201_coking else "", "primary": f"{cot_f:.0f}°F · {skin_f:.0f}S", "metrics": {"coil_out_f": cot_f, "tube_skin_f": skin_f, "fuel_valve_pct": self.fv205_pos_pct}},
            {"tag": "FV-205", "name": "Coker Heater Fuel Gas", "dexpi_class": "ControlValve", "status": "ALARM" if self.fv205_pos_pct >= 88 else "RUN", "alarm": self.fv205_pos_pct >= 88, "alarm_reason": "Overfiring Coker Coils" if self.fv205_pos_pct >= 88 else "", "primary": f"{self.fv205_pos_pct:.0f}% Open", "metrics": {"position_pct": self.fv205_pos_pct}},
            {"tag": "XV-201", "name": "4-Way Drum Switch Valve", "dexpi_class": "SwitchValve", "status": f"PAIR {self.xv201_drum_pair}", "alarm": False, "alarm_reason": "", "primary": f"FILL {self.xv201_drum_pair}", "metrics": {"active_pair": self.xv201_drum_pair, "standby_pair": "C/D" if self.xv201_drum_pair == "A/B" else "A/B"}},
            {"tag": "D-201A", "name": "Coke Drum A/B (Active)", "dexpi_class": "CokeDrum", "status": "FOAMOVER!" if foamover_alarm else ("FILLING" if self.xv201_drum_pair == "A/B" else "QUENCH"), "alarm": foamover_alarm, "alarm_reason": f"COKE DRUM FOAMOVER RISK ({foam_pct}% foam)!" if foamover_alarm else "", "primary": f"F{foam_pct:.0f}% · {drum_bar:.2f}b", "metrics": {"coke_level_pct": cycle_pct, "foam_level_pct": foam_pct, "pressure_bar": drum_bar, "antifoam_active": self.antifoam_enabled}},
            {"tag": "D-201B", "name": "Coke Drum C/D (Cycle)", "dexpi_class": "CokeDrum", "status": "FILLING" if self.xv201_drum_pair == "C/D" else "STEAM/CUT", "alarm": False, "alarm_reason": "", "primary": f"Q {self.quench_water_pct:.0f}%", "metrics": {"quench_water_pct": self.quench_water_pct, "mode": "FILLING" if self.xv201_drum_pair == "C/D" else "QUENCH/DECOKE"}},
            {"tag": "C-201", "name": "Coker Combination Tower", "dexpi_class": "DistillationColumn", "status": "ALARM" if foamover_alarm else ("RUN" if online else "HOLD"), "alarm": foamover_alarm, "alarm_reason": "Foam Carryover into Fractionator" if foamover_alarm else "", "primary": f"{drum_bar:.2f}b · 685°F", "metrics": {"pressure_bar": drum_bar, "bottoms_f": 685.0 if online else 110.0}},
            {"tag": "PV-202", "name": "Drum Overhead Press Valve", "dexpi_class": "ControlValve", "status": "ALARM" if self.pv202_pos_pct < 20 else "RUN", "alarm": self.pv202_pos_pct < 20, "alarm_reason": "Throttled Closed — Drum Pressure High" if self.pv202_pos_pct < 20 else "", "primary": f"{self.pv202_pos_pct:.0f}% · Cv{cv_pv202:.0f}", "metrics": {"position_pct": self.pv202_pos_pct, "isa75_cv": cv_pv202}},
            {"tag": "K-201", "name": "Coker Wet Gas Compressor", "dexpi_class": "CentrifugalCompressor", "status": "RUN" if online else "STOP", "alarm": False, "alarm_reason": "", "primary": f"{round(4.6*q_ratio,1)}MW · 2.4mm/s", "metrics": {"power_mw": round(4.6 * q_ratio, 2), "vibration_mm_s": 2.4 if online else 0.1}},
            {"tag": "PSV-201", "name": "Coke Drum Relief -> FL-MAIN", "dexpi_class": "PressureSafetyValve", "status": "LIFTED" if psv_lifted else "SEATED", "alarm": psv_lifted, "alarm_reason": f"RELIEVING {psv_mscfh} MSCFH TO FL-MAIN!" if psv_lifted else "", "primary": f"LIFT {psv_mscfh:.0f}" if psv_lifted else "SEATED (<4.1b)", "metrics": {"set_press_bar": psv_set, "upstream_bar": drum_bar, "lifted": psv_lifted, "relief_mscfh": psv_mscfh}},
        ]
        alarms = [{"tag": e["tag"], "name": e["name"], "reason": e["alarm_reason"]} for e in equipment if e["alarm"]]
        self.last_snapshot = {
            "unit_id": "DCU-2",
            "short_name": "DCU-2 Coker",
            "skid_name": "DCU-2 4-Drum Delayed Coker Skid (10 Assets)",
            "default_tag": "D-201A",
            "online": online,
            "libraries": {"valves": "fluids.control_valve (ISA-75.01)", "drums": "Batch Cycle & Foam Dynamics"},
            "controls": {
                "fv205_pos_pct": self.fv205_pos_pct,
                "pv202_pos_pct": self.pv202_pos_pct,
                "quench_water_pct": self.quench_water_pct,
                "antifoam_enabled": self.antifoam_enabled,
                "xv201_drum_pair": self.xv201_drum_pair,
            },
            "summary": {
                "asset_count": len(equipment),
                "alarm_count": len(alarms),
                "foamover_alarm": foamover_alarm,
                "drum_bar": drum_bar,
                "psv_lifted": psv_lifted,
                "psv_relief_mscfh": psv_mscfh,
            },
            "alarms": alarms,
            "equipment": equipment,
            "equipment_by_tag": {e["tag"]: e for e in equipment},
            "pid_layout": {
                "viewBox": "0 0 680 238",
                "pipes": [
                    {"d": "M 92 144 L 116 144 M 208 144 L 234 144 M 322 144 L 352 144", "color": "#f97316"},
                    {"d": "M 162 190 L 162 168", "color": "#fbbf24", "dashed": "3 2"},
                    {"d": "M 322 144 L 336 144 L 336 196 L 352 196", "color": "#94a3b8", "dashed": "3 2"},
                    {"d": "M 442 144 L 474 144 M 566 144 L 586 144", "color": "#22d3ee"},
                    {"d": "M 398 122 L 398 64 M 450 42 L 486 42 M 574 42 L 594 42", "color": "#22d3ee"},
                    {"d": "M 398 86 L 242 86 L 242 64 M 190 42 L 116 42", "color": "#ef4444" if psv_lifted else "#64748b", "width": 2.6 if psv_lifted else 1.5, "dashed": "5 2" if psv_lifted else "2 3"},
                ],
                "labels": [
                    {"x": 12, "y": 45, "text": "🔥 FL-MAIN!" if psv_lifted else "→ FL-MAIN Flare", "color": "#fca5a5" if psv_lifted else "#64748b", "bold": True},
                    {"x": 12, "y": 114, "text": "Vac Resid Feed", "color": "#64748b"},
                ],
                "nodes": [
                    {"tag": "P-201", "x": 10, "y": 122, "w": 82, "h": 44, "sub": "Resid Pump"},
                    {"tag": "H-201", "x": 116, "y": 120, "w": 92, "h": 48, "sub": "Coker Heater"},
                    {"tag": "FV-205", "x": 116, "y": 186, "w": 92, "h": 40, "sub": "Fuel Gas"},
                    {"tag": "XV-201", "x": 234, "y": 122, "w": 88, "h": 44, "sub": "4-Way Switch"},
                    {"tag": "D-201A", "x": 352, "y": 122, "w": 90, "h": 46, "sub": "Drum A/B"},
                    {"tag": "D-201B", "x": 352, "y": 176, "w": 90, "h": 42, "sub": "Drum C/D"},
                    {"tag": "C-201", "x": 474, "y": 114, "w": 92, "h": 62, "sub": "Combo Tower"},
                    {"tag": "PSV-201", "x": 190, "y": 20, "w": 104, "h": 44, "sub": "Relief 4.1b"},
                    {"tag": "PV-202", "x": 486, "y": 20, "w": 88, "h": 44, "sub": "Ovhd Press"},
                    {"tag": "K-201", "x": 586, "y": 20, "w": 86, "h": 44, "sub": "Coker Gas"},
                ],
            },
            "controls_schema": [
                {"key": "fv205_pos_pct", "label": "FV-205 Coker Fuel Gas", "type": "range", "min": 0, "max": 100, "step": 2, "unit": "%"},
                {"key": "pv202_pos_pct", "label": "PV-202 Drum Ovhd Valve", "type": "range", "min": 5, "max": 100, "step": 2, "unit": "%"},
                {"key": "quench_water_pct", "label": "Drum Quench Water", "type": "range", "min": 0, "max": 100, "step": 5, "unit": "%"},
                {"key": "antifoam_enabled", "label": "Antifoam Injection", "type": "toggle", "on_label": "ON", "off_label": "OFF"},
                {"key": "switch_drums", "label": "XV-201 Switch Drums", "type": "action", "btn_label": "Switch Pair"},
            ],
            "quick_faults": [
                {"label": "🌋 Foamover", "title": "Disable antifoam & overfire H-201 to trigger Coke Drum Foamover", "patch": {"antifoam_enabled": False, "fv205_pos_pct": 92.0, "pv202_pos_pct": 14.0}},
            ],
        }
        return self.last_snapshot


class HCU2EquipmentSkid:
    """Tier-2 10-asset High-Pressure Hydrocracker (HCU-2 · 62,300 BPCD @ 148.6 bar)."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.tv401_auto: bool = True  # Inter-bed H2 quench valve
        self.tv401_pos_pct: float = 55.0
        self.bdv401_open: bool = False  # Emergency 2-bar/min depressurizing blowdown -> FL-MAIN
        self.fv401_auto: bool = True  # Recycle H2 compressor anti-surge
        self.fv401_pos_pct: float = 24.0
        self.e401_fouling_rf: float = 0.0003
        self.h2_purity_pct: float = 88.0
        self.last_psv_flare_mscfh: float = 0.0
        self.last_snapshot: Dict[str, Any] = {}

    def apply_patch(self, patch: Dict[str, Any]):
        if patch.get("reset"):
            self.reset()
        if patch.get("tv401_auto") is not None:
            self.tv401_auto = bool(patch["tv401_auto"])
        if patch.get("tv401_pos_pct") is not None:
            self.tv401_pos_pct = max(0.0, min(100.0, float(patch["tv401_pos_pct"])))
            if patch.get("tv401_auto") is None:
                self.tv401_auto = False
        if patch.get("bdv401_open") is not None:
            self.bdv401_open = bool(patch["bdv401_open"])
        if patch.get("fv401_auto") is not None:
            self.fv401_auto = bool(patch["fv401_auto"])
        if patch.get("fv401_pos_pct") is not None:
            self.fv401_pos_pct = max(0.0, min(100.0, float(patch["fv401_pos_pct"])))
            if patch.get("fv401_auto") is None:
                self.fv401_auto = False
        if patch.get("e401_fouling_rf") is not None:
            self.e401_fouling_rf = max(0.0, min(0.0035, float(patch["e401_fouling_rf"])))
        if patch.get("h2_purity_pct") is not None:
            self.h2_purity_pct = max(55.0, min(98.0, float(patch["h2_purity_pct"])))

    def step(self, online: bool, flow_bpcd: float, ambient_k: float, fccu_fmu: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        q_ratio = min(1.3, flow_bpcd / 62300.0) if online else 0.0
        q_m3_s = flow_bpcd * 0.158987294928 / 86400.0 if online else 0.0
        mdot = q_m3_s * 890.0

        # Feed/Effluent HX E-401 (`ht.hx`)
        u_eff = 1.0 / (1.0 / 610.0 + max(0.0, self.e401_fouling_rf))
        c_cold = max(1e4, mdot * 2400.0) if mdot > 0.5 else 1e5
        eps = _ntu_eff((u_eff * 1350.0) / c_cold, 0.90) if mdot > 0.5 else 0.0
        t_in_k = max(ambient_k + 40.0, 350.0)
        t_hx_k = t_in_k + eps * (675.0 - t_in_k) if mdot > 0.5 else t_in_k
        e401_mw = round((mdot * 2400.0 * (t_hx_k - t_in_k)) / 1e6, 1)

        # Exothermic 3-Bed Hydrocracker Reactor R-401 + H2 Quench TV-401 (Thermal Runaway Physics!)
        if self.tv401_auto:
            self.tv401_pos_pct = round(max(25.0, min(95.0, 52.0 + (q_ratio - 1.0) * 35.0)), 1)
        quench_deficit = max(0.0, (50.0 - self.tv401_pos_pct) * 2.85)
        bdv_cooling = 95.0 if self.bdv401_open else 0.0
        rx_temp_f = round(max(120.0, 742.0 + quench_deficit + max(0.0, (82.0 - self.h2_purity_pct) * 1.6) - bdv_cooling), 1) if online else 110.0
        rx_runaway = online and rx_temp_f >= 825.0

        # 148.6 bar loop pressure + Emergency Blowdown BDV-401 + PSV-401 -> FL-MAIN
        rx_press_bar = round((148.6 + max(0.0, (rx_temp_f - 760.0) * 0.24) - (62.0 if self.bdv401_open else 0.0)), 1) if online else 12.0
        psv_set = 165.0
        psv_lifted = online and rx_press_bar >= psv_set
        bdv_mscfh = 240.0 if (online and self.bdv401_open) else 0.0
        psv_mscfh = round(max(0.0, (rx_press_bar - psv_set + 3.0) * 22.0), 1) if psv_lifted else 0.0
        self.last_psv_flare_mscfh = round(bdv_mscfh + psv_mscfh, 1)

        # Recycle H2 Compressor K-401 + Anti-Surge FV-401
        if self.fv401_auto:
            self.fv401_pos_pct = 24.0
        surge_margin = round(34.0 + (self.fv401_pos_pct - 24.0) * 0.65 - (42.0 if self.bdv401_open else 0.0), 1) if online else 100.0
        k401_surge = online and surge_margin < 0.0 and not self.bdv401_open
        cv_tv401 = _safe_gas_cv(330.0, 4.2, rx_press_bar * 1e5, max(10e5, (rx_press_bar - 8.0) * 1e5), max(0.1, (self.tv401_pos_pct / 100.0) * 18.0)) if online else 0.0
        cv_p401 = _safe_liq_cv(890.0, 0.006, 158.0e5, 149.0e5, q_m3_s) if online else 0.0
        t_hx_f = round((t_hx_k - 273.15) * 9.0 / 5.0 + 32.0, 0)

        equipment = [
            {"tag": "P-401", "name": "150-Bar Charge Pump", "dexpi_class": "MultistagePump", "status": "RUN" if online else "STOP", "alarm": False, "alarm_reason": "", "primary": f"{rx_press_bar+6:.0f}b · 6.2MW", "metrics": {"discharge_bar": round(rx_press_bar + 6.0, 1), "flow_bpcd": round(flow_bpcd, 0), "isa75_cv": cv_p401}},
            {"tag": "E-401", "name": "Feed/Effluent HX", "dexpi_class": "ShellAndTubeHeatExchanger", "status": "ALARM" if self.e401_fouling_rf >= 0.0015 else ("RUN" if online else "IDLE"), "alarm": self.e401_fouling_rf >= 0.0015, "alarm_reason": "Feed/Effluent HX Fouling" if self.e401_fouling_rf >= 0.0015 else "", "primary": f"{t_hx_f:.0f}°F · {e401_mw:.0f}MW", "metrics": {"t_out_f": t_hx_f, "duty_mw": e401_mw, "u_eff_w_m2k": round(u_eff, 1), "solver": "ht.hx.effectiveness_from_NTU"}},
            {"tag": "H-401", "name": "HCU Charge Heater", "dexpi_class": "FiredHeater", "status": "RUN" if online else "STOP", "alarm": False, "alarm_reason": "", "primary": f"695°F · 42MW", "metrics": {"outlet_f": 695.0 if online else 100.0, "duty_mw": 42.0 if online else 0.0}},
            {"tag": "R-401", "name": "3-Bed Hydrocracker Reactor", "dexpi_class": "HydrocrackingReactor", "status": "RUNAWAY!" if rx_runaway else ("BLOWDOWN" if self.bdv401_open else ("RUN" if online else "HOLD")), "alarm": rx_runaway, "alarm_reason": f"EXOTHERMIC THERMAL RUNAWAY ({rx_temp_f}°F >= 825°F)!" if rx_runaway else "", "primary": f"{rx_temp_f:.0f}°F · {rx_press_bar:.0f}b", "metrics": {"peak_bed_f": rx_temp_f, "pressure_bar": rx_press_bar, "h2_purity_pct": self.h2_purity_pct, "runaway": rx_runaway}},
            {"tag": "TV-401", "name": "Inter-Bed H₂ Quench Valve", "dexpi_class": "ControlValve", "status": "ALARM" if (not self.tv401_auto and self.tv401_pos_pct < 20.0) else ("AUTO" if self.tv401_auto else "MANUAL"), "alarm": (not self.tv401_auto and self.tv401_pos_pct < 20.0), "alarm_reason": "H₂ Quench Pinned Closed — Reactor Heating!" if (not self.tv401_auto and self.tv401_pos_pct < 20.0) else "", "primary": f"{self.tv401_pos_pct:.0f}% · Cv{cv_tv401:.0f}", "metrics": {"position_pct": self.tv401_pos_pct, "mode": "AUTO" if self.tv401_auto else "MANUAL", "isa75_cv": cv_tv401}},
            {"tag": "V-401", "name": "High-Pressure Separator", "dexpi_class": "PressureVessel", "status": "RUN" if online else "HOLD", "alarm": False, "alarm_reason": "", "primary": f"{rx_press_bar-3:.0f}b · 135°F", "metrics": {"pressure_bar": round(rx_press_bar - 3.0, 1), "temp_f": 135.0 if online else 80.0}},
            {"tag": "E-402", "name": "Recycle Gas Air Cooler", "dexpi_class": "AirFinCooler", "status": "RUN" if online else "IDLE", "alarm": False, "alarm_reason": "", "primary": "120°F · 28MW", "metrics": {"outlet_f": 120.0 if online else 80.0, "duty_mw": 28.0 if online else 0.0}},
            {"tag": "K-401", "name": "Recycle H₂ Compressor", "dexpi_class": "CentrifugalCompressor", "status": "SURGE!" if k401_surge else ("RUN" if online else "STOP"), "alarm": k401_surge, "alarm_reason": f"H₂ Recycle Surge ({surge_margin}%)" if k401_surge else "", "primary": f"{surge_margin:+.0f}% · {self.h2_purity_pct:.0f}%H₂", "metrics": {"surge_margin_pct": surge_margin, "h2_purity_pct": self.h2_purity_pct, "power_mw": 7.8 if online else 0.0}},
            {"tag": "BDV-401", "name": "SIS Emergency Blowdown -> FL-MAIN", "dexpi_class": "BlowdownValve", "status": "OPEN (2b/m)" if self.bdv401_open else "CLOSED", "alarm": self.bdv401_open, "alarm_reason": f"DEPRESSURIZING {bdv_mscfh} MSCFH TO FL-MAIN!" if self.bdv401_open else "", "primary": f"OPEN {bdv_mscfh:.0f}" if self.bdv401_open else "ARMED (SIL-3)", "metrics": {"open": self.bdv401_open, "blowdown_mscfh": bdv_mscfh}},
            {"tag": "PSV-401", "name": "Reactor Safety Relief -> FL-MAIN", "dexpi_class": "PressureSafetyValve", "status": "LIFTED" if psv_lifted else "SEATED", "alarm": psv_lifted, "alarm_reason": f"RELIEVING {psv_mscfh} MSCFH TO FL-MAIN!" if psv_lifted else "", "primary": f"LIFT {psv_mscfh:.0f}" if psv_lifted else "SEATED (<165b)", "metrics": {"set_press_bar": psv_set, "upstream_bar": rx_press_bar, "lifted": psv_lifted, "relief_mscfh": psv_mscfh}},
        ]
        alarms = [{"tag": e["tag"], "name": e["name"], "reason": e["alarm_reason"]} for e in equipment if e["alarm"]]
        relieving = self.last_psv_flare_mscfh > 0.0
        self.last_snapshot = {
            "unit_id": "HCU-2",
            "short_name": "HCU-2 Hydro",
            "skid_name": "HCU-2 149-Bar High-Pressure Hydrocracker Skid (10 Assets)",
            "default_tag": "R-401",
            "online": online,
            "libraries": {"valves": "fluids.control_valve (ISA-75.01)", "heat_exchangers": "ht.hx.effectiveness_from_NTU", "reactor": "3-Bed Exothermic Quench"},
            "controls": {
                "tv401_auto": self.tv401_auto,
                "tv401_pos_pct": self.tv401_pos_pct,
                "bdv401_open": self.bdv401_open,
                "fv401_auto": self.fv401_auto,
                "fv401_pos_pct": self.fv401_pos_pct,
                "e401_fouling_rf": self.e401_fouling_rf,
                "h2_purity_pct": self.h2_purity_pct,
            },
            "summary": {
                "asset_count": len(equipment),
                "alarm_count": len(alarms),
                "rx_temp_f": rx_temp_f,
                "rx_press_bar": rx_press_bar,
                "rx_runaway": rx_runaway,
                "bdv401_open": self.bdv401_open,
                "psv_lifted": psv_lifted,
                "psv_relief_mscfh": self.last_psv_flare_mscfh,
            },
            "alarms": alarms,
            "equipment": equipment,
            "equipment_by_tag": {e["tag"]: e for e in equipment},
            "pid_layout": {
                "viewBox": "0 0 680 238",
                "pipes": [
                    {"d": "M 92 144 L 116 144 M 208 144 L 234 144 M 322 144 L 352 144 M 452 144 L 484 144 M 574 144 L 594 144", "color": "#8b5cf6"},
                    {"d": "M 402 184 L 402 168", "color": "#ef4444" if rx_runaway else "#22d3ee", "width": 2.2},
                    {"d": "M 528 118 L 528 64 M 574 42 L 594 42 M 484 42 L 456 42", "color": "#22d3ee"},
                    {"d": "M 402 118 L 402 88 L 242 88 L 242 64 M 192 42 L 116 42", "color": "#ef4444" if relieving else "#64748b", "width": 2.6 if relieving else 1.5, "dashed": "5 2" if relieving else "2 3"},
                ],
                "labels": [
                    {"x": 12, "y": 45, "text": "🔥 FL-MAIN BLOWDOWN!" if relieving else "→ FL-MAIN Flare", "color": "#fca5a5" if relieving else "#64748b", "bold": True},
                    {"x": 12, "y": 114, "text": "HCGO + Makeup H₂", "color": "#64748b"},
                ],
                "nodes": [
                    {"tag": "P-401", "x": 10, "y": 122, "w": 82, "h": 44, "sub": "150b Pump"},
                    {"tag": "E-401", "x": 116, "y": 122, "w": 92, "h": 44, "sub": "Feed/Eff HX"},
                    {"tag": "H-401", "x": 234, "y": 122, "w": 88, "h": 44, "sub": "Chg Heater"},
                    {"tag": "R-401", "x": 352, "y": 116, "w": 100, "h": 54, "sub": "3-Bed HCU"},
                    {"tag": "TV-401", "x": 352, "y": 184, "w": 100, "h": 42, "sub": "H₂ Quench"},
                    {"tag": "V-401", "x": 484, "y": 118, "w": 90, "h": 50, "sub": "HP Sep"},
                    {"tag": "E-402", "x": 586, "y": 122, "w": 86, "h": 44, "sub": "Air Cooler"},
                    {"tag": "PSV-401", "x": 192, "y": 20, "w": 100, "h": 44, "sub": "Relief 165b"},
                    {"tag": "BDV-401", "x": 354, "y": 20, "w": 102, "h": 44, "sub": "SIS Blowdown"},
                    {"tag": "K-401", "x": 484, "y": 20, "w": 100, "h": 44, "sub": "H₂ Recycle"},
                ],
            },
            "controls_schema": [
                {"key": "tv401_pos_pct", "label": "TV-401 H₂ Quench Valve", "type": "range", "min": 0, "max": 100, "step": 2, "unit": "%"},
                {"key": "h2_purity_pct", "label": "Recycle H₂ Purity", "type": "range", "min": 60, "max": 98, "step": 1, "unit": "%"},
                {"key": "e401_fouling_rf", "label": "E-401 HX Fouling Rf", "type": "range", "min": 0.0001, "max": 0.0030, "step": 0.0001, "unit": ""},
                {"key": "tv401_auto", "label": "TV-401 Quench Mode", "type": "toggle", "on_label": "AUTO", "off_label": "MANUAL"},
                {"key": "bdv401_open", "label": "BDV-401 Blowdown", "type": "toggle", "on_label": "OPEN (2b/m)", "off_label": "CLOSED"},
            ],
            "quick_faults": [
                {"label": "☢ Runaway", "title": "Pin TV-401 H2 Quench CLOSED to trigger Exothermic Reactor Runaway (>825°F)", "patch": {"tv401_auto": False, "tv401_pos_pct": 0.0, "h2_purity_pct": 68.0}},
                {"label": "⚡ BDV Trip", "title": "Open SIS Emergency Blowdown BDV-401 to depressurize into FL-MAIN", "patch": {"bdv401_open": True}},
            ],
        }
        return self.last_snapshot


class MultiSkidManager:
    """Coordinates all 4 Tier-2 Unit Equipment Skids (44 total sub-assets)."""

    SKID_ORDER = ["VPS-5", "FCCU-3", "DCU-2", "HCU-2"]

    def __init__(self):
        self.vps5 = VPS5EquipmentSkid()
        self.fccu3 = FCCU3EquipmentSkid()
        self.dcu2 = DCU2EquipmentSkid()
        self.hcu2 = HCU2EquipmentSkid()
        self.last_snapshots: Dict[str, Dict[str, Any]] = {}

    def reset_all(self):
        self.vps5.reset()
        self.fccu3.reset()
        self.dcu2.reset()
        self.hcu2.reset()

    def total_relief_flare_mscfh(self) -> float:
        return round(
            float(self.vps5.last_psv_flare_mscfh)
            + float(self.fccu3.last_psv_flare_mscfh)
            + float(self.dcu2.last_psv_flare_mscfh)
            + float(self.hcu2.last_psv_flare_mscfh),
            1,
        )

    def step_all(
        self,
        offline_units: set,
        unit_flows: Dict[str, float],
        unit_temps: Dict[str, float],
        unit_press: Dict[str, float],
        rho: float,
        mu: float,
        cp: float,
        ambient_k: float,
        sim_hours: float,
        thermo: Dict[str, Any],
        heater_fmu: Dict[str, Any],
        fccu_fmu: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Dict[str, Any]]:
        s_vps5 = attach_vps5_ui_metadata(
            self.vps5.step(
                vps5_online="VPS-5" not in offline_units,
                crude_bpcd=unit_flows.get("VPS-5", 0.0),
                crude_rho_kg_m3=rho,
                crude_mu_pa_s=mu,
                crude_cp_j_kg_k=cp,
                ambient_k=ambient_k,
                thermo=thermo,
                heater_fmu=heater_fmu,
                cdu_temp_k=unit_temps.get("VPS-5", 635.4),
                cdu_press_bar=unit_press.get("VPS-5", 2.49),
            )
        )
        s_fccu3 = self.fccu3.step(
            online="FCCU-3" not in offline_units,
            flow_bpcd=unit_flows.get("FCCU-3", 0.0),
            ambient_k=ambient_k,
            fccu_fmu=fccu_fmu,
        )
        s_dcu2 = self.dcu2.step(
            online="DCU-2" not in offline_units,
            flow_bpcd=unit_flows.get("DCU-2", 0.0),
            sim_hours=sim_hours,
        )
        s_hcu2 = self.hcu2.step(
            online="HCU-2" not in offline_units,
            flow_bpcd=unit_flows.get("HCU-2", 0.0),
            ambient_k=ambient_k,
        )
        self.last_snapshots = {
            "VPS-5": s_vps5,
            "FCCU-3": s_fccu3,
            "DCU-2": s_dcu2,
            "HCU-2": s_hcu2,
        }
        return self.last_snapshots

    def apply_patch(self, unit_id: str, patch: Dict[str, Any]) -> bool:
        uid = unit_id.strip().upper()
        if uid == "FCCU-3":
            self.fccu3.apply_patch(patch)
            return True
        if uid == "DCU-2":
            self.dcu2.apply_patch(patch)
            return True
        if uid == "HCU-2":
            self.hcu2.apply_patch(patch)
            return True
        return False
