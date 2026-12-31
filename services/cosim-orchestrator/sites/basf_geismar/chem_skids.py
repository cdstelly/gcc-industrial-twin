"""
Tier-2 Chemical Process Equipment Skids for BASF Geismar, LA (3 Skids · 30 DEXPI Sub-Assets):
  1. `EO-EG-1` Ethylene Oxide Exothermic Reactor Skid (10 assets): Feed Mixer M-801,
     Cycle Gas Comp K-801, Silver-Catalyst EO Reactor R-801 (live native C FMI 2.0 `EOReactorCSTR.fmu`!),
     Boiling-Water Steam Drum D-801, Coolant Jacket Valve TV-801 (`fluids.control_valve`),
     O₂ Ratio Valve FV-801, EO Absorber C-801, CO₂ Stripper C-802, Emergency Quench XV-801,
     Reactor Rupture/Relief PSV-801.
  2. `PHOSGENE-1` Phosgene (CO + Cl₂) & Emergency Caustic Scrubber Skid (10 assets):
     CO Surge Drum V-901, Liquid Cl₂ Vaporizer E-901 (`ht.hx.effectiveness_from_NTU`),
     CO/Cl₂ Ratio Valve FV-901, Phosgene Reactor R-901, MDI Phosgenation Tower C-901,
     HCl Recovery C-902, Emergency Caustic Scrubber SCRUB-901, NaOH Circ Pumps P-901A/B,
     Perimeter Cl₂/COCl₂ Analyzer AT-901.
  3. `CW-CHEM-1` Verbund Cooling Water & Chilled Brine Skid (10 assets):
     Cooling Tower Cells CT-101A/B, Main Verbund CW Pumps P-1001A/B, Chilled Brine Chiller E-1001 (`ht`),
     Supply Pressure Valve PV-1001, 42-in Verbund Supply Header HDR-1001, Chemical Dosing P-1002,
     Basin Level LT-1001, Mississippi River Make-Up XV-1001.
"""

from __future__ import annotations

from typing import Any, Dict, List, Set

from fluids.control_valve import Cv_char_equal_percentage
from ht.hx import effectiveness_from_NTU


def _isa_cv(pos_pct: float, max_cv: float) -> float:
    x = max(0.0, min(1.0, pos_pct / 100.0))
    return max(0.5, float(Cv_char_equal_percentage(x)) * max_cv)


class CWChem1VerbundSkid:
    """CW-CHEM-1 Verbund Cooling Water & Chilled Brine Utility Skid (10 DEXPI sub-assets)."""

    UNIT_ID = "CW-CHEM-1"

    def __init__(self):
        self.reset()
        self.last_snapshot: Dict[str, Any] = {}

    def reset(self):
        self.p1001a_running: bool = True
        self.p1001b_running: bool = True
        self.pv1001_pos_pct: float = 82.0
        self.e1001_fouling_rf: float = 0.0002

    def step(self, *, online: bool, cw_sp_temp_c: float) -> Dict[str, Any]:
        pump_cap = ((0.55 if self.p1001a_running else 0.0) + (0.55 if self.p1001b_running else 0.0)) if online else 0.0
        pv_cv = round(_isa_cv(self.pv1001_pos_pct, 1650.0), 1)
        flow_frac = min(1.10, pump_cap * (self.pv1001_pos_pct / 80.0))
        hdr_press_bar = round(1.1 + 4.2 * flow_frac, 2) if online else 1.05

        # Real `ht.hx.effectiveness_from_NTU` on E-1001 Chilled Brine Chiller
        ntu = max(0.2, 3.8 / (1.0 + self.e1001_fouling_rf * 1400.0) * max(0.2, flow_frac))
        eps = float(effectiveness_from_NTU(NTU=min(10.0, ntu), Cr=0.62, subtype="counterflow")) if online else 0.0
        brine_out_c = round(12.0 - eps * 18.0, 1) if online else 24.0
        cw_temp_c = round(cw_sp_temp_c + max(0.0, (0.95 - flow_frac) * 14.0), 1)

        low_flow_alarm = (not online) or flow_frac < 0.55 or hdr_press_bar < 3.4
        cw_flow_th = round(950.0 * flow_frac, 1)

        eq: List[Dict[str, Any]] = [
            {"tag": "CT-101A", "name": "Cooling Tower Cell Bank A", "dexpi_class": "CoolingTower", "status": "RUN" if online else "STOP", "primary": f"{cw_temp_c}°C Basin", "alarm": False, "alarm_reason": "", "metrics": {"temp_c": cw_temp_c}},
            {"tag": "CT-101B", "name": "Cooling Tower Cell Bank B", "dexpi_class": "CoolingTower", "status": "RUN" if online else "STOP", "primary": f"{cw_temp_c}°C Basin", "alarm": False, "alarm_reason": "", "metrics": {"temp_c": cw_temp_c}},
            {"tag": "P-1001A", "name": "Main Verbund CW Pump A", "dexpi_class": "Pump", "status": "RUN" if (online and self.p1001a_running) else "TRIP", "primary": "ONLINE" if (online and self.p1001a_running) else "TRIPPED", "alarm": not self.p1001a_running, "alarm_reason": "Verbund Cooling Water Pump P-1001A tripped" if not self.p1001a_running else "", "metrics": {"running": online and self.p1001a_running}},
            {"tag": "P-1001B", "name": "Main Verbund CW Pump B", "dexpi_class": "Pump", "status": "RUN" if (online and self.p1001b_running) else "TRIP", "primary": "ONLINE" if (online and self.p1001b_running) else "TRIPPED", "alarm": not self.p1001b_running, "alarm_reason": "Verbund Cooling Water Pump P-1001B tripped" if not self.p1001b_running else "", "metrics": {"running": online and self.p1001b_running}},
            {"tag": "PV-1001", "name": "CW Header Pressure Control", "dexpi_class": "ControlValve", "status": "PINCHED" if self.pv1001_pos_pct < 35 else "OPEN", "primary": f"{self.pv1001_pos_pct:.0f}% · Cv {pv_cv}", "alarm": self.pv1001_pos_pct < 35, "alarm_reason": f"CW header valve PV-1001 throttled to {self.pv1001_pos_pct:.0f}%" if self.pv1001_pos_pct < 35 else "", "metrics": {"pos_pct": self.pv1001_pos_pct, "isa75_cv": pv_cv}},
            {"tag": "HDR-1001", "name": "42-in Verbund CW Supply Header", "dexpi_class": "PipeHeader", "status": "LOW FLOW" if low_flow_alarm else "RUN", "primary": f"{hdr_press_bar} bar · {cw_flow_th:.0f} t/h", "alarm": low_flow_alarm, "alarm_reason": f"Verbund CW header low pressure ({hdr_press_bar} bar) — starving EO-EG-1 & PHOSGENE-1!" if low_flow_alarm else "", "metrics": {"press_bar": hdr_press_bar, "flow_th": cw_flow_th, "flow_frac": round(flow_frac, 3)}},
            {"tag": "E-1001", "name": "Phosgene Chilled Brine Chiller", "dexpi_class": "HeatExchanger", "status": "WARM" if brine_out_c > 2.0 else "RUN", "primary": f"{brine_out_c}°C · ε {eps:.2f}", "alarm": brine_out_c > 2.0, "alarm_reason": f"Chilled brine warmed to {brine_out_c}°C (>2°C spec for PHOSGENE-1)" if brine_out_c > 2.0 else "", "metrics": {"brine_out_c": brine_out_c, "ntu_eps": round(eps, 3)}},
            {"tag": "P-1002", "name": "Scale & Biocide Dosing Pump", "dexpi_class": "Pump", "status": "RUN" if online else "STOP", "primary": "pH 7.4 · ORP OK", "alarm": False, "alarm_reason": "", "metrics": {"ph": 7.4}},
            {"tag": "LT-1001", "name": "Cooling Tower Basin Level", "dexpi_class": "Sensor", "status": "RUN", "primary": "78% Basin", "alarm": False, "alarm_reason": "", "metrics": {"level_pct": 78.0}},
            {"tag": "XV-1001", "name": "Mississippi River Make-Up Valve", "dexpi_class": "ControlValve", "status": "OPEN" if online else "CLOSED", "primary": "Clarified River H₂O", "alarm": False, "alarm_reason": "", "metrics": {"open": online}},
        ]
        alarms = [{"tag": e["tag"], "reason": e["alarm_reason"]} for e in eq if e["alarm"]]
        self.last_snapshot = {
            "unit_id": self.UNIT_ID,
            "short_name": "CW-CHEM-1",
            "skid_name": "CW-CHEM-1 Verbund Cooling Water & Brine Skid (10 Assets)",
            "default_tag": "HDR-1001",
            "libraries": {"chiller": "ht.hx.effectiveness_from_NTU", "valves": "fluids.control_valve (ISA-75.01)"},
            "summary": {
                "asset_count": len(eq),
                "alarm_count": len(alarms),
                "cw_flow_frac": round(flow_frac, 3),
                "hdr_press_bar": hdr_press_bar,
                "cw_temp_c": cw_temp_c,
                "brine_out_c": brine_out_c,
                "low_flow_alarm": low_flow_alarm,
                "relief_flare_mscfh": 22.0 if low_flow_alarm else 0.0,
            },
            "controls": {
                "p1001a_running": self.p1001a_running,
                "p1001b_running": self.p1001b_running,
                "pv1001_pos_pct": self.pv1001_pos_pct,
                "e1001_fouling_rf": self.e1001_fouling_rf,
            },
            "controls_schema": [
                {"key": "pv1001_pos_pct", "label": "PV-1001 CW Header Valve", "type": "range", "min": 5, "max": 100, "step": 1, "unit": "%"},
                {"key": "e1001_fouling_rf", "label": "E-1001 Brine Fouling", "type": "range", "min": 0.0, "max": 0.003, "step": 0.0001, "unit": " m²K/W"},
                {"key": "p1001a_running", "label": "P-1001A CW Pump", "type": "toggle", "on_label": "RUN", "off_label": "TRIP"},
                {"key": "p1001b_running", "label": "P-1001B CW Pump", "type": "toggle", "on_label": "RUN", "off_label": "TRIP"},
            ],
            "quick_faults": [
                {"label": "🔥 Verbund CW Loss", "title": "Trip P-1001A & throttle PV-1001 (cascades into EO-EG-1 reactor!)", "patch": {"p1001a_running": False, "pv1001_pos_pct": 18.0}},
            ],
            "pid_layout": {
                "viewBox": "0 0 680 238",
                "pipes": [
                    {"d": "M 32 82 L 615 82", "color": "#22d3ee", "width": 2.6},
                    {"d": "M 130 164 L 250 164 L 250 82", "color": "#06b6d4", "width": 2.0},
                    {"d": "M 470 82 L 470 164 L 590 164", "color": "#38bdf8", "width": 2.0},
                ],
                "labels": [
                    {"x": 14, "y": 54, "text": "River Make-Up", "color": "#38bdf8"},
                    {"x": 524, "y": 52, "text": "→ EO-EG-1 & MDI", "color": "#22d3ee", "bold": True},
                    {"x": 496, "y": 204, "text": "→ PHOSGENE-1 Brine", "color": "#84cc16", "bold": True},
                ],
                "nodes": [
                    {"tag": "XV-1001", "x": 24, "y": 60, "w": 86, "h": 44, "sub": "River Make-Up"},
                    {"tag": "CT-101A", "x": 124, "y": 60, "w": 86, "h": 44, "sub": "Tower Cell A"},
                    {"tag": "P-1001A", "x": 226, "y": 60, "w": 92, "h": 44, "sub": "CW Pump A"},
                    {"tag": "PV-1001", "x": 334, "y": 60, "w": 88, "h": 44, "sub": "Header Valve"},
                    {"tag": "HDR-1001", "x": 438, "y": 60, "w": 112, "h": 44, "sub": "42-in Verbund"},
                    {"tag": "P-1002", "x": 564, "y": 60, "w": 92, "h": 44, "sub": "Chem Dosing"},
                    {"tag": "LT-1001", "x": 24, "y": 142, "w": 86, "h": 44, "sub": "Basin Level"},
                    {"tag": "CT-101B", "x": 124, "y": 142, "w": 86, "h": 44, "sub": "Tower Cell B"},
                    {"tag": "P-1001B", "x": 226, "y": 142, "w": 92, "h": 44, "sub": "CW Pump B"},
                    {"tag": "E-1001", "x": 438, "y": 142, "w": 128, "h": 44, "sub": "Brine Chiller"},
                ],
            },
            "alarms": alarms,
            "equipment": eq,
            "equipment_by_tag": {e["tag"]: e for e in eq},
        }
        return self.last_snapshot


class EOReactorSkid:
    """EO-EG-1 Silver-Catalyst Ethylene Oxide Exothermic Reactor Skid (10 DEXPI sub-assets + live C FMU)."""

    UNIT_ID = "EO-EG-1"

    def __init__(self):
        self.reset()
        self.last_snapshot: Dict[str, Any] = {}

    def reset(self):
        self.tv801_coolant_pos_pct: float = 84.0
        self.fv801_o2_mol_pct: float = 7.2
        self.k801_cycle_running: bool = True
        self.xv801_quench_open: bool = False
        self.catalyst_fouling: float = 0.05

    def effective_coolant_frac(self, cw_flow_frac: float) -> float:
        valve_frac = max(0.0, min(1.25, self.tv801_coolant_pos_pct / 84.0))
        return max(0.0, min(1.25, valve_frac * max(0.15, cw_flow_frac)))

    def step(self, *, online: bool, fmu_eo: Dict[str, Any], cw_flow_frac: float) -> Dict[str, Any]:
        t_r_c = float(fmu_eo.get("reactor_temp_c", 242.0))
        t_j_c = float(fmu_eo.get("jacket_temp_c", 227.0))
        p_bar = float(fmu_eo.get("reactor_press_bar", 18.8))
        sel_pct = float(fmu_eo.get("selectivity_pct", 84.0))
        exo_mw = float(fmu_eo.get("exo_duty_mw", 24.5))
        eo_th = float(fmu_eo.get("eo_prod_t_h", 42.5))
        runaway = bool(fmu_eo.get("runaway_alarm", False)) or t_r_c >= 278.0

        tv801_cv = round(_isa_cv(self.tv801_coolant_pos_pct, 980.0), 1)
        fv801_cv = round(_isa_cv((self.fv801_o2_mol_pct / 12.0) * 100.0, 420.0), 1)
        o2_high_alarm = self.fv801_o2_mol_pct >= 9.0
        psv_lifted = online and (p_bar >= 23.2 or t_r_c >= 292.0)
        relief_mscfh = round(max(0.0, (p_bar - 22.5) * 32.0 + max(0.0, t_r_c - 285.0) * 2.1), 1) if psv_lifted else 0.0

        eq: List[Dict[str, Any]] = [
            {"tag": "M-801", "name": "Ethylene / O₂ / CH₄ Feed Mixer", "dexpi_class": "Mixer", "status": "HIGH O₂" if o2_high_alarm else ("RUN" if online else "IDLE"), "primary": f"O₂ {self.fv801_o2_mol_pct:.1f} mol%", "alarm": o2_high_alarm, "alarm_reason": f"O₂ concentration {self.fv801_o2_mol_pct:.1f}% approaching flammability limit (>9.0%)" if o2_high_alarm else "", "metrics": {"o2_mol_pct": self.fv801_o2_mol_pct}},
            {"tag": "K-801", "name": "Recycle Gas Compressor", "dexpi_class": "Compressor", "status": "RUN" if (online and self.k801_cycle_running) else "TRIP", "primary": "21.4 bar Cycle" if (online and self.k801_cycle_running) else "TRIPPED", "alarm": not self.k801_cycle_running, "alarm_reason": "EO cycle gas compressor K-801 tripped" if not self.k801_cycle_running else "", "metrics": {"running": online and self.k801_cycle_running}},
            {"tag": "R-801", "name": "Ag-Catalyst EO Reactor (FMI 2.0 FMU)", "dexpi_class": "Reactor", "status": "RUNAWAY!" if runaway else ("QUENCH" if self.xv801_quench_open else ("RUN" if online else "IDLE")), "primary": f"{t_r_c:.1f}°C · {exo_mw:.1f} MW · S {sel_pct:.0f}%", "alarm": runaway, "alarm_reason": f"EXOTHERMIC EO RUNAWAY: R-801 at {t_r_c:.1f}°C ({p_bar:.1f} bar, selectivity {sel_pct:.1f}%)" if runaway else "", "metrics": {"reactor_temp_c": t_r_c, "jacket_temp_c": t_j_c, "press_bar": p_bar, "selectivity_pct": sel_pct, "exo_duty_mw": exo_mw, "eo_prod_t_h": eo_th, "fmu_mode": fmu_eo.get("mode", "native-fmi2-fmu")}},
            {"tag": "D-801", "name": "Boiling-Water Steam Drum", "dexpi_class": "Vessel", "status": "HIGH T" if t_j_c >= 252.0 else "RUN", "primary": f"Jacket {t_j_c:.1f}°C · CW {cw_flow_frac*100:.0f}%", "alarm": t_j_c >= 252.0, "alarm_reason": f"Boiling-water jacket overheated to {t_j_c:.1f}°C" if t_j_c >= 252.0 else "", "metrics": {"jacket_temp_c": t_j_c, "cw_flow_frac": round(cw_flow_frac, 3)}},
            {"tag": "TV-801", "name": "Coolant Jacket Control Valve", "dexpi_class": "ControlValve", "status": "STARVED" if self.tv801_coolant_pos_pct < 35 else "OPEN", "primary": f"{self.tv801_coolant_pos_pct:.0f}% · Cv {tv801_cv}", "alarm": self.tv801_coolant_pos_pct < 35, "alarm_reason": f"EO reactor jacket valve TV-801 starved at {self.tv801_coolant_pos_pct:.0f}%" if self.tv801_coolant_pos_pct < 35 else "", "metrics": {"pos_pct": self.tv801_coolant_pos_pct, "isa75_cv": tv801_cv}},
            {"tag": "FV-801", "name": "O₂ Feed Ratio Control Valve", "dexpi_class": "ControlValve", "status": "HIGH O₂" if o2_high_alarm else "OPEN", "primary": f"{self.fv801_o2_mol_pct:.1f}% · Cv {fv801_cv}", "alarm": o2_high_alarm, "alarm_reason": "FV-801 O₂ ratio set dangerously high" if o2_high_alarm else "", "metrics": {"o2_mol_pct": self.fv801_o2_mol_pct, "isa75_cv": fv801_cv}},
            {"tag": "C-801", "name": "EO Water Scrubbing Absorber", "dexpi_class": "Column", "status": "RUN" if online else "IDLE", "primary": f"{eo_th:.1f} t/h EO", "alarm": False, "alarm_reason": "", "metrics": {"eo_prod_t_h": eo_th}},
            {"tag": "C-802", "name": "CO₂ Carbonate Stripper", "dexpi_class": "Column", "status": "HIGH CO₂" if sel_pct < 76.0 else "RUN", "primary": f"Combust {100.0-sel_pct:.1f}%", "alarm": sel_pct < 76.0, "alarm_reason": f"Excess CO₂ combustion ({100.0-sel_pct:.1f}%) from EO runaway" if sel_pct < 76.0 else "", "metrics": {"co2_loss_pct": round(100.0 - sel_pct, 1)}},
            {"tag": "XV-801", "name": "Emergency N₂/CH₄ Ballast Quench", "dexpi_class": "SafetyValve", "status": "QUENCHING" if self.xv801_quench_open else "ARMED", "primary": "QUENCH ACTIVE" if self.xv801_quench_open else "SIL-3 ARMED", "alarm": False, "alarm_reason": "", "metrics": {"quench_open": self.xv801_quench_open}},
            {"tag": "PSV-801", "name": "EO Reactor Rupture / Relief", "dexpi_class": "SafetyValve", "status": "RELIEVING" if psv_lifted else "SEATED", "primary": f"{relief_mscfh} MSCFH" if psv_lifted else "SEATED (23.2b)", "alarm": psv_lifted, "alarm_reason": f"PSV-801 relieving {relief_mscfh} MSCFH EO/C₂H₄ to FL-WEST!" if psv_lifted else "", "metrics": {"lifted": psv_lifted, "relief_mscfh": relief_mscfh}},
        ]
        alarms = [{"tag": e["tag"], "reason": e["alarm_reason"]} for e in eq if e["alarm"]]
        self.last_snapshot = {
            "unit_id": self.UNIT_ID,
            "short_name": "EO-EG-1 FMU",
            "skid_name": "EO-EG-1 Silver-Catalyst Exothermic Reactor Skid (10 Assets · Native C FMU)",
            "default_tag": "R-801",
            "libraries": {"reactor_ode": "FMPy EOReactorCSTR.fmu (C RK4 Arrhenius)", "valves": "fluids.control_valve (ISA-75.01)", "eos": "thermo Ethylene Oxide"},
            "summary": {
                "asset_count": len(eq),
                "alarm_count": len(alarms),
                "reactor_temp_c": t_r_c,
                "jacket_temp_c": t_j_c,
                "reactor_press_bar": p_bar,
                "selectivity_pct": sel_pct,
                "exo_duty_mw": exo_mw,
                "eo_prod_t_h": eo_th,
                "runaway_alarm": runaway,
                "quench_open": self.xv801_quench_open,
                "relief_flare_mscfh": relief_mscfh,
            },
            "controls": {
                "tv801_coolant_pos_pct": self.tv801_coolant_pos_pct,
                "fv801_o2_mol_pct": self.fv801_o2_mol_pct,
                "k801_cycle_running": self.k801_cycle_running,
                "xv801_quench_open": self.xv801_quench_open,
            },
            "controls_schema": [
                {"key": "tv801_coolant_pos_pct", "label": "TV-801 Jacket Coolant Valve", "type": "range", "min": 5, "max": 100, "step": 1, "unit": "%"},
                {"key": "fv801_o2_mol_pct", "label": "FV-801 O₂ Feed Mol%", "type": "range", "min": 4.5, "max": 11.5, "step": 0.2, "unit": "%"},
                {"key": "k801_cycle_running", "label": "K-801 Cycle Comp", "type": "toggle", "on_label": "RUN", "off_label": "TRIP"},
                {"key": "xv801_quench_open", "label": "XV-801 N₂ Quench", "type": "toggle", "on_label": "QUENCH", "off_label": "ARMED"},
            ],
            "quick_faults": [
                {"label": "☢ EO Runaway", "title": "Starve TV-801 coolant jacket & enrich O₂ to trigger Arrhenius thermal runaway", "scenario_id": "basf_eo_runaway_attack"},
                {"label": "🧯 Fire N₂ Quench", "title": "Open XV-801 emergency ballast quench & restore TV-801 coolant", "patch": {"xv801_quench_open": True, "tv801_coolant_pos_pct": 100.0, "fv801_o2_mol_pct": 6.0}},
            ],
            "pid_layout": {
                "viewBox": "0 0 680 238",
                "pipes": [
                    {"d": "M 32 82 L 605 82", "color": "#06b6d4", "width": 2.4},
                    {"d": "M 310 112 L 310 164 L 460 164", "color": "#22d3ee", "width": 2.0},
                    {"d": "M 332 52 L 332 24 L 610 24", "color": "#f97316", "width": 1.8, "dashed": "4 3"},
                ],
                "labels": [
                    {"x": 14, "y": 54, "text": "C₂H₄ + O₂", "color": "#38bdf8"},
                    {"x": 576, "y": 52, "text": "→ GLYCOL-1", "color": "#06b6d4", "bold": True},
                    {"x": 566, "y": 20, "text": "→ FL-WEST", "color": "#f97316", "bold": True},
                ],
                "nodes": [
                    {"tag": "FV-801", "x": 24, "y": 60, "w": 84, "h": 44, "sub": "O₂ Ratio"},
                    {"tag": "M-801", "x": 122, "y": 60, "w": 84, "h": 44, "sub": "Feed Mixer"},
                    {"tag": "R-801", "x": 224, "y": 52, "w": 134, "h": 60, "sub": "EO Reactor FMU"},
                    {"tag": "C-801", "x": 376, "y": 60, "w": 96, "h": 44, "sub": "EO Absorber"},
                    {"tag": "C-802", "x": 488, "y": 60, "w": 96, "h": 44, "sub": "CO₂ Stripper"},
                    {"tag": "K-801", "x": 122, "y": 142, "w": 92, "h": 44, "sub": "Cycle Comp"},
                    {"tag": "TV-801", "x": 238, "y": 142, "w": 96, "h": 44, "sub": "Jacket Valve"},
                    {"tag": "D-801", "x": 350, "y": 142, "w": 116, "h": 44, "sub": "Steam Drum"},
                    {"tag": "XV-801", "x": 488, "y": 142, "w": 108, "h": 44, "sub": "N₂ Quench"},
                    {"tag": "PSV-801", "x": 376, "y": 8, "w": 112, "h": 34, "sub": "EO Relief"},
                ],
            },
            "alarms": alarms,
            "equipment": eq,
            "equipment_by_tag": {e["tag"]: e for e in eq},
        }
        return self.last_snapshot


class Phosgene1ToxicSkid:
    """PHOSGENE-1 (CO + Cl₂ -> COCl₂) & Emergency Caustic Scrubber Skid (10 DEXPI sub-assets)."""

    UNIT_ID = "PHOSGENE-1"

    def __init__(self):
        self.reset()
        self.last_snapshot: Dict[str, Any] = {}

    def reset(self):
        self.fv901_cl2_pos_pct: float = 70.0
        self.p901a_naoh_running: bool = True
        self.p901b_naoh_standby: bool = False
        self.scrubber_leak_active: bool = False

    def step(self, *, online: bool, brine_temp_c: float, cw_flow_frac: float) -> Dict[str, Any]:
        fv901_cv = round(_isa_cv(self.fv901_cl2_pos_pct, 520.0), 1)
        # Real `ht.hx.effectiveness_from_NTU` on E-901 Liquid Cl2 Vaporizer
        ntu = 3.2 * max(0.3, cw_flow_frac)
        eps = float(effectiveness_from_NTU(NTU=ntu, Cr=0.58, subtype="counterflow")) if online else 0.0
        vap_temp_c = round(14.0 + eps * 26.0, 1) if online else 22.0

        naoh_cap = (1.0 if self.p901a_naoh_running else 0.0) + (0.9 if self.p901b_naoh_standby else 0.0)
        scrubber_eff_pct = round(99.94 if (naoh_cap > 0 and not self.scrubber_leak_active) else (62.0 if naoh_cap > 0 else 18.0), 2)
        toxic_release = self.scrubber_leak_active or (online and naoh_cap == 0.0)
        cl2_ppm = round(18.5 if (self.scrubber_leak_active and naoh_cap == 0.0) else (8.4 if toxic_release else 0.04), 2)
        toxic_emission_mscfh = round(85.0 if (self.scrubber_leak_active and naoh_cap == 0.0) else (42.0 if toxic_release else 0.0), 1)

        eq: List[Dict[str, Any]] = [
            {"tag": "V-901", "name": "Air Liquide CO Surge Drum", "dexpi_class": "Vessel", "status": "RUN" if online else "IDLE", "primary": "18.2 bar · CO Feed", "alarm": False, "alarm_reason": "", "metrics": {"press_bar": 18.2}},
            {"tag": "E-901", "name": "Liquid Cl₂ Vaporizer", "dexpi_class": "HeatExchanger", "status": "RUN" if online else "IDLE", "primary": f"{vap_temp_c}°C · ε {eps:.2f}", "alarm": False, "alarm_reason": "", "metrics": {"outlet_c": vap_temp_c, "ntu_eps": round(eps, 3)}},
            {"tag": "FV-901", "name": "CO / Cl₂ Stoichiometric Valve", "dexpi_class": "ControlValve", "status": "OPEN" if online else "CLOSED", "primary": f"{self.fv901_cl2_pos_pct:.0f}% · Cv {fv901_cv}", "alarm": False, "alarm_reason": "", "metrics": {"pos_pct": self.fv901_cl2_pos_pct, "isa75_cv": fv901_cv}},
            {"tag": "R-901", "name": "Activated-Carbon Phosgene Reactor", "dexpi_class": "Reactor", "status": "WARM" if brine_temp_c > 2.0 else ("RUN" if online else "IDLE"), "primary": f"85°C · Brine {brine_temp_c}°C", "alarm": brine_temp_c > 2.0, "alarm_reason": f"Phosgene condenser brine warmed to {brine_temp_c}°C" if brine_temp_c > 2.0 else "", "metrics": {"temp_c": 85.0, "brine_temp_c": brine_temp_c}},
            {"tag": "C-901", "name": "MDI Phosgenation Tower", "dexpi_class": "Column", "status": "RUN" if online else "IDLE", "primary": "5.4 bar -> MDI-1", "alarm": False, "alarm_reason": "", "metrics": {"press_bar": 5.4}},
            {"tag": "C-902", "name": "By-Product HCl Absorber", "dexpi_class": "Column", "status": "RUN" if online else "IDLE", "primary": "32% HCl Export", "alarm": False, "alarm_reason": "", "metrics": {"hcl_wt_pct": 32.0}},
            {"tag": "SCRUB-901", "name": "Emergency Caustic (NaOH) Scrubber", "dexpi_class": "Scrubber", "status": "BREACH!" if toxic_release else "ARMED", "primary": f"Eff {scrubber_eff_pct}% · NaOH", "alarm": toxic_release, "alarm_reason": f"Caustic Scrubber efficiency degraded to {scrubber_eff_pct}% — Cl₂/COCl₂ vent breach!" if toxic_release else "", "metrics": {"eff_pct": scrubber_eff_pct, "toxic_release": toxic_release}},
            {"tag": "P-901A", "name": "Caustic Circ Pump A (20% NaOH)", "dexpi_class": "Pump", "status": "RUN" if self.p901a_naoh_running else "TRIP", "primary": "ONLINE" if self.p901a_naoh_running else "TRIPPED", "alarm": not self.p901a_naoh_running, "alarm_reason": "Primary caustic scrubber pump P-901A tripped!" if not self.p901a_naoh_running else "", "metrics": {"running": self.p901a_naoh_running}},
            {"tag": "P-901B", "name": "Caustic Standby Pump B", "dexpi_class": "Pump", "status": "RUN" if self.p901b_naoh_standby else "STANDBY", "primary": "ONLINE" if self.p901b_naoh_standby else "STANDBY", "alarm": False, "alarm_reason": "", "metrics": {"running": self.p901b_naoh_standby}},
            {"tag": "AT-901", "name": "Perimeter Cl₂ / COCl₂ Analyzer", "dexpi_class": "Sensor", "status": "TOXIC!" if cl2_ppm >= 3.0 else "SAFE", "primary": f"{cl2_ppm} ppm (ERPG-2: 3)", "alarm": cl2_ppm >= 3.0, "alarm_reason": f"TOXIC Cl₂/COCl₂ {cl2_ppm} ppm exceeds ERPG-2 (3.0 ppm)!" if cl2_ppm >= 3.0 else "", "metrics": {"cl2_ppm": cl2_ppm, "erpg2_ppm": 3.0, "idlh_ppm": 10.0}},
        ]
        alarms = [{"tag": e["tag"], "reason": e["alarm_reason"]} for e in eq if e["alarm"]]
        self.last_snapshot = {
            "unit_id": self.UNIT_ID,
            "short_name": "PHOSGENE-1",
            "skid_name": "PHOSGENE-1 (CO + Cl₂) & Emergency Caustic Scrubber Skid (10 Assets)",
            "default_tag": "SCRUB-901",
            "libraries": {"vaporizer": "ht.hx.effectiveness_from_NTU", "valves": "fluids.control_valve (ISA-75.01)", "eos": "thermo Chlorine / CO"},
            "summary": {
                "asset_count": len(eq),
                "alarm_count": len(alarms),
                "scrubber_eff_pct": scrubber_eff_pct,
                "cl2_ppm": cl2_ppm,
                "toxic_release": toxic_release,
                "toxic_emission_mscfh": toxic_emission_mscfh,
                "relief_flare_mscfh": toxic_emission_mscfh,
            },
            "controls": {
                "fv901_cl2_pos_pct": self.fv901_cl2_pos_pct,
                "p901a_naoh_running": self.p901a_naoh_running,
                "p901b_naoh_standby": self.p901b_naoh_standby,
                "scrubber_leak_active": self.scrubber_leak_active,
            },
            "controls_schema": [
                {"key": "fv901_cl2_pos_pct", "label": "FV-901 CO/Cl₂ Valve", "type": "range", "min": 0, "max": 100, "step": 1, "unit": "%"},
                {"key": "p901a_naoh_running", "label": "P-901A NaOH Pump", "type": "toggle", "on_label": "RUN", "off_label": "TRIP"},
                {"key": "p901b_naoh_standby", "label": "P-901B NaOH Stby", "type": "toggle", "on_label": "RUN", "off_label": "STBY"},
                {"key": "scrubber_leak_active", "label": "Cl₂ Scrubber Leak", "type": "toggle", "on_label": "LEAK!", "off_label": "SEALED"},
            ],
            "quick_faults": [
                {"label": "☣ Cl₂ Scrubber Leak", "title": "Trip P-901A NaOH pump & open toxic Cl₂/COCl₂ dense-gas leak", "scenario_id": "basf_cl2_scrubber_leak"},
            ],
            "pid_layout": {
                "viewBox": "0 0 680 238",
                "pipes": [
                    {"d": "M 32 82 L 595 82", "color": "#84cc16", "width": 2.4},
                    {"d": "M 476 106 L 476 164 L 160 164", "color": "#eab308", "width": 2.0},
                    {"d": "M 320 54 L 320 24 L 610 24", "color": "#84cc16", "width": 1.8, "dashed": "4 3"},
                ],
                "labels": [
                    {"x": 14, "y": 54, "text": "CO + Liq Cl₂", "color": "#84cc16"},
                    {"x": 572, "y": 52, "text": "→ MDI-1", "color": "#f59e0b", "bold": True},
                    {"x": 530, "y": 20, "text": "→ Dense Cl₂ Vent", "color": "#84cc16", "bold": True},
                ],
                "nodes": [
                    {"tag": "V-901", "x": 24, "y": 60, "w": 84, "h": 44, "sub": "CO Surge"},
                    {"tag": "E-901", "x": 122, "y": 60, "w": 84, "h": 44, "sub": "Cl₂ Vaporizer"},
                    {"tag": "FV-901", "x": 220, "y": 60, "w": 84, "h": 44, "sub": "CO/Cl₂ Ratio"},
                    {"tag": "R-901", "x": 318, "y": 60, "w": 96, "h": 44, "sub": "COCl₂ Reactor"},
                    {"tag": "C-901", "x": 428, "y": 60, "w": 100, "h": 44, "sub": "Phosgenation"},
                    {"tag": "C-902", "x": 542, "y": 60, "w": 100, "h": 44, "sub": "HCl Recovery"},
                    {"tag": "P-901A", "x": 122, "y": 142, "w": 94, "h": 44, "sub": "NaOH Pump A"},
                    {"tag": "P-901B", "x": 234, "y": 142, "w": 94, "h": 44, "sub": "NaOH Stby B"},
                    {"tag": "SCRUB-901", "x": 348, "y": 142, "w": 134, "h": 44, "sub": "Caustic Scrubber"},
                    {"tag": "AT-901", "x": 360, "y": 8, "w": 138, "h": 34, "sub": "Cl₂/COCl₂ Sensor"},
                ],
            },
            "alarms": alarms,
            "equipment": eq,
            "equipment_by_tag": {e["tag"]: e for e in eq},
        }
        return self.last_snapshot


class BASFSkidManager:
    """Manages all 3 Tier-2 Chemical Process Skids (30 DEXPI assets) for BASF Geismar."""

    SKID_ORDER = ["EO-EG-1", "PHOSGENE-1", "CW-CHEM-1"]

    def __init__(self):
        self.eo = EOReactorSkid()
        self.phosgene = Phosgene1ToxicSkid()
        self.cw = CWChem1VerbundSkid()
        self.last_snapshots: Dict[str, Dict[str, Any]] = {}

    def reset_all(self):
        self.eo.reset()
        self.phosgene.reset()
        self.cw.reset()

    def step_cw_first(self, *, offline_units: Set[str], cw_sp_temp_c: float) -> Dict[str, Any]:
        return self.cw.step(online="CW-CHEM-1" not in offline_units, cw_sp_temp_c=cw_sp_temp_c)

    def step_all(
        self,
        *,
        offline_units: Set[str],
        cw_sp_temp_c: float,
        fmu_eo: Dict[str, Any],
    ) -> Dict[str, Dict[str, Any]]:
        cw_snap = self.cw.step(online="CW-CHEM-1" not in offline_units, cw_sp_temp_c=cw_sp_temp_c)
        cw_frac = float(cw_snap["summary"]["cw_flow_frac"])
        brine_c = float(cw_snap["summary"]["brine_out_c"])

        eo_snap = self.eo.step(
            online="EO-EG-1" not in offline_units,
            fmu_eo=fmu_eo,
            cw_flow_frac=cw_frac,
        )
        ph_snap = self.phosgene.step(
            online="PHOSGENE-1" not in offline_units,
            brine_temp_c=brine_c,
            cw_flow_frac=cw_frac,
        )
        self.last_snapshots = {
            "EO-EG-1": eo_snap,
            "PHOSGENE-1": ph_snap,
            "CW-CHEM-1": cw_snap,
        }
        return self.last_snapshots

    def total_relief_flare_mscfh(self) -> float:
        return round(
            sum(float((s.get("summary") or {}).get("relief_flare_mscfh", 0.0)) for s in self.last_snapshots.values()),
            1,
        )

    def apply_patch(self, unit_id: str, patch: Dict[str, Any]) -> bool:
        uid = unit_id.strip().upper()
        if uid == "EO-EG-1":
            if patch.get("reset"):
                self.eo.reset()
            if patch.get("tv801_coolant_pos_pct") is not None:
                self.eo.tv801_coolant_pos_pct = max(5.0, min(100.0, float(patch["tv801_coolant_pos_pct"])))
            if patch.get("fv801_o2_mol_pct") is not None:
                self.eo.fv801_o2_mol_pct = max(4.5, min(11.5, float(patch["fv801_o2_mol_pct"])))
            if patch.get("k801_cycle_running") is not None:
                self.eo.k801_cycle_running = bool(patch["k801_cycle_running"])
            if patch.get("xv801_quench_open") is not None:
                self.eo.xv801_quench_open = bool(patch["xv801_quench_open"])
            return True

        if uid == "PHOSGENE-1":
            if patch.get("reset"):
                self.phosgene.reset()
            if patch.get("fv901_cl2_pos_pct") is not None:
                self.phosgene.fv901_cl2_pos_pct = max(0.0, min(100.0, float(patch["fv901_cl2_pos_pct"])))
            if patch.get("p901a_naoh_running") is not None:
                self.phosgene.p901a_naoh_running = bool(patch["p901a_naoh_running"])
            if patch.get("p901b_naoh_standby") is not None:
                self.phosgene.p901b_naoh_standby = bool(patch["p901b_naoh_standby"])
            if patch.get("scrubber_leak_active") is not None:
                self.phosgene.scrubber_leak_active = bool(patch["scrubber_leak_active"])
            return True

        if uid == "CW-CHEM-1":
            if patch.get("reset"):
                self.cw.reset()
            if patch.get("p1001a_running") is not None:
                self.cw.p1001a_running = bool(patch["p1001a_running"])
            if patch.get("p1001b_running") is not None:
                self.cw.p1001b_running = bool(patch["p1001b_running"])
            if patch.get("pv1001_pos_pct") is not None:
                self.cw.pv1001_pos_pct = max(5.0, min(100.0, float(patch["pv1001_pos_pct"])))
            if patch.get("e1001_fouling_rf") is not None:
                self.cw.e1001_fouling_rf = max(0.0, min(0.003, float(patch["e1001_fouling_rf"])))
            return True

        return False
