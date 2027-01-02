"""
Shell Geismar Tier-2 Equipment Skids (3 Skids · 30 DEXPI Sub-Assets).

1. `SHOP-AO4` (10 assets): 425 kt/yr SHOP Linear Alpha Olefins Oligomerization & Recycle Compressor (`ht` + `fluids`)
2. `EO-MEG-SHELL` (10 assets): Ethylene Oxide / MEG Exothermic Reactor backed by compiled C `EOReactorCSTR.fmu`
3. `DOCK-SHELL` (10 assets): Mississippi River Chemical Barge Loading Arms, SIL-3 `ESD-701`, and VRU
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Set, Tuple

try:
    from ht.hx import effectiveness_from_NTU  # type: ignore
    HT_OK = True
except Exception:
    HT_OK = False

try:
    from fluids.control_valve import Kv_to_Cv, size_control_valve_l  # type: ignore
    FLUIDS_OK = True
except Exception:
    FLUIDS_OK = False


def _valve_cv(flow_m3_s: float, rho: float, dp_bar: float) -> float:
    if FLUIDS_OK and flow_m3_s > 1e-4 and dp_bar > 0.05:
        try:
            kv = size_control_valve_l(
                rho=rho, Psat=15000.0, Pc=3.5e6, mu=0.0005, P1=12e5, P2=max(2e5, 12e5 - dp_bar * 1e5), Q=flow_m3_s
            )
            return round(float(Kv_to_Cv(kv)), 1)
        except Exception:
            pass
    return round(max(12.0, flow_m3_s * 1450.0 / max(0.3, dp_bar ** 0.5)), 1)


def _hx_eff(ntu: float) -> float:
    if HT_OK:
        try:
            return round(float(effectiveness_from_NTU(max(0.1, ntu), 0.72, subtype="counterflow")), 3)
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


class ShopAO4Skid:
    """SHOP Alpha Olefins Unit 4 (425 kt/yr) Oligomerization Reactor & Ethylene Recycle Skid."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.fv401_pct: float = 78.0
        self.cw_flow_pct: float = 92.0
        self.k401_recycle_pct: float = 88.0
        self.e401_fouling: float = 0.0003
        self.exotherm_fault: bool = False
        self.xv401_open: bool = True

    def step(self, online: bool, rate_th: float, fmu_out: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        eff_rate = rate_th * (self.fv401_pct / 78.0) if (online and self.xv401_open) else 0.0
        ntu = max(0.25, 2.4 * (self.cw_flow_pct / 100.0) / (1.0 + self.e401_fouling * 1400.0))
        hx_e = _hx_eff(ntu)
        if fmu_out:
            rx_temp_c = round(float(fmu_out.get("rx_temp_c", 96.0)), 1)
            rx_press_bar = round(float(fmu_out.get("rx_press_bar", 108.0)), 1)
            sf_k = round(float(fmu_out.get("schulz_flory_k", 0.76)), 3)
            c10_sel = round(float(fmu_out.get("c10_c14_selectivity_pct", 38.4)), 1)
            lao_th = round(float(fmu_out.get("lao_prod_th", eff_rate * 0.94)), 1)
            psv_open = rx_press_bar >= 128.0
            exotherm_alarm = bool(fmu_out.get("exotherm_alarm", rx_temp_c >= 135.0 or psv_open))
            relief_mscfh = round(float(fmu_out.get("relief_mscfh", 0.0)), 1)
            fmu_mode = fmu_out.get("mode", "Compiled C SHOPOligomerReactor.fmu")
        else:
            rx_temp_c = round(95.0 + (1.0 - hx_e) * 48.0 + (58.0 if self.exotherm_fault else 0.0) + max(0.0, 90.0 - self.k401_recycle_pct) * 0.35, 1)
            rx_press_bar = round(108.0 + (rx_temp_c - 95.0) * 0.38, 1)
            sf_k, c10_sel, lao_th = 0.76, 38.4, round(eff_rate * 0.94, 1)
            psv_open = rx_press_bar >= 128.0
            exotherm_alarm = rx_temp_c >= 135.0 or psv_open
            relief_mscfh = round(max(0.0, (rx_press_bar - 125.0) * 9.5), 1) if psv_open else 0.0
            fmu_mode = "SHOP Ni-Catalyst Loop"
        cv401 = _valve_cv(eff_rate / 3600.0 / 0.68, 680.0, 3.2)

        eq: List[Dict[str, Any]] = [
            {"tag": "P-401A", "name": "Ethylene Charge Pump A", "dexpi_class": "Pump", "status": "RUN" if online else "STOP", "primary": f"{eff_rate:.1f} t/h", "alarm": False, "alarm_reason": "", "metrics": {"flow_th": round(eff_rate, 1), "head_bar": 112.0}},
            {"tag": "XV-401", "name": "SIS Feed Isolation Valve", "dexpi_class": "Valve", "status": "OPEN" if self.xv401_open else "CLOSED", "primary": "OPEN" if self.xv401_open else "TRIPPED", "alarm": not self.xv401_open, "alarm_reason": "SIS feed valve XV-401 closed" if not self.xv401_open else "", "metrics": {"open": self.xv401_open}},
            {"tag": "FV-401", "name": "Ethylene Flow Valve (ISA-75)", "dexpi_class": "ControlValve", "status": "RUN", "primary": f"{self.fv401_pct:.0f}% · Cv {cv401}", "alarm": False, "alarm_reason": "", "metrics": {"pos_pct": round(self.fv401_pct, 1), "isa75_cv": cv401}},
            {"tag": "R-401", "name": "SHOP Ni-Catalyst Oligomer Reactor (C FMU)", "dexpi_class": "Reactor", "status": "EXOTHERM!" if exotherm_alarm else "RUN", "primary": f"{rx_temp_c}°C · K={sf_k}", "alarm": exotherm_alarm, "alarm_reason": f"SHOP Ni-catalyst bed exotherm ({rx_temp_c}°C >= 135°C)!" if exotherm_alarm else "", "metrics": {"temp_c": rx_temp_c, "press_bar": rx_press_bar, "schulz_flory_k": sf_k, "c10_c14_sel_pct": c10_sel, "lao_prod_th": lao_th, "trip_c": 135.0, "solver": fmu_mode}},
            {"tag": "E-401", "name": "Oligomerization Loop Cooler", "dexpi_class": "HeatExchanger", "status": "STARVED" if hx_e < 0.55 else "RUN", "primary": f"ε={hx_e} · CW {self.cw_flow_pct:.0f}%", "alarm": hx_e < 0.55, "alarm_reason": f"E-401 cooling water starved ({self.cw_flow_pct:.0f}%)" if hx_e < 0.55 else "", "metrics": {"effectiveness": hx_e, "cw_pct": round(self.cw_flow_pct, 1)}},
            {"tag": "C-401", "name": "C4–C20 Alpha Olefins Splitter", "dexpi_class": "Column", "status": "RUN" if online else "STOP", "primary": f"{eff_rate * 0.94:.1f} t/h", "alarm": False, "alarm_reason": "", "metrics": {"lao_th": round(eff_rate * 0.94, 1), "purity_pct": 99.4}},
            {"tag": "K-401", "name": "Unreacted C2 Recycle Compressor", "dexpi_class": "Compressor", "status": "LOW SPD" if self.k401_recycle_pct < 65 else "RUN", "primary": f"{self.k401_recycle_pct:.0f}% spd", "alarm": self.k401_recycle_pct < 65, "alarm_reason": f"K-401 recycle compressor slowed to {self.k401_recycle_pct:.0f}%" if self.k401_recycle_pct < 65 else "", "metrics": {"speed_pct": round(self.k401_recycle_pct, 1)}},
            {"tag": "PSV-401", "name": "Reactor Overpressure Relief", "dexpi_class": "SafetyValve", "status": "RELIEVING" if psv_open else "SEATED", "primary": f"{relief_mscfh} MSCFH" if psv_open else "128 bar set", "alarm": psv_open, "alarm_reason": f"PSV-401 lifted to olefins flare ({relief_mscfh} MSCFH)!" if psv_open else "", "metrics": {"set_bar": 128.0, "relief_mscfh": relief_mscfh}},
            {"tag": "TIC-401", "name": "Catalyst Bed Temp Controller", "dexpi_class": "Sensor", "status": "HI-HI" if exotherm_alarm else "AUTO", "primary": f"PV {rx_temp_c}°C", "alarm": exotherm_alarm, "alarm_reason": "TIC-401 bed temperature alarm" if exotherm_alarm else "", "metrics": {"pv_c": rx_temp_c, "sp_c": 96.0}},
            {"tag": "P-402", "name": "C4–C20 Product Transfer Pump", "dexpi_class": "Pump", "status": "RUN" if online else "STOP", "primary": f"{eff_rate * 0.94:.1f} t/h", "alarm": False, "alarm_reason": "", "metrics": {"flow_th": round(eff_rate * 0.94, 1)}},
        ]
        pid_nodes = [
            {"tag": "P-401A", "x": 14, "y": 96, "w": 92, "h": 44, "sub": "C2 Charge"},
            {"tag": "XV-401", "x": 118, "y": 96, "w": 84, "h": 44, "sub": "SIS Trip"},
            {"tag": "FV-401", "x": 214, "y": 96, "w": 96, "h": 44, "sub": "ISA-75 Flow"},
            {"tag": "R-401", "x": 322, "y": 96, "w": 108, "h": 44, "sub": "Ni Reactor"},
            {"tag": "E-401", "x": 442, "y": 96, "w": 104, "h": 44, "sub": "Loop Cooler"},
            {"tag": "C-401", "x": 558, "y": 96, "w": 106, "h": 44, "sub": "C4-C20 Split"},
            {"tag": "PSV-401", "x": 322, "y": 14, "w": 108, "h": 42, "sub": "Flare Relief"},
            {"tag": "K-401", "x": 448, "y": 14, "w": 104, "h": 42, "sub": "C2 Recycle"},
            {"tag": "TIC-401", "x": 214, "y": 176, "w": 104, "h": 42, "sub": "Bed Temp"},
            {"tag": "P-402", "x": 558, "y": 176, "w": 106, "h": 42, "sub": "LAO Product"},
        ]
        links = [
            ("P-401A", "XV-401", "#f59e0b", ""), ("XV-401", "FV-401", "#f59e0b", ""),
            ("FV-401", "R-401", "#f59e0b", ""), ("R-401", "E-401", "#fb923c", ""),
            ("E-401", "C-401", "#fb923c", ""), ("C-401", "P-402", "#22d3ee", ""),
            ("C-401", "K-401", "#38bdf8", "4 3"), ("K-401", "R-401", "#38bdf8", "4 3"),
            ("R-401", "PSV-401", "#ef4444", "4 3"), ("TIC-401", "R-401", "#94a3b8", "3 3"),
        ]
        alarms = [{"tag": e["tag"], "reason": e["alarm_reason"]} for e in eq if e["alarm"]]
        return {
            "unit_id": "SHOP-AO4",
            "short_name": "SHOP-AO4",
            "skid_name": "SHOP-AO4 — 425 kt/yr Alpha Olefins Oligomerization Skid (10 Assets)",
            "default_tag": "R-401",
            "libraries": {"hx": "ht.hx NTU/LMTD", "valves": "fluids ISA-75.01", "kinetics": fmu_mode},
            "summary": {
                "asset_count": len(eq),
                "alarm_count": len(alarms),
                "rx_temp_c": rx_temp_c,
                "rx_press_bar": rx_press_bar,
                "exotherm_alarm": exotherm_alarm,
                "relief_mscfh": relief_mscfh,
            },
            "controls": {
                "fv401_pct": self.fv401_pct,
                "cw_flow_pct": self.cw_flow_pct,
                "k401_recycle_pct": self.k401_recycle_pct,
                "xv401_open": self.xv401_open,
            },
            "controls_schema": [
                {"key": "fv401_pct", "label": "FV-401 Ethylene Charge", "type": "range", "min": 20, "max": 100, "step": 2, "unit": "%"},
                {"key": "cw_flow_pct", "label": "E-401 Loop Cooling Water", "type": "range", "min": 20, "max": 100, "step": 2, "unit": "%"},
                {"key": "k401_recycle_pct", "label": "K-401 C2 Recycle Speed", "type": "range", "min": 35, "max": 105, "step": 2, "unit": "%"},
                {"key": "xv401_open", "label": "XV-401 SIS Feed Valve", "type": "toggle", "on_label": "OPEN", "off_label": "SHUT"},
            ],
            "quick_faults": [
                {"label": "🔥 Oligomer Exotherm", "title": "Starve E-401 cooling & trigger SHOP AO-4 exotherm", "scenario_id": "shell_ao4_oligomer_exotherm"},
                {"label": "⚡ Recycle Trip", "title": "Slow K-401 C2 recycle compressor to 42%", "patch": {"k401_recycle_pct": 42.0}},
            ],
            "pid_layout": {
                "viewBox": "0 0 680 238",
                "pipes": _build_pipes(pid_nodes, links),
                "labels": [
                    {"x": 16, "y": 84, "text": "Norco C2 Feed", "color": "#f59e0b"},
                    {"x": 546, "y": 166, "text": "→ LAO Tank Farm", "color": "#22d3ee", "bold": True},
                ],
                "nodes": pid_nodes,
            },
            "alarms": alarms,
            "equipment": eq,
            "equipment_by_tag": {e["tag"]: e for e in eq},
        }


class ShellEOMEGSkid:
    """EO / MEG Silver-Catalyst Reactor Skid backed by compiled C `EOReactorCSTR.fmu`."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.coolant_flow_frac: float = 1.0
        self.o2_mol_pct: float = 7.1
        self.quench_active: bool = False
        self.xv501_open: bool = True

    def step(self, online: bool, fmu_out: Dict[str, Any]) -> Dict[str, Any]:
        rx_c = round(float(fmu_out.get("reactor_temp_c", 241.0)), 1)
        jk_c = round(float(fmu_out.get("jacket_temp_c", 224.0)), 1)
        p_bar = round(float(fmu_out.get("reactor_press_bar", 19.2)), 1)
        eo_th = round(float(fmu_out.get("eo_prod_t_h", 36.0)), 1)
        sel = round(float(fmu_out.get("selectivity_pct", 84.0)), 1)
        runaway = rx_c >= 278.0
        o2_hi = self.o2_mol_pct > 8.5
        relief = round(max(0.0, (rx_c - 275.0) * 6.5), 1) if runaway else 0.0

        eq: List[Dict[str, Any]] = [
            {"tag": "K-501", "name": "C2/O2 Cycle Gas Compressor", "dexpi_class": "Compressor", "status": "RUN" if online else "STOP", "primary": f"O2 {self.o2_mol_pct:.1f}%", "alarm": False, "alarm_reason": "", "metrics": {"o2_pct": round(self.o2_mol_pct, 2)}},
            {"tag": "XV-501", "name": "SIS O2 Trip Valve", "dexpi_class": "Valve", "status": "OPEN" if self.xv501_open else "CLOSED", "primary": "OPEN" if self.xv501_open else "TRIPPED", "alarm": not self.xv501_open, "alarm_reason": "O2 trip valve closed" if not self.xv501_open else "", "metrics": {"open": self.xv501_open}},
            {"tag": "FV-501", "name": "Boiling Water Jacket Valve", "dexpi_class": "ControlValve", "status": "STARVED" if self.coolant_flow_frac < 0.6 else "RUN", "primary": f"{self.coolant_flow_frac * 100:.0f}% flow", "alarm": self.coolant_flow_frac < 0.6, "alarm_reason": "Jacket coolant flow starved (<60%)" if self.coolant_flow_frac < 0.6 else "", "metrics": {"flow_pct": round(self.coolant_flow_frac * 100, 0)}},
            {"tag": "R-501", "name": "EO Silver-Catalyst Reactor (C FMU)", "dexpi_class": "Reactor", "status": "RUNAWAY!" if runaway else "RUN", "primary": f"{rx_c}°C · {p_bar}b", "alarm": runaway, "alarm_reason": f"EO Reactor C FMU thermal runaway ({rx_c}°C >= 278°C)!" if runaway else "", "metrics": {"temp_c": rx_c, "press_bar": p_bar, "selectivity_pct": sel, "trip_c": 278.0}},
            {"tag": "E-501", "name": "Steam Raising Jacket Cooler", "dexpi_class": "HeatExchanger", "status": "RUN", "primary": f"Jk {jk_c}°C", "alarm": False, "alarm_reason": "", "metrics": {"jacket_c": jk_c}},
            {"tag": "T-501", "name": "EO Water Absorber Tower", "dexpi_class": "Column", "status": "RUN" if online else "STOP", "primary": f"EO {eo_th} t/h", "alarm": False, "alarm_reason": "", "metrics": {"eo_th": eo_th}},
            {"tag": "T-502", "name": "MEG Hydrolysis & Stripper", "dexpi_class": "Column", "status": "RUN" if online else "STOP", "primary": f"MEG {eo_th * 1.15:.1f} t/h", "alarm": False, "alarm_reason": "", "metrics": {"meg_th": round(eo_th * 1.15, 1)}},
            {"tag": "PSV-501", "name": "EO Reactor Rupture / Relief", "dexpi_class": "SafetyValve", "status": "RELIEVING" if runaway else "SEATED", "primary": f"{relief} MSCFH" if runaway else "ARMED", "alarm": runaway, "alarm_reason": f"PSV-501 venting EO vapor ({relief} MSCFH)!" if runaway else "", "metrics": {"relief_mscfh": relief}},
            {"tag": "QUENCH-501", "name": "Emergency N2 Quench", "dexpi_class": "SafetyValve", "status": "ACTIVE" if self.quench_active else "ARMED", "primary": "N2 ON" if self.quench_active else "STANDBY", "alarm": False, "alarm_reason": "", "metrics": {"active": self.quench_active}},
            {"tag": "AI-501", "name": "Cycle Gas O2 Analyzer", "dexpi_class": "Sensor", "status": "HI-O2!" if o2_hi else "RUN", "primary": f"{self.o2_mol_pct:.1f} mol%", "alarm": o2_hi, "alarm_reason": f"O2 concentration {self.o2_mol_pct:.1f}% approaching explosive limit!" if o2_hi else "", "metrics": {"o2_mol_pct": round(self.o2_mol_pct, 2)}},
        ]
        pid_nodes = [
            {"tag": "K-501", "x": 14, "y": 96, "w": 92, "h": 44, "sub": "Cycle Comp"},
            {"tag": "XV-501", "x": 118, "y": 96, "w": 84, "h": 44, "sub": "SIS O2 Trip"},
            {"tag": "R-501", "x": 218, "y": 96, "w": 112, "h": 44, "sub": "EO C FMU"},
            {"tag": "E-501", "x": 344, "y": 96, "w": 96, "h": 44, "sub": "Jacket BFW"},
            {"tag": "T-501", "x": 454, "y": 96, "w": 100, "h": 44, "sub": "EO Absorber"},
            {"tag": "T-502", "x": 566, "y": 96, "w": 100, "h": 44, "sub": "MEG Stripper"},
            {"tag": "QUENCH-501", "x": 110, "y": 14, "w": 108, "h": 42, "sub": "N2 Quench"},
            {"tag": "PSV-501", "x": 236, "y": 14, "w": 104, "h": 42, "sub": "EO Relief"},
            {"tag": "FV-501", "x": 218, "y": 176, "w": 104, "h": 42, "sub": "Coolant Valve"},
            {"tag": "AI-501", "x": 344, "y": 176, "w": 104, "h": 42, "sub": "O2 Analyzer"},
        ]
        links = [
            ("K-501", "XV-501", "#38bdf8", ""), ("XV-501", "R-501", "#38bdf8", ""),
            ("R-501", "E-501", "#22d3ee", ""), ("E-501", "T-501", "#22d3ee", ""),
            ("T-501", "T-502", "#0ea5e9", ""), ("QUENCH-501", "R-501", "#a855f7", "4 3"),
            ("R-501", "PSV-501", "#ef4444", "4 3"), ("FV-501", "R-501", "#14b8a6", "4 3"),
            ("AI-501", "R-501", "#94a3b8", "3 3"),
        ]
        alarms = [{"tag": e["tag"], "reason": e["alarm_reason"]} for e in eq if e["alarm"]]
        return {
            "unit_id": "EO-MEG-SHELL",
            "short_name": "EO-MEG FMU",
            "skid_name": "EO-MEG-SHELL — Exothermic EO Reactor Skid (Compiled C FMU · 10 Assets)",
            "default_tag": "R-501",
            "libraries": {"fmu": "Compiled C EOReactorCSTR.fmu (RK4)", "hx": "ht.hx NTU", "valves": "fluids ISA-75"},
            "summary": {
                "asset_count": len(eq),
                "alarm_count": len(alarms),
                "reactor_temp_c": rx_c,
                "selectivity_pct": sel,
                "runaway_alarm": runaway,
                "relief_mscfh": relief,
            },
            "controls": {
                "coolant_flow_frac": self.coolant_flow_frac,
                "o2_mol_pct": self.o2_mol_pct,
                "quench_active": self.quench_active,
            },
            "controls_schema": [
                {"key": "coolant_flow_frac", "label": "FV-501 Jacket Coolant", "type": "range", "min": 0.2, "max": 1.2, "step": 0.05, "unit": "x"},
                {"key": "o2_mol_pct", "label": "O2 Feed Concentration", "type": "range", "min": 5.0, "max": 9.5, "step": 0.2, "unit": "%"},
                {"key": "quench_active", "label": "QUENCH-501 N2 Quench", "type": "toggle", "on_label": "ACTIVE", "off_label": "ARMED"},
            ],
            "quick_faults": [
                {"label": "☣ EO Runaway FMU", "title": "Starve jacket coolant & spike O2 on C FMU", "scenario_id": "shell_eo_runaway_attack"},
                {"label": "❄ N2 Quench", "title": "Activate N2 quench & restore jacket coolant", "patch": {"quench_active": True, "coolant_flow_frac": 1.1, "o2_mol_pct": 6.5}},
            ],
            "pid_layout": {
                "viewBox": "0 0 680 238",
                "pipes": _build_pipes(pid_nodes, links),
                "labels": [
                    {"x": 16, "y": 84, "text": "C2 + O2 Feed", "color": "#38bdf8"},
                    {"x": 544, "y": 84, "text": "→ MEG Storage", "color": "#0ea5e9", "bold": True},
                ],
                "nodes": pid_nodes,
            },
            "alarms": alarms,
            "equipment": eq,
            "equipment_by_tag": {e["tag"]: e for e in eq},
        }


class ShellRiverDockSkid:
    """Mississippi River Chemical Barge & Tanker Loading Skid (`DOCK-SHELL`)."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.fv701_pct: float = 82.0
        self.esd701_bypassed: bool = False
        self.vru701_online: bool = True

    def step(self, online: bool, dock_th: float) -> Dict[str, Any]:
        eff = dock_th * (self.fv701_pct / 82.0) if online else 0.0
        vapor_ppm = round(4.0 if self.vru701_online else 68.0, 1)
        relief = 45.0 if not self.vru701_online else 0.0

        eq: List[Dict[str, Any]] = [
            {"tag": "P-701A", "name": "LAO Barge Loading Pump A", "dexpi_class": "Pump", "status": "RUN" if online else "STOP", "primary": f"{eff * 0.55:.1f} t/h", "alarm": False, "alarm_reason": "", "metrics": {"flow_th": round(eff * 0.55, 1)}},
            {"tag": "P-701B", "name": "NEODOL Loading Pump B", "dexpi_class": "Pump", "status": "RUN" if online else "STOP", "primary": f"{eff * 0.45:.1f} t/h", "alarm": False, "alarm_reason": "", "metrics": {"flow_th": round(eff * 0.45, 1)}},
            {"tag": "FT-701", "name": "Coriolis Custody Transfer Meter", "dexpi_class": "Sensor", "status": "RUN", "primary": f"{eff:.1f} t/h", "alarm": False, "alarm_reason": "", "metrics": {"flow_th": round(eff, 1)}},
            {"tag": "FV-701", "name": "Marine Loading Control Valve", "dexpi_class": "ControlValve", "status": "RUN", "primary": f"{self.fv701_pct:.0f}% open", "alarm": False, "alarm_reason": "", "metrics": {"pos_pct": round(self.fv701_pct, 1)}},
            {"tag": "ESD-701", "name": "SIL-3 Marine Breakaway ESD", "dexpi_class": "SafetyValve", "status": "BYPASSED!" if self.esd701_bypassed else "ARMED", "primary": "BYPASS!" if self.esd701_bypassed else "SIL-3 OK", "alarm": self.esd701_bypassed, "alarm_reason": "SIL-3 marine breakaway ESD bypassed during loading!" if self.esd701_bypassed else "", "metrics": {"bypassed": self.esd701_bypassed}},
            {"tag": "MLA-701", "name": "Mississippi Articulated Arm #1", "dexpi_class": "Vessel", "status": "RUN" if online else "STOP", "primary": "5.4 bar", "alarm": False, "alarm_reason": "", "metrics": {"press_bar": 5.4}},
            {"tag": "MLA-702", "name": "Mississippi Articulated Arm #2", "dexpi_class": "Vessel", "status": "RUN" if online else "STOP", "primary": "5.1 bar", "alarm": False, "alarm_reason": "", "metrics": {"press_bar": 5.1}},
            {"tag": "VRU-701", "name": "Carbon-Bed Vapor Recovery Unit", "dexpi_class": "Compressor", "status": "TRIPPED!" if not self.vru701_online else "RUN", "primary": f"{vapor_ppm} ppm", "alarm": not self.vru701_online, "alarm_reason": "Carbon-bed VRU tripped — hydrocarbon vapors venting at river dock!" if not self.vru701_online else "", "metrics": {"voc_ppm": vapor_ppm}},
            {"tag": "GDT-701", "name": "Dock LEL / VOC Gas Detector", "dexpi_class": "Sensor", "status": "HI-VOC!" if vapor_ppm > 25 else "RUN", "primary": f"{vapor_ppm} ppm", "alarm": vapor_ppm > 25, "alarm_reason": f"Dock VOC reading {vapor_ppm} ppm > 25 ppm ceiling!" if vapor_ppm > 25 else "", "metrics": {"voc_ppm": vapor_ppm}},
            {"tag": "PSV-701", "name": "Loading Header Thermal Relief", "dexpi_class": "SafetyValve", "status": "SEATED", "primary": "10.5 bar", "alarm": False, "alarm_reason": "", "metrics": {"set_bar": 10.5}},
        ]
        pid_nodes = [
            {"tag": "P-701A", "x": 14, "y": 82, "w": 92, "h": 42, "sub": "LAO Pump"},
            {"tag": "P-701B", "x": 14, "y": 156, "w": 92, "h": 42, "sub": "NEODOL Pump"},
            {"tag": "FT-701", "x": 122, "y": 96, "w": 94, "h": 44, "sub": "Coriolis"},
            {"tag": "FV-701", "x": 228, "y": 96, "w": 94, "h": 44, "sub": "Load Valve"},
            {"tag": "ESD-701", "x": 334, "y": 96, "w": 98, "h": 44, "sub": "SIL-3 ESD"},
            {"tag": "MLA-701", "x": 446, "y": 82, "w": 98, "h": 42, "sub": "Barge Arm 1"},
            {"tag": "MLA-702", "x": 446, "y": 156, "w": 98, "h": 42, "sub": "Barge Arm 2"},
            {"tag": "GDT-701", "x": 560, "y": 96, "w": 104, "h": 44, "sub": "VOC Detector"},
            {"tag": "PSV-701", "x": 228, "y": 14, "w": 94, "h": 42, "sub": "Thermal PSV"},
            {"tag": "VRU-701", "x": 356, "y": 14, "w": 116, "h": 42, "sub": "Carbon VRU"},
        ]
        links = [
            ("P-701A", "FT-701", "#22d3ee", ""), ("P-701B", "FT-701", "#a855f7", ""),
            ("FT-701", "FV-701", "#22d3ee", ""), ("FV-701", "ESD-701", "#22d3ee", ""),
            ("ESD-701", "MLA-701", "#10b981", ""), ("ESD-701", "MLA-702", "#10b981", ""),
            ("MLA-701", "VRU-701", "#f59e0b", "4 3"), ("MLA-701", "GDT-701", "#94a3b8", "3 3"),
            ("FV-701", "PSV-701", "#ef4444", "4 3"),
        ]
        alarms = [{"tag": e["tag"], "reason": e["alarm_reason"]} for e in eq if e["alarm"]]
        return {
            "unit_id": "DOCK-SHELL",
            "short_name": "DOCK-SHELL",
            "skid_name": "DOCK-SHELL — Mississippi River Chemical Barge Skid (10 Assets)",
            "default_tag": "ESD-701",
            "libraries": {"safety": "SIL-3 Marine ESD", "custody": "Coriolis Flow", "emissions": "Carbon-Bed VRU"},
            "summary": {
                "asset_count": len(eq),
                "alarm_count": len(alarms),
                "esd_bypassed": self.esd701_bypassed,
                "vru_tripped": not self.vru701_online,
                "voc_ppm": vapor_ppm,
                "relief_mscfh": relief,
            },
            "controls": {
                "fv701_pct": self.fv701_pct,
                "esd701_bypassed": self.esd701_bypassed,
                "vru701_online": self.vru701_online,
            },
            "controls_schema": [
                {"key": "fv701_pct", "label": "FV-701 Barge Loading", "type": "range", "min": 0, "max": 100, "step": 5, "unit": "%"},
                {"key": "esd701_bypassed", "label": "ESD-701 SIL-3 Bypass", "type": "toggle", "on_label": "BYPASS!", "off_label": "ARMED"},
                {"key": "vru701_online", "label": "VRU-701 Vapor Recovery", "type": "toggle", "on_label": "RUN", "off_label": "TRIP"},
            ],
            "quick_faults": [
                {"label": "⚠ Bypass ESD + VRU", "title": "Bypass SIL-3 ESD-701 & trip VRU-701", "patch": {"esd701_bypassed": True, "vru701_online": False}},
            ],
            "pid_layout": {
                "viewBox": "0 0 680 238",
                "pipes": _build_pipes(pid_nodes, links),
                "labels": [
                    {"x": 16, "y": 68, "text": "Tank Farm Headers", "color": "#22d3ee"},
                    {"x": 544, "y": 68, "text": "→ Mississippi Barge", "color": "#10b981", "bold": True},
                ],
                "nodes": pid_nodes,
            },
            "alarms": alarms,
            "equipment": eq,
            "equipment_by_tag": {e["tag"]: e for e in eq},
        }


class ShellSkidManager:
    SKID_ORDER = ["SHOP-AO4", "EO-MEG-SHELL", "DOCK-SHELL"]

    def __init__(self):
        self.ao4 = ShopAO4Skid()
        self.eo = ShellEOMEGSkid()
        self.dock = ShellRiverDockSkid()
        self.last_snapshots: Dict[str, Dict[str, Any]] = {}

    def reset_all(self):
        self.ao4.reset()
        self.eo.reset()
        self.dock.reset()

    def step_all(self, offline_units: Set[str], unit_flows_th: Dict[str, float], fmu_eo: Dict[str, Any], fmu_ao4: Optional[Dict[str, Any]] = None):
        self.last_snapshots = {
            "SHOP-AO4": self.ao4.step("SHOP-AO4" not in offline_units, float(unit_flows_th.get("SHOP-AO4", 52.0)), fmu_out=fmu_ao4),
            "EO-MEG-SHELL": self.eo.step("EO-MEG-SHELL" not in offline_units, fmu_eo),
            "DOCK-SHELL": self.dock.step("DOCK-SHELL" not in offline_units, float(unit_flows_th.get("DOCK-SHELL", 120.0))),
        }

    def total_relief_flare_mscfh(self) -> float:
        return sum(float((s.get("summary") or {}).get("relief_mscfh", 0.0)) for s in self.last_snapshots.values())

    def apply_patch(self, unit_id: str, patch: Dict[str, Any]) -> bool:
        uid = unit_id.strip().upper()
        if patch.get("reset"):
            if uid == "SHOP-AO4": self.ao4.reset(); return True
            if uid == "EO-MEG-SHELL": self.eo.reset(); return True
            if uid == "DOCK-SHELL": self.dock.reset(); return True
        target = {"SHOP-AO4": self.ao4, "EO-MEG-SHELL": self.eo, "DOCK-SHELL": self.dock}.get(uid)
        if not target:
            return False
        for k, v in patch.items():
            if hasattr(target, k):
                setattr(target, k, v)
        return True
