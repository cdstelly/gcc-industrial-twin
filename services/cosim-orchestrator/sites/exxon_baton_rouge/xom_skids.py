"""
ExxonMobil Baton Rouge Refinery Tier-2 Equipment Skids (3 Skids · 30 DEXPI Sub-Assets).

1. `PSLA-7` (10 assets): Mega-Pipestill CDU/VDU Fired Heater backed by native C `VPS5HeaterCDU.fmu`
2. `PCLA-3` (10 assets): 136k BPD Mega-FCCU Regenerator, Slide Valve, Main Air Blower & Wet Gas Comp
3. `COKER-2` (10 assets): 127.6k BPD Delayed Coker Furnace, Switch Valve, Coke Drums & Foam Radar
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Set, Tuple

try:
    from ht.hx import effectiveness_from_NTU  # type: ignore
    HT_OK = True
except Exception:
    HT_OK = False


def _hx_eff(ntu: float) -> float:
    if HT_OK:
        try:
            return round(float(effectiveness_from_NTU(max(0.1, ntu), 0.70, subtype="counterflow")), 3)
        except Exception:
            pass
    return round(min(0.95, ntu / (1.0 + ntu)), 3)


def _build_pipes(nodes: List[Dict[str, Any]], links: List[Tuple[str, str, str, str]]) -> List[Dict[str, Any]]:
    by_t = {n["tag"]: n for n in nodes}
    pipes = []
    for a, b, color, dashed in links:
        na, nb = by_t.get(a), by_t.get(b)
        if not na or not nb:
            continue
        x1, y1 = na["x"] + na["w"] / 2, na["y"] + na["h"] / 2
        x2, y2 = nb["x"] + nb["w"] / 2, nb["y"] + nb["h"] / 2
        p: Dict[str, Any] = {"d": f"M {x1:.0f} {y1:.0f} L {x2:.0f} {y2:.0f}", "color": color, "width": 2.2 if not dashed else 1.7}
        if dashed:
            p["dashed"] = dashed
        pipes.append(p)
    return pipes


class PSLA7Skid:
    """Pipestill 7 Mega-CDU Fired Heater & Overhead Skid (`VPS5HeaterCDU.fmu`)."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.fv101_pct: float = 76.0
        self.target_coil_k: float = 636.0
        self.extra_fouling: float = 0.0
        self.psv_lift_test: bool = False
        self.xv101_open: bool = True

    def step(self, online: bool, fmu_out: Dict[str, Any]) -> Dict[str, Any]:
        skin_f = round(float(fmu_out.get("tube_skin_f", 745.0)), 1)
        coil_f = round(float(fmu_out.get("coil_out_f", 680.0)), 1)
        duty_mw = round(float(fmu_out.get("duty_mw", 118.0)), 1)
        col_bar = round(float(fmu_out.get("col_press_bar", 2.2)) + (1.4 if self.psv_lift_test else 0.0), 2)
        overheat = skin_f >= 845.0
        psv_open = col_bar >= 3.4 or self.psv_lift_test
        relief = round(48.0 if psv_open else 0.0, 1)
        hx_e = _hx_eff(max(0.3, 2.2 / (1.0 + self.extra_fouling * 8.0)))

        eq: List[Dict[str, Any]] = [
            {"tag": "P-101A", "name": "Crude Charge Pump A", "dexpi_class": "Pump", "status": "RUN" if online else "STOP", "primary": "15.8 bar", "alarm": False, "alarm_reason": "", "metrics": {"head_bar": 15.8}},
            {"tag": "XV-101", "name": "SIS Crude ESD Valve", "dexpi_class": "Valve", "status": "OPEN" if self.xv101_open else "CLOSED", "primary": "OPEN" if self.xv101_open else "SHUT", "alarm": not self.xv101_open, "alarm_reason": "Crude ESD valve closed" if not self.xv101_open else "", "metrics": {"open": self.xv101_open}},
            {"tag": "FV-101", "name": "Charge Flow Valve (ISA-75)", "dexpi_class": "ControlValve", "status": "RUN", "primary": f"{self.fv101_pct:.0f}% open", "alarm": False, "alarm_reason": "", "metrics": {"pos_pct": round(self.fv101_pct, 1)}},
            {"tag": "E-101", "name": "Crude Preheat Train", "dexpi_class": "HeatExchanger", "status": "FOULED" if hx_e < 0.52 else "RUN", "primary": f"ε={hx_e}", "alarm": hx_e < 0.52, "alarm_reason": f"Crude preheat train fouled (ε={hx_e})" if hx_e < 0.52 else "", "metrics": {"effectiveness": hx_e}},
            {"tag": "H-101", "name": "PSLA-7 Fired Heater (C FMU)", "dexpi_class": "Furnace", "status": "OVERHEAT!" if overheat else "RUN", "primary": f"Skin {skin_f}°F", "alarm": overheat, "alarm_reason": f"PSLA-7 C FMU tube skin exceeded 845°F ({skin_f}°F)!" if overheat else "", "metrics": {"skin_f": skin_f, "coil_f": coil_f, "duty_mw": duty_mw}},
            {"tag": "C-101", "name": "PSLA-7 Atmospheric Tower", "dexpi_class": "Column", "status": "HI-PRESS!" if psv_open else ("RUN" if online else "STOP"), "primary": f"{col_bar} bar", "alarm": psv_open, "alarm_reason": f"C-101 tower overpressure ({col_bar} bar)" if psv_open else "", "metrics": {"press_bar": col_bar}},
            {"tag": "E-102", "name": "Overhead Naphtha Condenser", "dexpi_class": "HeatExchanger", "status": "RUN", "primary": f"{duty_mw * 0.28:.1f} MW", "alarm": False, "alarm_reason": "", "metrics": {"duty_mw": round(duty_mw * 0.28, 1)}},
            {"tag": "PSV-101", "name": "Tower Overpressure Relief", "dexpi_class": "SafetyValve", "status": "RELIEVING" if psv_open else "SEATED", "primary": f"{relief} MSCFH" if psv_open else "3.4 bar set", "alarm": psv_open, "alarm_reason": f"PSV-101 lifted to main flare ({relief} MSCFH)!" if psv_open else "", "metrics": {"set_bar": 3.4, "relief_mscfh": relief}},
            {"tag": "K-101", "name": "PSLA Wet Gas Compressor", "dexpi_class": "Compressor", "status": "RUN" if online else "STOP", "primary": "CR 3.7:1", "alarm": False, "alarm_reason": "", "metrics": {"ratio": 3.7}},
            {"tag": "FV-105", "name": "Fuel Gas Burner Control", "dexpi_class": "ControlValve", "status": "RUN", "primary": f"SP {self.target_coil_k:.0f} K", "alarm": False, "alarm_reason": "", "metrics": {"target_k": round(self.target_coil_k, 1)}},
        ]
        pid_nodes = [
            {"tag": "P-101A", "x": 14, "y": 96, "w": 92, "h": 44, "sub": "Crude Pump"},
            {"tag": "XV-101", "x": 116, "y": 96, "w": 84, "h": 44, "sub": "SIS ESD"},
            {"tag": "FV-101", "x": 210, "y": 96, "w": 92, "h": 44, "sub": "ISA-75 Flow"},
            {"tag": "E-101", "x": 312, "y": 96, "w": 94, "h": 44, "sub": "Preheat HX"},
            {"tag": "H-101", "x": 416, "y": 96, "w": 114, "h": 44, "sub": "Heater C FMU"},
            {"tag": "C-101", "x": 544, "y": 96, "w": 116, "h": 44, "sub": "CDU Tower"},
            {"tag": "PSV-101", "x": 312, "y": 14, "w": 108, "h": 42, "sub": "Flare Relief"},
            {"tag": "E-102", "x": 438, "y": 14, "w": 102, "h": 42, "sub": "Ovhd Cond"},
            {"tag": "K-101", "x": 556, "y": 14, "w": 104, "h": 42, "sub": "Wet Gas Comp"},
            {"tag": "FV-105", "x": 416, "y": 176, "w": 114, "h": 42, "sub": "Fuel Gas"},
        ]
        links = [
            ("P-101A", "XV-101", "#38bdf8", ""), ("XV-101", "FV-101", "#38bdf8", ""),
            ("FV-101", "E-101", "#38bdf8", ""), ("E-101", "H-101", "#f97316", ""),
            ("H-101", "C-101", "#f97316", ""), ("C-101", "E-102", "#22d3ee", "4 3"),
            ("E-102", "K-101", "#22d3ee", "4 3"), ("C-101", "PSV-101", "#ef4444", "4 3"),
            ("FV-105", "H-101", "#fde047", "4 3"),
        ]
        alarms = [{"tag": e["tag"], "reason": e["alarm_reason"]} for e in eq if e["alarm"]]
        return {
            "unit_id": "PSLA-7",
            "short_name": "PSLA-7 FMU",
            "skid_name": "PSLA-7 — 225k BPCD Mega-Pipestill Fired Heater & CDU (C FMU · 10 Assets)",
            "default_tag": "H-101",
            "libraries": {"fmu": "Compiled C VPS5HeaterCDU.fmu", "hx": "ht.hx NTU", "valves": "fluids ISA-75.01"},
            "summary": {
                "asset_count": len(eq),
                "alarm_count": len(alarms),
                "tube_skin_f": skin_f,
                "overheat_alarm": overheat,
                "psv_lifted": psv_open,
                "relief_mscfh": relief,
            },
            "controls": {
                "target_coil_k": self.target_coil_k,
                "extra_fouling": self.extra_fouling,
                "psv_lift_test": self.psv_lift_test,
            },
            "controls_schema": [
                {"key": "target_coil_k", "label": "H-101 Coil Target (K)", "type": "range", "min": 610, "max": 695, "step": 3, "unit": "K"},
                {"key": "extra_fouling", "label": "Tube Coking / Fouling", "type": "range", "min": 0.0, "max": 0.65, "step": 0.05, "unit": ""},
                {"key": "psv_lift_test", "label": "PSV-101 Lift Test", "type": "toggle", "on_label": "LIFTED!", "off_label": "SEATED"},
            ],
            "quick_faults": [
                {"label": "🔥 Tube Overheat", "title": "Spike H-101 coil target & tube fouling", "patch": {"target_coil_k": 692.0, "extra_fouling": 0.55}},
                {"label": "💨 PSV Lift", "title": "Force C-101 overpressure PSV lift", "patch": {"psv_lift_test": True}},
            ],
            "pid_layout": {
                "viewBox": "0 0 680 238",
                "pipes": _build_pipes(pid_nodes, links),
                "labels": [
                    {"x": 16, "y": 84, "text": "North Crude Farm", "color": "#38bdf8"},
                    {"x": 544, "y": 166, "text": "→ VGO to PCLA-3", "color": "#f97316", "bold": True},
                ],
                "nodes": pid_nodes,
            },
            "alarms": alarms,
            "equipment": eq,
            "equipment_by_tag": {e["tag"]: e for e in eq},
        }


class PCLA3Skid:
    """PCLA-3 136k BPD Mega Fluid Catalytic Cracker Regenerator & Slide Valve Skid."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.air_blower_pct: float = 84.0
        self.slide_valve_pct: float = 64.0
        self.afterburn_fault: bool = False

    def step(self, online: bool, fcc_bpcd: float, fmu_out: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        if fmu_out:
            regen_c = round(max(float(fmu_out.get("regen_bed_temp_c", 704.0)), float(fmu_out.get("cyclone_temp_c", 711.0))), 1)
            riser_c = round(float(fmu_out.get("riser_temp_c", 534.0)), 1)
            afterburn = bool(fmu_out.get("afterburn_alarm", regen_c >= 755.0))
            coke_wt = round(float(fmu_out.get("coke_on_cat_wt_pct", 0.18)), 3)
            gaso_pct = round(float(fmu_out.get("gasoline_yield_pct", 54.2)), 1)
            relief = round(float(fmu_out.get("flue_relief_mscfh", 0.0)), 1)
            fmu_mode = fmu_out.get("mode", "Compiled C FCCURiserRegen.fmu")
        else:
            regen_c = round(704.0 + (self.air_blower_pct - 84.0) * 1.4 + (72.0 if self.afterburn_fault else 0.0), 1)
            riser_c = round(534.0 + (self.slide_valve_pct - 64.0) * 0.6, 1)
            afterburn = regen_c >= 755.0
            coke_wt, gaso_pct = 0.18, 54.2
            relief = round(82.0 if afterburn else 0.0, 1)
            fmu_mode = "FCC Regenerator Afterburn"
        dp_slide = round(0.45 - (0.52 if self.slide_valve_pct < 25.0 else 0.0), 2)
        dp_alarm = dp_slide < 0.05

        eq: List[Dict[str, Any]] = [
            {"tag": "P-301", "name": "VGO Feed Charge Pump", "dexpi_class": "Pump", "status": "RUN" if online else "STOP", "primary": f"{fcc_bpcd / 1000:.0f}k BPCD", "alarm": False, "alarm_reason": "", "metrics": {"bpcd": round(fcc_bpcd, 0)}},
            {"tag": "SLV-301", "name": "Regenerated Cat Slide Valve", "dexpi_class": "ControlValve", "status": "REV FLOW!" if dp_alarm else "RUN", "primary": f"{self.slide_valve_pct:.0f}% · ΔP {dp_slide}b", "alarm": dp_alarm, "alarm_reason": f"Slide-valve ΔP {dp_slide} bar — catalyst reversal risk!" if dp_alarm else "", "metrics": {"pos_pct": round(self.slide_valve_pct, 1), "dp_bar": dp_slide}},
            {"tag": "R-301", "name": "FCC Riser Reactor", "dexpi_class": "Reactor", "status": "RUN" if online else "STOP", "primary": f"Riser {riser_c}°C", "alarm": False, "alarm_reason": "", "metrics": {"riser_c": riser_c}},
            {"tag": "REG-301", "name": "Catalyst Regenerator (C FMU)", "dexpi_class": "Vessel", "status": "AFTERBURN!" if afterburn else "RUN", "primary": f"{regen_c}°C (755 max)", "alarm": afterburn, "alarm_reason": f"PCLA-3 regenerator CO afterburn ({regen_c}°C > 755°C)!" if afterburn else "", "metrics": {"temp_c": regen_c, "limit_c": 755.0, "coke_wt_pct": coke_wt, "gasoline_yield_pct": gaso_pct, "solver": fmu_mode}},
            {"tag": "MAB-301", "name": "Main Air Blower", "dexpi_class": "Compressor", "status": "OVERDRIVE" if self.air_blower_pct > 96 else "RUN", "primary": f"{self.air_blower_pct:.0f}% load", "alarm": self.air_blower_pct > 96, "alarm_reason": f"MAB-301 excess air ({self.air_blower_pct:.0f}%)" if self.air_blower_pct > 96 else "", "metrics": {"load_pct": round(self.air_blower_pct, 1)}},
            {"tag": "T-301", "name": "FCC Main Fractionator", "dexpi_class": "Column", "status": "RUN" if online else "STOP", "primary": f"{fcc_bpcd * 0.54 / 1000:.0f}k Gaso", "alarm": False, "alarm_reason": "", "metrics": {"gasoline_bpcd": round(fcc_bpcd * 0.54, 0)}},
            {"tag": "WGC-301", "name": "Wet Gas Centrifugal Comp", "dexpi_class": "Compressor", "status": "RUN" if online else "STOP", "primary": "CR 4.2:1", "alarm": False, "alarm_reason": "", "metrics": {"ratio": 4.2}},
            {"tag": "E-301", "name": "Slurry Steam Generator", "dexpi_class": "HeatExchanger", "status": "RUN", "primary": "64 t/h 600#", "alarm": False, "alarm_reason": "", "metrics": {"steam_th": 64.0}},
            {"tag": "PSV-301", "name": "Regenerator Flue Relief", "dexpi_class": "SafetyValve", "status": "RELIEVING" if afterburn else "SEATED", "primary": f"{relief} MSCFH" if afterburn else "ARMED", "alarm": afterburn, "alarm_reason": f"PSV-301 venting hot flue gas ({relief} MSCFH)!" if afterburn else "", "metrics": {"relief_mscfh": relief}},
            {"tag": "TIC-301", "name": "Dense Bed Afterburn Monitor", "dexpi_class": "Sensor", "status": "HI-HI!" if afterburn else "RUN", "primary": f"ΔT +{regen_c - 704.0:.1f}°C", "alarm": afterburn, "alarm_reason": "Cyclone plenum ΔT afterburn trip" if afterburn else "", "metrics": {"delta_c": round(regen_c - 704.0, 1)}},
        ]
        pid_nodes = [
            {"tag": "P-301", "x": 14, "y": 94, "w": 100, "h": 44, "sub": "VGO Charge"},
            {"tag": "R-301", "x": 134, "y": 94, "w": 108, "h": 44, "sub": "FCC Riser"},
            {"tag": "T-301", "x": 274, "y": 94, "w": 112, "h": 44, "sub": "Main Frac"},
            {"tag": "WGC-301", "x": 416, "y": 94, "w": 112, "h": 44, "sub": "Wet Gas Comp"},
            {"tag": "E-301", "x": 548, "y": 94, "w": 112, "h": 44, "sub": "Slurry Steam"},
            {"tag": "TIC-301", "x": 134, "y": 14, "w": 108, "h": 42, "sub": "Afterburn ΔT"},
            {"tag": "PSV-301", "x": 274, "y": 14, "w": 112, "h": 42, "sub": "Flue Relief"},
            {"tag": "SLV-301", "x": 134, "y": 176, "w": 116, "h": 42, "sub": "Slide Valve"},
            {"tag": "REG-301", "x": 274, "y": 176, "w": 122, "h": 42, "sub": "Regenerator"},
            {"tag": "MAB-301", "x": 422, "y": 176, "w": 114, "h": 42, "sub": "Air Blower"},
        ]
        links = [
            ("P-301", "R-301", "#f97316", ""), ("R-301", "T-301", "#ef4444", ""),
            ("T-301", "WGC-301", "#22d3ee", ""), ("T-301", "E-301", "#10b981", ""),
            ("MAB-301", "REG-301", "#38bdf8", ""), ("REG-301", "SLV-301", "#f59e0b", ""),
            ("SLV-301", "R-301", "#f59e0b", ""), ("REG-301", "PSV-301", "#ef4444", "4 3"),
            ("TIC-301", "R-301", "#94a3b8", "3 3"),
        ]
        alarms = [{"tag": e["tag"], "reason": e["alarm_reason"]} for e in eq if e["alarm"]]
        return {
            "unit_id": "PCLA-3",
            "short_name": "PCLA-3 FCCU",
            "skid_name": "PCLA-3 — 136k BPD Mega-FCCU Regenerator & Slide Valve Skid (10 Assets)",
            "default_tag": "REG-301",
            "libraries": {"fcc": fmu_mode, "interlock": "Slide-Valve ΔP", "comp": "Wet Gas Centrifugal"},
            "summary": {
                "asset_count": len(eq),
                "alarm_count": len(alarms),
                "regen_temp_c": regen_c,
                "afterburn_alarm": afterburn,
                "relief_mscfh": relief,
            },
            "controls": {
                "air_blower_pct": self.air_blower_pct,
                "slide_valve_pct": self.slide_valve_pct,
                "afterburn_fault": self.afterburn_fault,
            },
            "controls_schema": [
                {"key": "air_blower_pct", "label": "MAB-301 Main Air Blower", "type": "range", "min": 50, "max": 105, "step": 2, "unit": "%"},
                {"key": "slide_valve_pct", "label": "SLV-301 Cat Slide Valve", "type": "range", "min": 15, "max": 95, "step": 2, "unit": "%"},
                {"key": "afterburn_fault", "label": "CO Afterburn Fault", "type": "toggle", "on_label": "ACTIVE!", "off_label": "NORMAL"},
            ],
            "quick_faults": [
                {"label": "🔥 Regen Afterburn", "title": "Overdrive MAB-301 & trigger PCLA-3 CO afterburn", "scenario_id": "xom_fccu_afterburn_attack"},
            ],
            "pid_layout": {
                "viewBox": "0 0 680 238",
                "pipes": _build_pipes(pid_nodes, links),
                "labels": [
                    {"x": 16, "y": 82, "text": "VGO from PSLA-7", "color": "#f97316"},
                    {"x": 544, "y": 82, "text": "→ Colonial Gaso", "color": "#10b981", "bold": True},
                ],
                "nodes": pid_nodes,
            },
            "alarms": alarms,
            "equipment": eq,
            "equipment_by_tag": {e["tag"]: e for e in eq},
        }


class Coker2Skid:
    """Baton Rouge Delayed Coker (`COKER-2`, 127.6k BPD) Coke Drums & Foam Radar Skid."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.antifoam_pct: float = 85.0
        self.furnace_cot_c: float = 496.0
        self.foamover_fault: bool = False

    def step(self, online: bool, coker_bpcd: float, fmu_out: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        if fmu_out:
            foam_pct = round(float(fmu_out.get("foam_height_pct", 58.0)), 1)
            foam_alarm = bool(fmu_out.get("foamover_alarm", foam_pct >= 88.0))
            relief = round(float(fmu_out.get("blowdown_relief_mscfh", 0.0)), 1)
            coke_bed = round(float(fmu_out.get("drum_coke_level_pct", 52.0)), 1)
            lcgo_pct = round(float(fmu_out.get("gasoil_yield_pct", 62.0)), 1)
            fmu_mode = fmu_out.get("mode", "Compiled C DelayedCokerDrum.fmu")
        else:
            foam_pct = round(58.0 + max(0.0, 80.0 - self.antifoam_pct) * 0.45 + (34.0 if self.foamover_fault else 0.0), 1)
            foam_alarm = foam_pct >= 88.0
            relief = round(74.0 if foam_alarm else 0.0, 1)
            coke_bed, lcgo_pct = 52.0, 62.0
            fmu_mode = "Coke Drum Foam Hydraulics"

        eq: List[Dict[str, Any]] = [
            {"tag": "P-201", "name": "Vacuum Resid Charge Pump", "dexpi_class": "Pump", "status": "RUN" if online else "STOP", "primary": f"{coker_bpcd / 1000:.0f}k BPCD", "alarm": False, "alarm_reason": "", "metrics": {"bpcd": round(coker_bpcd, 0)}},
            {"tag": "H-201", "name": "Delayed Coker Heater", "dexpi_class": "Furnace", "status": "HI-COT" if self.furnace_cot_c > 508 else "RUN", "primary": f"COT {self.furnace_cot_c:.0f}°C", "alarm": self.furnace_cot_c > 508, "alarm_reason": "Coker furnace coil outlet > 508°C" if self.furnace_cot_c > 508 else "", "metrics": {"cot_c": round(self.furnace_cot_c, 1)}},
            {"tag": "SWV-201", "name": "4-Way Drum Switch Valve", "dexpi_class": "Valve", "status": "RUN", "primary": "To D-201A", "alarm": False, "alarm_reason": "", "metrics": {"active_drum": "D-201A"}},
            {"tag": "D-201A", "name": "Coke Drum A (C FMU)", "dexpi_class": "Vessel", "status": "FOAMOVER!" if foam_alarm else "RUN", "primary": f"Foam {foam_pct}% · Bed {coke_bed}%", "alarm": foam_alarm, "alarm_reason": f"Coke Drum D-201A foamover ({foam_pct}% >= 88%)!" if foam_alarm else "", "metrics": {"foam_pct": foam_pct, "bed_pct": coke_bed, "trip_pct": 88.0, "lcgo_yield_pct": lcgo_pct, "solver": fmu_mode}},
            {"tag": "D-201B", "name": "Coke Drum B (Decoking)", "dexpi_class": "Vessel", "status": "RUN", "primary": "Quench/Cut", "alarm": False, "alarm_reason": "", "metrics": {"cycle": "Quench/Cut"}},
            {"tag": "LT-201", "name": "Neutron Foam Level Radar", "dexpi_class": "Sensor", "status": "HI-HI!" if foam_alarm else "RUN", "primary": f"{foam_pct}% Lvl", "alarm": foam_alarm, "alarm_reason": f"Neutron foam radar alarm ({foam_pct}%)" if foam_alarm else "", "metrics": {"level_pct": foam_pct}},
            {"tag": "FV-202", "name": "Silicone Antifoam Injection", "dexpi_class": "ControlValve", "status": "STARVED!" if self.antifoam_pct < 30 else "RUN", "primary": f"Dose {self.antifoam_pct:.0f}%", "alarm": self.antifoam_pct < 30, "alarm_reason": f"Silicone antifoam injection cut to {self.antifoam_pct:.0f}%!" if self.antifoam_pct < 30 else "", "metrics": {"dose_pct": round(self.antifoam_pct, 1)}},
            {"tag": "T-201", "name": "Coker Combination Tower", "dexpi_class": "Column", "status": "RUN" if online else "STOP", "primary": f"{coker_bpcd * 0.62 / 1000:.0f}k LCGO", "alarm": False, "alarm_reason": "", "metrics": {"gasoil_bpcd": round(coker_bpcd * 0.62, 0)}},
            {"tag": "K-201", "name": "Coker Wet Gas Compressor", "dexpi_class": "Compressor", "status": "RUN" if online else "STOP", "primary": "CR 3.5:1", "alarm": False, "alarm_reason": "", "metrics": {"ratio": 3.5}},
            {"tag": "PSV-201", "name": "Blowdown Flare Relief", "dexpi_class": "SafetyValve", "status": "RELIEVING" if foam_alarm else "SEATED", "primary": f"{relief} MSCFH" if foam_alarm else "ARMED", "alarm": foam_alarm, "alarm_reason": f"Blowdown relief venting sour H2S/VOC ({relief} MSCFH)!" if foam_alarm else "", "metrics": {"relief_mscfh": relief}},
        ]
        pid_nodes = [
            {"tag": "P-201", "x": 14, "y": 96, "w": 96, "h": 44, "sub": "Resid Pump"},
            {"tag": "H-201", "x": 122, "y": 96, "w": 98, "h": 44, "sub": "Coker Heater"},
            {"tag": "SWV-201", "x": 232, "y": 96, "w": 92, "h": 44, "sub": "4-Way Valve"},
            {"tag": "D-201A", "x": 336, "y": 82, "w": 102, "h": 44, "sub": "Coke Drum A"},
            {"tag": "D-201B", "x": 336, "y": 166, "w": 102, "h": 44, "sub": "Coke Drum B"},
            {"tag": "T-201", "x": 452, "y": 96, "w": 102, "h": 44, "sub": "Combo Tower"},
            {"tag": "K-201", "x": 566, "y": 96, "w": 98, "h": 44, "sub": "Wet Gas Comp"},
            {"tag": "LT-201", "x": 212, "y": 14, "w": 104, "h": 42, "sub": "Foam Radar"},
            {"tag": "PSV-201", "x": 336, "y": 14, "w": 102, "h": 42, "sub": "Blowdown PSV"},
            {"tag": "FV-202", "x": 456, "y": 14, "w": 108, "h": 42, "sub": "Antifoam Dose"},
        ]
        links = [
            ("P-201", "H-201", "#eab308", ""), ("H-201", "SWV-201", "#f97316", ""),
            ("SWV-201", "D-201A", "#f97316", ""), ("SWV-201", "D-201B", "#64748b", "4 3"),
            ("D-201A", "T-201", "#22d3ee", ""), ("T-201", "K-201", "#22d3ee", ""),
            ("FV-202", "D-201A", "#a855f7", "4 3"), ("D-201A", "PSV-201", "#ef4444", "4 3"),
            ("LT-201", "D-201A", "#94a3b8", "3 3"),
        ]
        alarms = [{"tag": e["tag"], "reason": e["alarm_reason"]} for e in eq if e["alarm"]]
        return {
            "unit_id": "COKER-2",
            "short_name": "COKER-2",
            "skid_name": "COKER-2 — 127.6k BPD Delayed Coker & Foam Radar Skid (10 Assets)",
            "default_tag": "D-201A",
            "libraries": {"hydraulics": fmu_mode, "dosing": "Silicone Antifoam", "relief": "Blowdown Flare"},
            "summary": {
                "asset_count": len(eq),
                "alarm_count": len(alarms),
                "foam_pct": foam_pct,
                "foamover_alarm": foam_alarm,
                "relief_mscfh": relief,
            },
            "controls": {
                "antifoam_pct": self.antifoam_pct,
                "furnace_cot_c": self.furnace_cot_c,
                "foamover_fault": self.foamover_fault,
            },
            "controls_schema": [
                {"key": "antifoam_pct", "label": "FV-202 Antifoam Dose", "type": "range", "min": 0, "max": 100, "step": 5, "unit": "%"},
                {"key": "furnace_cot_c", "label": "H-201 Furnace COT", "type": "range", "min": 480, "max": 518, "step": 2, "unit": "°C"},
                {"key": "foamover_fault", "label": "Drum Foamover Fault", "type": "toggle", "on_label": "ACTIVE!", "off_label": "NORMAL"},
            ],
            "quick_faults": [
                {"label": "🫧 Drum Foamover", "title": "Cut antifoam to 5% & trigger Coke Drum A foamover", "scenario_id": "xom_coker_foamover_attack"},
            ],
            "pid_layout": {
                "viewBox": "0 0 680 238",
                "pipes": _build_pipes(pid_nodes, links),
                "labels": [
                    {"x": 16, "y": 84, "text": "Vacuum Resid", "color": "#eab308"},
                    {"x": 544, "y": 84, "text": "→ Gasoil & Gas", "color": "#22d3ee", "bold": True},
                ],
                "nodes": pid_nodes,
            },
            "alarms": alarms,
            "equipment": eq,
            "equipment_by_tag": {e["tag"]: e for e in eq},
        }


class ExxonSkidManager:
    SKID_ORDER = ["PSLA-7", "PCLA-3", "COKER-2"]

    def __init__(self):
        self.psla7 = PSLA7Skid()
        self.pcla3 = PCLA3Skid()
        self.coker2 = Coker2Skid()
        self.last_snapshots: Dict[str, Dict[str, Any]] = {}

    def reset_all(self):
        self.psla7.reset()
        self.pcla3.reset()
        self.coker2.reset()

    def step_all(
        self,
        offline_units: Set[str],
        unit_flows_bpcd: Dict[str, float],
        fmu_psla7: Dict[str, Any],
        fmu_pcla3: Optional[Dict[str, Any]] = None,
        fmu_coker2: Optional[Dict[str, Any]] = None,
    ):
        self.last_snapshots = {
            "PSLA-7": self.psla7.step("PSLA-7" not in offline_units, fmu_psla7),
            "PCLA-3": self.pcla3.step("PCLA-3" not in offline_units, float(unit_flows_bpcd.get("PCLA-3", 136000.0)), fmu_out=fmu_pcla3),
            "COKER-2": self.coker2.step("COKER-2" not in offline_units, float(unit_flows_bpcd.get("COKER-2", 127000.0)), fmu_out=fmu_coker2),
        }

    def total_relief_flare_mscfh(self) -> float:
        return sum(float((s.get("summary") or {}).get("relief_mscfh", 0.0)) for s in self.last_snapshots.values())

    def apply_patch(self, unit_id: str, patch: Dict[str, Any]) -> bool:
        uid = unit_id.strip().upper()
        if patch.get("reset"):
            if uid == "PSLA-7": self.psla7.reset(); return True
            if uid == "PCLA-3": self.pcla3.reset(); return True
            if uid == "COKER-2": self.coker2.reset(); return True
        target = {"PSLA-7": self.psla7, "PCLA-3": self.pcla3, "COKER-2": self.coker2}.get(uid)
        if not target:
            return False
        for k, v in patch.items():
            if hasattr(target, k):
                setattr(target, k, v)
        return True
