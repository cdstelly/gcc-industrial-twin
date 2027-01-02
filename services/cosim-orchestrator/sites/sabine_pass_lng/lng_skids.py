"""
Tier-2 Cryogenic Equipment Skids for Cheniere Sabine Pass LNG (3 Skids · 30 DEXPI Sub-Assets):
  1. `TRAIN-1` Liquefaction Train (10 assets): Feed Scrubber V-501, AGRU C-501, Dehy D-501,
     Propane Comp K-501, Mixed-Refrigerant Comp K-502, Main Cryogenic Heat Exchanger (MCHE) E-501
     (`ht.hx.effectiveness_from_NTU`), JT Valve FV-501 (`fluids.control_valve` ISA-75.01),
     End-Flash Drum V-502, MR Anti-Surge FV-502, Relief Valve PSV-501.
  2. `BOG-1` Boil-Off Gas & Tank Pressure Skid (10 assets): Vapor Header HDR-601, KO Drum V-601,
     LP BOG Comps K-601A/B, HP BOG Comp K-602, Recondenser C-601 (`ht.hx`), Tank Press Valve PV-601,
     Flare Diverter PV-602, Rollover Sensor TI-601, Tank Cryo Relief PSV-601.
  3. `BERTH-1` Marine LNG Carrier Loading & ESD Skid (10 assets): In-Tank Pumps P-701A/B,
     Loading Header HDR-701, Custody Meter FT-701, Flow Control Valve FV-701 (`fluids.control_valve`),
     Emergency Shutdown ESD-701, Powered Emergency Release Coupler PERC-701, Marine Loading Arm MLA-701,
     Vapor Return Arm VRA-701, Berth Relief PSV-701.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Set

from fluids.control_valve import Cv_char_equal_percentage
from ht.hx import effectiveness_from_NTU


def _isa_cv(pos_pct: float, max_cv: float) -> float:
    x = max(0.0, min(1.0, pos_pct / 100.0))
    return max(0.5, float(Cv_char_equal_percentage(x)) * max_cv)


class Train1LiquefactionSkid:
    """TRAIN-1 5.0 MTPA C3MR Liquefaction Skid (10 DEXPI sub-assets)."""

    UNIT_ID = "TRAIN-1"

    def __init__(self):
        self.reset()
        self.last_snapshot: Dict[str, Any] = {}

    def reset(self):
        self.k502_mr_speed_pct: float = 96.0
        self.e501_fouling_rf: float = 0.0002
        self.fv501_jt_pos_pct: float = 68.0
        self.fv502_antisurge_auto: bool = True
        self.fv502_pos_pct: float = 12.0

    def step(self, *, online: bool, lng_m3h: float, rho_lng: float, cp_lng: float, target_subcool_c: float, c3mr_fmu: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        # Real `ht.hx.effectiveness_from_NTU` for MCHE cooling natural gas from -35°C down to -162°C
        ua_clean = 18.5e6  # W/K spiral-wound aluminum MCHE
        ua_eff = ua_clean / (1.0 + self.e501_fouling_rf * 1650.0) * max(0.25, self.k502_mr_speed_pct / 100.0)
        mdot = max(1.0, (lng_m3h / 3600.0) * rho_lng) if online else 0.0
        c_min = max(1e5, mdot * cp_lng)
        ntu = ua_eff / c_min
        eps = float(effectiveness_from_NTU(NTU=min(12.0, ntu), Cr=0.72, subtype="counterflow")) if online else 0.0

        t_precool_c = -35.0
        t_mr_cold_c = -168.0 + max(0.0, (92.0 - self.k502_mr_speed_pct) * 0.65)
        if c3mr_fmu:
            mche_out_c = round(float(c3mr_fmu.get("mche_out_c", -161.5)), 1)
            mche_duty_mw = round(float(c3mr_fmu.get("mche_duty_mw", 104.0)), 1)
            fmu_mode = c3mr_fmu.get("mode", "Compiled C C3MRLiquefaction.fmu")
        else:
            mche_out_c = round(t_precool_c - eps * (t_precool_c - t_mr_cold_c), 1) if online else 20.0
            mche_duty_mw = round((mdot * cp_lng * max(0.0, t_precool_c - mche_out_c)) / 1e6, 1) if online else 0.0
            fmu_mode = "CoolProp Methane"

        # MR Compressor K-502 surge physics + ISA-75.01 valves
        fv501_cv = round(_isa_cv(self.fv501_jt_pos_pct, 920.0), 1)
        if self.fv502_antisurge_auto:
            self.fv502_pos_pct = 85.0 if self.k502_mr_speed_pct < 68.0 else 12.0
        fv502_cv = round(_isa_cv(self.fv502_pos_pct, 680.0), 1)

        surge_margin = round(
            (self.k502_mr_speed_pct - 72.0) * 0.85 + (self.fv502_pos_pct * 0.42) - (100.0 - self.fv501_jt_pos_pct) * 0.35,
            1,
        ) if online else 25.0
        k502_in_surge = online and surge_margin < 0.0
        k502_vib = round(2.2 + (14.8 + abs(surge_margin) * 0.55 if k502_in_surge else 0.0), 2)

        mche_warmup_alarm = online and mche_out_c > -148.0
        flash_gas_pct = round(max(4.5, 6.2 + max(0.0, mche_out_c + 160.0) * 0.95), 1)
        psv_lifted = online and (mche_out_c > -144.0 or self.fv501_jt_pos_pct < 18.0)
        relief_mscfh = round(max(0.0, (mche_out_c + 148.0) * 18.0 + (20.0 - self.fv501_jt_pos_pct) * 6.5), 1) if psv_lifted else 0.0

        eq: List[Dict[str, Any]] = [
            {"tag": "V-501", "name": "Feed Gas Slug Catcher", "dexpi_class": "Vessel", "status": "RUN" if online else "IDLE", "primary": f"58.2 bar · 25°C", "alarm": False, "alarm_reason": "", "metrics": {"press_bar": 58.2, "temp_c": 25.0}},
            {"tag": "C-501", "name": "Amine Acid Gas Absorber", "dexpi_class": "Column", "status": "RUN" if online else "IDLE", "primary": "CO₂ < 40 ppm", "alarm": False, "alarm_reason": "", "metrics": {"co2_ppmv": 36.0, "press_bar": 57.4}},
            {"tag": "D-501", "name": "Mol-Sieve Dehy & Hg Bed", "dexpi_class": "Adsorber", "status": "RUN" if online else "IDLE", "primary": "H₂O < 0.1 ppm", "alarm": False, "alarm_reason": "", "metrics": {"h2o_ppmv": 0.08, "hg_ng_m3": 3.0}},
            {"tag": "K-501", "name": "Propane Pre-Cool Compressor", "dexpi_class": "Compressor", "status": "RUN" if online else "STOP", "primary": f"-35°C · 17.8 MW" if online else "STOP", "alarm": False, "alarm_reason": "", "metrics": {"evap_c": -35.0, "power_mw": 17.8 if online else 0.0}},
            {"tag": "K-502", "name": "Mixed-Refrigerant Compressor", "dexpi_class": "Compressor", "status": "SURGE" if k502_in_surge else ("RUN" if online else "STOP"), "primary": f"SM {surge_margin:+.1f}% · {k502_vib}mm/s", "alarm": k502_in_surge, "alarm_reason": f"K-502 MR Compressor IN SURGE ({surge_margin:+.1f}%)" if k502_in_surge else "", "metrics": {"speed_pct": self.k502_mr_speed_pct, "surge_margin_pct": surge_margin, "vibration_mm_s": k502_vib}},
            {"tag": "E-501", "name": "Main Cryogenic HX (MCHE)", "dexpi_class": "HeatExchanger", "status": "WARM" if mche_warmup_alarm else ("RUN" if online else "IDLE"), "primary": f"{mche_out_c}°C · {mche_duty_mw} MW", "alarm": mche_warmup_alarm, "alarm_reason": f"MCHE outlet warmed to {mche_out_c}°C (>-148°C spec)" if mche_warmup_alarm else "", "metrics": {"outlet_c": mche_out_c, "duty_mw": mche_duty_mw, "ntu_eps": round(eps, 3), "fouling_rf": self.e501_fouling_rf}},
            {"tag": "FV-501", "name": "Cryogenic JT Expansion Valve", "dexpi_class": "ControlValve", "status": "OPEN" if online else "CLOSED", "primary": f"{self.fv501_jt_pos_pct:.0f}% · Cv {fv501_cv}", "alarm": False, "alarm_reason": "", "metrics": {"pos_pct": self.fv501_jt_pos_pct, "isa75_cv": fv501_cv}},
            {"tag": "FV-502", "name": "MR Anti-Surge Recycle Valve", "dexpi_class": "ControlValve", "status": "MANUAL" if not self.fv502_antisurge_auto else "AUTO", "primary": f"{self.fv502_pos_pct:.0f}% · {'AUTO' if self.fv502_antisurge_auto else 'MAN'}", "alarm": k502_in_surge and not self.fv502_antisurge_auto, "alarm_reason": "MR anti-surge pinned manual closed during surge" if (k502_in_surge and not self.fv502_antisurge_auto) else "", "metrics": {"auto": self.fv502_antisurge_auto, "pos_pct": self.fv502_pos_pct, "isa75_cv": fv502_cv}},
            {"tag": "V-502", "name": "LNG End-Flash Drum", "dexpi_class": "Vessel", "status": "HIGH FLASH" if mche_warmup_alarm else ("RUN" if online else "IDLE"), "primary": f"Flash {flash_gas_pct}% · {lng_m3h:.0f} m³/h", "alarm": mche_warmup_alarm, "alarm_reason": f"Excess end-flash vapor ({flash_gas_pct}%)" if mche_warmup_alarm else "", "metrics": {"flash_pct": flash_gas_pct, "lng_m3h": round(lng_m3h, 1)}},
            {"tag": "PSV-501", "name": "MCHE Cold-Box Relief Valve", "dexpi_class": "SafetyValve", "status": "RELIEVING" if psv_lifted else "SEATED", "primary": f"{relief_mscfh} MSCFH" if psv_lifted else "SEATED", "alarm": psv_lifted, "alarm_reason": f"PSV-501 venting {relief_mscfh} MSCFH to FL-WET" if psv_lifted else "", "metrics": {"lifted": psv_lifted, "relief_mscfh": relief_mscfh}},
        ]
        alarms = [{"tag": e["tag"], "reason": e["alarm_reason"]} for e in eq if e["alarm"]]
        self.last_snapshot = {
            "unit_id": self.UNIT_ID,
            "short_name": "TRAIN-1 MCHE",
            "skid_name": "TRAIN-1 5.0 MTPA C3MR Liquefaction Skid (10 Assets)",
            "default_tag": "E-501",
            "libraries": {"hx": "ht.hx.effectiveness_from_NTU", "valves": "fluids.control_valve (ISA-75.01)", "fmu": fmu_mode},
            "summary": {
                "asset_count": len(eq),
                "alarm_count": len(alarms),
                "mche_out_c": mche_out_c,
                "mche_duty_mw": mche_duty_mw,
                "mche_warmup_alarm": mche_warmup_alarm,
                "k502_in_surge": k502_in_surge,
                "k502_surge_margin_pct": surge_margin,
                "relief_flare_mscfh": relief_mscfh,
            },
            "controls": {
                "k502_mr_speed_pct": self.k502_mr_speed_pct,
                "e501_fouling_rf": self.e501_fouling_rf,
                "fv501_jt_pos_pct": self.fv501_jt_pos_pct,
                "fv502_antisurge_auto": self.fv502_antisurge_auto,
                "fv502_pos_pct": self.fv502_pos_pct,
            },
            "controls_schema": [
                {"key": "k502_mr_speed_pct", "label": "K-502 MR Comp Speed", "type": "range", "min": 45, "max": 105, "step": 1, "unit": "%"},
                {"key": "e501_fouling_rf", "label": "E-501 MCHE Freeze Fouling", "type": "range", "min": 0.0, "max": 0.0035, "step": 0.0001, "unit": " m²K/W"},
                {"key": "fv501_jt_pos_pct", "label": "FV-501 Cryo JT Valve", "type": "range", "min": 10, "max": 100, "step": 1, "unit": "%"},
                {"key": "fv502_antisurge_auto", "label": "FV-502 Anti-Surge", "type": "toggle", "on_label": "AUTO", "off_label": "MANUAL"},
            ],
            "quick_faults": [
                {"label": "❄ MCHE Warm-Up", "title": "Inject MCHE heavy-end freeze fouling & MR derating", "patch": {"e501_fouling_rf": 0.0029, "k502_mr_speed_pct": 62.0}},
                {"label": "💥 K-502 MR Surge", "title": "Pin FV-502 anti-surge closed & throttle JT valve", "patch": {"fv502_antisurge_auto": False, "fv502_pos_pct": 0.0, "k502_mr_speed_pct": 64.0, "fv501_jt_pos_pct": 25.0}},
            ],
            "pid_layout": {
                "viewBox": "0 0 680 238",
                "pipes": [
                    {"d": "M 32 76 L 560 76", "color": "#38bdf8", "width": 2.4},
                    {"d": "M 380 76 L 380 158 L 560 158", "color": "#22d3ee", "width": 2.2},
                    {"d": "M 225 158 L 380 158", "color": "#a855f7", "width": 2.0},
                    {"d": "M 330 158 L 330 198 L 430 198", "color": "#f59e0b", "width": 1.6, "dashed": "4 3"},
                    {"d": "M 412 46 L 412 24 L 610 24", "color": "#f97316", "width": 1.8, "dashed": "4 3"},
                ],
                "labels": [
                    {"x": 14, "y": 66, "text": "Feed Gas", "color": "#f59e0b"},
                    {"x": 576, "y": 72, "text": "-162°C LNG", "color": "#22d3ee", "bold": True},
                    {"x": 572, "y": 28, "text": "→ FL-WET", "color": "#f97316", "bold": True},
                ],
                "nodes": [
                    {"tag": "V-501", "x": 28, "y": 54, "w": 84, "h": 44, "sub": "Slug Catcher"},
                    {"tag": "C-501", "x": 124, "y": 54, "w": 84, "h": 44, "sub": "AGRU Amine"},
                    {"tag": "D-501", "x": 220, "y": 54, "w": 84, "h": 44, "sub": "Dehy / Hg"},
                    {"tag": "E-501", "x": 324, "y": 46, "w": 112, "h": 58, "sub": "MCHE Cold-Box"},
                    {"tag": "FV-501", "x": 452, "y": 54, "w": 84, "h": 44, "sub": "JT Valve"},
                    {"tag": "V-502", "x": 552, "y": 54, "w": 106, "h": 44, "sub": "End-Flash"},
                    {"tag": "K-501", "x": 124, "y": 136, "w": 96, "h": 44, "sub": "Propane Comp"},
                    {"tag": "K-502", "x": 244, "y": 136, "w": 114, "h": 44, "sub": "MR Compressor"},
                    {"tag": "FV-502", "x": 384, "y": 176, "w": 104, "h": 42, "sub": "MR Anti-Surge"},
                    {"tag": "PSV-501", "x": 462, "y": 8, "w": 96, "h": 34, "sub": "Cryo Relief"},
                ],
            },
            "alarms": alarms,
            "equipment": eq,
            "equipment_by_tag": {e["tag"]: e for e in eq},
        }
        return self.last_snapshot


class BOG1VaporSkid:
    """BOG-1 Boil-Off Gas, Tank Pressure & Rollover Control Skid (10 DEXPI sub-assets)."""

    UNIT_ID = "BOG-1"

    def __init__(self):
        self.reset()
        self.last_snapshot: Dict[str, Any] = {}

    def reset(self):
        self.k601a_running: bool = True
        self.k601b_running: bool = False
        self.pv601_pos_pct: float = 55.0
        self.pv602_flare_pos_pct: float = 8.0
        self.rollover_active: bool = False

    def step(self, *, online: bool, base_bog_kg_s: float, tank_press_sp_bar: float) -> Dict[str, Any]:
        bog_mult = 4.6 if self.rollover_active else 1.0
        bog_in_kg_s = round(base_bog_kg_s * bog_mult, 2)
        comp_cap = (1.0 if self.k601a_running else 0.0) + (0.85 if self.k601b_running else 0.0)
        if not online:
            comp_cap = 0.0

        pv601_cv = round(_isa_cv(self.pv601_pos_pct, 820.0), 1)
        pv602_cv = round(_isa_cv(self.pv602_flare_pos_pct, 640.0), 1)

        recond_eps = float(effectiveness_from_NTU(NTU=3.4 if comp_cap > 0 else 0.2, Cr=0.55, subtype="counterflow"))
        excess_bog = max(0.0, bog_in_kg_s - (base_bog_kg_s * 1.4 * comp_cap * (self.pv601_pos_pct / 55.0)))
        tank_press_bar = round(tank_press_sp_bar + excess_bog * 0.018 - (self.pv602_flare_pos_pct - 8.0) * 0.0008, 3)
        tank_overpress = tank_press_bar >= 1.24
        psv_lifted = tank_press_bar >= 1.26
        relief_mscfh = round(max(0.0, (tank_press_bar - 1.22) * 1450.0 + self.pv602_flare_pos_pct * 1.4), 1) if (psv_lifted or self.pv602_flare_pos_pct > 25.0) else 0.0
        strat_delta_c = 2.8 if self.rollover_active else 0.3

        eq: List[Dict[str, Any]] = [
            {"tag": "HDR-601", "name": "5-Tank Cryo Vapor Header", "dexpi_class": "PipeHeader", "status": "HIGH P" if tank_overpress else "RUN", "primary": f"{tank_press_bar:.3f} bar · {bog_in_kg_s} kg/s", "alarm": tank_overpress, "alarm_reason": f"LNG tank vapor space reached {tank_press_bar:.3f} bar (>1.24 bar)" if tank_overpress else "", "metrics": {"press_bar": tank_press_bar, "bog_kg_s": bog_in_kg_s}},
            {"tag": "V-601", "name": "BOG Suction KO Drum", "dexpi_class": "Vessel", "status": "RUN" if online else "IDLE", "primary": "-146°C · Dry Vapor", "alarm": False, "alarm_reason": "", "metrics": {"temp_c": -146.0}},
            {"tag": "K-601A", "name": "LP BOG Compressor A", "dexpi_class": "Compressor", "status": "RUN" if (online and self.k601a_running) else "TRIP", "primary": "ONLINE · 4.2 MW" if (online and self.k601a_running) else "TRIPPED", "alarm": not self.k601a_running and tank_overpress, "alarm_reason": "Primary LP BOG compressor K-601A tripped" if (not self.k601a_running and tank_overpress) else "", "metrics": {"running": online and self.k601a_running}},
            {"tag": "K-601B", "name": "LP BOG Compressor B (Standby)", "dexpi_class": "Compressor", "status": "RUN" if (online and self.k601b_running) else "STANDBY", "primary": "ONLINE" if (online and self.k601b_running) else "STANDBY", "alarm": False, "alarm_reason": "", "metrics": {"running": online and self.k601b_running}},
            {"tag": "K-602", "name": "HP Fuel-Gas BOG Booster", "dexpi_class": "Compressor", "status": "RUN" if comp_cap > 0 else "IDLE", "primary": "28.5 bar -> GT Fuel", "alarm": False, "alarm_reason": "", "metrics": {"discharge_bar": 28.5 if comp_cap > 0 else 1.2}},
            {"tag": "C-601", "name": "Cryogenic BOG Recondenser", "dexpi_class": "HeatExchanger", "status": "RUN" if comp_cap > 0 else "BYPASS", "primary": f"ε {recond_eps:.2f} · -158°C", "alarm": False, "alarm_reason": "", "metrics": {"effectiveness": round(recond_eps, 3)}},
            {"tag": "PV-601", "name": "Tank Suction Pressure Valve", "dexpi_class": "ControlValve", "status": "OPEN", "primary": f"{self.pv601_pos_pct:.0f}% · Cv {pv601_cv}", "alarm": False, "alarm_reason": "", "metrics": {"pos_pct": self.pv601_pos_pct, "isa75_cv": pv601_cv}},
            {"tag": "PV-602", "name": "BOG Flare Diverter Valve", "dexpi_class": "ControlValve", "status": "VENTING" if self.pv602_flare_pos_pct > 25 else "NORMAL", "primary": f"{self.pv602_flare_pos_pct:.0f}% · Cv {pv602_cv}", "alarm": False, "alarm_reason": "", "metrics": {"pos_pct": self.pv602_flare_pos_pct, "isa75_cv": pv602_cv}},
            {"tag": "TI-601", "name": "LNG Stratification / Rollover", "dexpi_class": "Sensor", "status": "ROLLOVER" if self.rollover_active else "NOMINAL", "primary": f"ΔT {strat_delta_c}°C", "alarm": self.rollover_active, "alarm_reason": "Cryogenic tank rollover inversion detected (4.6× BOG surge)" if self.rollover_active else "", "metrics": {"strat_delta_c": strat_delta_c, "rollover_active": self.rollover_active}},
            {"tag": "PSV-601", "name": "Full-Containment Tank Relief", "dexpi_class": "SafetyValve", "status": "RELIEVING" if psv_lifted else "SEATED", "primary": f"{relief_mscfh} MSCFH" if psv_lifted else "SEATED (1.26b)", "alarm": psv_lifted, "alarm_reason": f"PSV-601 lifted — venting {relief_mscfh} MSCFH dense CH₄ vapor" if psv_lifted else "", "metrics": {"lifted": psv_lifted, "relief_mscfh": relief_mscfh}},
        ]
        alarms = [{"tag": e["tag"], "reason": e["alarm_reason"]} for e in eq if e["alarm"]]
        self.last_snapshot = {
            "unit_id": self.UNIT_ID,
            "short_name": "BOG-1 Vapor",
            "skid_name": "BOG-1 Boil-Off Gas & Tank Pressure Skid (10 Assets)",
            "default_tag": "HDR-601",
            "libraries": {"recondenser": "ht.hx.effectiveness_from_NTU", "valves": "fluids.control_valve (ISA-75.01)", "eos": "CoolProp Methane"},
            "summary": {
                "asset_count": len(eq),
                "alarm_count": len(alarms),
                "tank_press_bar": tank_press_bar,
                "bog_in_kg_s": bog_in_kg_s,
                "tank_overpress": tank_overpress,
                "rollover_active": self.rollover_active,
                "relief_flare_mscfh": relief_mscfh,
            },
            "controls": {
                "k601a_running": self.k601a_running,
                "k601b_running": self.k601b_running,
                "pv601_pos_pct": self.pv601_pos_pct,
                "pv602_flare_pos_pct": self.pv602_flare_pos_pct,
                "rollover_active": self.rollover_active,
            },
            "controls_schema": [
                {"key": "pv601_pos_pct", "label": "PV-601 Tank Suction Valve", "type": "range", "min": 5, "max": 100, "step": 1, "unit": "%"},
                {"key": "pv602_flare_pos_pct", "label": "PV-602 Flare Diverter", "type": "range", "min": 0, "max": 100, "step": 1, "unit": "%"},
                {"key": "k601a_running", "label": "K-601A LP BOG", "type": "toggle", "on_label": "RUN", "off_label": "TRIP"},
                {"key": "k601b_running", "label": "K-601B Standby", "type": "toggle", "on_label": "RUN", "off_label": "STBY"},
                {"key": "rollover_active", "label": "Rollover", "type": "toggle", "on_label": "ACTIVE", "off_label": "NORMAL"},
            ],
            "quick_faults": [
                {"label": "🌋 Tank Rollover", "title": "Trigger LNG tank rollover + BOG trip", "scenario_id": "lng_tank_rollover_bog"},
                {"label": "⚡ BOG Comp Trip", "title": "Trip K-601A LP BOG compressor", "patch": {"k601a_running": False, "pv601_pos_pct": 18.0}},
            ],
            "pid_layout": {
                "viewBox": "0 0 680 238",
                "pipes": [
                    {"d": "M 32 82 L 585 82", "color": "#8b5cf6", "width": 2.4},
                    {"d": "M 240 82 L 240 164 L 420 164 L 420 82", "color": "#a855f7", "width": 1.8},
                    {"d": "M 124 58 L 124 24 L 610 24", "color": "#f97316", "width": 1.8, "dashed": "4 3"},
                ],
                "labels": [
                    {"x": 14, "y": 72, "text": "5× LNG Tanks", "color": "#22d3ee"},
                    {"x": 572, "y": 28, "text": "→ FL-MARINE", "color": "#f97316", "bold": True},
                ],
                "nodes": [
                    {"tag": "HDR-601", "x": 28, "y": 60, "w": 96, "h": 44, "sub": "Tank Header"},
                    {"tag": "PV-601", "x": 138, "y": 60, "w": 84, "h": 44, "sub": "Press Valve"},
                    {"tag": "V-601", "x": 236, "y": 60, "w": 84, "h": 44, "sub": "KO Drum"},
                    {"tag": "K-601A", "x": 334, "y": 60, "w": 94, "h": 44, "sub": "LP BOG A"},
                    {"tag": "C-601", "x": 442, "y": 60, "w": 98, "h": 44, "sub": "Recondenser"},
                    {"tag": "K-602", "x": 554, "y": 60, "w": 98, "h": 44, "sub": "HP Fuel Gas"},
                    {"tag": "TI-601", "x": 28, "y": 142, "w": 116, "h": 44, "sub": "Stratification"},
                    {"tag": "K-601B", "x": 292, "y": 142, "w": 106, "h": 44, "sub": "LP BOG Stby"},
                    {"tag": "PV-602", "x": 244, "y": 8, "w": 106, "h": 34, "sub": "Flare Diverter"},
                    {"tag": "PSV-601", "x": 420, "y": 8, "w": 108, "h": 34, "sub": "Tank Relief"},
                ],
            },
            "alarms": alarms,
            "equipment": eq,
            "equipment_by_tag": {e["tag"]: e for e in eq},
        }
        return self.last_snapshot


class Berth1MarineSkid:
    """BERTH-1 Marine LNG Carrier Loading Arm & ESD Skid (10 DEXPI sub-assets)."""

    UNIT_ID = "BERTH-1"

    def __init__(self):
        self.reset()
        self.last_snapshot: Dict[str, Any] = {}

    def reset(self):
        self.fv701_pos_pct: float = 72.0
        self.esd701_armed: bool = True
        self.perc701_coupled: bool = True
        self.surge_hammer_bar: float = 0.0

    def step(self, *, online: bool, loading_m3h: float) -> Dict[str, Any]:
        fv701_cv = round(_isa_cv(self.fv701_pos_pct, 1250.0), 1)
        arm_press_bar = round(6.2 + (self.fv701_pos_pct / 100.0) * 1.8 + self.surge_hammer_bar, 2) if online else 1.2
        esd_bypass_alarm = not self.esd701_armed
        overpress_alarm = online and arm_press_bar >= 10.5
        psv_lifted = online and arm_press_bar >= 11.0
        relief_mscfh = round(max(0.0, (arm_press_bar - 10.2) * 58.0), 1) if psv_lifted else 0.0

        eq: List[Dict[str, Any]] = [
            {"tag": "P-701A", "name": "In-Tank Submersible Pump A", "dexpi_class": "Pump", "status": "RUN" if online else "STOP", "primary": f"{loading_m3h*0.5:.0f} m³/h", "alarm": False, "alarm_reason": "", "metrics": {"flow_m3h": round(loading_m3h * 0.5, 1)}},
            {"tag": "P-701B", "name": "In-Tank Submersible Pump B", "dexpi_class": "Pump", "status": "RUN" if online else "STOP", "primary": f"{loading_m3h*0.5:.0f} m³/h", "alarm": False, "alarm_reason": "", "metrics": {"flow_m3h": round(loading_m3h * 0.5, 1)}},
            {"tag": "HDR-701", "name": "36-in Cryo Jetty Header", "dexpi_class": "PipeHeader", "status": "SURGE" if overpress_alarm else ("RUN" if online else "IDLE"), "primary": f"{arm_press_bar} bar · -161°C", "alarm": overpress_alarm, "alarm_reason": f"Jetty cryogenic hydraulic surge {arm_press_bar} bar (>10.5 bar)" if overpress_alarm else "", "metrics": {"press_bar": arm_press_bar}},
            {"tag": "FT-701", "name": "Ultrasonic Custody Meter", "dexpi_class": "Sensor", "status": "RUN" if online else "IDLE", "primary": f"{loading_m3h:,.0f} m³/h", "alarm": False, "alarm_reason": "", "metrics": {"flow_m3h": round(loading_m3h, 1)}},
            {"tag": "FV-701", "name": "Berth Loading Control Valve", "dexpi_class": "ControlValve", "status": "OPEN" if online else "CLOSED", "primary": f"{self.fv701_pos_pct:.0f}% · Cv {fv701_cv}", "alarm": False, "alarm_reason": "", "metrics": {"pos_pct": self.fv701_pos_pct, "isa75_cv": fv701_cv}},
            {"tag": "ESD-701", "name": "Marine ESD-1/2 Safety Valve", "dexpi_class": "SafetyValve", "status": "BYPASSED" if esd_bypass_alarm else "ARMED", "primary": "BYPASSED!" if esd_bypass_alarm else "SIL-3 ARMED", "alarm": esd_bypass_alarm, "alarm_reason": "SIL-3 Marine ESD-701 interlock BYPASSED during active LNG carrier loading!" if esd_bypass_alarm else "", "metrics": {"armed": self.esd701_armed}},
            {"tag": "PERC-701", "name": "Powered Emergency Release", "dexpi_class": "Coupler", "status": "COUPLED" if self.perc701_coupled else "RELEASED", "primary": "DRY-BREAK OK" if self.perc701_coupled else "RELEASED", "alarm": not self.perc701_coupled, "alarm_reason": "PERC dry-break emergency uncoupled" if not self.perc701_coupled else "", "metrics": {"coupled": self.perc701_coupled}},
            {"tag": "MLA-701", "name": "Marine Loading Arms #1–#3", "dexpi_class": "LoadingArm", "status": "OVERPRESS" if overpress_alarm else ("LOADING" if online else "STOWED"), "primary": f"{arm_press_bar} bar · Carrier", "alarm": overpress_alarm, "alarm_reason": f"MLA-701 arm pressure {arm_press_bar} bar exceeds MAWP" if overpress_alarm else "", "metrics": {"press_bar": arm_press_bar}},
            {"tag": "VRA-701", "name": "Ship Vapor Return Arm", "dexpi_class": "LoadingArm", "status": "RUN" if online else "STOWED", "primary": "1.14 bar -> BOG-1", "alarm": False, "alarm_reason": "", "metrics": {"press_bar": 1.14}},
            {"tag": "PSV-701", "name": "Berth Cryo Thermal Relief", "dexpi_class": "SafetyValve", "status": "RELIEVING" if psv_lifted else "SEATED", "primary": f"{relief_mscfh} MSCFH" if psv_lifted else "SEATED", "alarm": psv_lifted, "alarm_reason": f"PSV-701 relieving {relief_mscfh} MSCFH at marine berth" if psv_lifted else "", "metrics": {"lifted": psv_lifted, "relief_mscfh": relief_mscfh}},
        ]
        alarms = [{"tag": e["tag"], "reason": e["alarm_reason"]} for e in eq if e["alarm"]]
        self.last_snapshot = {
            "unit_id": self.UNIT_ID,
            "short_name": "BERTH-1 ESD",
            "skid_name": "BERTH-1 Marine LNG Carrier Loading & ESD Skid (10 Assets)",
            "default_tag": "ESD-701",
            "libraries": {"valves": "fluids.control_valve (ISA-75.01)", "safety": "SIL-3 Marine ESD / PERC"},
            "summary": {
                "asset_count": len(eq),
                "alarm_count": len(alarms),
                "arm_press_bar": arm_press_bar,
                "esd_bypassed": esd_bypass_alarm,
                "overpress_alarm": overpress_alarm,
                "relief_flare_mscfh": relief_mscfh,
            },
            "controls": {
                "fv701_pos_pct": self.fv701_pos_pct,
                "esd701_armed": self.esd701_armed,
                "perc701_coupled": self.perc701_coupled,
                "surge_hammer_bar": self.surge_hammer_bar,
            },
            "controls_schema": [
                {"key": "fv701_pos_pct", "label": "FV-701 Loading Valve", "type": "range", "min": 5, "max": 100, "step": 1, "unit": "%"},
                {"key": "surge_hammer_bar", "label": "Hydraulic Surge ΔP", "type": "range", "min": 0, "max": 6.5, "step": 0.5, "unit": " bar"},
                {"key": "esd701_armed", "label": "ESD-701 SIL-3", "type": "toggle", "on_label": "ARMED", "off_label": "BYPASS"},
                {"key": "perc701_coupled", "label": "PERC Coupler", "type": "toggle", "on_label": "COUPLED", "off_label": "RELEASE"},
            ],
            "quick_faults": [
                {"label": "🚨 ESD Bypass + Surge", "title": "Bypass SIL-3 ESD-701 & inject marine arm hydraulic surge", "scenario_id": "lng_berth_esd_attack"},
            ],
            "pid_layout": {
                "viewBox": "0 0 680 238",
                "pipes": [
                    {"d": "M 32 84 L 620 84", "color": "#10b981", "width": 2.4},
                    {"d": "M 560 166 L 140 166", "color": "#8b5cf6", "width": 2.0, "dashed": "5 3"},
                    {"d": "M 420 62 L 420 24 L 610 24", "color": "#f97316", "width": 1.8, "dashed": "4 3"},
                ],
                "labels": [
                    {"x": 14, "y": 54, "text": "LNG Tanks", "color": "#22d3ee"},
                    {"x": 500, "y": 204, "text": "→ LNG Carrier", "color": "#10b981", "bold": True},
                    {"x": 556, "y": 20, "text": "→ FL-MARINE", "color": "#f97316", "bold": True},
                ],
                "nodes": [
                    {"tag": "P-701A", "x": 28, "y": 62, "w": 84, "h": 44, "sub": "Subm Pump A"},
                    {"tag": "P-701B", "x": 28, "y": 144, "w": 84, "h": 44, "sub": "Subm Pump B"},
                    {"tag": "HDR-701", "x": 128, "y": 62, "w": 92, "h": 44, "sub": "Jetty 36-in"},
                    {"tag": "FT-701", "x": 234, "y": 62, "w": 84, "h": 44, "sub": "Custody Flow"},
                    {"tag": "FV-701", "x": 332, "y": 62, "w": 84, "h": 44, "sub": "Flow Valve"},
                    {"tag": "ESD-701", "x": 430, "y": 62, "w": 92, "h": 44, "sub": "SIL-3 ESD"},
                    {"tag": "PERC-701", "x": 536, "y": 62, "w": 98, "h": 44, "sub": "Dry-Break"},
                    {"tag": "MLA-701", "x": 476, "y": 144, "w": 116, "h": 44, "sub": "Loading Arms"},
                    {"tag": "VRA-701", "x": 264, "y": 144, "w": 116, "h": 44, "sub": "Vapor Return"},
                    {"tag": "PSV-701", "x": 436, "y": 8, "w": 102, "h": 34, "sub": "Berth Relief"},
                ],
            },
            "alarms": alarms,
            "equipment": eq,
            "equipment_by_tag": {e["tag"]: e for e in eq},
        }
        return self.last_snapshot


class SabineSkidManager:
    """Manages all 3 Tier-2 Cryogenic Equipment Skids (30 DEXPI assets) for Sabine Pass LNG."""

    SKID_ORDER = ["TRAIN-1", "BOG-1", "BERTH-1"]

    def __init__(self):
        self.train1 = Train1LiquefactionSkid()
        self.bog1 = BOG1VaporSkid()
        self.berth1 = Berth1MarineSkid()
        self.last_snapshots: Dict[str, Dict[str, Any]] = {}

    def reset_all(self):
        self.train1.reset()
        self.bog1.reset()
        self.berth1.reset()

    def step_all(
        self,
        *,
        offline_units: Set[str],
        unit_flows_m3h: Dict[str, float],
        rho_lng: float,
        cp_lng: float,
        target_subcool_c: float,
        base_bog_kg_s: float,
        tank_press_sp_bar: float,
        c3mr_fmu: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Dict[str, Any]]:
        self.last_snapshots = {
            "TRAIN-1": self.train1.step(
                online="TRAIN-1" not in offline_units,
                lng_m3h=float(unit_flows_m3h.get("TRAIN-1", 0.0)),
                rho_lng=rho_lng,
                cp_lng=cp_lng,
                target_subcool_c=target_subcool_c,
                c3mr_fmu=c3mr_fmu,
            ),
            "BOG-1": self.bog1.step(
                online="BOG-1" not in offline_units,
                base_bog_kg_s=base_bog_kg_s,
                tank_press_sp_bar=tank_press_sp_bar,
            ),
            "BERTH-1": self.berth1.step(
                online="BERTH-1" not in offline_units,
                loading_m3h=float(unit_flows_m3h.get("BERTH-1", 0.0)),
            ),
        }
        return self.last_snapshots

    def total_relief_flare_mscfh(self) -> float:
        return round(
            sum(float((s.get("summary") or {}).get("relief_flare_mscfh", 0.0)) for s in self.last_snapshots.values()),
            1,
        )

    def apply_patch(self, unit_id: str, patch: Dict[str, Any]) -> bool:
        uid = unit_id.strip().upper()
        if uid == "TRAIN-1":
            if patch.get("reset"):
                self.train1.reset()
            if patch.get("k502_mr_speed_pct") is not None:
                self.train1.k502_mr_speed_pct = max(45.0, min(105.0, float(patch["k502_mr_speed_pct"])))
            if patch.get("e501_fouling_rf") is not None:
                self.train1.e501_fouling_rf = max(0.0, min(0.0035, float(patch["e501_fouling_rf"])))
            if patch.get("fv501_jt_pos_pct") is not None:
                self.train1.fv501_jt_pos_pct = max(10.0, min(100.0, float(patch["fv501_jt_pos_pct"])))
            if patch.get("fv502_antisurge_auto") is not None:
                self.train1.fv502_antisurge_auto = bool(patch["fv502_antisurge_auto"])
            if patch.get("fv502_pos_pct") is not None:
                self.train1.fv502_pos_pct = max(0.0, min(100.0, float(patch["fv502_pos_pct"])))
                if patch.get("fv502_antisurge_auto") is None:
                    self.train1.fv502_antisurge_auto = False
            return True

        if uid == "BOG-1":
            if patch.get("reset"):
                self.bog1.reset()
            if patch.get("k601a_running") is not None:
                self.bog1.k601a_running = bool(patch["k601a_running"])
            if patch.get("k601b_running") is not None:
                self.bog1.k601b_running = bool(patch["k601b_running"])
            if patch.get("pv601_pos_pct") is not None:
                self.bog1.pv601_pos_pct = max(5.0, min(100.0, float(patch["pv601_pos_pct"])))
            if patch.get("pv602_flare_pos_pct") is not None:
                self.bog1.pv602_flare_pos_pct = max(0.0, min(100.0, float(patch["pv602_flare_pos_pct"])))
            if patch.get("rollover_active") is not None:
                self.bog1.rollover_active = bool(patch["rollover_active"])
            return True

        if uid == "BERTH-1":
            if patch.get("reset"):
                self.berth1.reset()
            if patch.get("fv701_pos_pct") is not None:
                self.berth1.fv701_pos_pct = max(5.0, min(100.0, float(patch["fv701_pos_pct"])))
            if patch.get("esd701_armed") is not None:
                self.berth1.esd701_armed = bool(patch["esd701_armed"])
            if patch.get("perc701_coupled") is not None:
                self.berth1.perc701_coupled = bool(patch["perc701_coupled"])
            if patch.get("surge_hammer_bar") is not None:
                self.berth1.surge_hammer_bar = max(0.0, min(6.5, float(patch["surge_hammer_bar"])))
            return True

        return False
