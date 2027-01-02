"""
Tier-2 Olefins Equipment Skids for Sasol Lake Charles Ethane Cracker (3 Skids · 30 DEXPI Sub-Assets):
  1. `CRACKER-FURN` Radiant Ethane Steam Cracking Furnace Skid (10 assets + live C `EthaneCrackerFurnace.fmu`)
  2. `C2-SPLITTER` Cryogenic C2 Ethylene Splitter & Refrigeration Skid (10 assets)
  3. `LDPE-1` 2,600-Bar High-Pressure LDPE Reactor & Decomp Safety Skid (10 assets)
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Set

from fluids.control_valve import Cv_char_equal_percentage
from ht.hx import effectiveness_from_NTU


def _isa_cv(pos_pct: float, max_cv: float) -> float:
    x = max(0.0, min(1.0, pos_pct / 100.0))
    return max(0.5, float(Cv_char_equal_percentage(x)) * max_cv)


class CrackerFurnaceSkid:
    """CRACKER-FURN Radiant Ethane Steam Cracking Furnaces & TLE Skid (10 DEXPI assets + native C FMU)."""

    UNIT_ID = "CRACKER-FURN"

    def __init__(self):
        self.reset()
        self.last_snapshot: Dict[str, Any] = {}

    def reset(self):
        self.fv1401_steam_ratio: float = 0.35
        self.fv1402_cot_sp_c: float = 845.0
        self.coke_factor: float = 0.12
        self.xv1401_decoke: bool = False

    def step(self, *, online: bool, fmu_cr: Dict[str, Any]) -> Dict[str, Any]:
        cot_c = float(fmu_cr.get("cot_c", 845.0))
        tmt_c = float(fmu_cr.get("tmt_c", 982.0))
        tle_c = float(fmu_cr.get("tle_out_c", 368.0))
        conv = float(fmu_cr.get("conversion_pct", 65.2))
        duty_mw = float(fmu_cr.get("fired_duty_mw", 248.0))
        eth_th = float(fmu_cr.get("ethylene_t_h", 176.0))
        creep_alarm = bool(fmu_cr.get("creep_alarm", False)) or tmt_c >= 1075.0
        low_steam_alarm = online and self.fv1401_steam_ratio < 0.22

        fv1401_cv = round(_isa_cv((self.fv1401_steam_ratio / 0.6) * 100.0, 920.0), 1)
        tle_eps = float(effectiveness_from_NTU(NTU=max(0.5, 4.2 - self.coke_factor * 2.2), Cr=0.58, subtype="counterflow"))
        psv_lifted = online and (tmt_c >= 1095.0 or tle_c >= 445.0)
        relief_mscfh = round(max(0.0, (tmt_c - 1075.0) * 1.9 + max(0.0, tle_c - 430.0) * 1.2), 1) if psv_lifted else 0.0

        eq: List[Dict[str, Any]] = [
            {"tag": "E-1401", "name": "Ethane Feed Convection Preheater", "dexpi_class": "HeatExchanger", "status": "RUN" if online else "IDLE", "primary": "620°C Crossover", "alarm": False, "alarm_reason": "", "metrics": {"crossover_c": 620.0}},
            {"tag": "FV-1401", "name": "Dilution Steam Ratio Valve", "dexpi_class": "ControlValve", "status": "LOW STM" if low_steam_alarm else "OPEN", "primary": f"S/E {self.fv1401_steam_ratio:.2f} · Cv {fv1401_cv}", "alarm": low_steam_alarm, "alarm_reason": f"Dilution steam starved (S/E={self.fv1401_steam_ratio:.2f} < 0.22) — rapid tube coking!" if low_steam_alarm else "", "metrics": {"steam_ratio": self.fv1401_steam_ratio, "isa75_cv": fv1401_cv}},
            {"tag": "FV-1402", "name": "Radiant Fuel-Gas Burner Valve", "dexpi_class": "ControlValve", "status": "OVERFIRE" if self.fv1402_cot_sp_c >= 875.0 else "OPEN", "primary": f"SP {self.fv1402_cot_sp_c:.0f}°C", "alarm": self.fv1402_cot_sp_c >= 880.0, "alarm_reason": f"COT setpoint over-fired to {self.fv1402_cot_sp_c:.0f}°C!" if self.fv1402_cot_sp_c >= 880.0 else "", "metrics": {"cot_sp_c": self.fv1402_cot_sp_c}},
            {"tag": "F-1401", "name": "Radiant Cracking Furnaces A–F (FMU)", "dexpi_class": "FiredHeater", "status": "CREEP!" if creep_alarm else ("DECOKE" if self.xv1401_decoke else ("RUN" if online else "IDLE")), "primary": f"TMT {tmt_c:.0f}°C · COT {cot_c:.0f}°C", "alarm": creep_alarm, "alarm_reason": f"ALLOY TUBE CREEP ALARM: Radiant TMT {tmt_c:.0f}°C (>=1075°C) at {duty_mw:.0f} MW!" if creep_alarm else "", "metrics": {"cot_c": cot_c, "tmt_c": tmt_c, "conversion_pct": conv, "fired_duty_mw": duty_mw, "ethylene_t_h": eth_th, "fmu_mode": fmu_cr.get("mode", "native-fmi2-fmu")}},
            {"tag": "TLE-1401", "name": "115-Bar Transfer-Line Exchanger", "dexpi_class": "HeatExchanger", "status": "FOULED" if tle_c >= 430.0 else "RUN", "primary": f"{tle_c:.0f}°C · ε {tle_eps:.2f}", "alarm": tle_c >= 430.0, "alarm_reason": f"TLE outlet climbed to {tle_c:.0f}°C (coke fouling)" if tle_c >= 430.0 else "", "metrics": {"tle_out_c": tle_c, "ntu_eps": round(tle_eps, 3)}},
            {"tag": "C-1401", "name": "Primary Quench Water Tower", "dexpi_class": "Column", "status": "RUN" if online else "IDLE", "primary": "42°C Quench Out", "alarm": False, "alarm_reason": "", "metrics": {"temp_c": 42.0}},
            {"tag": "K-1401", "name": "5-Stage Cracked Gas Compressor", "dexpi_class": "Compressor", "status": "RUN" if online else "STOP", "primary": "34 bar · 38 MW", "alarm": False, "alarm_reason": "", "metrics": {"discharge_bar": 34.0}},
            {"tag": "FV-1403", "name": "CGC Anti-Surge Recycle Valve", "dexpi_class": "ControlValve", "status": "AUTO", "primary": "14% · AUTO", "alarm": False, "alarm_reason": "", "metrics": {"auto": True}},
            {"tag": "XV-1401", "name": "Steam-Air Decoke Header", "dexpi_class": "SafetyValve", "status": "DECOKING" if self.xv1401_decoke else "ISOLATED", "primary": "ACTIVE" if self.xv1401_decoke else "STANDBY", "alarm": False, "alarm_reason": "", "metrics": {"decoke": self.xv1401_decoke}},
            {"tag": "PSV-1401", "name": "Cracked Gas Flare Relief", "dexpi_class": "SafetyValve", "status": "RELIEVING" if psv_lifted else "SEATED", "primary": f"{relief_mscfh} MSCFH" if psv_lifted else "SEATED", "alarm": psv_lifted, "alarm_reason": f"PSV-1401 venting {relief_mscfh} MSCFH to FL-CRACKER-N" if psv_lifted else "", "metrics": {"lifted": psv_lifted, "relief_mscfh": relief_mscfh}},
        ]
        alarms = [{"tag": e["tag"], "reason": e["alarm_reason"]} for e in eq if e["alarm"]]
        self.last_snapshot = {
            "unit_id": self.UNIT_ID,
            "short_name": "CRACKER FMU",
            "skid_name": "CRACKER-FURN 1.54 Mt/yr Radiant Cracking Furnace Skid (10 Assets · C FMU)",
            "default_tag": "F-1401",
            "libraries": {"furnace_ode": "FMPy EthaneCrackerFurnace.fmu (C RK4)", "tle": "ht.hx.effectiveness_from_NTU", "valves": "fluids ISA-75.01"},
            "summary": {
                "asset_count": len(eq),
                "alarm_count": len(alarms),
                "cot_c": cot_c,
                "tmt_c": tmt_c,
                "tle_out_c": tle_c,
                "conversion_pct": conv,
                "fired_duty_mw": duty_mw,
                "ethylene_t_h": eth_th,
                "creep_alarm": creep_alarm,
                "relief_flare_mscfh": relief_mscfh,
            },
            "controls": {
                "fv1401_steam_ratio": self.fv1401_steam_ratio,
                "fv1402_cot_sp_c": self.fv1402_cot_sp_c,
                "coke_factor": self.coke_factor,
                "xv1401_decoke": self.xv1401_decoke,
            },
            "controls_schema": [
                {"key": "fv1401_steam_ratio", "label": "FV-1401 Steam/Ethane", "type": "range", "min": 0.08, "max": 0.55, "step": 0.02, "unit": " wt/wt"},
                {"key": "fv1402_cot_sp_c", "label": "FV-1402 Target COT", "type": "range", "min": 790, "max": 900, "step": 2, "unit": "°C"},
                {"key": "coke_factor", "label": "Radiant Tube Coking", "type": "range", "min": 0.0, "max": 0.85, "step": 0.05, "unit": ""},
                {"key": "xv1401_decoke", "label": "XV-1401 Decoke", "type": "toggle", "on_label": "DECOKE", "off_label": "CRACK"},
            ],
            "quick_faults": [
                {"label": "🔥 Tube Creep Attack", "title": "Starve dilution steam & over-fire COT to drive TMT > 1080°C", "scenario_id": "lc_furnace_creep_attack"},
            ],
            "pid_layout": {
                "viewBox": "0 0 680 238",
                "pipes": [
                    {"d": "M 24 82 L 620 82", "color": "#f97316", "width": 2.6},
                    {"d": "M 300 164 L 300 112", "color": "#22d3ee", "width": 2.0},
                    {"d": "M 420 54 L 420 24 L 610 24", "color": "#ef4444", "width": 1.8, "dashed": "4 3"},
                ],
                "labels": [
                    {"x": 14, "y": 54, "text": "Ethane + Steam", "color": "#38bdf8"},
                    {"x": 544, "y": 20, "text": "→ FL-CRACKER-N", "color": "#f97316", "bold": True},
                ],
                "nodes": [
                    {"tag": "E-1401", "x": 24, "y": 60, "w": 84, "h": 44, "sub": "Convection"},
                    {"tag": "FV-1401", "x": 122, "y": 60, "w": 86, "h": 44, "sub": "Dil Steam"},
                    {"tag": "F-1401", "x": 222, "y": 52, "w": 134, "h": 60, "sub": "Cracking FMU"},
                    {"tag": "TLE-1401", "x": 370, "y": 60, "w": 92, "h": 44, "sub": "115b TLE"},
                    {"tag": "C-1401", "x": 476, "y": 60, "w": 84, "h": 44, "sub": "Quench"},
                    {"tag": "K-1401", "x": 572, "y": 60, "w": 88, "h": 44, "sub": "5-Stg CGC"},
                    {"tag": "FV-1402", "x": 122, "y": 142, "w": 96, "h": 44, "sub": "Fuel Burners"},
                    {"tag": "XV-1401", "x": 242, "y": 142, "w": 106, "h": 44, "sub": "Decoke Stm"},
                    {"tag": "FV-1403", "x": 476, "y": 142, "w": 112, "h": 44, "sub": "CGC Surge"},
                    {"tag": "PSV-1401", "x": 398, "y": 8, "w": 112, "h": 34, "sub": "Flare Relief"},
                ],
            },
            "alarms": alarms,
            "equipment": eq,
            "equipment_by_tag": {e["tag"]: e for e in eq},
        }
        return self.last_snapshot


class C2SplitterCryoSkid:
    """C2-SPLITTER Cryogenic Ethylene Fractionation & Refrigeration Skid (10 DEXPI assets)."""

    UNIT_ID = "C2-SPLITTER"

    def __init__(self):
        self.reset()
        self.last_snapshot: Dict[str, Any] = {}

    def reset(self):
        self.k1501_c2_refrig_run: bool = True
        self.fv1501_reflux_pct: float = 74.0
        self.c2_press_bar: float = 19.2

    def step(self, *, online: bool, eth_th: float) -> Dict[str, Any]:
        fv_cv = round(_isa_cv(self.fv1501_reflux_pct, 1100.0), 1)
        eps = float(effectiveness_from_NTU(NTU=4.1 if (online and self.k1501_c2_refrig_run) else 0.4, Cr=0.65, subtype="counterflow"))
        top_c = round(-30.0 + (0.0 if self.k1501_c2_refrig_run else 24.0), 1) if online else 15.0
        press = round(self.c2_press_bar + (0.0 if self.k1501_c2_refrig_run else 5.8), 1) if online else 2.0
        trip_alarm = online and (not self.k1501_c2_refrig_run)
        purity_pct = round(99.96 if not trip_alarm else 97.4, 2)
        relief_mscfh = round(145.0 if trip_alarm else 0.0, 1)

        eq: List[Dict[str, Any]] = [
            {"tag": "E-1501", "name": "Cryogenic Cold-Box Chilling Train", "dexpi_class": "HeatExchanger", "status": "WARM" if trip_alarm else "RUN", "primary": f"ε {eps:.2f} · -102°C", "alarm": trip_alarm, "alarm_reason": "Cold-box warming due to K-1501 ethylene refrigeration trip!" if trip_alarm else "", "metrics": {"ntu_eps": round(eps, 3)}},
            {"tag": "C-1501", "name": "Demethanizer (-100°C)", "dexpi_class": "Column", "status": "RUN" if online else "IDLE", "primary": "H₂ / CH₄ Overhead", "alarm": False, "alarm_reason": "", "metrics": {"temp_c": -100.0}},
            {"tag": "C-1502", "name": "Deethanizer Column", "dexpi_class": "Column", "status": "RUN" if online else "IDLE", "primary": "C2 Cut -> R-1501", "alarm": False, "alarm_reason": "", "metrics": {"press_bar": 26.0}},
            {"tag": "R-1501", "name": "Acetylene Hydrogenation Reactor", "dexpi_class": "Reactor", "status": "RUN" if online else "IDLE", "primary": "C₂H₂ < 1 ppm", "alarm": False, "alarm_reason": "", "metrics": {"c2h2_ppm": 0.4}},
            {"tag": "C-1503", "name": "140-Tray Cryo C2 Ethylene Splitter", "dexpi_class": "Column", "status": "HIGH P" if trip_alarm else "RUN", "primary": f"{top_c}°C · {press} bar", "alarm": trip_alarm, "alarm_reason": f"C2 Splitter overpressuring ({press} bar) — flaring polymer-grade ethylene!" if trip_alarm else "", "metrics": {"top_c": top_c, "press_bar": press}},
            {"tag": "K-1501", "name": "Ethylene Refrigeration Comp", "dexpi_class": "Compressor", "status": "TRIPPED!" if trip_alarm else "RUN", "primary": "TRIPPED" if trip_alarm else "-102°C · 14 MW", "alarm": trip_alarm, "alarm_reason": "K-1501 Ethylene refrigeration compressor tripped!" if trip_alarm else "", "metrics": {"running": self.k1501_c2_refrig_run}},
            {"tag": "K-1502", "name": "Propylene Refrigeration Comp", "dexpi_class": "Compressor", "status": "RUN" if online else "STOP", "primary": "-40°C · 22 MW", "alarm": False, "alarm_reason": "", "metrics": {"running": online}},
            {"tag": "FV-1501", "name": "C2 Splitter Reflux Valve", "dexpi_class": "ControlValve", "status": "OPEN", "primary": f"{self.fv1501_reflux_pct:.0f}% · Cv {fv_cv}", "alarm": False, "alarm_reason": "", "metrics": {"pos_pct": self.fv1501_reflux_pct, "isa75_cv": fv_cv}},
            {"tag": "AT-1501", "name": "Online Ethylene Purity GC", "dexpi_class": "Sensor", "status": "OFF-SPEC" if purity_pct < 99.9 else "ON-SPEC", "primary": f"{purity_pct}% C₂H₄", "alarm": purity_pct < 99.9, "alarm_reason": f"Ethylene purity dropped to {purity_pct}% (<99.9% polymer spec)" if purity_pct < 99.9 else "", "metrics": {"purity_pct": purity_pct}},
            {"tag": "PSV-1501", "name": "C2 Splitter Emergency Flare", "dexpi_class": "SafetyValve", "status": "RELIEVING" if trip_alarm else "SEATED", "primary": f"{relief_mscfh} MSCFH" if trip_alarm else "SEATED", "alarm": trip_alarm, "alarm_reason": f"PSV-1501 venting {relief_mscfh} MSCFH ethylene to FL-CRACKER-N!" if trip_alarm else "", "metrics": {"lifted": trip_alarm, "relief_mscfh": relief_mscfh}},
        ]
        alarms = [{"tag": e["tag"], "reason": e["alarm_reason"]} for e in eq if e["alarm"]]
        self.last_snapshot = {
            "unit_id": self.UNIT_ID,
            "short_name": "C2-SPLITTER",
            "skid_name": "C2-SPLITTER Cryogenic Ethylene Fractionation Skid (10 Assets)",
            "default_tag": "C-1503",
            "libraries": {"chilling": "ht.hx.effectiveness_from_NTU", "valves": "fluids ISA-75.01", "eos": "thermo Ethylene"},
            "summary": {
                "asset_count": len(eq),
                "alarm_count": len(alarms),
                "top_c": top_c,
                "press_bar": press,
                "purity_pct": purity_pct,
                "refrig_tripped": trip_alarm,
                "relief_flare_mscfh": relief_mscfh,
            },
            "controls": {"k1501_c2_refrig_run": self.k1501_c2_refrig_run, "fv1501_reflux_pct": self.fv1501_reflux_pct},
            "controls_schema": [
                {"key": "fv1501_reflux_pct", "label": "FV-1501 Reflux Valve", "type": "range", "min": 10, "max": 100, "step": 1, "unit": "%"},
                {"key": "k1501_c2_refrig_run", "label": "K-1501 C2 Refrig", "type": "toggle", "on_label": "RUN", "off_label": "TRIP"},
            ],
            "quick_faults": [
                {"label": "❄ C2 Refrig Trip", "title": "Trip K-1501 ethylene refrigeration causing massive ethylene flare", "patch": {"k1501_c2_refrig_run": False}},
            ],
            "pid_layout": {
                "viewBox": "0 0 680 238",
                "pipes": [
                    {"d": "M 24 82 L 620 82", "color": "#22d3ee", "width": 2.6},
                    {"d": "M 200 164 L 460 164 L 460 82", "color": "#38bdf8", "width": 2.0},
                    {"d": "M 476 54 L 476 24 L 610 24", "color": "#f97316", "width": 1.8, "dashed": "4 3"},
                ],
                "labels": [
                    {"x": 14, "y": 54, "text": "Cracked Gas", "color": "#22d3ee"},
                    {"x": 544, "y": 20, "text": "→ FL-CRACKER-N", "color": "#f97316", "bold": True},
                ],
                "nodes": [
                    {"tag": "E-1501", "x": 24, "y": 60, "w": 84, "h": 44, "sub": "Cold-Box"},
                    {"tag": "C-1501", "x": 120, "y": 60, "w": 84, "h": 44, "sub": "Demeth"},
                    {"tag": "C-1502", "x": 216, "y": 60, "w": 84, "h": 44, "sub": "Deeth"},
                    {"tag": "R-1501", "x": 312, "y": 60, "w": 84, "h": 44, "sub": "C2H2 Conv"},
                    {"tag": "C-1503", "x": 410, "y": 52, "w": 116, "h": 60, "sub": "C2 Splitter"},
                    {"tag": "AT-1501", "x": 540, "y": 60, "w": 102, "h": 44, "sub": "99.96% GC"},
                    {"tag": "K-1501", "x": 120, "y": 142, "w": 112, "h": 44, "sub": "C2 Refrig"},
                    {"tag": "K-1502", "x": 252, "y": 142, "w": 112, "h": 44, "sub": "C3 Refrig"},
                    {"tag": "FV-1501", "x": 410, "y": 142, "w": 112, "h": 44, "sub": "Reflux Valve"},
                    {"tag": "PSV-1501", "x": 410, "y": 8, "w": 116, "h": 34, "sub": "C2 Flare"},
                ],
            },
            "alarms": alarms,
            "equipment": eq,
            "equipment_by_tag": {e["tag"]: e for e in eq},
        }
        return self.last_snapshot


class LDPEHyperSkid:
    """LDPE-1 2,600-Bar High-Pressure Tubular Reactor & Decomposition Safety Skid (10 DEXPI assets)."""

    UNIT_ID = "LDPE-1"

    def __init__(self):
        self.reset()
        self.last_snapshot: Dict[str, Any] = {}

    def reset(self):
        self.initiator_ppm: float = 42.0
        self.pv1601_pos_pct: float = 64.0
        self.decomp_active: bool = False

    def step(self, *, online: bool, rate_th: float, fmu_ldpe: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        pv_cv = round(_isa_cv(self.pv1601_pos_pct, 320.0), 1)
        if fmu_ldpe:
            temp_c = round(float(fmu_ldpe.get("peak_temp_c", 282.0)), 1)
            press_bar = round(float(fmu_ldpe.get("reactor_press_bar", 2600.0)), 0)
            decomp_alarm = bool(fmu_ldpe.get("decomp_alarm", False)) or (online and self.decomp_active)
            relief_mscfh = round(float(fmu_ldpe.get("decomp_relief_mscfh", 0.0)), 1)
            conv_pct = round(float(fmu_ldpe.get("conversion_pct", 31.5)), 1)
            fmu_mode = fmu_ldpe.get("mode", "Compiled C LDPETubularReactor.fmu")
        else:
            temp_c = round(275.0 + max(0.0, (self.initiator_ppm - 42.0) * 1.4) + (95.0 if self.decomp_active else 0.0), 1) if online else 30.0
            press_bar = round(2600.0 + (540.0 if self.decomp_active else 0.0), 0) if online else 20.0
            decomp_alarm = online and (self.decomp_active or temp_c >= 325.0)
            relief_mscfh = round(160.0 if decomp_alarm else 0.0, 1)
            conv_pct = 31.5
            fmu_mode = "2,600-bar LDPE Decomp Protection"

        eq: List[Dict[str, Any]] = [
            {"tag": "K-1601", "name": "2,600-Bar Hyper-Compressor", "dexpi_class": "Compressor", "status": "HIGH P" if decomp_alarm else ("RUN" if online else "STOP"), "primary": f"{press_bar:,.0f} bar · 22 MW", "alarm": decomp_alarm, "alarm_reason": f"Hyper-compressor discharge hit {press_bar:,.0f} bar during LDPE decomp!" if decomp_alarm else "", "metrics": {"press_bar": press_bar}},
            {"tag": "P-1601", "name": "Peroxide Initiator Dosing Pump", "dexpi_class": "Pump", "status": "OVERDOSE" if self.initiator_ppm >= 75 else "RUN", "primary": f"{self.initiator_ppm:.0f} ppm Peroxide", "alarm": self.initiator_ppm >= 75, "alarm_reason": f"Excess peroxide initiator ({self.initiator_ppm:.0f} ppm) triggering exothermic decomposition!" if self.initiator_ppm >= 75 else "", "metrics": {"initiator_ppm": self.initiator_ppm}},
            {"tag": "R-1601", "name": "High-Pressure Tubular LDPE Reactor (C FMU)", "dexpi_class": "Reactor", "status": "DECOMP!" if decomp_alarm else ("RUN" if online else "IDLE"), "primary": f"{temp_c}°C · {press_bar:,.0f} bar", "alarm": decomp_alarm, "alarm_reason": f"ETHYLENE DECOMPOSITION EVENT: R-1601 spiked to {temp_c}°C / {press_bar:,.0f} bar!" if decomp_alarm else "", "metrics": {"temp_c": temp_c, "press_bar": press_bar, "conversion_pct": conv_pct, "solver": fmu_mode}},
            {"tag": "V-1601", "name": "High-Pressure Product Separator", "dexpi_class": "Vessel", "status": "RUN" if online else "IDLE", "primary": "280 bar Recycle", "alarm": False, "alarm_reason": "", "metrics": {"press_bar": 280.0}},
            {"tag": "PV-1601", "name": "Reactor Pressure Let-Down Valve", "dexpi_class": "ControlValve", "status": "OPEN", "primary": f"{self.pv1601_pos_pct:.0f}% · Cv {pv_cv}", "alarm": False, "alarm_reason": "", "metrics": {"pos_pct": self.pv1601_pos_pct, "isa75_cv": pv_cv}},
            {"tag": "V-1602", "name": "Low-Pressure Polymer Separator", "dexpi_class": "Vessel", "status": "RUN" if online else "IDLE", "primary": "2.4 bar Melt", "alarm": False, "alarm_reason": "", "metrics": {"press_bar": 2.4}},
            {"tag": "EXT-1601", "name": "Underwater Pelletizer & Extruder", "dexpi_class": "Extruder", "status": "RUN" if online else "STOP", "primary": f"{rate_th:.1f} t/h LDPE", "alarm": False, "alarm_reason": "", "metrics": {"rate_th": round(rate_th, 1)}},
            {"tag": "BL-1601", "name": "Pneumatic Silo Conveying Blower", "dexpi_class": "Compressor", "status": "RUN" if online else "STOP", "primary": "-> PELLET-SILOS", "alarm": False, "alarm_reason": "", "metrics": {"running": online}},
            {"tag": "RD-1601", "name": "High-Pressure Rupture Disc", "dexpi_class": "SafetyValve", "status": "BLOWN!" if decomp_alarm else "INTACT", "primary": "VENTING DECOMP" if decomp_alarm else "INTACT (3050b)", "alarm": decomp_alarm, "alarm_reason": "RD-1601 rupture disc blown — venting soot/H₂/CH₄ to decomp stack!" if decomp_alarm else "", "metrics": {"blown": decomp_alarm}},
            {"tag": "PSV-1601", "name": "LDPE Decomp Stack / Flare", "dexpi_class": "SafetyValve", "status": "RELIEVING" if decomp_alarm else "SEATED", "primary": f"{relief_mscfh} MSCFH" if decomp_alarm else "SEATED", "alarm": decomp_alarm, "alarm_reason": f"PSV-1601 venting {relief_mscfh} MSCFH decomp gas to FL-CRACKER-S!" if decomp_alarm else "", "metrics": {"relief_mscfh": relief_mscfh}},
        ]
        alarms = [{"tag": e["tag"], "reason": e["alarm_reason"]} for e in eq if e["alarm"]]
        self.last_snapshot = {
            "unit_id": self.UNIT_ID,
            "short_name": "LDPE-1 (2600b)",
            "skid_name": "LDPE-1 2,600-Bar High-Pressure Tubular Reactor Skid (10 Assets)",
            "default_tag": "R-1601",
            "libraries": {"valves": "fluids ISA-75.01", "reactor_ode": fmu_mode},
            "summary": {
                "asset_count": len(eq),
                "alarm_count": len(alarms),
                "reactor_temp_c": temp_c,
                "press_bar": press_bar,
                "decomp_alarm": decomp_alarm,
                "relief_flare_mscfh": relief_mscfh,
            },
            "controls": {"initiator_ppm": self.initiator_ppm, "pv1601_pos_pct": self.pv1601_pos_pct, "decomp_active": self.decomp_active},
            "controls_schema": [
                {"key": "initiator_ppm", "label": "P-1601 Peroxide Initiator", "type": "range", "min": 20, "max": 95, "step": 2, "unit": " ppm"},
                {"key": "pv1601_pos_pct", "label": "PV-1601 Let-Down Valve", "type": "range", "min": 10, "max": 100, "step": 1, "unit": "%"},
                {"key": "decomp_active", "label": "LDPE Decomp Event", "type": "toggle", "on_label": "DECOMP!", "off_label": "NORMAL"},
            ],
            "quick_faults": [
                {"label": "💥 LDPE Decomp", "title": "Overdose peroxide initiator & trigger 3,140 bar ethylene decomposition", "scenario_id": "lc_ldpe_decomp_attack"},
            ],
            "pid_layout": {
                "viewBox": "0 0 680 238",
                "pipes": [
                    {"d": "M 24 82 L 620 82", "color": "#c084fc", "width": 2.6},
                    {"d": "M 260 54 L 260 24 L 610 24", "color": "#ef4444", "width": 1.8, "dashed": "4 3"},
                ],
                "labels": [
                    {"x": 14, "y": 54, "text": "99.96% C₂H₄", "color": "#22d3ee"},
                    {"x": 544, "y": 20, "text": "→ FL-CRACKER-S", "color": "#ef4444", "bold": True},
                ],
                "nodes": [
                    {"tag": "K-1601", "x": 24, "y": 60, "w": 92, "h": 44, "sub": "2600b Hyper"},
                    {"tag": "R-1601", "x": 130, "y": 52, "w": 122, "h": 60, "sub": "Tubular LDPE"},
                    {"tag": "PV-1601", "x": 266, "y": 60, "w": 84, "h": 44, "sub": "Let-Down"},
                    {"tag": "V-1601", "x": 364, "y": 60, "w": 84, "h": 44, "sub": "HP Sep"},
                    {"tag": "V-1602", "x": 462, "y": 60, "w": 84, "h": 44, "sub": "LP Sep"},
                    {"tag": "EXT-1601", "x": 560, "y": 60, "w": 96, "h": 44, "sub": "Pelletizer"},
                    {"tag": "P-1601", "x": 130, "y": 142, "w": 116, "h": 44, "sub": "Peroxide Pump"},
                    {"tag": "BL-1601", "x": 540, "y": 142, "w": 116, "h": 44, "sub": "Silo Blower"},
                    {"tag": "RD-1601", "x": 266, "y": 8, "w": 112, "h": 34, "sub": "Rupture Disc"},
                    {"tag": "PSV-1601", "x": 400, "y": 8, "w": 112, "h": 34, "sub": "Decomp Stack"},
                ],
            },
            "alarms": alarms,
            "equipment": eq,
            "equipment_by_tag": {e["tag"]: e for e in eq},
        }
        return self.last_snapshot


class LakeCharlesSkidManager:
    SKID_ORDER = ["CRACKER-FURN", "C2-SPLITTER", "LDPE-1"]

    def __init__(self):
        self.furnace = CrackerFurnaceSkid()
        self.splitter = C2SplitterCryoSkid()
        self.ldpe = LDPEHyperSkid()
        self.last_snapshots: Dict[str, Dict[str, Any]] = {}

    def reset_all(self):
        self.furnace.reset()
        self.splitter.reset()
        self.ldpe.reset()

    def step_all(
        self,
        *,
        offline_units: Set[str],
        fmu_cr: Dict[str, Any],
        unit_flows_th: Dict[str, float],
        fmu_ldpe: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Dict[str, Any]]:
        self.last_snapshots = {
            "CRACKER-FURN": self.furnace.step(online="CRACKER-FURN" not in offline_units, fmu_cr=fmu_cr),
            "C2-SPLITTER": self.splitter.step(online="C2-SPLITTER" not in offline_units, eth_th=float(fmu_cr.get("ethylene_t_h", 176.0))),
            "LDPE-1": self.ldpe.step(online="LDPE-1" not in offline_units, rate_th=float(unit_flows_th.get("LDPE-1", 48.0)), fmu_ldpe=fmu_ldpe),
        }
        return self.last_snapshots

    def total_relief_flare_mscfh(self) -> float:
        return round(
            sum(float((s.get("summary") or {}).get("relief_flare_mscfh", 0.0)) for s in self.last_snapshots.values()),
            1,
        )

    def apply_patch(self, unit_id: str, patch: Dict[str, Any]) -> bool:
        uid = unit_id.strip().upper()
        if uid == "CRACKER-FURN":
            if patch.get("reset"):
                self.furnace.reset()
            if patch.get("fv1401_steam_ratio") is not None:
                self.furnace.fv1401_steam_ratio = max(0.08, min(0.55, float(patch["fv1401_steam_ratio"])))
            if patch.get("fv1402_cot_sp_c") is not None:
                self.furnace.fv1402_cot_sp_c = max(790.0, min(900.0, float(patch["fv1402_cot_sp_c"])))
            if patch.get("coke_factor") is not None:
                self.furnace.coke_factor = max(0.0, min(0.85, float(patch["coke_factor"])))
            if patch.get("xv1401_decoke") is not None:
                self.furnace.xv1401_decoke = bool(patch["xv1401_decoke"])
            return True

        if uid == "C2-SPLITTER":
            if patch.get("reset"):
                self.splitter.reset()
            if patch.get("k1501_c2_refrig_run") is not None:
                self.splitter.k1501_c2_refrig_run = bool(patch["k1501_c2_refrig_run"])
            if patch.get("fv1501_reflux_pct") is not None:
                self.splitter.fv1501_reflux_pct = max(10.0, min(100.0, float(patch["fv1501_reflux_pct"])))
            return True

        if uid == "LDPE-1":
            if patch.get("reset"):
                self.ldpe.reset()
            if patch.get("initiator_ppm") is not None:
                self.ldpe.initiator_ppm = max(20.0, min(95.0, float(patch["initiator_ppm"])))
            if patch.get("pv1601_pos_pct") is not None:
                self.ldpe.pv1601_pos_pct = max(10.0, min(100.0, float(patch["pv1601_pos_pct"])))
            if patch.get("decomp_active") is not None:
                self.ldpe.decomp_active = bool(patch["decomp_active"])
            return True

        return False
