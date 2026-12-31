"""
Tier-2 Midstream Equipment Skids for St. James, LA Crude Oil Hub (3 Skids · 30 DEXPI Sub-Assets):
  1. `LOCAP-48` 48-in LOOP Mainline Pump & Water-Hammer Surge Skid (10 assets)
  2. `CAPLINE-PS` 40-in Heavy WCS Booster, Line Heater & RTTM Leak Skid (10 assets)
  3. `DOCK-PLAINS` Mississippi River Aframax Tanker Loading & VRU/ESD Skid (10 assets)
"""

from __future__ import annotations

from typing import Any, Dict, List, Set

from fluids.control_valve import Cv_char_equal_percentage
from ht.hx import effectiveness_from_NTU


def _isa_cv(pos_pct: float, max_cv: float) -> float:
    x = max(0.0, min(1.0, pos_pct / 100.0))
    return max(0.5, float(Cv_char_equal_percentage(x)) * max_cv)


class Locap48MainlineSkid:
    """LOCAP-48 48-in LOOP Mainline Booster & Joukowsky Water-Hammer Surge Skid (10 DEXPI assets)."""

    UNIT_ID = "LOCAP-48"

    def __init__(self):
        self.reset()
        self.last_snapshot: Dict[str, Any] = {}

    def reset(self):
        self.p1101_speed_pct: float = 92.0
        self.mov1101_pos_pct: float = 95.0
        self.surge_relief_auto: bool = True
        self.rapid_slam_active: bool = False

    def step(self, *, online: bool, flow_bpcd: float, rho: float, wave_speed_m_s: float) -> Dict[str, Any]:
        mov_cv = round(_isa_cv(self.mov1101_pos_pct, 4200.0), 1)
        # 48-in (1.219 m) pipe flow velocity (m/s)
        area_m2 = 3.14159 * (0.6095 ** 2)
        v_m_s = ((flow_bpcd * 0.158987 / 86400.0) / area_m2) if online else 0.0
        # Real Joukowsky hydraulic transient surge ΔP = ρ·a·Δv (in bar) when MOV-1101 slams shut!
        dv_m_s = v_m_s * (1.25 if self.rapid_slam_active else max(0.0, (45.0 - self.mov1101_pos_pct) / 45.0))
        joukowsky_bar = (rho * wave_speed_m_s * dv_m_s) / 1e5
        if self.surge_relief_auto:
            joukowsky_bar *= 0.30
        base_press = 62.0 * (self.p1101_speed_pct / 92.0) if online else 4.0
        peak_press_bar = round(base_press + joukowsky_bar, 1)

        maop_alarm = online and peak_press_bar >= 76.0  # 48-in API 5L X70 MAOP ~76 bar (1100 psig)
        psv_lifted = online and peak_press_bar >= 74.0
        relief_mscfh = round(max(0.0, (peak_press_bar - 72.0) * 3.8), 1) if psv_lifted else 0.0

        eq: List[Dict[str, Any]] = [
            {"tag": "P-1101A", "name": "LOCAP 48-in Mainline Pump A", "dexpi_class": "Pump", "status": "RUN" if online else "STOP", "primary": f"{self.p1101_speed_pct:.0f}% · 6.2 MW", "alarm": False, "alarm_reason": "", "metrics": {"speed_pct": self.p1101_speed_pct}},
            {"tag": "P-1101B", "name": "LOCAP 48-in Mainline Pump B", "dexpi_class": "Pump", "status": "RUN" if online else "STOP", "primary": f"{self.p1101_speed_pct:.0f}% · 6.2 MW", "alarm": False, "alarm_reason": "", "metrics": {"speed_pct": self.p1101_speed_pct}},
            {"tag": "P-1101C", "name": "LOCAP Booster Pump C (Trim)", "dexpi_class": "Pump", "status": "RUN" if online else "STOP", "primary": f"{v_m_s:.2f} m/s", "alarm": False, "alarm_reason": "", "metrics": {"velocity_m_s": round(v_m_s, 2)}},
            {"tag": "FT-1101", "name": "48-in Ultrasonic Custody Meter", "dexpi_class": "Sensor", "status": "RUN" if online else "IDLE", "primary": f"{flow_bpcd:,.0f} BPCD", "alarm": False, "alarm_reason": "", "metrics": {"flow_bpcd": round(flow_bpcd, 0)}},
            {"tag": "MOV-1101", "name": "48-in Mainline Block Valve", "dexpi_class": "ControlValve", "status": "SLAMMED!" if self.rapid_slam_active else ("PINCHED" if self.mov1101_pos_pct < 35 else "OPEN"), "primary": f"{self.mov1101_pos_pct:.0f}% · Cv {mov_cv}", "alarm": self.rapid_slam_active or self.mov1101_pos_pct < 25, "alarm_reason": "Malicious rapid closure of 48-in MOV-1101 during full mainline flow!" if (self.rapid_slam_active or self.mov1101_pos_pct < 25) else "", "metrics": {"pos_pct": self.mov1101_pos_pct, "isa75_cv": mov_cv}},
            {"tag": "PT-1101", "name": "Acoustic Water-Hammer Sensor", "dexpi_class": "Sensor", "status": "MAOP BREACH" if maop_alarm else "RUN", "primary": f"{peak_press_bar} bar (MAOP 76)", "alarm": maop_alarm, "alarm_reason": f"Joukowsky hydraulic surge hit {peak_press_bar} bar (>76 bar MAOP)!" if maop_alarm else "", "metrics": {"peak_press_bar": peak_press_bar, "joukowsky_dp_bar": round(joukowsky_bar, 1), "wave_speed_m_s": wave_speed_m_s}},
            {"tag": "PSV-1101", "name": "Fast-Acting Surge Relief Valve", "dexpi_class": "SafetyValve", "status": "DISABLED" if not self.surge_relief_auto else ("RELIEVING" if psv_lifted else "ARMED"), "primary": "BYPASSED!" if not self.surge_relief_auto else ("OPEN" if psv_lifted else "AUTO"), "alarm": not self.surge_relief_auto and maop_alarm, "alarm_reason": "Surge relief valve PSV-1101 inhibited during water-hammer!" if (not self.surge_relief_auto and maop_alarm) else "", "metrics": {"auto": self.surge_relief_auto, "relief_mscfh": relief_mscfh}},
            {"tag": "V-1101", "name": "Crude Surge Relief Tank", "dexpi_class": "Vessel", "status": "FILLING" if psv_lifted else "STANDBY", "primary": "18% Level", "alarm": False, "alarm_reason": "", "metrics": {"level_pct": 42.0 if psv_lifted else 18.0}},
            {"tag": "PIG-1101", "name": "48-in Smart-Pig Receiver Trap", "dexpi_class": "Vessel", "status": "ISOLATED", "primary": "Clovelly 54-mi", "alarm": False, "alarm_reason": "", "metrics": {"isolated": True}},
            {"tag": "RTTM-1101", "name": "LOCAP Transient Leak Monitor", "dexpi_class": "Sensor", "status": "SURGE!" if maop_alarm else "OK", "primary": f"a={wave_speed_m_s} m/s", "alarm": maop_alarm, "alarm_reason": f"RTTM transient wave ΔP +{joukowsky_bar:.1f} bar" if maop_alarm else "", "metrics": {"joukowsky_dp_bar": round(joukowsky_bar, 1)}},
        ]
        alarms = [{"tag": e["tag"], "reason": e["alarm_reason"]} for e in eq if e["alarm"]]
        self.last_snapshot = {
            "unit_id": self.UNIT_ID,
            "short_name": "LOCAP-48",
            "skid_name": "LOCAP 48-in Mainline Booster & Joukowsky Surge Skid (10 Assets)",
            "default_tag": "PT-1101",
            "libraries": {"valves": "fluids.control_valve (ISA-75.01)", "transient": "Joukowsky ΔP = ρ·a·Δv"},
            "summary": {
                "asset_count": len(eq),
                "alarm_count": len(alarms),
                "peak_press_bar": peak_press_bar,
                "joukowsky_dp_bar": round(joukowsky_bar, 1),
                "maop_alarm": maop_alarm,
                "relief_flare_mscfh": relief_mscfh,
            },
            "controls": {
                "p1101_speed_pct": self.p1101_speed_pct,
                "mov1101_pos_pct": self.mov1101_pos_pct,
                "surge_relief_auto": self.surge_relief_auto,
                "rapid_slam_active": self.rapid_slam_active,
            },
            "controls_schema": [
                {"key": "p1101_speed_pct", "label": "P-1101 Mainline Pumps", "type": "range", "min": 40, "max": 105, "step": 1, "unit": "%"},
                {"key": "mov1101_pos_pct", "label": "MOV-1101 48-in Block Valve", "type": "range", "min": 5, "max": 100, "step": 1, "unit": "%"},
                {"key": "surge_relief_auto", "label": "PSV-1101 Surge Relief", "type": "toggle", "on_label": "AUTO", "off_label": "INHIBIT"},
                {"key": "rapid_slam_active", "label": "Rapid Valve Slam", "type": "toggle", "on_label": "SLAM!", "off_label": "NORMAL"},
            ],
            "quick_faults": [
                {"label": "🌊 Water-Hammer Surge", "title": "Inhibit PSV-1101 & slam 48-in MOV-1101 for Joukowsky MAOP breach", "scenario_id": "sj_water_hammer_attack"},
            ],
            "pid_layout": {
                "viewBox": "0 0 680 238",
                "pipes": [
                    {"d": "M 28 82 L 620 82", "color": "#10b981", "width": 3.0},
                    {"d": "M 420 82 L 420 164 L 580 164", "color": "#f59e0b", "width": 2.0, "dashed": "4 3"},
                    {"d": "M 320 58 L 320 24 L 560 24", "color": "#38bdf8", "width": 1.6, "dashed": "4 3"},
                ],
                "labels": [
                    {"x": 14, "y": 54, "text": "LOOP 48-in", "color": "#10b981"},
                    {"x": 542, "y": 54, "text": "→ Breakout Tanks", "color": "#38bdf8", "bold": True},
                ],
                "nodes": [
                    {"tag": "PIG-1101", "x": 24, "y": 60, "w": 84, "h": 44, "sub": "Pig Receiver"},
                    {"tag": "P-1101A", "x": 120, "y": 60, "w": 84, "h": 44, "sub": "Booster A"},
                    {"tag": "P-1101B", "x": 216, "y": 60, "w": 84, "h": 44, "sub": "Booster B"},
                    {"tag": "FT-1101", "x": 312, "y": 60, "w": 88, "h": 44, "sub": "LACT Meter"},
                    {"tag": "MOV-1101", "x": 414, "y": 60, "w": 96, "h": 44, "sub": "48-in Block"},
                    {"tag": "PT-1101", "x": 524, "y": 60, "w": 116, "h": 44, "sub": "Surge Wave"},
                    {"tag": "P-1101C", "x": 120, "y": 142, "w": 92, "h": 44, "sub": "Trim Pump C"},
                    {"tag": "PSV-1101", "x": 368, "y": 142, "w": 112, "h": 44, "sub": "Surge Relief"},
                    {"tag": "V-1101", "x": 502, "y": 142, "w": 112, "h": 44, "sub": "Surge Tank"},
                    {"tag": "RTTM-1101", "x": 344, "y": 8, "w": 144, "h": 34, "sub": "RTTM Transient"},
                ],
            },
            "alarms": alarms,
            "equipment": eq,
            "equipment_by_tag": {e["tag"]: e for e in eq},
        }
        return self.last_snapshot


class Capline40LeakSkid:
    """CAPLINE-PS 40-in Heavy WCS Crude Booster, Line Heater & RTTM Leak Skid (10 DEXPI assets)."""

    UNIT_ID = "CAPLINE-PS"

    def __init__(self):
        self.reset()
        self.last_snapshot: Dict[str, Any] = {}

    def reset(self):
        self.p1201a_running: bool = True
        self.pv1201_pos_pct: float = 78.0
        self.leak_severity_bpcd: float = 0.0
        self.mov1201_open: bool = True

    def step(self, *, online: bool, flow_bpcd: float) -> Dict[str, Any]:
        pv_cv = round(_isa_cv(self.pv1201_pos_pct, 3400.0), 1)
        # Real `ht.hx.effectiveness_from_NTU` on E-1201 Heavy WCS Crude Line Heater
        eps = float(effectiveness_from_NTU(NTU=2.4 if online else 0.1, Cr=0.5, subtype="counterflow"))
        temp_c = round(24.0 + eps * 14.0, 1) if online else 22.0
        leak_bpcd = round(self.leak_severity_bpcd if (online and self.mov1201_open) else 0.0, 0)
        leak_alarm = leak_bpcd >= 15_000.0
        line_press_bar = round(52.0 - (leak_bpcd / 1000.0) * 0.28, 1) if online else 3.0
        voc_mscfh = round((leak_bpcd / 1000.0) * 2.2, 1) if leak_alarm else 0.0

        eq: List[Dict[str, Any]] = [
            {"tag": "P-1201A", "name": "Capline 40-in Booster A", "dexpi_class": "Pump", "status": "RUN" if (online and self.p1201a_running) else "STOP", "primary": "8.1 MW · 52 bar", "alarm": False, "alarm_reason": "", "metrics": {"running": online and self.p1201a_running}},
            {"tag": "P-1201B", "name": "Capline 40-in Booster B", "dexpi_class": "Pump", "status": "RUN" if online else "STOP", "primary": "8.1 MW · WCS", "alarm": False, "alarm_reason": "", "metrics": {"running": online}},
            {"tag": "E-1201", "name": "Heavy Crude Viscosity Heater", "dexpi_class": "HeatExchanger", "status": "RUN" if online else "IDLE", "primary": f"{temp_c}°C · ε {eps:.2f}", "alarm": False, "alarm_reason": "", "metrics": {"temp_c": temp_c, "ntu_eps": round(eps, 3)}},
            {"tag": "PV-1201", "name": "Capline Discharge Control Valve", "dexpi_class": "ControlValve", "status": "OPEN" if online else "CLOSED", "primary": f"{self.pv1201_pos_pct:.0f}% · Cv {pv_cv}", "alarm": False, "alarm_reason": "", "metrics": {"pos_pct": self.pv1201_pos_pct, "isa75_cv": pv_cv}},
            {"tag": "FT-1201", "name": "Capline LACT Prover Loop", "dexpi_class": "Sensor", "status": "DRIFT!" if leak_alarm else "RUN", "primary": f"Δ -{leak_bpcd:,.0f} BPCD" if leak_alarm else f"{flow_bpcd:,.0f} BPCD", "alarm": leak_alarm, "alarm_reason": f"RTTM LACT imbalance -{leak_bpcd:,.0f} BPCD across 40-in Capline!" if leak_alarm else "", "metrics": {"leak_bpcd": leak_bpcd, "flow_bpcd": round(flow_bpcd, 0)}},
            {"tag": "AT-1201", "name": "BS&W / Sulfur Analyzer", "dexpi_class": "Sensor", "status": "RUN", "primary": "0.32% BS&W · WCS", "alarm": False, "alarm_reason": "", "metrics": {"bsw_pct": 0.32}},
            {"tag": "MOV-1201", "name": "Capline Block Isolation Valve", "dexpi_class": "SafetyValve", "status": "OPEN" if self.mov1201_open else "CLOSED", "primary": "OPEN" if self.mov1201_open else "ISOLATED", "alarm": False, "alarm_reason": "", "metrics": {"open": self.mov1201_open}},
            {"tag": "LEAK-1201", "name": "40-in Mainline Integrity / Rupture", "dexpi_class": "Sensor", "status": "RUPTURE!" if leak_alarm else "INTACT", "primary": f"{leak_bpcd:,.0f} bpd LOSS" if leak_alarm else f"{line_press_bar} bar OK", "alarm": leak_alarm, "alarm_reason": f"40-in Capline mainline rupture ({leak_bpcd:,.0f} BPCD crude & VOC/H₂S release)!" if leak_alarm else "", "metrics": {"leak_bpcd": leak_bpcd, "press_bar": line_press_bar}},
            {"tag": "PSV-1201", "name": "Capline Thermal Relief Valve", "dexpi_class": "SafetyValve", "status": "SEATED", "primary": "SEATED (62b)", "alarm": False, "alarm_reason": "", "metrics": {"lifted": False}},
            {"tag": "RTU-1201", "name": "Pipeline SCADA RTU (DNP3/Modbus)", "dexpi_class": "Controller", "status": "ALARM" if leak_alarm else "ONLINE", "primary": "POLL 500ms", "alarm": False, "alarm_reason": "", "metrics": {"online": True}},
        ]
        alarms = [{"tag": e["tag"], "reason": e["alarm_reason"]} for e in eq if e["alarm"]]
        self.last_snapshot = {
            "unit_id": self.UNIT_ID,
            "short_name": "CAPLINE-PS",
            "skid_name": "CAPLINE 40-in Heavy Crude Booster & RTTM Leak Skid (10 Assets)",
            "default_tag": "LEAK-1201",
            "libraries": {"heater": "ht.hx.effectiveness_from_NTU", "valves": "fluids.control_valve (ISA-75.01)", "rttm": "Inlet/Outlet Mass-Balance Leak"},
            "summary": {
                "asset_count": len(eq),
                "alarm_count": len(alarms),
                "line_press_bar": line_press_bar,
                "leak_bpcd": leak_bpcd,
                "leak_alarm": leak_alarm,
                "relief_flare_mscfh": voc_mscfh,
            },
            "controls": {
                "pv1201_pos_pct": self.pv1201_pos_pct,
                "leak_severity_bpcd": self.leak_severity_bpcd,
                "mov1201_open": self.mov1201_open,
                "p1201a_running": self.p1201a_running,
            },
            "controls_schema": [
                {"key": "pv1201_pos_pct", "label": "PV-1201 Discharge Valve", "type": "range", "min": 10, "max": 100, "step": 1, "unit": "%"},
                {"key": "leak_severity_bpcd", "label": "Mainline Leak Rate", "type": "range", "min": 0, "max": 85000, "step": 5000, "unit": " BPCD"},
                {"key": "mov1201_open", "label": "MOV-1201 Line Isolation", "type": "toggle", "on_label": "OPEN", "off_label": "ISOLATED"},
                {"key": "p1201a_running", "label": "P-1201A Booster", "type": "toggle", "on_label": "RUN", "off_label": "STOP"},
            ],
            "quick_faults": [
                {"label": "🛢 40-in Rupture", "title": "Inject 65k BPCD Capline rupture & VOC vapor plume", "scenario_id": "sj_capline_leak_attack"},
            ],
            "pid_layout": {
                "viewBox": "0 0 680 238",
                "pipes": [
                    {"d": "M 24 82 L 620 82", "color": "#f59e0b", "width": 2.8},
                    {"d": "M 130 164 L 310 164 L 310 82", "color": "#fbbf24", "width": 2.0},
                    {"d": "M 470 58 L 470 24 L 610 24", "color": "#ef4444", "width": 1.8, "dashed": "4 3"},
                ],
                "labels": [
                    {"x": 14, "y": 54, "text": "Capline 40-in", "color": "#f59e0b"},
                    {"x": 542, "y": 54, "text": "→ Sugarland Hub", "color": "#a855f7", "bold": True},
                ],
                "nodes": [
                    {"tag": "P-1201A", "x": 24, "y": 60, "w": 86, "h": 44, "sub": "Booster A"},
                    {"tag": "E-1201", "x": 124, "y": 60, "w": 88, "h": 44, "sub": "WCS Heater"},
                    {"tag": "PV-1201", "x": 226, "y": 60, "w": 88, "h": 44, "sub": "Control Valve"},
                    {"tag": "FT-1201", "x": 328, "y": 60, "w": 92, "h": 44, "sub": "LACT Prover"},
                    {"tag": "MOV-1201", "x": 434, "y": 60, "w": 92, "h": 44, "sub": "Block Valve"},
                    {"tag": "LEAK-1201", "x": 540, "y": 60, "w": 112, "h": 44, "sub": "RTTM Integrity"},
                    {"tag": "P-1201B", "x": 24, "y": 142, "w": 86, "h": 44, "sub": "Booster B"},
                    {"tag": "AT-1201", "x": 124, "y": 142, "w": 100, "h": 44, "sub": "BS&W / Sulfur"},
                    {"tag": "RTU-1201", "x": 328, "y": 142, "w": 112, "h": 44, "sub": "SCADA RTU"},
                    {"tag": "PSV-1201", "x": 456, "y": 8, "w": 114, "h": 34, "sub": "Line Relief"},
                ],
            },
            "alarms": alarms,
            "equipment": eq,
            "equipment_by_tag": {e["tag"]: e for e in eq},
        }
        return self.last_snapshot


class DockPlainsMarineSkid:
    """DOCK-PLAINS Mississippi River Aframax Tanker Loading & VRU/ESD Skid (10 DEXPI assets)."""

    UNIT_ID = "DOCK-PLAINS"

    def __init__(self):
        self.reset()
        self.last_snapshot: Dict[str, Any] = {}

    def reset(self):
        self.fv1301_pos_pct: float = 76.0
        self.vru1301_running: bool = True
        self.esd1301_armed: bool = True

    def step(self, *, online: bool, loading_bpcd: float) -> Dict[str, Any]:
        fv_cv = round(_isa_cv(self.fv1301_pos_pct, 2600.0), 1)
        arm_press_bar = round(9.8 + (self.fv1301_pos_pct / 100.0) * 2.8, 1) if online else 1.2
        vru_alarm = online and (not self.vru1301_running)
        esd_alarm = not self.esd1301_armed
        voc_mscfh = round(58.0 if vru_alarm else 0.0, 1)

        eq: List[Dict[str, Any]] = [
            {"tag": "P-1301A", "name": "Dock Loading Pump A", "dexpi_class": "Pump", "status": "RUN" if online else "STOP", "primary": f"{loading_bpcd*0.5:,.0f} BPCD", "alarm": False, "alarm_reason": "", "metrics": {"flow_bpcd": round(loading_bpcd * 0.5, 0)}},
            {"tag": "P-1301B", "name": "Dock Loading Pump B", "dexpi_class": "Pump", "status": "RUN" if online else "STOP", "primary": f"{loading_bpcd*0.5:,.0f} BPCD", "alarm": False, "alarm_reason": "", "metrics": {"flow_bpcd": round(loading_bpcd * 0.5, 0)}},
            {"tag": "HDR-1301", "name": "24-in River Jetty Header", "dexpi_class": "PipeHeader", "status": "RUN" if online else "IDLE", "primary": f"{arm_press_bar} bar", "alarm": False, "alarm_reason": "", "metrics": {"press_bar": arm_press_bar}},
            {"tag": "FT-1301", "name": "Marine Custody Coriolis Meter", "dexpi_class": "Sensor", "status": "RUN" if online else "IDLE", "primary": f"{loading_bpcd:,.0f} BPCD", "alarm": False, "alarm_reason": "", "metrics": {"flow_bpcd": round(loading_bpcd, 0)}},
            {"tag": "FV-1301", "name": "Tanker Loading Control Valve", "dexpi_class": "ControlValve", "status": "OPEN" if online else "CLOSED", "primary": f"{self.fv1301_pos_pct:.0f}% · Cv {fv_cv}", "alarm": False, "alarm_reason": "", "metrics": {"pos_pct": self.fv1301_pos_pct, "isa75_cv": fv_cv}},
            {"tag": "ESD-1301", "name": "Marine Dock SIL-3 ESD", "dexpi_class": "SafetyValve", "status": "BYPASSED" if esd_alarm else "ARMED", "primary": "BYPASSED!" if esd_alarm else "SIL-3 ARMED", "alarm": esd_alarm, "alarm_reason": "Marine Dock ESD-1301 safety interlock bypassed during tanker loading!" if esd_alarm else "", "metrics": {"armed": self.esd1301_armed}},
            {"tag": "QDC-1301", "name": "Quick-Disconnect Coupler", "dexpi_class": "Coupler", "status": "LOCKED" if online else "STOWED", "primary": "DRY-BREAK OK", "alarm": False, "alarm_reason": "", "metrics": {"locked": online}},
            {"tag": "MLA-1301", "name": "Aframax Crude Loading Arms", "dexpi_class": "LoadingArm", "status": "LOADING" if online else "STOWED", "primary": f"{arm_press_bar} bar · Tanker", "alarm": False, "alarm_reason": "", "metrics": {"press_bar": arm_press_bar}},
            {"tag": "VRU-1301", "name": "Marine Vapor Recovery Unit", "dexpi_class": "Scrubber", "status": "TRIPPED!" if vru_alarm else "RUN", "primary": "VENTING VOC!" if vru_alarm else "99.2% Capture", "alarm": vru_alarm, "alarm_reason": "Marine VRU-1301 tripped — uncombusted crude VOC/H₂S venting at river dock!" if vru_alarm else "", "metrics": {"running": self.vru1301_running}},
            {"tag": "PSV-1301", "name": "Jetty Thermal Relief", "dexpi_class": "SafetyValve", "status": "SEATED", "primary": "SEATED", "alarm": False, "alarm_reason": "", "metrics": {"lifted": False}},
        ]
        alarms = [{"tag": e["tag"], "reason": e["alarm_reason"]} for e in eq if e["alarm"]]
        self.last_snapshot = {
            "unit_id": self.UNIT_ID,
            "short_name": "DOCK-PLAINS",
            "skid_name": "DOCK-PLAINS Mississippi River Tanker Loading & VRU Skid (10 Assets)",
            "default_tag": "VRU-1301",
            "libraries": {"valves": "fluids.control_valve (ISA-75.01)", "safety": "Marine SIL-3 ESD & VRU"},
            "summary": {
                "asset_count": len(eq),
                "alarm_count": len(alarms),
                "arm_press_bar": arm_press_bar,
                "vru_tripped": vru_alarm,
                "esd_bypassed": esd_alarm,
                "relief_flare_mscfh": voc_mscfh,
            },
            "controls": {
                "fv1301_pos_pct": self.fv1301_pos_pct,
                "vru1301_running": self.vru1301_running,
                "esd1301_armed": self.esd1301_armed,
            },
            "controls_schema": [
                {"key": "fv1301_pos_pct", "label": "FV-1301 Dock Loading Valve", "type": "range", "min": 5, "max": 100, "step": 1, "unit": "%"},
                {"key": "vru1301_running", "label": "VRU-1301 Vapor Recovery", "type": "toggle", "on_label": "RUN", "off_label": "TRIP"},
                {"key": "esd1301_armed", "label": "ESD-1301 Marine SIL-3", "type": "toggle", "on_label": "ARMED", "off_label": "BYPASS"},
            ],
            "quick_faults": [
                {"label": "🚨 ESD Bypass + VRU Trip", "title": "Bypass Marine ESD-1301 & trip VRU vapor capture", "patch": {"esd1301_armed": False, "vru1301_running": False}},
            ],
            "pid_layout": {
                "viewBox": "0 0 680 238",
                "pipes": [
                    {"d": "M 24 82 L 620 82", "color": "#10b981", "width": 2.6},
                    {"d": "M 540 164 L 220 164", "color": "#f97316", "width": 2.0, "dashed": "4 3"},
                ],
                "labels": [
                    {"x": 14, "y": 54, "text": "Plains Tanks", "color": "#10b981"},
                    {"x": 510, "y": 204, "text": "→ Aframax Tanker", "color": "#38bdf8", "bold": True},
                ],
                "nodes": [
                    {"tag": "P-1301A", "x": 24, "y": 60, "w": 84, "h": 44, "sub": "Dock Pump A"},
                    {"tag": "P-1301B", "x": 24, "y": 142, "w": 84, "h": 44, "sub": "Dock Pump B"},
                    {"tag": "HDR-1301", "x": 122, "y": 60, "w": 88, "h": 44, "sub": "24-in Jetty"},
                    {"tag": "FT-1301", "x": 224, "y": 60, "w": 86, "h": 44, "sub": "Coriolis LACT"},
                    {"tag": "FV-1301", "x": 324, "y": 60, "w": 84, "h": 44, "sub": "Flow Valve"},
                    {"tag": "ESD-1301", "x": 422, "y": 60, "w": 92, "h": 44, "sub": "SIL-3 ESD"},
                    {"tag": "QDC-1301", "x": 528, "y": 60, "w": 96, "h": 44, "sub": "Dry-Break"},
                    {"tag": "MLA-1301", "x": 476, "y": 142, "w": 124, "h": 44, "sub": "Loading Arms"},
                    {"tag": "VRU-1301", "x": 224, "y": 142, "w": 136, "h": 44, "sub": "Vapor Recovery"},
                    {"tag": "PSV-1301", "x": 428, "y": 8, "w": 106, "h": 34, "sub": "Jetty Relief"},
                ],
            },
            "alarms": alarms,
            "equipment": eq,
            "equipment_by_tag": {e["tag"]: e for e in eq},
        }
        return self.last_snapshot


class StJamesSkidManager:
    SKID_ORDER = ["LOCAP-48", "CAPLINE-PS", "DOCK-PLAINS"]

    def __init__(self):
        self.locap = Locap48MainlineSkid()
        self.capline = Capline40LeakSkid()
        self.dock = DockPlainsMarineSkid()
        self.last_snapshots: Dict[str, Dict[str, Any]] = {}

    def reset_all(self):
        self.locap.reset()
        self.capline.reset()
        self.dock.reset()

    def step_all(
        self,
        *,
        offline_units: Set[str],
        unit_flows_bpcd: Dict[str, float],
        rho: float,
        wave_speed_m_s: float,
    ) -> Dict[str, Dict[str, Any]]:
        self.last_snapshots = {
            "LOCAP-48": self.locap.step(
                online="LOCAP-48" not in offline_units,
                flow_bpcd=float(unit_flows_bpcd.get("LOCAP-48", 0.0)),
                rho=rho,
                wave_speed_m_s=wave_speed_m_s,
            ),
            "CAPLINE-PS": self.capline.step(
                online="CAPLINE-PS" not in offline_units,
                flow_bpcd=float(unit_flows_bpcd.get("CAPLINE-PS", 0.0)),
            ),
            "DOCK-PLAINS": self.dock.step(
                online="DOCK-PLAINS" not in offline_units,
                loading_bpcd=float(unit_flows_bpcd.get("DOCK-PLAINS", 0.0)),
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
        if uid == "LOCAP-48":
            if patch.get("reset"):
                self.locap.reset()
            if patch.get("p1101_speed_pct") is not None:
                self.locap.p1101_speed_pct = max(40.0, min(105.0, float(patch["p1101_speed_pct"])))
            if patch.get("mov1101_pos_pct") is not None:
                self.locap.mov1101_pos_pct = max(5.0, min(100.0, float(patch["mov1101_pos_pct"])))
            if patch.get("surge_relief_auto") is not None:
                self.locap.surge_relief_auto = bool(patch["surge_relief_auto"])
            if patch.get("rapid_slam_active") is not None:
                self.locap.rapid_slam_active = bool(patch["rapid_slam_active"])
            return True

        if uid == "CAPLINE-PS":
            if patch.get("reset"):
                self.capline.reset()
            if patch.get("pv1201_pos_pct") is not None:
                self.capline.pv1201_pos_pct = max(10.0, min(100.0, float(patch["pv1201_pos_pct"])))
            if patch.get("leak_severity_bpcd") is not None:
                self.capline.leak_severity_bpcd = max(0.0, min(85000.0, float(patch["leak_severity_bpcd"])))
            if patch.get("mov1201_open") is not None:
                self.capline.mov1201_open = bool(patch["mov1201_open"])
            if patch.get("p1201a_running") is not None:
                self.capline.p1201a_running = bool(patch["p1201a_running"])
            return True

        if uid == "DOCK-PLAINS":
            if patch.get("reset"):
                self.dock.reset()
            if patch.get("fv1301_pos_pct") is not None:
                self.dock.fv1301_pos_pct = max(5.0, min(100.0, float(patch["fv1301_pos_pct"])))
            if patch.get("vru1301_running") is not None:
                self.dock.vru1301_running = bool(patch["vru1301_running"])
            if patch.get("esd1301_armed") is not None:
                self.dock.esd1301_armed = bool(patch["esd1301_armed"])
            return True

        return False
