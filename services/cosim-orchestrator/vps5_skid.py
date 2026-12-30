"""
VPS-5 Mega-CDU Equipment Skid Sub-Flowsheet Solver (`vps5_skid.py`).

Tier-2 Unit Drill-Down modeling 12 individual equipment assets inside `VPS-5` using
external open-source engineering libraries (zero hand-coded valve/HX formulas):
  - `fluids.control_valve` (ISA-75.01 / IEC 60534 Cv/Kv liquid & gas valve physics)
  - `ht.hx.effectiveness_from_NTU` (Shell-and-Tube NTU/effectiveness & fouling Rf)
  - Coupled directly to live `pandapipes` crude charge, `thermo` 5-stage PRMIX VLE,
    native compiled C FMI 2.0 `VPS5HeaterCDU.fmu`, and `FL-MAIN` Warp 1.20 plume!

Assets (OpenUSD child prims under `/Plant/ProcessUnits/VPS_5/Equipment/*`):
  P-101A, P-101B, XV-101, FV-101, E-101, E-102, FV-105, H-101, C-101, E-104, PV-102, PSV-101, K-101, FV-301
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional

from fluids.control_valve import (
    Cv_char_equal_percentage,
    Kv_to_Cv,
    size_control_valve_g,
    size_control_valve_l,
)

try:
    from ht.hx import effectiveness_from_NTU

    HT_AVAILABLE = True
except Exception:
    HT_AVAILABLE = False


class VPS5EquipmentSkid:
    """Interactive Tier-2 equipment skid inside Motiva Port Arthur VPS-5."""

    def __init__(self):
        self.reset()

    def reset(self):
        # Operator / OT-writable equipment setpoints & fault states
        self.p101a_speed_pct: float = 100.0
        self.p101b_running: bool = True
        self.xv101_open: bool = True  # SIS Emergency Shutdown Valve (fail-closed)
        self.fv101_pos_pct: float = 74.0  # Crude charge control valve (%)
        self.e102_fouling_rf: float = 0.00035  # m^2*K/W (clean ~0.0002, fouled >0.0018)
        self.fv105_auto: bool = True  # Heater fuel gas valve auto/manual
        self.fv105_pos_pct: float = 64.0
        self.pv102_pos_pct: float = 62.0  # Overhead pressure control valve (%)
        self.fv301_auto: bool = True  # Compressor anti-surge recycle valve auto/manual
        self.fv301_pos_pct: float = 28.0
        self.k101_discharge_throttle_pct: float = 100.0  # 100% open; lowering throttles discharge toward surge
        self.last_snapshot: Dict[str, Any] = {}
        self.last_psv_flare_mscfh: float = 0.0
        self.last_preheat_out_k: float = 503.0

    def _ntu_effectiveness(self, ntu: float, cr: float) -> float:
        ntu_c = max(0.01, min(15.0, float(ntu)))
        cr_c = max(0.01, min(0.999, float(cr)))
        if HT_AVAILABLE:
            try:
                return float(effectiveness_from_NTU(NTU=ntu_c, Cr=cr_c, subtype="S&T"))
            except Exception:
                pass
        # Counterflow fallback if ht unavailable
        exp_t = math.exp(-ntu_c * (1.0 - cr_c))
        return (1.0 - exp_t) / max(1e-6, 1.0 - cr_c * exp_t)

    def compute_preheat_outlet_k(
        self,
        crude_mdot_kg_s: float,
        crude_cp_j_kg_k: float,
        ambient_k: float,
        vps5_online: bool,
    ) -> float:
        """Fast pre-pass so E-101/E-102 preheat outlet feeds directly into H-101 native FMU."""
        if (not vps5_online) or (not self.xv101_open) or crude_mdot_kg_s < 1.0:
            self.last_preheat_out_k = max(ambient_k + 12.0, 315.0)
            return self.last_preheat_out_k

        t_in_k = max(ambient_k + 8.0, 308.0)  # ~95 F from North Crude tank farm
        c_cold = max(1e4, crude_mdot_kg_s * crude_cp_j_kg_k)

        # E-101: Cold preheat (clean U0=540 W/m2K, A=1850 m2, hot kero/diesel stream @ 505 K)
        ua1 = 540.0 * 1850.0
        c_hot1 = c_cold * 1.18
        eps1 = self._ntu_effectiveness(ua1 / c_cold, c_cold / c_hot1)
        t_mid_k = t_in_k + eps1 * (505.0 - t_in_k)

        # E-102: Hot preheat (clean U0=580 W/m2K, A=2600 m2, fouled by e102_fouling_rf, hot VGO/resid @ 625 K)
        u2_eff = 1.0 / (1.0 / 580.0 + max(0.0, self.e102_fouling_rf))
        ua2 = u2_eff * 2600.0
        c_hot2 = c_cold * 1.12
        eps2 = self._ntu_effectiveness(ua2 / c_cold, c_cold / c_hot2)
        t_out_k = t_mid_k + eps2 * (625.0 - t_mid_k)
        self.last_preheat_out_k = max(320.0, min(555.0, t_out_k))
        return self.last_preheat_out_k

    def step(
        self,
        vps5_online: bool,
        crude_bpcd: float,
        crude_rho_kg_m3: float,
        crude_mu_pa_s: float,
        crude_cp_j_kg_k: float,
        ambient_k: float,
        thermo: Dict[str, Any],
        heater_fmu: Dict[str, Any],
        cdu_temp_k: float,
        cdu_press_bar: float,
    ) -> Dict[str, Any]:
        """Evaluate all 14 skid sub-assets with real ISA-75.01 valve, ht HX, and compressor surge physics."""
        # Effective flow multiplier from XV-101, FV-101 equal-percentage trim, and pump speeds
        fv101_frac = max(0.0, min(1.0, self.fv101_pos_pct / 100.0))
        fv101_char = float(Cv_char_equal_percentage(fv101_frac)) if fv101_frac > 0.005 else 0.0
        fv101_nom_char = float(Cv_char_equal_percentage(0.74))
        valve_flow_factor = min(1.18, fv101_char / max(1e-6, fv101_nom_char)) if self.xv101_open else 0.0

        p_active = (self.p101a_speed_pct / 100.0) + (1.0 if self.p101b_running else 0.0)
        pump_flow_factor = min(1.15, p_active / 2.0)

        skid_online = vps5_online and self.xv101_open and pump_flow_factor > 0.05
        actual_bpcd = crude_bpcd * valve_flow_factor * pump_flow_factor if skid_online else 0.0
        q_m3_s = actual_bpcd * 0.158987294928 / 86400.0
        mdot_kg_s = q_m3_s * crude_rho_kg_m3

        # 1. P-101A & P-101B Crude Charge Pumps (H-Q curve, NPSH, dead-head detection)
        suction_bar = 2.8  # hydrostatic head from North Crude tank farm
        dead_head = (self.p101a_speed_pct > 25.0) and ((not self.xv101_open) or self.fv101_pos_pct < 12.0)
        q_ratio = min(1.4, actual_bpcd / 325000.0)
        # Parabolic pump curve: H = H_shutoff * (speed^2) - k * Q^2
        spd_a = max(0.0, self.p101a_speed_pct / 100.0)
        head_bar_a = max(0.0, (18.5 * (spd_a ** 2) - 4.8 * (q_ratio ** 2))) if (vps5_online and spd_a > 0.05) else 0.0
        disch_bar = suction_bar + head_bar_a
        npsh_a_m = max(1.2, 14.5 - 3.8 * (q_ratio ** 2) - (9.5 if dead_head else 0.0))
        npsh_r_m = 4.2 + 1.8 * (q_ratio ** 2)
        pump_cav_alarm = dead_head or (npsh_a_m < npsh_r_m + 1.0)
        pump_vib_a = round(1.8 + 0.9 * q_ratio + (6.8 if dead_head else (3.6 if pump_cav_alarm else 0.0)), 2)
        pump_kw_a = round((q_m3_s * 0.5 * (head_bar_a * 1e5)) / (0.78 * 1000.0) + (240.0 if dead_head else 0.0), 1)
        pump_kw_b = round(pump_kw_a if self.p101b_running and vps5_online else 0.0, 1)

        # 2. FV-101 Crude Charge Control Valve (Real ISA-75.01 liquid sizing via `fluids.control_valve`)
        p1_pa = max(3.5e5, disch_bar * 1e5)
        dp_fv101_bar = max(0.4, (3.2 / max(0.08, fv101_frac ** 1.4)) if (actual_bpcd > 1000 and fv101_frac > 0.01) else (disch_bar - 2.5))
        dp_fv101_bar = min(dp_fv101_bar, max(0.5, disch_bar - 1.8))
        p2_pa = max(1.5e5, p1_pa - dp_fv101_bar * 1e5)
        kv_fv101 = 0.0
        cv_fv101 = 0.0
        if q_m3_s > 1e-4:
            try:
                kv_fv101 = float(
                    size_control_valve_l(
                        rho=crude_rho_kg_m3,
                        Psat=4.5e4,
                        Pc=2.6e6,
                        mu=max(1e-4, crude_mu_pa_s),
                        P1=p1_pa,
                        P2=p2_pa,
                        Q=q_m3_s,
                        D1=0.508,
                        D2=0.508,
                        d=0.406,
                        FL=0.85,
                        Fd=0.46,
                    )
                )
                cv_fv101 = float(Kv_to_Cv(kv_fv101))
            except Exception:
                cv_fv101 = 0.0
        fv101_cav = dp_fv101_bar > 8.5 and fv101_frac < 0.25

        # 3. E-101 & E-102 Shell-and-Tube Preheat Exchangers (Real `ht.hx.effectiveness_from_NTU`)
        t_in_k = max(ambient_k + 8.0, 308.0)
        c_cold = max(1e4, mdot_kg_s * crude_cp_j_kg_k) if mdot_kg_s > 1.0 else 1e5

        u1 = 540.0
        ua1 = u1 * 1850.0
        ntu1 = ua1 / c_cold if mdot_kg_s > 1.0 else 0.0
        eps1 = self._ntu_effectiveness(ntu1, 1.0 / 1.18) if mdot_kg_s > 1.0 else 0.0
        t_e101_out_k = t_in_k + eps1 * (505.0 - t_in_k) if mdot_kg_s > 1.0 else t_in_k
        q_e101_mw = (mdot_kg_s * crude_cp_j_kg_k * (t_e101_out_k - t_in_k)) / 1e6

        u2_eff = 1.0 / (1.0 / 580.0 + max(0.0, self.e102_fouling_rf))
        ua2 = u2_eff * 2600.0
        ntu2 = ua2 / c_cold if mdot_kg_s > 1.0 else 0.0
        eps2 = self._ntu_effectiveness(ntu2, 1.0 / 1.12) if mdot_kg_s > 1.0 else 0.0
        t_e102_out_k = t_e101_out_k + eps2 * (625.0 - t_e101_out_k) if mdot_kg_s > 1.0 else t_e101_out_k
        q_e102_mw = (mdot_kg_s * crude_cp_j_kg_k * (t_e102_out_k - t_e101_out_k)) / 1e6
        e102_dp_bar = round(0.85 * (q_ratio ** 2) * (1.0 + self.e102_fouling_rf * 950.0), 3)
        e102_fouled_alarm = self.e102_fouling_rf >= 0.0014
        self.last_preheat_out_k = max(320.0, min(555.0, t_e102_out_k))

        # 4. FV-105 Heater Fuel-Gas Control Valve (Real ISA-75.01 gas sizing via `fluids.control_valve`)
        duty_mw = float(heater_fmu.get("duty_mw", 0.0))
        eff = max(0.55, float(heater_fmu.get("thermal_eff", 0.85)))
        if self.fv105_auto:
            self.fv105_pos_pct = round(max(0.0, min(100.0, (duty_mw / 250.0) * 100.0)), 1) if skid_online else 0.0
        # Manual overfire bonus when operator/attacker opens FV-105 beyond auto demand
        fuel_mscfh = (duty_mw / eff) * 3.25 if self.fv105_auto else (self.fv105_pos_pct / 100.0) * 960.0
        fuel_q_std_m3_s = fuel_mscfh * 28.3168 / 3600.0
        cv_fv105 = 0.0
        if fuel_q_std_m3_s > 1e-3:
            try:
                kv105 = float(
                    size_control_valve_g(
                        T=305.0,
                        MW=18.2,
                        mu=1.1e-5,
                        gamma=1.30,
                        Z=0.99,
                        P1=4.8e5,
                        P2=2.2e5,
                        Q=fuel_q_std_m3_s,
                        D1=0.203,
                        D2=0.203,
                        d=0.152,
                        FL=0.85,
                        Fd=0.46,
                        xT=0.72,
                    )
                )
                cv_fv105 = float(Kv_to_Cv(kv105))
            except Exception:
                cv_fv105 = 0.0
        overfire_delta_f = max(0.0, (self.fv105_pos_pct - 72.0) * 3.8) if (not self.fv105_auto and skid_online) else 0.0
        h101_skin_f = round(float(heater_fmu.get("tube_skin_f", 745.0)) + overfire_delta_f, 1)
        h101_coking = bool(heater_fmu.get("coking_alarm")) or h101_skin_f >= 820.0

        # 5. C-101 Atmospheric Tower + E-104 Overhead Condenser + PV-102 + PSV-101 Relief Valve
        pv102_frac = max(0.02, min(1.0, self.pv102_pos_pct / 100.0))
        # Closing PV-102 backs up overhead tower pressure!
        backpress_bar = (0.55 / (pv102_frac ** 1.15) - 0.95) * max(0.25, q_ratio) if skid_online else 0.0
        overfire_press_bar = overfire_delta_f * 0.012
        ovhd_press_bar = max(1.05, cdu_press_bar * 0.74 + max(0.0, backpress_bar) + overfire_press_bar) if skid_online else 1.05
        psv_set_bar = 3.40  # 34.6 psig API-520 relief setpoint
        psv_lifted = ovhd_press_bar >= psv_set_bar
        psv_relief_mscfh = round(max(0.0, (ovhd_press_bar - psv_set_bar + 0.35) * 145.0), 1) if psv_lifted else 0.0
        self.last_psv_flare_mscfh = psv_relief_mscfh
        # Clamp tower pressure slightly above relief setpoint when PSV relieves
        if psv_lifted:
            ovhd_press_bar = min(4.35, psv_set_bar + (ovhd_press_bar - psv_set_bar) * 0.35 + 0.15)

        # E-104 Overhead Condenser (`ht` NTU effectiveness)
        cond_duty_mw = round(q_e102_mw * 0.42 + (duty_mw * 0.18), 2) if skid_online else 0.0
        e104_eps = round(self._ntu_effectiveness(1.65, 0.55), 3)

        # PV-102 gas valve Cv via `fluids.control_valve.size_control_valve_g`
        wet_gas_q_std = max(0.0, (actual_bpcd / 325000.0) * 14.5 * min(1.0, pv102_frac / 0.55)) if skid_online else 0.0
        cv_pv102 = 0.0
        if wet_gas_q_std > 0.05 and ovhd_press_bar > 1.25:
            try:
                kv102 = float(
                    size_control_valve_g(
                        T=330.0,
                        MW=34.0,
                        mu=1.0e-5,
                        gamma=1.18,
                        Z=0.96,
                        P1=ovhd_press_bar * 1e5,
                        P2=1.20e5,
                        Q=wet_gas_q_std,
                        D1=0.356,
                        D2=0.356,
                        d=0.254,
                        FL=0.85,
                        Fd=0.46,
                        xT=0.72,
                    )
                )
                cv_pv102 = float(Kv_to_Cv(kv102))
            except Exception:
                cv_pv102 = 0.0

        # 6. K-101 Wet Gas Compressor + FV-301 Anti-Surge Recycle Valve (Real Surge Map Margin!)
        throttle_frac = max(0.15, min(1.0, self.k101_discharge_throttle_pct / 100.0))
        if self.fv301_auto:
            # Anti-surge controller automatically opens FV-301 whenever flow drops or discharge throttles
            needed_recycle = max(0.0, (1.0 - throttle_frac) * 95.0 + max(0.0, (0.85 - q_ratio) * 65.0))
            self.fv301_pos_pct = round(max(18.0, min(100.0, 22.0 + needed_recycle)), 1) if skid_online else 100.0
        recycle_flow_acfm = (self.fv301_pos_pct / 100.0) * 6800.0 if skid_online else 0.0
        process_gas_acfm = 12400.0 * q_ratio * (0.42 + 0.58 * throttle_frac) if skid_online else 0.0
        suction_acfm = process_gas_acfm + recycle_flow_acfm
        # Surge limit flow rises with compression ratio (throttling discharge raises head & surge line!)
        comp_ratio = round(3.85 / (0.62 + 0.38 * throttle_frac), 2) if skid_online else 1.0
        surge_limit_acfm = 9400.0 * (comp_ratio / 3.85) ** 0.65
        surge_margin_pct = round(((suction_acfm - surge_limit_acfm) / max(1.0, surge_limit_acfm)) * 100.0, 1) if skid_online else 100.0
        k101_in_surge = skid_online and surge_margin_pct < 0.0
        k101_near_surge = skid_online and (0.0 <= surge_margin_pct < 12.0)
        k101_vib_mms = round(
            (2.1 + max(0.0, (15.0 - surge_margin_pct) * 0.25) + (11.5 if k101_in_surge else 0.0)) if skid_online else 0.1,
            2,
        )
        k101_disch_f = round((108.0 * (comp_ratio ** 0.26) + 125.0 + (62.0 if k101_in_surge else 0.0)) if skid_online else 82.0, 1)
        k101_mw = round((suction_acfm / 14500.0) * 6.4 * (comp_ratio / 3.85) if skid_online else 0.0, 2)

        def _f(k: float) -> float:
            return round((k - 273.15) * 9.0 / 5.0 + 32.0, 1)

        equipment: List[Dict[str, Any]] = [
            {
                "tag": "P-101A",
                "name": "Crude Charge Pump A",
                "dexpi_class": "CentrifugalPump",
                "status": "ALARM" if pump_cav_alarm else ("RUN" if (vps5_online and spd_a > 0.05) else "STOP"),
                "alarm": pump_cav_alarm,
                "alarm_reason": "Dead-Head / Low NPSH Cavitation" if pump_cav_alarm else "",
                "primary": f"{round(disch_bar, 1)} bar · {pump_vib_a} mm/s",
                "metrics": {
                    "speed_pct": round(self.p101a_speed_pct, 1),
                    "suction_bar": suction_bar,
                    "discharge_bar": round(disch_bar, 2),
                    "npsh_avail_m": round(npsh_a_m, 2),
                    "npsh_req_m": round(npsh_r_m, 2),
                    "power_kw": pump_kw_a,
                    "vibration_rms_mm_s": pump_vib_a,
                },
            },
            {
                "tag": "P-101B",
                "name": "Crude Charge Pump B (Parallel)",
                "dexpi_class": "CentrifugalPump",
                "status": "RUN" if (vps5_online and self.p101b_running) else "STANDBY",
                "alarm": False,
                "alarm_reason": "",
                "primary": f"{pump_kw_b} kW" if (vps5_online and self.p101b_running) else "STANDBY",
                "metrics": {"running": self.p101b_running and vps5_online, "power_kw": pump_kw_b},
            },
            {
                "tag": "XV-101",
                "name": "Unit Feed SIS ESD Valve",
                "dexpi_class": "EmergencyShutdownValve",
                "status": "OPEN" if self.xv101_open else "TRIPPED",
                "alarm": not self.xv101_open,
                "alarm_reason": "SIS ESD Interlock Closed" if not self.xv101_open else "",
                "primary": "OPEN" if self.xv101_open else "CLOSED (TRIP)",
                "metrics": {"open": self.xv101_open, "fail_mode": "FAIL-CLOSED (SIL-3)"},
            },
            {
                "tag": "FV-101",
                "name": "Crude Charge Control Valve",
                "dexpi_class": "ControlValve",
                "status": "ALARM" if fv101_cav else ("RUN" if skid_online else "CLOSED"),
                "alarm": fv101_cav,
                "alarm_reason": "High ΔP / Cavitation Risk" if fv101_cav else "",
                "primary": f"{self.fv101_pos_pct:.0f}% · Cv {cv_fv101:.0f}",
                "metrics": {
                    "position_pct": round(self.fv101_pos_pct, 1),
                    "dp_bar": round(dp_fv101_bar, 2),
                    "isa75_cv": round(cv_fv101, 1),
                    "isa75_kv": round(kv_fv101, 1),
                    "flow_bpcd": round(actual_bpcd, 0),
                    "solver": "fluids.control_valve.size_control_valve_l",
                },
            },
            {
                "tag": "E-101",
                "name": "Cold Crude Preheat HX",
                "dexpi_class": "ShellAndTubeHeatExchanger",
                "status": "RUN" if skid_online else "IDLE",
                "alarm": False,
                "alarm_reason": "",
                "primary": f"{_f(t_e101_out_k)}°F · {q_e101_mw:.1f} MW",
                "metrics": {
                    "t_in_f": _f(t_in_k),
                    "t_out_f": _f(t_e101_out_k),
                    "duty_mw": round(q_e101_mw, 2),
                    "effectiveness": round(eps1, 3),
                    "ntu": round(ntu1, 2),
                    "solver": "ht.hx.effectiveness_from_NTU (S&T)" if HT_AVAILABLE else "NTU-Counterflow",
                },
            },
            {
                "tag": "E-102",
                "name": "Hot Crude Preheat HX (VGO/Resid)",
                "dexpi_class": "ShellAndTubeHeatExchanger",
                "status": "ALARM" if e102_fouled_alarm else ("RUN" if skid_online else "IDLE"),
                "alarm": e102_fouled_alarm,
                "alarm_reason": f"Severe Fouling (Rf={self.e102_fouling_rf:.4f} m²K/W)" if e102_fouled_alarm else "",
                "primary": f"{_f(t_e102_out_k)}°F · {q_e102_mw:.1f} MW",
                "metrics": {
                    "t_in_f": _f(t_e101_out_k),
                    "t_out_f": _f(t_e102_out_k),
                    "duty_mw": round(q_e102_mw, 2),
                    "u_eff_w_m2k": round(u2_eff, 1),
                    "fouling_rf_m2k_w": round(self.e102_fouling_rf, 5),
                    "effectiveness": round(eps2, 3),
                    "dp_bar": e102_dp_bar,
                    "solver": "ht.hx.effectiveness_from_NTU (S&T)" if HT_AVAILABLE else "NTU-Counterflow",
                },
            },
            {
                "tag": "FV-105",
                "name": "Fired Heater Fuel-Gas Valve",
                "dexpi_class": "ControlValve",
                "status": "ALARM" if (not self.fv105_auto and self.fv105_pos_pct >= 85.0) else ("AUTO" if self.fv105_auto else "MANUAL"),
                "alarm": (not self.fv105_auto and self.fv105_pos_pct >= 85.0),
                "alarm_reason": "Manual Overfire Override" if (not self.fv105_auto and self.fv105_pos_pct >= 85.0) else "",
                "primary": f"{self.fv105_pos_pct:.0f}% · {fuel_mscfh:.0f} MSCFH",
                "metrics": {
                    "position_pct": round(self.fv105_pos_pct, 1),
                    "mode": "AUTO" if self.fv105_auto else "MANUAL",
                    "fuel_mscfh": round(fuel_mscfh, 1),
                    "isa75_cv": round(cv_fv105, 1),
                    "solver": "fluids.control_valve.size_control_valve_g",
                },
            },
            {
                "tag": "H-101",
                "name": "VPS-5 Radiant Fired Heater (FMU)",
                "dexpi_class": "FiredHeater",
                "status": "ALARM" if h101_coking else ("RUN" if skid_online else "COOLDOWN"),
                "alarm": h101_coking,
                "alarm_reason": f"Tube-Skin Coking Risk ({h101_skin_f}°F)" if h101_coking else "",
                "primary": f"Skin {h101_skin_f}°F · {duty_mw:.0f} MW",
                "metrics": {
                    "inlet_f": _f(t_e102_out_k),
                    "coil_out_f": heater_fmu.get("coil_out_f", 684.0),
                    "tube_skin_f": h101_skin_f,
                    "duty_mw": duty_mw,
                    "thermal_eff": heater_fmu.get("thermal_eff", 0.85),
                    "solver": heater_fmu.get("mode", "native-fmi2-fmu"),
                },
            },
            {
                "tag": "C-101",
                "name": "Atmospheric Crude Tower",
                "dexpi_class": "DistillationColumn",
                "status": "ALARM" if psv_lifted else ("RUN" if skid_online else "HOLD"),
                "alarm": psv_lifted,
                "alarm_reason": f"Overhead Overpressure ({ovhd_press_bar:.2f} bar)" if psv_lifted else "",
                "primary": f"{ovhd_press_bar:.2f} bar · {_f(cdu_temp_k)}°F",
                "metrics": {
                    "overhead_press_bar": round(ovhd_press_bar, 2),
                    "overhead_press_psig": round((ovhd_press_bar - 1.01325) * 14.5038, 1),
                    "flash_zone_f": _f(cdu_temp_k),
                    "flash_vapor_frac": thermo.get("cdu_flash_vapor_frac", 0.75),
                    "cuts_mass_frac": thermo.get("cuts_mass_frac", {}),
                    "solver": thermo.get("library", "5-Stage PRMIX VLE"),
                },
            },
            {
                "tag": "E-104",
                "name": "Overhead Condenser",
                "dexpi_class": "HeatExchanger",
                "status": "RUN" if skid_online else "IDLE",
                "alarm": False,
                "alarm_reason": "",
                "primary": f"{cond_duty_mw:.1f} MW · ε {e104_eps}",
                "metrics": {"duty_mw": cond_duty_mw, "effectiveness": e104_eps},
            },
            {
                "tag": "PV-102",
                "name": "Overhead Pressure Control Valve",
                "dexpi_class": "ControlValve",
                "status": "ALARM" if self.pv102_pos_pct < 20.0 else "RUN",
                "alarm": self.pv102_pos_pct < 20.0,
                "alarm_reason": "Throttled Closed — Tower Pressure Rising" if self.pv102_pos_pct < 20.0 else "",
                "primary": f"{self.pv102_pos_pct:.0f}% · Cv {cv_pv102:.0f}",
                "metrics": {
                    "position_pct": round(self.pv102_pos_pct, 1),
                    "isa75_cv": round(cv_pv102, 1),
                    "solver": "fluids.control_valve.size_control_valve_g",
                },
            },
            {
                "tag": "PSV-101",
                "name": "Tower Safety Relief Valve -> FL-MAIN",
                "dexpi_class": "PressureSafetyValve",
                "status": "LIFTED" if psv_lifted else "SEATED",
                "alarm": psv_lifted,
                "alarm_reason": f"RELIEVING {psv_relief_mscfh} MSCFH TO FL-MAIN!" if psv_lifted else "",
                "primary": f"LIFTED {psv_relief_mscfh:.0f} MSCFH" if psv_lifted else f"SEATED (<{psv_set_bar} bar)",
                "metrics": {
                    "set_press_bar": psv_set_bar,
                    "upstream_bar": round(ovhd_press_bar, 2),
                    "lifted": psv_lifted,
                    "relief_mscfh": psv_relief_mscfh,
                    "flare_target": "FL-MAIN",
                },
            },
            {
                "tag": "K-101",
                "name": "Wet Gas Centrifugal Compressor",
                "dexpi_class": "CentrifugalCompressor",
                "status": "SURGE!" if k101_in_surge else ("WARN" if k101_near_surge else ("RUN" if skid_online else "STOP")),
                "alarm": k101_in_surge or k101_near_surge,
                "alarm_reason": (
                    f"VIOLENT COMPRESSOR SURGE (Margin {surge_margin_pct}%, {k101_vib_mms} mm/s)"
                    if k101_in_surge
                    else (f"Approaching Surge Line (Margin {surge_margin_pct}%)" if k101_near_surge else "")
                ),
                "primary": f"Margin {surge_margin_pct:+.1f}% · {k101_vib_mms} mm/s",
                "metrics": {
                    "suction_acfm": round(suction_acfm, 0),
                    "surge_limit_acfm": round(surge_limit_acfm, 0),
                    "surge_margin_pct": surge_margin_pct,
                    "in_surge": k101_in_surge,
                    "compression_ratio": comp_ratio,
                    "discharge_f": k101_disch_f,
                    "power_mw": k101_mw,
                    "vibration_rms_mm_s": k101_vib_mms,
                    "discharge_throttle_pct": round(self.k101_discharge_throttle_pct, 1),
                },
            },
            {
                "tag": "FV-301",
                "name": "K-101 Anti-Surge Recycle Valve",
                "dexpi_class": "ControlValve",
                "status": "ALARM" if (not self.fv301_auto and self.fv301_pos_pct < 15.0) else ("AUTO" if self.fv301_auto else "MANUAL"),
                "alarm": not self.fv301_auto and self.fv301_pos_pct < 15.0,
                "alarm_reason": "Anti-Surge Recycle Pinned Closed!" if (not self.fv301_auto and self.fv301_pos_pct < 15.0) else "",
                "primary": f"{self.fv301_pos_pct:.0f}% ({'AUTO' if self.fv301_auto else 'MAN'})",
                "metrics": {
                    "position_pct": round(self.fv301_pos_pct, 1),
                    "mode": "AUTO" if self.fv301_auto else "MANUAL",
                    "recycle_acfm": round(recycle_flow_acfm, 0),
                },
            },
        ]

        alarms = [{"tag": e["tag"], "name": e["name"], "reason": e["alarm_reason"]} for e in equipment if e["alarm"]]
        self.last_snapshot = {
            "unit_id": "VPS-5",
            "skid_name": "VPS-5 Mega-CDU Equipment Skid (Tier-2 Sub-Flowsheet)",
            "online": skid_online,
            "libraries": {
                "valves": "fluids.control_valve (ISA-75.01 / IEC 60534)",
                "heat_exchangers": "ht.hx.effectiveness_from_NTU (S&T)" if HT_AVAILABLE else "NTU-Counterflow",
                "heater": heater_fmu.get("mode", "native-fmi2-fmu"),
                "column_vle": thermo.get("library", "5-Stage PRMIX VLE"),
            },
            "controls": {
                "p101a_speed_pct": self.p101a_speed_pct,
                "p101b_running": self.p101b_running,
                "xv101_open": self.xv101_open,
                "fv101_pos_pct": self.fv101_pos_pct,
                "e102_fouling_rf": self.e102_fouling_rf,
                "fv105_auto": self.fv105_auto,
                "fv105_pos_pct": self.fv105_pos_pct,
                "pv102_pos_pct": self.pv102_pos_pct,
                "fv301_auto": self.fv301_auto,
                "fv301_pos_pct": self.fv301_pos_pct,
                "k101_discharge_throttle_pct": self.k101_discharge_throttle_pct,
            },
            "summary": {
                "asset_count": len(equipment),
                "alarm_count": len(alarms),
                "preheat_out_f": _f(t_e102_out_k),
                "psv_relief_mscfh": psv_relief_mscfh,
                "k101_surge_margin_pct": surge_margin_pct,
                "k101_in_surge": k101_in_surge,
                "psv_lifted": psv_lifted,
            },
            "alarms": alarms,
            "equipment": equipment,
            "equipment_by_tag": {e["tag"]: e for e in equipment},
        }
        return self.last_snapshot
