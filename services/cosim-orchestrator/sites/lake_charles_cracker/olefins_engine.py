"""
Sasol / LyondellBasell Lake Charles Ethane Cracker (`thermo` Cryo Olefins EOS,
`CoolProp` 115-Bar Dilution Steam & `pandapipes` Olefins Distribution Solver).
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Set, Tuple

import numpy as np
import pandapipes as pp

try:
    from thermo import Chemical  # type: ignore

    THERMO_OK = True
except Exception:
    THERMO_OK = False

try:
    from CoolProp.CoolProp import PropsSI  # type: ignore

    COOLPROP_OK = True
except Exception:
    COOLPROP_OK = False

BBL_TO_M3 = 0.158987294928


def compute_olefins_thermo(splitter_press_bar: float = 19.2) -> Dict[str, Any]:
    """Compute real cryogenic ethylene/ethane properties using `thermo.Chemical` + `CoolProp` 115-bar steam."""
    out: Dict[str, Any] = {
        "library": "thermo Cryo Olefins EOS + CoolProp 115-bar Steam" if THERMO_OK else "Olefins EOS Fallback",
        "thermo_available": THERMO_OK,
        "coolprop_available": COOLPROP_OK,
    }
    if THERMO_OK:
        try:
            c2h4 = Chemical("ethylene", T=243.15, P=max(10e5, splitter_press_bar * 1e5))
            c2h6 = Chemical("ethane", T=255.15, P=19.2e5)
            out.update(
                {
                    "ethylene_rho_kg_m3": round(float(c2h4.rhol or 438.0), 1),
                    "ethylene_bp_c": round(float((c2h4.Tb or 169.4) - 273.15), 1),
                    "ethylene_cp_j_kg_k": round(float(c2h4.Cpl or 2680.0), 1),
                    "ethane_rho_kg_m3": round(float(c2h6.rhol or 442.0), 1),
                    "ethane_bp_c": round(float((c2h6.Tb or 184.5) - 273.15), 1),
                }
            )
        except Exception:
            out.update({"ethylene_rho_kg_m3": 438.0, "ethylene_bp_c": -103.7, "ethylene_cp_j_kg_k": 2680.0, "ethane_rho_kg_m3": 442.0, "ethane_bp_c": -88.6})
    else:
        out.update({"ethylene_rho_kg_m3": 438.0, "ethylene_bp_c": -103.7, "ethylene_cp_j_kg_k": 2680.0, "ethane_rho_kg_m3": 442.0, "ethane_bp_c": -88.6})

    stm_h = 3395.0
    if COOLPROP_OK:
        try:
            stm_h = float(PropsSI("H", "P", 115e5, "T", 783.15, "Water")) / 1000.0
        except Exception:
            pass
    out["dilution_steam_kj_kg"] = round(stm_h, 1)
    return out


class LakeCharlesOlefinsEngine:
    """Coupled `pandapipes` Olefins Network + `thermo` Cryo C2 EOS + 38-Vessel SI Inventory Solver (`t/h` & `m³`)."""

    ZONES = ("cryo_olefins", "polyethylene_silos", "eo_derivatives", "alcohols_specialty")

    def __init__(self, units: List[Dict[str, Any]], tanks: List[Dict[str, Any]], osm_pipelines: List[Dict[str, Any]]):
        self.units = units
        self.units_by_id = {u["id"]: u for u in units}
        self.tanks = tanks
        self.osm_pipelines = osm_pipelines

        # Process Controls (real 1.54 Mt/yr Sasol LCCP setpoints)
        self.ethane_feed_th: float = 235.0         # Fresh ethane feed (t/h -> ~176 t/h ethylene = 1.54 Mt/yr)
        self.target_cot_c: float = 845.0           # Cracking furnace coil outlet temp (°C)
        self.steam_ratio: float = 0.35             # Dilution steam-to-ethane weight ratio
        self.rail_pipeline_export_th: float = 170.0 # Combined polymer rail + merchant ethylene pipeline export (t/h)
        self.ambient_temp_k: float = 297.0
        self.offline_units: Set[str] = set()

        self.pipe_roughness_mm: float = 0.035
        self.hx_fouling_factor: float = 0.12       # Furnace radiant coil coke factor
        self.valve_loss_k: float = 0.32

        self.n_tanks = max(1, len(tanks))
        self.tank_diam_m = np.array([float(t.get("diam_m", 20.0)) for t in tanks], dtype=np.float64)
        self.tank_height_m = np.array([float(t.get("height_m", 16.0)) for t in tanks], dtype=np.float64)
        self.tank_cap_m3 = np.pi * (self.tank_diam_m * 0.5) ** 2 * self.tank_height_m
        self.tank_zones = [str(t.get("zone_key", "cryo_olefins")) for t in tanks]

        self.zone_indices: Dict[str, np.ndarray] = {}
        self.zone_cap_m3: Dict[str, float] = {}
        for z in self.ZONES:
            idxs = np.array([i for i, zk in enumerate(self.tank_zones) if zk == z], dtype=np.int64)
            self.zone_indices[z] = idxs
            self.zone_cap_m3[z] = float(np.sum(self.tank_cap_m3[idxs])) if len(idxs) else 1.0

        rng = np.random.default_rng(202605)
        self.tank_vol_m3 = self.tank_cap_m3 * rng.uniform(0.48, 0.62, size=self.n_tanks)
        self.tank_net_m3_s = np.zeros(self.n_tanks, dtype=np.float64)
        self.tank_hydro_psi = np.zeros(self.n_tanks, dtype=np.float64)

        self.unit_temp_k: Dict[str, float] = {u["id"]: float(u.get("design_temp_k", 360.0)) for u in units}
        self.unit_press_bar: Dict[str, float] = {u["id"]: float(u.get("design_press_bar", 18.0)) for u in units}
        self.unit_flow_th: Dict[str, float] = {u["id"]: 0.0 for u in units}

        self.last_thermo: Dict[str, Any] = compute_olefins_thermo(19.2)
        self.last_network_summary: Dict[str, Any] = {}
        self.last_pipe_results: List[Dict[str, Any]] = []
        self.last_zone_balances: Dict[str, Dict[str, Any]] = {}
        self.last_utilities: Dict[str, Any] = {}
        self.last_mass_closure_err_pct: float = 0.0

        self.step(1.0)

    def reset_inventories(self):
        rng = np.random.default_rng(202605)
        self.tank_vol_m3 = self.tank_cap_m3 * rng.uniform(0.48, 0.62, size=self.n_tanks)
        self.offline_units.clear()
        self.ethane_feed_th = 235.0
        self.target_cot_c = 845.0
        self.steam_ratio = 0.35
        self.rail_pipeline_export_th = 170.0
        self.pipe_roughness_mm = 0.035
        self.hx_fouling_factor = 0.12
        self.valve_loss_k = 0.32
        for u in self.units:
            self.unit_temp_k[u["id"]] = float(u.get("design_temp_k", 360.0))
        self.step(1.0)

    def _build_and_solve_pandapipes(
        self,
        rho_c2: float,
        unit_targets_kg_s: Dict[str, float],
        export_targets_kg_s: Dict[str, float],
    ) -> Tuple[Dict[str, float], List[Dict[str, Any]], Dict[str, Any]]:
        net = pp.create_empty_network(fluid="water", name="lake_charles_olefins_hydraulics")
        net.fluid.add_property("density", pp.FluidPropertyConstant(rho_c2), overwrite=True)
        net.fluid.add_property("viscosity", pp.FluidPropertyConstant(0.00018), overwrite=True)
        t_k = 245.0

        j_c2 = pp.create_junction(net, pn_bar=21.0, tfluid_k=t_k, name="J_C2_SPLITTER_HDR")
        j_poly = pp.create_junction(net, pn_bar=19.8, tfluid_k=t_k, name="J_POLYETHYLENE_WEST")
        j_deriv = pp.create_junction(net, pn_bar=19.6, tfluid_k=t_k, name="J_DERIVATIVES_EAST")
        j_spheres = pp.create_junction(net, pn_bar=19.2, tfluid_k=t_k, name="J_CRYO_SPHERES")

        pp.create_ext_grid(net, junction=j_spheres, p_bar=19.2, t_k=t_k, name="GRID_ETHYLENE_SPHERES")

        pipe_specs = [
            ("PIPE_C2_TO_POLY", j_c2, j_poly, 0.58, 0.355, "C2 Splitter -> LDPE/LLDPE Header (14 in)"),
            ("PIPE_C2_TO_DERIV", j_c2, j_deriv, 0.64, 0.305, "C2 Splitter -> EO/Alcohols Header (12 in)"),
            ("PIPE_C2_TO_SPHERES", j_c2, j_spheres, 0.72, 0.355, "C2 Splitter -> Cryo Spheres & Geismar Spine (14 in)"),
        ]
        pipe_idx_map: Dict[str, Tuple[int, str]] = {}
        for pname, jf, jt, l_km, d_m, lbl in pipe_specs:
            pidx = pp.create_pipe_from_parameters(
                net, from_junction=jf, to_junction=jt, length_km=l_km, diameter_m=d_m,
                k_mm=self.pipe_roughness_mm, loss_coefficient=self.valve_loss_k, name=pname,
            )
            pipe_idx_map[pname] = (pidx, lbl)

        branch_defs = [
            ("CRACKER-FURN", j_c2, 0.34, 0.457, "source"),
            ("LLDPE-1", j_poly, 0.28, 0.254, "sink"),
            ("LDPE-1", j_poly, 0.36, 0.254, "sink"),
            ("EO-EG-LC", j_deriv, 0.32, 0.203, "sink"),
            ("ALCOHOLS-1", j_deriv, 0.42, 0.203, "sink"),
            ("SPHERE-FARM", j_spheres, 0.25, 0.305, "sink"),
        ]
        unit_pipe_idx: Dict[str, int] = {}
        for uid, hdr_j, l_km, d_m, role in branch_defs:
            j_u = pp.create_junction(net, pn_bar=19.0, tfluid_k=t_k, name=f"J_{uid}")
            j_mid = pp.create_junction(net, pn_bar=19.0, tfluid_k=t_k, name=f"J_{uid}_MID")
            is_open = uid not in self.offline_units
            pp.create_valve(net, from_junction=hdr_j, to_junction=j_mid, diameter_m=d_m, opened=is_open, loss_coefficient=self.valve_loss_k, name=f"XV_{uid}")
            pidx = pp.create_pipe_from_parameters(net, from_junction=j_mid, to_junction=j_u, length_km=l_km, diameter_m=d_m, k_mm=self.pipe_roughness_mm, in_service=is_open, name=f"PIPE_{uid}")
            unit_pipe_idx[uid] = pidx
            if role == "source":
                mdot = unit_targets_kg_s.get(uid, 0.0) if is_open else 0.0
                if mdot > 0.0:
                    pp.create_source(net, junction=j_u, mdot_kg_per_s=mdot, name=f"SRC_{uid}")
            else:
                mdot = export_targets_kg_s.get(uid, 0.0) if is_open else 0.0
                if mdot > 0.0:
                    pp.create_sink(net, junction=j_u, mdot_kg_per_s=mdot, name=f"SINK_{uid}")

        converged = True
        try:
            pp.pipeflow(net, mode="hydraulics", iter=40, tol_p=1e-4, tol_m=1e-4)
        except Exception:
            converged = False

        solved_kg_s: Dict[str, float] = {}
        pipe_results: List[Dict[str, Any]] = []
        if converged and len(net.res_pipe) > 0:
            for pname, (pidx, lbl) in pipe_idx_map.items():
                row = net.res_pipe.iloc[pidx]
                pf, pt = float(row.get("p_from_bar", 19.5)), float(row.get("p_to_bar", 19.2))
                pipe_results.append(
                    {
                        "id": pname,
                        "label": lbl,
                        "kind": "trunk",
                        "p_from_bar": round(pf, 3),
                        "p_to_bar": round(pt, 3),
                        "dp_bar": round(abs(pf - pt), 4),
                        "mdot_kg_s": round(abs(float(row.get("mdot_from_kg_per_s", 0.0))), 2),
                        "velocity_m_s": round(abs(float(row.get("v_mean_m_per_s", 0.0))), 2),
                    }
                )
            for uid, pidx in unit_pipe_idx.items():
                row = net.res_pipe.iloc[pidx]
                mdot = abs(float(row.get("mdot_from_kg_per_s", 0.0))) if uid not in self.offline_units else 0.0
                solved_kg_s[uid] = mdot
                pf, pt = float(row.get("p_from_bar", 19.2)), float(row.get("p_to_bar", 19.0))
                pipe_results.append(
                    {
                        "id": f"PIPE_{uid}",
                        "unit": uid,
                        "label": f"{uid} Ethylene Header",
                        "kind": "branch",
                        "p_from_bar": round(pf, 3),
                        "p_to_bar": round(pt, 3),
                        "dp_bar": round(abs(pf - pt), 4),
                        "mdot_kg_s": round(mdot, 2),
                        "velocity_m_s": round(abs(float(row.get("v_mean_m_per_s", 0.0))), 2),
                    }
                )

        summary = {
            "library": f"pandapipes {getattr(pp, '__version__', '0.12')} (LCCP Ethane Cracker & Ethylene Spine)",
            "converged": converged,
            "junctions": int(len(net.junction)),
            "pipes": int(len(net.pipe)),
            "valves": int(len(net.valve)),
            "roughness_mm": self.pipe_roughness_mm,
        }
        return solved_kg_s, pipe_results, summary

    def step(self, sim_dt_s: float, *, fmu_ethylene_th: float | None = None) -> Dict[str, Any]:
        dt = max(0.0, float(sim_dt_s))
        rho_c2 = float(self.last_thermo.get("ethylene_rho_kg_m3", 438.0))
        cracker_on = ("CRACKER-FURN" not in self.offline_units) and ("C2-SPLITTER" not in self.offline_units)
        eth_prod_th = (float(fmu_ethylene_th) if fmu_ethylene_th is not None else self.ethane_feed_th * 0.749) if cracker_on else 0.0

        th_to_kgs = 1000.0 / 3600.0
        unit_targets_kg_s = {"CRACKER-FURN": eth_prod_th * th_to_kgs}
        export_targets_kg_s = {
            "LLDPE-1": (54.0 if "LLDPE-1" not in self.offline_units else 0.0) * th_to_kgs,
            "LDPE-1": (48.0 if "LDPE-1" not in self.offline_units else 0.0) * th_to_kgs,
            "EO-EG-LC": (36.0 if "EO-EG-LC" not in self.offline_units else 0.0) * th_to_kgs,
            "ALCOHOLS-1": (24.0 if "ALCOHOLS-1" not in self.offline_units else 0.0) * th_to_kgs,
            "SPHERE-FARM": (max(8.0, self.rail_pipeline_export_th * 0.14) if "SPHERE-FARM" not in self.offline_units else 0.0) * th_to_kgs,
        }

        solved_kg_s, pipe_results, net_summary = self._build_and_solve_pandapipes(rho_c2, unit_targets_kg_s, export_targets_kg_s)
        self.last_pipe_results = pipe_results
        self.last_network_summary = net_summary

        c2_in_kgs = solved_kg_s.get("CRACKER-FURN", 0.0)
        poly_in_kgs = solved_kg_s.get("LLDPE-1", 0.0) + solved_kg_s.get("LDPE-1", 0.0)
        eo_in_kgs = solved_kg_s.get("EO-EG-LC", 0.0)
        alc_in_kgs = solved_kg_s.get("ALCOHOLS-1", 0.0)
        merch_out_kgs = solved_kg_s.get("SPHERE-FARM", 0.0)
        rail_out_kgs = (self.rail_pipeline_export_th * 0.86 * th_to_kgs) if "RAIL-EXPORT-LC" not in self.offline_units else 0.0

        zone_net_m3_s = {
            "cryo_olefins": (c2_in_kgs - poly_in_kgs - eo_in_kgs - alc_in_kgs - merch_out_kgs) / rho_c2,
            "polyethylene_silos": (poly_in_kgs - rail_out_kgs * 0.62) / 560.0,
            "eo_derivatives": (eo_in_kgs - rail_out_kgs * 0.22) / 960.0,
            "alcohols_specialty": (alc_in_kgs - rail_out_kgs * 0.16) / 830.0,
        }

        self.tank_net_m3_s.fill(0.0)
        for z, znet in zone_net_m3_s.items():
            idxs = self.zone_indices[z]
            if len(idxs) == 0:
                continue
            weights = self.tank_cap_m3[idxs] / max(1.0, self.zone_cap_m3[z])
            self.tank_net_m3_s[idxs] = znet * weights
            if dt > 0.0:
                self.tank_vol_m3[idxs] = np.clip(
                    self.tank_vol_m3[idxs] + self.tank_net_m3_s[idxs] * dt,
                    0.06 * self.tank_cap_m3[idxs],
                    0.95 * self.tank_cap_m3[idxs],
                )

        fill_frac = self.tank_vol_m3 / np.maximum(1.0, self.tank_cap_m3)
        self.tank_hydro_psi = (680.0 * 9.80665 * fill_frac * self.tank_height_m) / 6894.757

        expected_net = sum(zone_net_m3_s.values())
        actual_net = float(np.sum(self.tank_net_m3_s))
        denom = max(1e-4, sum(abs(v) for v in zone_net_m3_s.values()))
        self.last_mass_closure_err_pct = round(abs(expected_net - actual_net) / denom * 100.0, 4)

        kgs_to_th = 3.6
        for u in self.units:
            uid = u["id"]
            online = uid not in self.offline_units
            if uid in solved_kg_s:
                self.unit_flow_th[uid] = round(solved_kg_s[uid] * kgs_to_th, 1)
            elif uid in ("CRACKER-COLD", "C2-SPLITTER"):
                self.unit_flow_th[uid] = round(c2_in_kgs * kgs_to_th, 1) if online else 0.0
            elif uid == "ETHANE-FEED":
                self.unit_flow_th[uid] = round(self.ethane_feed_th, 1) if online else 0.0
            elif uid == "RAIL-EXPORT-LC":
                self.unit_flow_th[uid] = round(rail_out_kgs * kgs_to_th, 1) if online else 0.0
            else:
                self.unit_flow_th[uid] = float(u.get("rated_bpcd", 0.0)) if online else 0.0

            target_k = float(u["design_temp_k"]) if online else self.ambient_temp_k
            alpha = 1.0 - math.exp(-dt / 1800.0) if dt > 0.0 else 0.05
            self.unit_temp_k[uid] += (target_k - self.unit_temp_k[uid]) * alpha

        z_labels = {
            "cryo_olefins": "Cryo Ethylene Spheres",
            "polyethylene_silos": "LDPE / LLDPE Silos",
            "eo_derivatives": "EO / MEG Storage",
            "alcohols_specialty": "Ziegler Alcohols",
        }
        z_rho = {"cryo_olefins": rho_c2, "polyethylene_silos": 560.0, "eo_derivatives": 960.0, "alcohols_specialty": 830.0}
        zone_balances: Dict[str, Dict[str, Any]] = {}
        for z in self.ZONES:
            idxs = self.zone_indices[z]
            cap_m3 = max(1.0, self.zone_cap_m3[z])
            vol_m3 = float(np.sum(self.tank_vol_m3[idxs])) if len(idxs) else 0.0
            pct = (vol_m3 / cap_m3) * 100.0
            net_m3_s = float(np.sum(self.tank_net_m3_s[idxs])) if len(idxs) else 0.0
            net_th = (net_m3_s * z_rho[z]) * 3.6
            hh_h = round((0.90 * cap_m3 - vol_m3) / net_m3_s / 3600.0, 1) if (net_m3_s > 1e-5 and pct < 90.0) else None
            ll_h = round((vol_m3 - 0.15 * cap_m3) / (-net_m3_s) / 3600.0, 1) if (net_m3_s < -1e-5 and pct > 15.0) else None
            zone_balances[z] = {
                "label": z_labels[z],
                "tank_count": int(len(idxs)),
                "fill_pct": round(pct, 2),
                "volume_m3": round(vol_m3, 0),
                "capacity_m3": round(cap_m3, 0),
                "volume_mmbbl": round(vol_m3 / BBL_TO_M3 / 1e6, 3),
                "net_flow_th": round(net_th, 1),
                "net_flow_bpcd": round(net_th, 1),
                "hours_to_hh_90": hh_h,
                "hours_to_ll_15": ll_h,
                "alarm": "HH_ULLAGE" if pct >= 90.0 else ("LL_SUCTION" if pct <= 15.0 else "OK"),
            }
        self.last_zone_balances = zone_balances

        ethylene_mtyr = round((c2_in_kgs * 3600.0 * 8760.0) / 1e9, 2)
        flare_base = 20.0 + len(self.offline_units) * 11.0
        self.last_utilities = {
            "ethylene_prod_th": round(c2_in_kgs * kgs_to_th, 1),
            "ethylene_mtyr": ethylene_mtyr,
            "polymer_prod_th": round(poly_in_kgs * kgs_to_th, 1),
            "merchant_ethylene_th": round(merch_out_kgs * kgs_to_th, 1),
            "cogen_mw": 0.0 if "COGEN-LC" in self.offline_units else 98.0,
            "flare_mscfh": round(flare_base, 1),
            "max_tank_hydro_psi": round(float(np.max(self.tank_hydro_psi)), 2),
            "mass_closure_err_pct": self.last_mass_closure_err_pct,
        }
        return self.snapshot()

    def snapshot(self) -> Dict[str, Any]:
        fill_pct = np.round((self.tank_vol_m3 / np.maximum(1.0, self.tank_cap_m3)) * 100.0, 2)
        units_out: Dict[str, Any] = {}
        for u in self.units:
            uid = u["id"]
            tk = self.unit_temp_k[uid]
            units_out[uid] = {
                "status": "TURNAROUND" if uid in self.offline_units else "RUN",
                "flow_bpcd": round(self.unit_flow_th.get(uid, 0.0), 1),
                "flow_th": round(self.unit_flow_th.get(uid, 0.0), 1),
                "temp_k": round(tk, 1),
                "temp_c": round(tk - 273.15, 1),
                "temp_f": round((tk - 273.15) * 9.0 / 5.0 + 32.0, 1),
                "press_bar": round(self.unit_press_bar[uid], 2),
            }
        return {
            "offline_units": sorted(self.offline_units),
            "units": units_out,
            "tanks": {
                "count": self.n_tanks,
                "levels_pct": fill_pct.tolist(),
                "vol_bbl": np.round(self.tank_vol_m3 / BBL_TO_M3, 0).tolist(),
                "vol_m3": np.round(self.tank_vol_m3, 0).tolist(),
                "hydro_psi": np.round(self.tank_hydro_psi, 2).tolist(),
                "net_bpcd": np.round(self.tank_net_m3_s * 560.0 * 3.6, 1).tolist(),
            },
            "zone_balances": self.last_zone_balances,
            "hydraulics": self.last_network_summary,
            "pipes": self.last_pipe_results,
            "thermo": self.last_thermo,
            "steam": {"enthalpy_kj_kg": self.last_thermo.get("dilution_steam_kj_kg", 3395.0)},
            "utilities": self.last_utilities,
            "calibration": {
                "pipe_roughness_mm": self.pipe_roughness_mm,
                "valve_loss_k": self.valve_loss_k,
                "hx_fouling_factor": self.hx_fouling_factor,
            },
        }
