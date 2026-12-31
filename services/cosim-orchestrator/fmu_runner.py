"""
FMI 2.0 / 3.0 Co-Simulation Runner (`FMPy`).

Discovers and natively executes compiled FMI 2.0 `.fmu` binaries in `/app/fmus/`
(including our compiled `VPS5HeaterCDU.fmu` RK4 heater/column FMU) using
`fmpy.fmi2.FMU2Slave` (`setReal`, `doStep`, `getReal`).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import fmpy
from fmpy import extract, read_model_description
from fmpy.fmi2 import FMU2Slave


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
                if md.modelName in ("EOReactorCSTR", "EthaneCrackerFurnace"):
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
        """Executes one native FMI 2.0 `doStep` across loaded `.fmu` slaves."""
        fmu_outputs: Dict[str, Any] = {}
        vps5_out: Dict[str, Any] = {}

        if self._vps5_slave is not None:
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
            vps5_out = {
                "mode": "native-fmi2-fmu (VPS5HeaterCDU.fmu)",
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
        if self._slave is None:
            return {
                "fmpy_version": self.fmpy_version,
                "native_fmus": self.loaded_fmus,
                "eo_reactor": {
                    "mode": "fallback",
                    "reactor_temp_c": 242.0,
                    "jacket_temp_c": 227.0,
                    "reactor_press_bar": 18.8,
                    "selectivity_pct": 84.0,
                    "exo_duty_mw": 24.5,
                    "eo_prod_t_h": 42.5,
                    "runaway_alarm": False,
                },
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
        t_r_c = float(t_r_k) - 273.15
        t_j_c = float(t_j_k) - 273.15
        eo_out = {
            "mode": "native-fmi2-fmu (EOReactorCSTR.fmu)",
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
        if self._slave is None:
            return {
                "fmpy_version": self.fmpy_version,
                "native_fmus": self.loaded_fmus,
                "cracker_furnace": {
                    "mode": "fallback",
                    "cot_c": 845.0,
                    "tmt_c": 982.0,
                    "tle_out_c": 368.0,
                    "conversion_pct": 65.2,
                    "fired_duty_mw": 248.0,
                    "ethylene_t_h": 176.0,
                    "creep_alarm": False,
                },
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
        out = {
            "mode": "native-fmi2-fmu (EthaneCrackerFurnace.fmu)",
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
