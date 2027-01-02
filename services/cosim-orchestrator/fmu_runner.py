"""
FMI 2.0 / 3.0 Co-Simulation Runner (`FMPy`).

Discovers and natively executes compiled FMI 2.0 `.fmu` binaries in `/app/fmus/`
(including our compiled `VPS5HeaterCDU.fmu` RK4 heater/column FMU) using
`fmpy.fmi2.FMU2Slave` (`setReal`, `doStep`, `getReal`).
"""

from __future__ import annotations

import math
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import fmpy
from fmpy import extract, read_model_description
from fmpy.fmi2 import FMU2Slave

# Runtime per-FMU solver mode registry ("native_fmu" vs "algebraic") + last step timing (µs)
FMU_REGISTRY_META: Dict[str, Dict[str, str]] = {
    "VPS5HeaterCDU": {
        "label": "Fired Heater CDU (VPS-5 / PSLA-7)",
        "sites": "Motiva Port Arthur · Exxon Baton Rouge",
    },
    "FCCURiserRegen": {
        "label": "FCCU Riser & Regenerator (FCCU-3 / PCLA-3)",
        "sites": "Motiva Port Arthur · Exxon Baton Rouge",
    },
    "C3MRLiquefaction": {
        "label": "C3MR Cryogenic LNG Train (TRAIN-1..6)",
        "sites": "Sabine Pass LNG",
    },
    "EOReactorCSTR": {
        "label": "EO Exothermic CSTR (EO-EG-1 / EO-MEG)",
        "sites": "BASF Geismar · Shell Geismar",
    },
    "SHOPOligomerReactor": {
        "label": "SHOP Oligomerization Reactor (SHOP-AO4)",
        "sites": "Shell Geismar",
    },
    "EthaneCrackerFurnace": {
        "label": "Ethane Pyrolysis Furnace (CRACKER-FURN)",
        "sites": "Lake Charles Cracker",
    },
    "DelayedCokerDrum": {
        "label": "Delayed Coker Drum & Foam (COKER-2)",
        "sites": "Exxon Baton Rouge",
    },
    "LDPETubularReactor": {
        "label": "2,600-Bar LDPE Tubular Reactor (LDPE-1)",
        "sites": "Lake Charles Cracker",
    },
}
FMU_SOLVER_MODES: Dict[str, str] = {k: "native_fmu" for k in FMU_REGISTRY_META}
FMU_LAST_TIMING_US: Dict[str, float] = {k: 0.0 for k in FMU_REGISTRY_META}


def get_fmu_solver_settings() -> Dict[str, Any]:
    return {
        "modes": dict(FMU_SOLVER_MODES),
        "timing_us": {k: round(v, 1) for k, v in FMU_LAST_TIMING_US.items()},
        "catalog": [
            {
                "name": name,
                "label": meta["label"],
                "sites": meta["sites"],
                "mode": FMU_SOLVER_MODES.get(name, "native_fmu"),
                "last_solve_us": round(FMU_LAST_TIMING_US.get(name, 0.0), 1),
            }
            for name, meta in FMU_REGISTRY_META.items()
        ],
    }


def set_fmu_solver_mode(name: str, mode: str) -> bool:
    if name not in FMU_SOLVER_MODES:
        return False
    m = "algebraic" if str(mode).strip().lower() in ("algebraic", "fast", "approx") else "native_fmu"
    FMU_SOLVER_MODES[name] = m
    return True


class FMIUnitRunner:
    def __init__(self, fmu_dir: str = "/app/fmus"):
        self.fmu_dir = Path(fmu_dir)
        self.fmpy_version = getattr(fmpy, "__version__", "0.3.x")
        self.loaded_fmus: List[Dict[str, Any]] = []
        self._slaves: List[Tuple[FMU2Slave, Any, Dict[str, int]]] = []
        self._vps5_slave: Optional[Tuple[FMU2Slave, Dict[str, int]]] = None
        self._sim_time_s: float = 0.0
        self._discover_fmus()

    def _discover_fmus(self):
        if not self.fmu_dir.exists():
            return
        for fmu_path in sorted(self.fmu_dir.glob("*.fmu")):
            try:
                md = read_model_description(str(fmu_path))
                if md.modelName in ("EOReactorCSTR", "EthaneCrackerFurnace", "FCCURiserRegen", "C3MRLiquefaction", "SHOPOligomerReactor", "DelayedCokerDrum", "LDPETubularReactor"):
                    continue
                unzipdir = extract(str(fmu_path))
                if md.coSimulation is None:
                    continue
                slave = FMU2Slave(
                    guid=md.guid,
                    unzipDirectory=unzipdir,
                    modelIdentifier=md.coSimulation.modelIdentifier,
                    instanceName=fmu_path.stem,
                )
                slave.instantiate()
                slave.setupExperiment(startTime=0.0)
                slave.enterInitializationMode()
                slave.exitInitializationMode()
                vrs = {v.name: v.valueReference for v in md.modelVariables}
                self._slaves.append((slave, md, vrs))
                if md.modelName == "VPS5HeaterCDU":
                    self._vps5_slave = (slave, vrs)
                self.loaded_fmus.append(
                    {
                        "name": md.modelName,
                        "file": fmu_path.name,
                        "fmi_version": md.fmiVersion,
                        "variables": len(vrs),
                        "native_binary": True,
                    }
                )
            except Exception as exc:
                self.loaded_fmus.append({"file": fmu_path.name, "error": str(exc), "native_binary": False})

    def reset(self):
        self._sim_time_s = 0.0
        for slave, _, _ in self._slaves:
            try:
                slave.reset()
                slave.setupExperiment(startTime=0.0)
                slave.enterInitializationMode()
                slave.exitInitializationMode()
            except Exception:
                pass

    def do_step(
        self,
        current_time_s: float,
        dt_s: float,
        crude_mdot_kg_s: float,
        crude_cp_j_kg_k: float,
        inlet_temp_k: float,
        target_outlet_k: float,
        fouling_factor: float,
        ambient_temp_k: float,
        online: bool,
    ) -> Dict[str, Any]:
        """Executes one native FMI 2.0 `doStep` (or fast algebraic mode when toggled in Settings)."""
        fmu_outputs: Dict[str, Any] = {}
        vps5_out: Dict[str, Any] = {}

        t0 = time.perf_counter()
        use_alg = FMU_SOLVER_MODES.get("VPS5HeaterCDU", "native_fmu") == "algebraic"
        if use_alg or self._vps5_slave is None:
            # Fast steady-state algebraic surrogate (no RK4 thermal inertia lag)
            coil_k = float(target_outlet_k) if online else float(ambient_temp_k)
            dt_c = max(0.0, coil_k - float(inlet_temp_k))
            duty_mw = (float(crude_mdot_kg_s) * float(crude_cp_j_kg_k) * dt_c) / 1e6 if online else 0.0
            eff = max(0.68, 0.875 - 0.14 * float(fouling_factor))
            skin_k = coil_k + (36.0 + 135.0 * float(fouling_factor)) if online else float(ambient_temp_k)
            flash_k = coil_k - 7.5 if online else float(ambient_temp_k)
            press_bar = 2.15 + 0.002 * max(0.0, coil_k - 630.0) if online else 1.05
            solve_us = (time.perf_counter() - t0) * 1e6
            FMU_LAST_TIMING_US["VPS5HeaterCDU"] = solve_us
            vps5_out = {
                "mode": "fast-algebraic (FMU bypassed)",
                "solver_mode": "algebraic",
                "solve_us": round(solve_us, 1),
                "online": online,
                "crude_mdot_kg_s": round(crude_mdot_kg_s, 2),
                "crude_cp_j_kg_k": round(crude_cp_j_kg_k, 1),
                "inlet_temp_k": round(inlet_temp_k, 2),
                "coil_out_k": round(coil_k, 2),
                "coil_out_f": round((coil_k - 273.15) * 9.0 / 5.0 + 32.0, 1),
                "tube_skin_k": round(skin_k, 2),
                "tube_skin_f": round((skin_k - 273.15) * 9.0 / 5.0 + 32.0, 1),
                "col_flash_k": round(flash_k, 2),
                "col_press_bar": round(press_bar, 3),
                "duty_mw": round(duty_mw, 2),
                "thermal_eff": round(eff, 3),
                "coking_alarm": skin_k >= 710.9,
            }
            fmu_outputs["VPS5HeaterCDU"] = vps5_out
        elif self._vps5_slave is not None:
            slave, vrs = self._vps5_slave
            in_refs = [
                vrs["crude_mdot_kg_s"],
                vrs["crude_cp_j_kg_k"],
                vrs["inlet_temp_k"],
                vrs["target_outlet_k"],
                vrs["fouling_factor"],
                vrs["ambient_temp_k"],
                vrs["online_flag"],
            ]
            in_vals = [
                float(crude_mdot_kg_s),
                float(crude_cp_j_kg_k),
                float(inlet_temp_k),
                float(target_outlet_k),
                float(fouling_factor),
                float(ambient_temp_k),
                1.0 if online else 0.0,
            ]
            slave.setReal(in_refs, in_vals)
            slave.doStep(currentCommunicationPoint=float(current_time_s), communicationStepSize=float(max(0.0, dt_s)))

            out_refs = [
                vrs["coil_out_k"],
                vrs["tube_skin_k"],
                vrs["duty_mw"],
                vrs["col_flash_k"],
                vrs["col_press_bar"],
                vrs["thermal_eff"],
            ]
            coil_k, skin_k, duty_mw, flash_k, press_bar, eff = slave.getReal(out_refs)
            solve_us = (time.perf_counter() - t0) * 1e6
            FMU_LAST_TIMING_US["VPS5HeaterCDU"] = solve_us
            vps5_out = {
                "mode": "native-fmi2-fmu (VPS5HeaterCDU.fmu)",
                "solver_mode": "native_fmu",
                "solve_us": round(solve_us, 1),
                "online": online,
                "crude_mdot_kg_s": round(crude_mdot_kg_s, 2),
                "crude_cp_j_kg_k": round(crude_cp_j_kg_k, 1),
                "inlet_temp_k": round(inlet_temp_k, 2),
                "coil_out_k": round(float(coil_k), 2),
                "coil_out_f": round((float(coil_k) - 273.15) * 9.0 / 5.0 + 32.0, 1),
                "tube_skin_k": round(float(skin_k), 2),
                "tube_skin_f": round((float(skin_k) - 273.15) * 9.0 / 5.0 + 32.0, 1),
                "col_flash_k": round(float(flash_k), 2),
                "col_press_bar": round(float(press_bar), 3),
                "duty_mw": round(float(duty_mw), 2),
                "thermal_eff": round(float(eff), 3),
                "coking_alarm": float(skin_k) >= 710.9,  # >= 820 F
            }
            fmu_outputs["VPS5HeaterCDU"] = vps5_out

        # Step any additional user-mounted FMUs in /app/fmus/
        for slave, md, vrs in self._slaves:
            if md.modelName == "VPS5HeaterCDU":
                continue
            if dt_s > 0.0:
                slave.doStep(currentCommunicationPoint=float(current_time_s), communicationStepSize=float(dt_s))
            vals = {}
            for name, vr in list(vrs.items())[:12]:
                try:
                    vals[name] = round(float(slave.getReal([vr])[0]), 4)
                except Exception:
                    pass
            fmu_outputs[md.modelName] = vals

        self._sim_time_s = current_time_s + dt_s
        return {
            "fmpy_version": self.fmpy_version,
            "native_fmus": self.loaded_fmus,
            "native_fmu_outputs": fmu_outputs,
            "vps5_fired_heater": vps5_out,
        }


class EOReactorFMURunner:
    """Dedicated native FMI 2.0 runner for BASF Geismar's `EOReactorCSTR.fmu`."""

    def __init__(self, fmu_dir: str = "/app/fmus"):
        self.fmu_dir = Path(fmu_dir)
        self.fmpy_version = getattr(fmpy, "__version__", "0.3.x")
        self.loaded_fmus: List[Dict[str, Any]] = []
        self._slave: Optional[FMU2Slave] = None
        self._vrs: Dict[str, int] = {}
        self._discover()

    def _discover(self):
        fmu_path = self.fmu_dir / "EOReactorCSTR.fmu"
        if not fmu_path.exists():
            return
        try:
            md = read_model_description(str(fmu_path))
            unzipdir = extract(str(fmu_path))
            slave = FMU2Slave(
                guid=md.guid,
                unzipDirectory=unzipdir,
                modelIdentifier=md.coSimulation.modelIdentifier,
                instanceName="EOReactorCSTR",
            )
            slave.instantiate()
            slave.setupExperiment(startTime=0.0)
            slave.enterInitializationMode()
            slave.exitInitializationMode()
            self._vrs = {v.name: v.valueReference for v in md.modelVariables}
            self._slave = slave
            self.loaded_fmus.append(
                {
                    "name": md.modelName,
                    "file": fmu_path.name,
                    "fmi_version": md.fmiVersion,
                    "variables": len(self._vrs),
                    "native_binary": True,
                }
            )
        except Exception as exc:
            self.loaded_fmus.append({"file": fmu_path.name, "error": str(exc), "native_binary": False})

    def reset(self):
        if self._slave is not None:
            try:
                self._slave.reset()
                self._slave.setupExperiment(startTime=0.0)
                self._slave.enterInitializationMode()
                self._slave.exitInitializationMode()
            except Exception:
                pass

    def do_step(
        self,
        *,
        current_time_s: float,
        dt_s: float,
        ethylene_feed_kg_s: float,
        o2_mol_pct: float,
        coolant_flow_frac: float,
        fouling_factor: float,
        quench_active: bool,
        ambient_temp_k: float,
        online: bool,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        use_alg = FMU_SOLVER_MODES.get("EOReactorCSTR", "native_fmu") == "algebraic"
        if use_alg or self._slave is None:
            if not online or quench_active:
                t_r_c, t_j_c, p_bar, sel_pct, exo_mw, eo_th = 185.0 if quench_active else 210.0, 180.0, 14.5, 85.0, 4.0, 0.0
            else:
                cool = max(0.15, float(coolant_flow_frac))
                t_r_c = 238.0 + max(0.0, (1.0 - cool) * 62.0) + max(0.0, (float(o2_mol_pct) - 7.1) * 14.0) + float(fouling_factor) * 28.0
                t_j_c = 224.0 + max(0.0, (1.0 - cool) * 22.0)
                p_bar = 18.8 + (t_r_c - 240.0) * 0.08
                sel_pct = max(58.0, 84.5 - max(0.0, t_r_c - 242.0) * 0.35)
                exo_mw = max(4.0, float(ethylene_feed_kg_s) * 2.15 * (1.0 + max(0.0, t_r_c - 245.0) * 0.015))
                eo_th = max(0.0, float(ethylene_feed_kg_s) * 3.6 * 1.12 * (sel_pct / 84.0))
            solve_us = (time.perf_counter() - t0) * 1e6
            FMU_LAST_TIMING_US["EOReactorCSTR"] = solve_us
            eo_out = {
                "mode": "fast-algebraic (FMU bypassed)" if use_alg else "fallback",
                "solver_mode": "algebraic",
                "solve_us": round(solve_us, 1),
                "online": online,
                "reactor_temp_k": round(t_r_c + 273.15, 2),
                "reactor_temp_c": round(t_r_c, 1),
                "jacket_temp_k": round(t_j_c + 273.15, 2),
                "jacket_temp_c": round(t_j_c, 1),
                "reactor_press_bar": round(p_bar, 2),
                "selectivity_pct": round(sel_pct, 1),
                "exo_duty_mw": round(exo_mw, 2),
                "eo_prod_t_h": round(eo_th, 1),
                "runaway_alarm": t_r_c >= 278.0,
            }
            return {
                "fmpy_version": self.fmpy_version,
                "native_fmus": self.loaded_fmus,
                "native_fmu_outputs": {"EOReactorCSTR": eo_out},
                "eo_reactor": eo_out,
            }

        vrs = self._vrs
        self._slave.setReal(
            [
                vrs["ethylene_feed_kg_s"],
                vrs["o2_mol_pct"],
                vrs["coolant_flow_frac"],
                vrs["fouling_factor"],
                vrs["quench_flag"],
                vrs["ambient_temp_k"],
                vrs["online_flag"],
            ],
            [
                float(ethylene_feed_kg_s),
                float(o2_mol_pct),
                float(coolant_flow_frac),
                float(fouling_factor),
                1.0 if quench_active else 0.0,
                float(ambient_temp_k),
                1.0 if online else 0.0,
            ],
        )
        self._slave.doStep(
            currentCommunicationPoint=float(current_time_s),
            communicationStepSize=float(max(0.0, dt_s)),
        )
        t_r_k, t_j_k, p_bar, sel_pct, exo_mw, eo_th = self._slave.getReal(
            [
                vrs["reactor_temp_k"],
                vrs["jacket_temp_k"],
                vrs["reactor_press_bar"],
                vrs["selectivity_pct"],
                vrs["exo_duty_mw"],
                vrs["eo_prod_t_h"],
            ]
        )
        solve_us = (time.perf_counter() - t0) * 1e6
        FMU_LAST_TIMING_US["EOReactorCSTR"] = solve_us
        t_r_c = float(t_r_k) - 273.15
        t_j_c = float(t_j_k) - 273.15
        eo_out = {
            "mode": "native-fmi2-fmu (EOReactorCSTR.fmu)",
            "solver_mode": "native_fmu",
            "solve_us": round(solve_us, 1),
            "online": online,
            "reactor_temp_k": round(float(t_r_k), 2),
            "reactor_temp_c": round(t_r_c, 1),
            "jacket_temp_k": round(float(t_j_k), 2),
            "jacket_temp_c": round(t_j_c, 1),
            "reactor_press_bar": round(float(p_bar), 2),
            "selectivity_pct": round(float(sel_pct), 1),
            "exo_duty_mw": round(float(exo_mw), 2),
            "eo_prod_t_h": round(float(eo_th), 1),
            "runaway_alarm": t_r_c >= 278.0,
        }
        return {
            "fmpy_version": self.fmpy_version,
            "native_fmus": self.loaded_fmus,
            "native_fmu_outputs": {"EOReactorCSTR": eo_out},
            "eo_reactor": eo_out,
        }


class EthaneCrackerFMURunner:
    """Dedicated native FMI 2.0 runner for Lake Charles `EthaneCrackerFurnace.fmu`."""

    def __init__(self, fmu_dir: str = "/app/fmus"):
        self.fmu_dir = Path(fmu_dir)
        self.fmpy_version = getattr(fmpy, "__version__", "0.3.x")
        self.loaded_fmus: List[Dict[str, Any]] = []
        self._slave: Optional[FMU2Slave] = None
        self._vrs: Dict[str, int] = {}
        self._discover()

    def _discover(self):
        fmu_path = self.fmu_dir / "EthaneCrackerFurnace.fmu"
        if not fmu_path.exists():
            return
        try:
            md = read_model_description(str(fmu_path))
            unzipdir = extract(str(fmu_path))
            slave = FMU2Slave(
                guid=md.guid,
                unzipDirectory=unzipdir,
                modelIdentifier=md.coSimulation.modelIdentifier,
                instanceName="EthaneCrackerFurnace",
            )
            slave.instantiate()
            slave.setupExperiment(startTime=0.0)
            slave.enterInitializationMode()
            slave.exitInitializationMode()
            self._vrs = {v.name: v.valueReference for v in md.modelVariables}
            self._slave = slave
            self.loaded_fmus.append(
                {
                    "name": md.modelName,
                    "file": fmu_path.name,
                    "fmi_version": md.fmiVersion,
                    "variables": len(self._vrs),
                    "native_binary": True,
                }
            )
        except Exception as exc:
            self.loaded_fmus.append({"file": fmu_path.name, "error": str(exc), "native_binary": False})

    def reset(self):
        if self._slave is not None:
            try:
                self._slave.reset()
                self._slave.setupExperiment(startTime=0.0)
                self._slave.enterInitializationMode()
                self._slave.exitInitializationMode()
            except Exception:
                pass

    def do_step(
        self,
        *,
        current_time_s: float,
        dt_s: float,
        ethane_feed_t_h: float,
        steam_ratio: float,
        target_cot_c: float,
        coke_factor: float,
        decoke_active: bool,
        ambient_temp_k: float,
        online: bool,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        use_alg = FMU_SOLVER_MODES.get("EthaneCrackerFurnace", "native_fmu") == "algebraic"
        if use_alg or self._slave is None:
            if not online or decoke_active:
                cot_c, tmt_c, tle_c, conv, duty_mw, eth_th = 680.0 if decoke_active else 320.0, 740.0 if decoke_active else 330.0, 320.0, 0.0, 35.0 if decoke_active else 0.0, 0.0
            else:
                cot_c = float(target_cot_c)
                tmt_c = cot_c + 132.0 + float(coke_factor) * 140.0 + max(0.0, 0.35 - float(steam_ratio)) * 180.0
                tle_c = 355.0 + float(coke_factor) * 48.0
                conv = min(74.0, max(48.0, 65.0 + (cot_c - 845.0) * 0.42))
                duty_mw = max(20.0, float(ethane_feed_t_h) * 0.94 * (1.0 + float(coke_factor) * 0.14))
                eth_th = float(ethane_feed_t_h) * (conv / 100.0) * 0.81
            solve_us = (time.perf_counter() - t0) * 1e6
            FMU_LAST_TIMING_US["EthaneCrackerFurnace"] = solve_us
            out = {
                "mode": "fast-algebraic (FMU bypassed)" if use_alg else "fallback",
                "solver_mode": "algebraic",
                "solve_us": round(solve_us, 1),
                "online": online,
                "cot_c": round(cot_c, 1),
                "tmt_c": round(tmt_c, 1),
                "tle_out_c": round(tle_c, 1),
                "conversion_pct": round(conv, 1),
                "fired_duty_mw": round(duty_mw, 1),
                "ethylene_t_h": round(eth_th, 1),
                "creep_alarm": tmt_c >= 1075.0,
            }
            return {
                "fmpy_version": self.fmpy_version,
                "native_fmus": self.loaded_fmus,
                "native_fmu_outputs": {"EthaneCrackerFurnace": out},
                "cracker_furnace": out,
            }

        vrs = self._vrs
        self._slave.setReal(
            [
                vrs["ethane_feed_t_h"],
                vrs["steam_ratio"],
                vrs["target_cot_c"],
                vrs["coke_factor"],
                vrs["decoke_flag"],
                vrs["ambient_temp_k"],
                vrs["online_flag"],
            ],
            [
                float(ethane_feed_t_h),
                float(steam_ratio),
                float(target_cot_c),
                float(coke_factor),
                1.0 if decoke_active else 0.0,
                float(ambient_temp_k),
                1.0 if online else 0.0,
            ],
        )
        self._slave.doStep(
            currentCommunicationPoint=float(current_time_s),
            communicationStepSize=float(max(0.0, dt_s)),
        )
        cot_c, tmt_c, tle_c, conv, duty_mw, eth_th = self._slave.getReal(
            [
                vrs["cot_c"],
                vrs["tmt_c"],
                vrs["tle_out_c"],
                vrs["conversion_pct"],
                vrs["fired_duty_mw"],
                vrs["ethylene_t_h"],
            ]
        )
        solve_us = (time.perf_counter() - t0) * 1e6
        FMU_LAST_TIMING_US["EthaneCrackerFurnace"] = solve_us
        out = {
            "mode": "native-fmi2-fmu (EthaneCrackerFurnace.fmu)",
            "solver_mode": "native_fmu",
            "solve_us": round(solve_us, 1),
            "online": online,
            "cot_c": round(float(cot_c), 1),
            "tmt_c": round(float(tmt_c), 1),
            "tle_out_c": round(float(tle_c), 1),
            "conversion_pct": round(float(conv), 1),
            "fired_duty_mw": round(float(duty_mw), 1),
            "ethylene_t_h": round(float(eth_th), 1),
            "creep_alarm": float(tmt_c) >= 1075.0,
        }
        return {
            "fmpy_version": self.fmpy_version,
            "native_fmus": self.loaded_fmus,
            "native_fmu_outputs": {"EthaneCrackerFurnace": out},
            "cracker_furnace": out,
        }


class FCCURiserRegenFMURunner:
    """Dedicated native FMI 2.0 runner for `FCCURiserRegen.fmu` (Motiva FCCU-3 & Exxon PCLA-3)."""

    def __init__(self, fmu_dir: str = "/app/fmus"):
        self.fmu_dir = Path(fmu_dir)
        self.fmpy_version = getattr(fmpy, "__version__", "0.3.x")
        self.loaded_fmus: List[Dict[str, Any]] = []
        self._slave: Optional[FMU2Slave] = None
        self._vrs: Dict[str, int] = {}
        self._discover()

    def _discover(self):
        fmu_path = self.fmu_dir / "FCCURiserRegen.fmu"
        if not fmu_path.exists():
            return
        try:
            md = read_model_description(str(fmu_path))
            unzipdir = extract(str(fmu_path))
            slave = FMU2Slave(
                guid=md.guid, unzipDirectory=unzipdir, modelIdentifier=md.coSimulation.modelIdentifier, instanceName="FCCURiserRegen"
            )
            slave.instantiate()
            slave.setupExperiment(startTime=0.0)
            slave.enterInitializationMode()
            slave.exitInitializationMode()
            self._vrs = {v.name: v.valueReference for v in md.modelVariables}
            self._slave = slave
            self.loaded_fmus.append({"name": md.modelName, "file": fmu_path.name, "fmi_version": md.fmiVersion, "variables": len(self._vrs), "native_binary": True})
        except Exception as exc:
            self.loaded_fmus.append({"file": fmu_path.name, "error": str(exc), "native_binary": False})

    def reset(self):
        if self._slave is not None:
            try:
                self._slave.reset()
                self._slave.setupExperiment(startTime=0.0)
                self._slave.enterInitializationMode()
                self._slave.exitInitializationMode()
            except Exception:
                pass

    def do_step(
        self,
        *,
        current_time_s: float,
        dt_s: float,
        vgo_feed_kbpd: float,
        air_blower_pct: float,
        slide_valve_pct: float,
        feed_preheat_c: float = 345.0,
        afterburn_fault: bool = False,
        ambient_temp_k: float = 299.0,
        online: bool = True,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        use_alg = FMU_SOLVER_MODES.get("FCCURiserRegen", "native_fmu") == "algebraic"
        if use_alg or self._slave is None:
            if not online:
                ris_c, reg_c, cyc_c, coke, gaso, rel = 120.0, 140.0, 140.0, 0.18, 0.0, 0.0
            else:
                reg_c = 704.0 + max(0.0, float(air_blower_pct) - 84.0) * 1.55 + (55.0 if afterburn_fault else 0.0) - max(0.0, 84.0 - float(air_blower_pct)) * 0.85
                cyc_c = reg_c + 7.0 + max(0.0, float(air_blower_pct) - 91.0) * 3.8 + (42.0 if afterburn_fault else 0.0)
                ris_c = 534.0 + (float(slide_valve_pct) - 64.0) * 0.62 + (reg_c - 704.0) * 0.25
                coke = max(0.04, min(0.95, 0.18 + max(0.0, 84.0 - float(air_blower_pct)) * 0.014))
                gaso = max(34.0, min(58.0, 54.2 - 0.008 * ((ris_c - 538.0) ** 2)))
                rel = max(0.0, (max(cyc_c, reg_c) - 750.0) * 2.4) if max(cyc_c, reg_c) >= 755.0 else 0.0
            solve_us = (time.perf_counter() - t0) * 1e6
            FMU_LAST_TIMING_US["FCCURiserRegen"] = solve_us
            out = {
                "mode": "fast-algebraic (FMU bypassed)" if use_alg else "fallback",
                "solver_mode": "algebraic",
                "solve_us": round(solve_us, 1),
                "online": online,
                "riser_temp_c": round(ris_c, 1),
                "regen_bed_temp_c": round(reg_c, 1),
                "cyclone_temp_c": round(cyc_c, 1),
                "coke_on_cat_wt_pct": round(coke, 3),
                "gasoline_yield_pct": round(gaso, 1),
                "flue_relief_mscfh": round(rel, 1),
                "afterburn_alarm": max(cyc_c, reg_c) >= 755.0,
            }
            return {"fmpy_version": self.fmpy_version, "native_fmus": self.loaded_fmus, "fccu_riser_regen": out}

        vrs = self._vrs
        self._slave.setReal(
            [vrs["vgo_feed_kbpd"], vrs["air_blower_pct"], vrs["slide_valve_pct"], vrs["feed_preheat_c"], vrs["afterburn_fault_flag"], vrs["ambient_temp_k"], vrs["online_flag"]],
            [float(vgo_feed_kbpd), float(air_blower_pct), float(slide_valve_pct), float(feed_preheat_c), 1.0 if afterburn_fault else 0.0, float(ambient_temp_k), 1.0 if online else 0.0],
        )
        self._slave.doStep(currentCommunicationPoint=float(current_time_s), communicationStepSize=float(max(0.0, dt_s)))
        ris_c, reg_c, cyc_c, coke, gaso, rel = self._slave.getReal(
            [vrs["riser_temp_c"], vrs["regen_bed_temp_c"], vrs["cyclone_temp_c"], vrs["coke_on_cat_wt_pct"], vrs["gasoline_yield_pct"], vrs["flue_relief_mscfh"]]
        )
        solve_us = (time.perf_counter() - t0) * 1e6
        FMU_LAST_TIMING_US["FCCURiserRegen"] = solve_us
        out = {
            "mode": "native-fmi2-fmu (FCCURiserRegen.fmu)",
            "solver_mode": "native_fmu",
            "solve_us": round(solve_us, 1),
            "online": online,
            "riser_temp_c": round(float(ris_c), 1),
            "regen_bed_temp_c": round(float(reg_c), 1),
            "cyclone_temp_c": round(float(cyc_c), 1),
            "coke_on_cat_wt_pct": round(float(coke), 3),
            "gasoline_yield_pct": round(float(gaso), 1),
            "flue_relief_mscfh": round(float(rel), 1),
            "afterburn_alarm": max(float(cyc_c), float(reg_c)) >= 755.0,
        }
        return {"fmpy_version": self.fmpy_version, "native_fmus": self.loaded_fmus, "fccu_riser_regen": out}


class C3MRLiquefactionFMURunner:
    """Dedicated native FMI 2.0 runner for `C3MRLiquefaction.fmu` (Sabine Pass LNG TRAIN-1..6)."""

    def __init__(self, fmu_dir: str = "/app/fmus"):
        self.fmu_dir = Path(fmu_dir)
        self.fmpy_version = getattr(fmpy, "__version__", "0.3.x")
        self.loaded_fmus: List[Dict[str, Any]] = []
        self._slave: Optional[FMU2Slave] = None
        self._vrs: Dict[str, int] = {}
        self._discover()

    def _discover(self):
        fmu_path = self.fmu_dir / "C3MRLiquefaction.fmu"
        if not fmu_path.exists():
            return
        try:
            md = read_model_description(str(fmu_path))
            unzipdir = extract(str(fmu_path))
            slave = FMU2Slave(
                guid=md.guid, unzipDirectory=unzipdir, modelIdentifier=md.coSimulation.modelIdentifier, instanceName="C3MRLiquefaction"
            )
            slave.instantiate()
            slave.setupExperiment(startTime=0.0)
            slave.enterInitializationMode()
            slave.exitInitializationMode()
            self._vrs = {v.name: v.valueReference for v in md.modelVariables}
            self._slave = slave
            self.loaded_fmus.append({"name": md.modelName, "file": fmu_path.name, "fmi_version": md.fmiVersion, "variables": len(self._vrs), "native_binary": True})
        except Exception as exc:
            self.loaded_fmus.append({"file": fmu_path.name, "error": str(exc), "native_binary": False})

    def reset(self):
        if self._slave is not None:
            try:
                self._slave.reset()
                self._slave.setupExperiment(startTime=0.0)
                self._slave.enterInitializationMode()
                self._slave.exitInitializationMode()
            except Exception:
                pass

    def do_step(
        self,
        *,
        current_time_s: float,
        dt_s: float,
        feed_gas_mmscfd: float,
        mr_comp_speed_pct: float,
        mche_fouling_rf: float,
        jt_valve_pct: float,
        antisurge_valve_pct: float,
        ambient_temp_k: float = 296.0,
        online: bool = True,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        use_alg = FMU_SOLVER_MODES.get("C3MRLiquefaction", "native_fmu") == "algebraic"
        if use_alg or self._slave is None:
            if not online:
                mche_c, psuc, sm, duty, flash, lng = 20.0, 4.2, 25.0, 0.0, 0.0, 0.0
            else:
                ua = (float(mr_comp_speed_pct) / 96.0) / (1.0 + float(mche_fouling_rf) * 1850.0)
                eps = min(0.96, max(0.25, (3.4 * ua) / (1.0 + 3.4 * ua)))
                t_cold = -168.5 + max(0.0, 92.0 - float(mr_comp_speed_pct)) * 0.58
                mche_c = -35.0 - eps * (-35.0 - t_cold)
                psuc = 3.8 + (100.0 - float(mr_comp_speed_pct)) * 0.025
                sm = (float(mr_comp_speed_pct) - 72.0) * 0.85 + (float(antisurge_valve_pct) * 0.42) - (100.0 - float(jt_valve_pct)) * 0.35
                mdot = float(feed_gas_mmscfd) * 0.2222
                duty = (mdot * 3485.0 * max(0.0, -35.0 - mche_c)) / 1e6
                flash = max(4.2, 6.1 + max(0.0, mche_c + 160.5) * 0.98)
                lng = ((mdot * (1.0 - flash / 100.0)) / 421.0) * 3600.0
            solve_us = (time.perf_counter() - t0) * 1e6
            FMU_LAST_TIMING_US["C3MRLiquefaction"] = solve_us
            out = {
                "mode": "fast-algebraic (FMU bypassed)" if use_alg else "fallback",
                "solver_mode": "algebraic",
                "solve_us": round(solve_us, 1),
                "online": online,
                "mche_out_c": round(mche_c, 1),
                "mr_suction_bar": round(psuc, 2),
                "surge_margin_pct": round(sm, 1),
                "mche_duty_mw": round(duty, 1),
                "end_flash_pct": round(flash, 1),
                "lng_prod_m3h": round(lng, 1),
                "warmup_alarm": online and mche_c > -148.0,
                "surge_alarm": online and sm < 0.0,
            }
            return {"fmpy_version": self.fmpy_version, "native_fmus": self.loaded_fmus, "c3mr_liquefaction": out}

        vrs = self._vrs
        self._slave.setReal(
            [vrs["feed_gas_mmscfd"], vrs["mr_comp_speed_pct"], vrs["mche_fouling_rf"], vrs["jt_valve_pct"], vrs["antisurge_valve_pct"], vrs["ambient_temp_k"], vrs["online_flag"]],
            [float(feed_gas_mmscfd), float(mr_comp_speed_pct), float(mche_fouling_rf), float(jt_valve_pct), float(antisurge_valve_pct), float(ambient_temp_k), 1.0 if online else 0.0],
        )
        self._slave.doStep(currentCommunicationPoint=float(current_time_s), communicationStepSize=float(max(0.0, dt_s)))
        mche_c, psuc, sm, duty, flash, lng = self._slave.getReal(
            [vrs["mche_out_c"], vrs["mr_suction_bar"], vrs["surge_margin_pct"], vrs["mche_duty_mw"], vrs["end_flash_pct"], vrs["lng_prod_m3h"]]
        )
        solve_us = (time.perf_counter() - t0) * 1e6
        FMU_LAST_TIMING_US["C3MRLiquefaction"] = solve_us
        out = {
            "mode": "native-fmi2-fmu (C3MRLiquefaction.fmu)",
            "solver_mode": "native_fmu",
            "solve_us": round(solve_us, 1),
            "online": online,
            "mche_out_c": round(float(mche_c), 1),
            "mr_suction_bar": round(float(psuc), 2),
            "surge_margin_pct": round(float(sm), 1),
            "mche_duty_mw": round(float(duty), 1),
            "end_flash_pct": round(float(flash), 1),
            "lng_prod_m3h": round(float(lng), 1),
            "warmup_alarm": online and float(mche_c) > -148.0,
            "surge_alarm": online and float(sm) < 0.0,
        }
        return {"fmpy_version": self.fmpy_version, "native_fmus": self.loaded_fmus, "c3mr_liquefaction": out}


class SHOPOligomerFMURunner:
    """Dedicated native FMI 2.0 runner for `SHOPOligomerReactor.fmu` (Shell Geismar SHOP-AO4)."""

    def __init__(self, fmu_dir: str = "/app/fmus"):
        self.fmu_dir = Path(fmu_dir)
        self.fmpy_version = getattr(fmpy, "__version__", "0.3.x")
        self.loaded_fmus: List[Dict[str, Any]] = []
        self._slave: Optional[FMU2Slave] = None
        self._vrs: Dict[str, int] = {}
        self._discover()

    def _discover(self):
        fmu_path = self.fmu_dir / "SHOPOligomerReactor.fmu"
        if not fmu_path.exists():
            return
        try:
            md = read_model_description(str(fmu_path))
            unzipdir = extract(str(fmu_path))
            slave = FMU2Slave(
                guid=md.guid, unzipDirectory=unzipdir, modelIdentifier=md.coSimulation.modelIdentifier, instanceName="SHOPOligomerReactor"
            )
            slave.instantiate()
            slave.setupExperiment(startTime=0.0)
            slave.enterInitializationMode()
            slave.exitInitializationMode()
            self._vrs = {v.name: v.valueReference for v in md.modelVariables}
            self._slave = slave
            self.loaded_fmus.append({"name": md.modelName, "file": fmu_path.name, "fmi_version": md.fmiVersion, "variables": len(self._vrs), "native_binary": True})
        except Exception as exc:
            self.loaded_fmus.append({"file": fmu_path.name, "error": str(exc), "native_binary": False})

    def reset(self):
        if self._slave is not None:
            try:
                self._slave.reset()
                self._slave.setupExperiment(startTime=0.0)
                self._slave.enterInitializationMode()
                self._slave.exitInitializationMode()
            except Exception:
                pass

    def do_step(
        self,
        *,
        current_time_s: float,
        dt_s: float,
        ethylene_feed_th: float,
        cw_flow_pct: float,
        recycle_comp_pct: float,
        hx_fouling_rf: float = 0.0003,
        exotherm_fault: bool = False,
        cw_supply_c: float = 28.5,
        online: bool = True,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        use_alg = FMU_SOLVER_MODES.get("SHOPOligomerReactor", "native_fmu") == "algebraic"
        if use_alg or self._slave is None:
            if not online:
                rx_c, rx_p, sf_k, sel, lao, rel = cw_supply_c, 42.0, 0.76, 0.0, 0.0, 0.0
            else:
                ntu = max(0.25, 2.4 * (float(cw_flow_pct) / 100.0) / (1.0 + float(hx_fouling_rf) * 1400.0))
                eps = ntu / (1.0 + ntu)
                rx_c = 82.0 + (float(cw_supply_c) - 28.5) * 0.45 + (1.0 - eps) * 48.0 + (55.0 if exotherm_fault else 0.0) + max(0.0, 90.0 - float(recycle_comp_pct)) * 0.35
                rx_p = 108.0 + (rx_c - 96.0) * 0.52 + (8.0 if exotherm_fault else 0.0)
                sf_k = max(0.58, min(0.84, 0.76 - (rx_c - 96.0) * 0.0018))
                sel = 38.4 * math.exp(-(((sf_k - 0.76) / 0.14) ** 2))
                lao = float(ethylene_feed_th) * 0.94
                rel = max(0.0, (rx_p - 125.0) * 9.5) if rx_p >= 128.0 else 0.0
            solve_us = (time.perf_counter() - t0) * 1e6
            FMU_LAST_TIMING_US["SHOPOligomerReactor"] = solve_us
            out = {
                "mode": "fast-algebraic (FMU bypassed)" if use_alg else "fallback",
                "solver_mode": "algebraic",
                "solve_us": round(solve_us, 1),
                "online": online,
                "rx_temp_c": round(rx_c, 1),
                "rx_press_bar": round(rx_p, 1),
                "schulz_flory_k": round(sf_k, 3),
                "c10_c14_selectivity_pct": round(sel, 1),
                "lao_prod_th": round(lao, 1),
                "relief_mscfh": round(rel, 1),
                "exotherm_alarm": rx_c >= 135.0 or rx_p >= 128.0,
            }
            return {"fmpy_version": self.fmpy_version, "native_fmus": self.loaded_fmus, "shop_oligomer": out}

        vrs = self._vrs
        self._slave.setReal(
            [vrs["ethylene_feed_th"], vrs["cw_flow_pct"], vrs["recycle_comp_pct"], vrs["hx_fouling_rf"], vrs["exotherm_fault_flag"], vrs["cw_supply_c"], vrs["online_flag"]],
            [float(ethylene_feed_th), float(cw_flow_pct), float(recycle_comp_pct), float(hx_fouling_rf), 1.0 if exotherm_fault else 0.0, float(cw_supply_c), 1.0 if online else 0.0],
        )
        self._slave.doStep(currentCommunicationPoint=float(current_time_s), communicationStepSize=float(max(0.0, dt_s)))
        rx_c, rx_p, sf_k, sel, lao, rel = self._slave.getReal(
            [vrs["rx_temp_c"], vrs["rx_press_bar"], vrs["schulz_flory_k"], vrs["c10_c14_selectivity_pct"], vrs["lao_prod_th"], vrs["relief_mscfh"]]
        )
        solve_us = (time.perf_counter() - t0) * 1e6
        FMU_LAST_TIMING_US["SHOPOligomerReactor"] = solve_us
        out = {
            "mode": "native-fmi2-fmu (SHOPOligomerReactor.fmu)",
            "solver_mode": "native_fmu",
            "solve_us": round(solve_us, 1),
            "online": online,
            "rx_temp_c": round(float(rx_c), 1),
            "rx_press_bar": round(float(rx_p), 1),
            "schulz_flory_k": round(float(sf_k), 3),
            "c10_c14_selectivity_pct": round(float(sel), 1),
            "lao_prod_th": round(float(lao), 1),
            "relief_mscfh": round(float(rel), 1),
            "exotherm_alarm": float(rx_c) >= 135.0 or float(rx_p) >= 128.0,
        }
        return {"fmpy_version": self.fmpy_version, "native_fmus": self.loaded_fmus, "shop_oligomer": out}


class DelayedCokerFMURunner:
    """Dedicated native FMI 2.0 runner for `DelayedCokerDrum.fmu` (Exxon Baton Rouge COKER-2)."""

    def __init__(self, fmu_dir: str = "/app/fmus"):
        self.fmu_dir = Path(fmu_dir)
        self.fmpy_version = getattr(fmpy, "__version__", "0.3.x")
        self.loaded_fmus: List[Dict[str, Any]] = []
        self._slave: Optional[FMU2Slave] = None
        self._vrs: Dict[str, int] = {}
        self._discover()

    def _discover(self):
        fmu_path = self.fmu_dir / "DelayedCokerDrum.fmu"
        if not fmu_path.exists():
            return
        try:
            md = read_model_description(str(fmu_path))
            unzipdir = extract(str(fmu_path))
            slave = FMU2Slave(
                guid=md.guid, unzipDirectory=unzipdir, modelIdentifier=md.coSimulation.modelIdentifier, instanceName="DelayedCokerDrum"
            )
            slave.instantiate()
            slave.setupExperiment(startTime=0.0)
            slave.enterInitializationMode()
            slave.exitInitializationMode()
            self._vrs = {v.name: v.valueReference for v in md.modelVariables}
            self._slave = slave
            self.loaded_fmus.append({"name": md.modelName, "file": fmu_path.name, "fmi_version": md.fmiVersion, "variables": len(self._vrs), "native_binary": True})
        except Exception as exc:
            self.loaded_fmus.append({"file": fmu_path.name, "error": str(exc), "native_binary": False})

    def reset(self):
        if self._slave is not None:
            try:
                self._slave.reset()
                self._slave.setupExperiment(startTime=0.0)
                self._slave.enterInitializationMode()
                self._slave.exitInitializationMode()
            except Exception:
                pass

    def do_step(
        self,
        *,
        current_time_s: float,
        dt_s: float,
        resid_feed_kbpd: float,
        furnace_cot_c: float,
        antifoam_pct: float,
        drum_press_bar: float = 2.4,
        foamover_fault: bool = False,
        ambient_temp_k: float = 299.0,
        online: bool = True,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        use_alg = FMU_SOLVER_MODES.get("DelayedCokerDrum", "native_fmu") == "algebraic"
        if use_alg or self._slave is None:
            if not online:
                bed, foam, ovhd, lcgo, coke, rel = 52.0, 20.0, ambient_temp_k - 273.15, 0.0, 0.0, 0.0
            else:
                bed = max(35.0, min(78.0, 52.0 + (float(resid_feed_kbpd) / 127.6 - 1.0) * 14.0))
                foam = min(99.5, max(30.0, bed + 6.0 + max(0.0, 80.0 - float(antifoam_pct)) * 0.45 + max(0.0, float(furnace_cot_c) - 500.0) * 0.95 + (34.0 if foamover_fault else 0.0)))
                ovhd = float(furnace_cot_c) - 58.0 + (float(drum_press_bar) - 2.4) * 4.5
                coke = max(20.0, min(34.0, 26.5 + (float(drum_press_bar) - 2.4) * 2.2 - (float(furnace_cot_c) - 496.0) * 0.15))
                lcgo = max(50.0, min(68.0, 62.0 - (coke - 26.5) * 0.85))
                rel = min(160.0, (foam - 84.0) * 7.5 + (42.0 if foamover_fault else 0.0)) if foam >= 88.0 else 0.0
            solve_us = (time.perf_counter() - t0) * 1e6
            FMU_LAST_TIMING_US["DelayedCokerDrum"] = solve_us
            out = {
                "mode": "fast-algebraic (FMU bypassed)" if use_alg else "fallback",
                "solver_mode": "algebraic",
                "solve_us": round(solve_us, 1),
                "online": online,
                "drum_coke_level_pct": round(bed, 1),
                "foam_height_pct": round(foam, 1),
                "overhead_vapor_c": round(ovhd, 1),
                "gasoil_yield_pct": round(lcgo, 1),
                "coke_yield_pct": round(coke, 1),
                "blowdown_relief_mscfh": round(rel, 1),
                "foamover_alarm": online and foam >= 88.0,
            }
            return {"fmpy_version": self.fmpy_version, "native_fmus": self.loaded_fmus, "delayed_coker": out}

        vrs = self._vrs
        self._slave.setReal(
            [vrs["resid_feed_kbpd"], vrs["furnace_cot_c"], vrs["antifoam_pct"], vrs["drum_press_bar"], vrs["foamover_fault_flag"], vrs["ambient_temp_k"], vrs["online_flag"]],
            [float(resid_feed_kbpd), float(furnace_cot_c), float(antifoam_pct), float(drum_press_bar), 1.0 if foamover_fault else 0.0, float(ambient_temp_k), 1.0 if online else 0.0],
        )
        self._slave.doStep(currentCommunicationPoint=float(current_time_s), communicationStepSize=float(max(0.0, dt_s)))
        bed, foam, ovhd, lcgo, coke, rel = self._slave.getReal(
            [vrs["drum_coke_level_pct"], vrs["foam_height_pct"], vrs["overhead_vapor_c"], vrs["gasoil_yield_pct"], vrs["coke_yield_pct"], vrs["blowdown_relief_mscfh"]]
        )
        solve_us = (time.perf_counter() - t0) * 1e6
        FMU_LAST_TIMING_US["DelayedCokerDrum"] = solve_us
        out = {
            "mode": "native-fmi2-fmu (DelayedCokerDrum.fmu)",
            "solver_mode": "native_fmu",
            "solve_us": round(solve_us, 1),
            "online": online,
            "drum_coke_level_pct": round(float(bed), 1),
            "foam_height_pct": round(float(foam), 1),
            "overhead_vapor_c": round(float(ovhd), 1),
            "gasoil_yield_pct": round(float(lcgo), 1),
            "coke_yield_pct": round(float(coke), 1),
            "blowdown_relief_mscfh": round(float(rel), 1),
            "foamover_alarm": online and float(foam) >= 88.0,
        }
        return {"fmpy_version": self.fmpy_version, "native_fmus": self.loaded_fmus, "delayed_coker": out}


class LDPETubularFMURunner:
    """Dedicated native FMI 2.0 runner for `LDPETubularReactor.fmu` (Lake Charles LDPE-1)."""

    def __init__(self, fmu_dir: str = "/app/fmus"):
        self.fmu_dir = Path(fmu_dir)
        self.fmpy_version = getattr(fmpy, "__version__", "0.3.x")
        self.loaded_fmus: List[Dict[str, Any]] = []
        self._slave: Optional[FMU2Slave] = None
        self._vrs: Dict[str, int] = {}
        self._discover()

    def _discover(self):
        fmu_path = self.fmu_dir / "LDPETubularReactor.fmu"
        if not fmu_path.exists():
            return
        try:
            md = read_model_description(str(fmu_path))
            unzipdir = extract(str(fmu_path))
            slave = FMU2Slave(
                guid=md.guid, unzipDirectory=unzipdir, modelIdentifier=md.coSimulation.modelIdentifier, instanceName="LDPETubularReactor"
            )
            slave.instantiate()
            slave.setupExperiment(startTime=0.0)
            slave.enterInitializationMode()
            slave.exitInitializationMode()
            self._vrs = {v.name: v.valueReference for v in md.modelVariables}
            self._slave = slave
            self.loaded_fmus.append({"name": md.modelName, "file": fmu_path.name, "fmi_version": md.fmiVersion, "variables": len(self._vrs), "native_binary": True})
        except Exception as exc:
            self.loaded_fmus.append({"file": fmu_path.name, "error": str(exc), "native_binary": False})

    def reset(self):
        if self._slave is not None:
            try:
                self._slave.reset()
                self._slave.setupExperiment(startTime=0.0)
                self._slave.enterInitializationMode()
                self._slave.exitInitializationMode()
            except Exception:
                pass

    def do_step(
        self,
        *,
        current_time_s: float,
        dt_s: float,
        ethylene_feed_th: float,
        hyper_press_sp_bar: float = 2600.0,
        peroxide_dose_pct: float = 55.0,
        jacket_cool_pct: float = 92.0,
        decomp_fault: bool = False,
        ambient_temp_k: float = 297.0,
        online: bool = True,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        use_alg = FMU_SOLVER_MODES.get("LDPETubularReactor", "native_fmu") == "algebraic"
        if use_alg or self._slave is None:
            if not online:
                t_pk, p_bar, conv, prod, burst, rel = ambient_temp_k - 273.15, 250.0, 0.0, 0.0, 0.0, 0.0
            else:
                t_pk = 282.0 + (float(peroxide_dose_pct) - 55.0) * 1.15 + max(0.0, 92.0 - float(jacket_cool_pct)) * 0.95 + (75.0 if decomp_fault else 0.0)
                p_bar = float(hyper_press_sp_bar) + max(0.0, t_pk - 310.0) * 12.5 + (420.0 if decomp_fault else 0.0)
                conv = max(12.0, min(42.0, 31.5 + (float(hyper_press_sp_bar) - 2600.0) * 0.008 + (float(peroxide_dose_pct) - 55.0) * 0.12))
                prod = float(ethylene_feed_th) * max(0.2, min(1.15, conv / 31.5)) * 0.97
                burst = 1.0 if (p_bar >= 3100.0 or t_pk >= 330.0) else 0.0
                rel = min(320.0, 95.0 + max(0.0, p_bar - 3100.0) * 0.35 + max(0.0, t_pk - 330.0) * 1.8) if burst > 0.5 else 0.0
            solve_us = (time.perf_counter() - t0) * 1e6
            FMU_LAST_TIMING_US["LDPETubularReactor"] = solve_us
            out = {
                "mode": "fast-algebraic (FMU bypassed)" if use_alg else "fallback",
                "solver_mode": "algebraic",
                "solve_us": round(solve_us, 1),
                "online": online,
                "peak_temp_c": round(t_pk, 1),
                "reactor_press_bar": round(p_bar, 0),
                "conversion_pct": round(conv, 1),
                "ldpe_prod_th": round(prod, 1),
                "rd601_burst": burst >= 0.5,
                "decomp_relief_mscfh": round(rel, 1),
                "decomp_alarm": online and (burst >= 0.5 or t_pk >= 330.0),
            }
            return {"fmpy_version": self.fmpy_version, "native_fmus": self.loaded_fmus, "ldpe_tubular": out}

        vrs = self._vrs
        self._slave.setReal(
            [vrs["ethylene_feed_th"], vrs["hyper_press_sp_bar"], vrs["peroxide_dose_pct"], vrs["jacket_cool_pct"], vrs["decomp_fault_flag"], vrs["ambient_temp_k"], vrs["online_flag"]],
            [float(ethylene_feed_th), float(hyper_press_sp_bar), float(peroxide_dose_pct), float(jacket_cool_pct), 1.0 if decomp_fault else 0.0, float(ambient_temp_k), 1.0 if online else 0.0],
        )
        self._slave.doStep(currentCommunicationPoint=float(current_time_s), communicationStepSize=float(max(0.0, dt_s)))
        t_pk, p_bar, conv, prod, burst, rel = self._slave.getReal(
            [vrs["peak_temp_c"], vrs["reactor_press_bar"], vrs["conversion_pct"], vrs["ldpe_prod_th"], vrs["rd601_burst_flag"], vrs["decomp_relief_mscfh"]]
        )
        solve_us = (time.perf_counter() - t0) * 1e6
        FMU_LAST_TIMING_US["LDPETubularReactor"] = solve_us
        out = {
            "mode": "native-fmi2-fmu (LDPETubularReactor.fmu)",
            "solver_mode": "native_fmu",
            "solve_us": round(solve_us, 1),
            "online": online,
            "peak_temp_c": round(float(t_pk), 1),
            "reactor_press_bar": round(float(p_bar), 0),
            "conversion_pct": round(float(conv), 1),
            "ldpe_prod_th": round(float(prod), 1),
            "rd601_burst": float(burst) >= 0.5,
            "decomp_relief_mscfh": round(float(rel), 1),
            "decomp_alarm": online and (float(burst) >= 0.5 or float(t_pk) >= 330.0),
        }
        return {"fmpy_version": self.fmpy_version, "native_fmus": self.loaded_fmus, "ldpe_tubular": out}
