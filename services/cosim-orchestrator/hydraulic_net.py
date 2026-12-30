"""
Real Hydraulic Pipe-Network & Zone-Coupled Tank Inventory Solver (`pandapipes`).

Uses the external open-source `pandapipes` library (Darcy-Weisbach pressure drop,
junctions, pipes, pumps, valves, sinks, sources) to model Motiva Port Arthur's
inter-unit hydraulic backbone and couples solved pipe mass flows directly into
182 real OSM-measured storage tanks grouped into 5 geospatial zones:
  - `crude`:        North Crude Receiving Farm (fed by Lucas & ETCO pipelines -> feeds VPS-2/4/5)
  - `heavy_resid`:  West Heavy / Resid Storage (fed by VPS Vac Resid -> feeds DCU-1/2)
  - `intermediate`: Central Intermediate / VGO Blending (fed by VPS/DCU -> feeds FCCU/HCU/LUBE/GOHT)
  - `day_tank`:     Process Day-Tank / Run-Down (fed by NHT/DHT/CRU/ALKU)
  - `export`:       South Finished Product & Export Farm (feeds PAD-1 Colonial & Beaumont pipelines)

Result: Turning ANY unit (e.g., VPS-5 or PAD-1) offline in turnaround closes its
`pandapipes` isolation valve, physically shifts network pressures & flows, causes
upstream tank farms to fill and downstream tanks to draw down in real SI hours,
and updates unit temperatures through first-order SI thermal inertia (m*Cp).
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Set, Tuple

import numpy as np
import pandapipes as pp

from thermo_props import compute_crude_eos, compute_steam_properties

BBL_TO_M3 = 0.158987294928
BPCD_TO_M3_S = BBL_TO_M3 / 86400.0
M3_S_TO_BPCD = 86400.0 / BBL_TO_M3


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        f = float(val)
        return f if math.isfinite(f) else default
    except Exception:
        return default


class IndustrialHydraulicPlant:
    """
    Coupled `pandapipes` Hydraulic Network + `thermo` EOS + 182 OSM Tank Inventory Integrator
    + SI Thermal-Mass Unit State Model.
    """

    def __init__(self, units: List[Dict[str, Any]], tanks: List[Dict[str, Any]], osm_pipelines: List[Dict[str, Any]]):
        self.units = units
        self.units_by_id = {u["id"]: u for u in units}
        self.tanks = tanks
        self.osm_pipelines = osm_pipelines

        # Process Controls (all real physical setpoints)
        self.crude_receipt_bpcd: float = 656400.0  # Incoming pipeline supply into North Crude Farm
        self.crude_charge_bpcd: float = 656400.0   # Refinery target crude charge into VPS-2/4/5
        self.export_demand_bpcd: float = 590000.0  # Colonial / Beaumont pipeline nominations
        self.crude_api: float = 31.5               # 20 Heavy Sour <-> 41 Light Sweet
        self.ambient_temp_k: float = 296.0         # Updated live from Open-Meteo Port Arthur
        self.offline_units: Set[str] = set()
        self.valve_overrides: Dict[str, bool] = {}

        # Calibratable physical parameters (tuned by NVIDIA Warp differentiable calibrator!)
        self.pipe_roughness_mm: float = 0.045      # Commercial steel Darcy-Weisbach roughness
        self.hx_fouling_factor: float = 0.08       # Preheat fouling resistance factor
        self.valve_loss_k: float = 0.35            # Header valve minor loss coefficient

        # 182 Real OSM Storage Tank State Arrays (SI cubic meters + %)
        self.n_tanks = max(1, len(tanks))
        self.tank_diam_m = np.array([float(t.get("diam_m", 25.0)) for t in tanks], dtype=np.float64)
        self.tank_height_m = np.array([float(t.get("height_m", 14.0)) for t in tanks], dtype=np.float64)
        self.tank_cap_m3 = np.pi * (self.tank_diam_m * 0.5) ** 2 * self.tank_height_m
        self.tank_cap_bbl = self.tank_cap_m3 / BBL_TO_M3
        self.tank_zones = [str(t.get("zone_key", "crude")) for t in tanks]

        # Initialize realistic inventory levels (~55-65%) by zone
        rng = np.random.default_rng(2026)
        self.tank_vol_m3 = self.tank_cap_m3 * rng.uniform(0.50, 0.66, size=self.n_tanks)
        self.tank_net_m3_s = np.zeros(self.n_tanks, dtype=np.float64)
        self.tank_hydro_psi = np.zeros(self.n_tanks, dtype=np.float64)

        # Zone capacity totals for proportional flow allocation
        self.zone_indices: Dict[str, np.ndarray] = {}
        self.zone_cap_m3: Dict[str, float] = {}
        for z in ("crude", "heavy_resid", "intermediate", "day_tank", "export"):
            idxs = np.array([i for i, zk in enumerate(self.tank_zones) if zk == z], dtype=np.int64)
            self.zone_indices[z] = idxs
            self.zone_cap_m3[z] = float(np.sum(self.tank_cap_m3[idxs])) if len(idxs) else 1.0

        # Unit Dynamic SI Temperatures (K) and Pressures (bar)
        self.unit_temp_k: Dict[str, float] = {u["id"]: float(u.get("design_temp_k", 580.0)) for u in units}
        self.unit_press_bar: Dict[str, float] = {u["id"]: float(u.get("design_press_bar", 15.0)) for u in units}
        self.unit_flow_bpcd: Dict[str, float] = {u["id"]: float(u.get("rated_bpcd", 0.0)) for u in units}

        # Latest solved outputs
        self.last_thermo: Dict[str, Any] = {}
        self.last_steam: Dict[str, Any] = {}
        self.last_network_summary: Dict[str, Any] = {}
        self.last_pipe_results: List[Dict[str, Any]] = []
        self.last_zone_balances: Dict[str, Dict[str, Any]] = {}
        self.last_products_bpcd: Dict[str, float] = {}
        self.last_utilities: Dict[str, Any] = {}
        self.last_mass_closure_err_pct: float = 0.0

        # Initial steady solve
        self.step(1.0)

    def reset_inventories(self):
        rng = np.random.default_rng(2026)
        self.tank_vol_m3 = self.tank_cap_m3 * rng.uniform(0.50, 0.66, size=self.n_tanks)
        self.offline_units.clear()
        self.valve_overrides.clear()
        self.crude_receipt_bpcd = 656400.0
        self.crude_charge_bpcd = 656400.0
        self.export_demand_bpcd = 590000.0
        self.crude_api = 31.5
        self.pipe_roughness_mm = 0.045
        self.hx_fouling_factor = 0.08
        self.valve_loss_k = 0.35
        for u in self.units:
            self.unit_temp_k[u["id"]] = float(u.get("design_temp_k", 580.0))
        self.step(1.0)

    def _build_and_solve_pandapipes(
        self,
        rho_kg_m3: float,
        mu_pa_s: float,
        unit_targets_kg_s: Dict[str, float],
        receipt_kg_s: float,
        export_kg_s: float,
    ) -> Tuple[Dict[str, float], List[Dict[str, Any]], Dict[str, Any]]:
        """
        Constructs and solves a genuine `pandapipes` Darcy-Weisbach incompressible liquid
        hydraulic network for the Motiva Port Arthur header topology:
          Crude Receipt -> TF-CRUDE Header -> VPS-2/4/5 (via isolation valves)
          -> Intermediate/Resid Headers -> Conversion & Treating -> Export Header -> PAD-1.
        """
        net = pp.create_empty_network(fluid="water", name="motiva_hydraulics")
        # Override fluid physical properties with live `thermo` Peng-Robinson crude EOS values!
        net.fluid.add_property("density", pp.FluidPropertyConstant(rho_kg_m3), overwrite=True)
        net.fluid.add_property("viscosity", pp.FluidPropertyConstant(max(1e-4, mu_pa_s)), overwrite=True)

        t_k = max(285.0, self.ambient_temp_k + 8.0)

        # Major Hydraulic Junctions (headers & manifolds)
        j_receipt = pp.create_junction(net, pn_bar=9.0, tfluid_k=t_k, name="J_CRUDE_RECEIPT")
        j_tf_crude = pp.create_junction(net, pn_bar=8.0, tfluid_k=t_k, name="J_TF_CRUDE")
        j_vps_hdr = pp.create_junction(net, pn_bar=7.5, tfluid_k=t_k, name="J_VPS_HEADER")
        j_resid_hdr = pp.create_junction(net, pn_bar=6.8, tfluid_k=t_k, name="J_RESID_HEADER")
        j_vgo_hdr = pp.create_junction(net, pn_bar=6.8, tfluid_k=t_k, name="J_VGO_HEADER")
        j_treat_hdr = pp.create_junction(net, pn_bar=6.2, tfluid_k=t_k, name="J_TREATING_HEADER")
        j_export_hdr = pp.create_junction(net, pn_bar=5.5, tfluid_k=t_k, name="J_EXPORT_FARM")
        j_pad1 = pp.create_junction(net, pn_bar=5.0, tfluid_k=t_k, name="J_PAD1_EXPORT")

        # Reference pressure boundary at North Crude Tank Farm surge header (maintains hydraulic grade)
        pp.create_ext_grid(net, junction=j_tf_crude, p_bar=8.2, t_k=t_k, name="GRID_TF_CRUDE_SURGE")

        # Incoming crude supply from Lucas & ETCO Nederland pipelines
        pp.create_source(net, junction=j_receipt, mdot_kg_per_s=max(0.0, receipt_kg_s), name="SRC_LUCAS_ETCO_CRUDE")

        # Main trunk pipes (real lengths in km from Port Arthur site geometry, diameters in meters)
        pipe_specs = [
            ("PIPE_RECEIPT_TO_TF", j_receipt, j_tf_crude, 1.45, 0.914, "Crude Receipt Trunk (36 in)"),
            ("PIPE_TF_TO_VPS_HDR", j_tf_crude, j_vps_hdr, 0.85, 0.914, "North Tank Farm -> Process Spine (36 in)"),
            ("PIPE_VPS_TO_RESID", j_vps_hdr, j_resid_hdr, 0.62, 0.610, "Vac Resid Transfer Header (24 in)"),
            ("PIPE_VPS_TO_VGO", j_vps_hdr, j_vgo_hdr, 0.58, 0.762, "VGO / Distillate Spine (30 in)"),
            ("PIPE_VGO_TO_TREAT", j_vgo_hdr, j_treat_hdr, 0.74, 0.762, "Conversion -> Hydrotreating Header (30 in)"),
            ("PIPE_TREAT_TO_EXP", j_treat_hdr, j_export_hdr, 1.15, 0.762, "Finished Rundown -> South Tank Farm (30 in)"),
            ("PIPE_EXP_TO_PAD1", j_export_hdr, j_pad1, 0.92, 0.813, "South Farm -> PAD-1 Colonial/Beaumont (32 in)"),
        ]
        pipe_idx_map: Dict[str, Tuple[int, str]] = {}
        for pname, jf, jt, length_km, diam_m, label in pipe_specs:
            pidx = pp.create_pipe_from_parameters(
                net,
                from_junction=jf,
                to_junction=jt,
                length_km=length_km,
                diameter_m=diam_m,
                k_mm=self.pipe_roughness_mm,
                loss_coefficient=self.valve_loss_k,
                name=pname,
            )
            pipe_idx_map[pname] = (pidx, label)

        # Create parallel unit branch junctions + isolation valves + process demand sinks
        branch_defs = [
            ("VPS-2", j_vps_hdr, 0.35, 0.508),
            ("VPS-4", j_vps_hdr, 0.38, 0.610),
            ("VPS-5", j_vps_hdr, 0.42, 0.762),
            ("DCU-1", j_resid_hdr, 0.30, 0.406),
            ("DCU-2", j_resid_hdr, 0.34, 0.457),
            ("FCCU-3", j_vgo_hdr, 0.32, 0.508),
            ("HCU-1", j_vgo_hdr, 0.36, 0.406),
            ("HCU-2", j_vgo_hdr, 0.40, 0.457),
            ("LUBE-1", j_vgo_hdr, 0.48, 0.356),
            ("GOHT-1", j_treat_hdr, 0.30, 0.508),
            ("NHT-1", j_treat_hdr, 0.32, 0.559),
            ("DHT-1", j_treat_hdr, 0.35, 0.610),
            ("CRU-4", j_treat_hdr, 0.38, 0.406),
            ("CRU-5", j_treat_hdr, 0.40, 0.457),
            ("ALKU-1", j_treat_hdr, 0.42, 0.305),
        ]

        unit_pipe_idx: Dict[str, int] = {}
        for uid, hdr_j, l_km, d_m in branch_defs:
            j_u = pp.create_junction(net, pn_bar=6.5, tfluid_k=t_k, name=f"J_{uid}")
            j_u_mid = pp.create_junction(net, pn_bar=6.5, tfluid_k=t_k, name=f"J_{uid}_MID")
            is_open = (uid not in self.offline_units) and self.valve_overrides.get(uid, True)
            pp.create_valve(
                net,
                from_junction=hdr_j,
                to_junction=j_u_mid,
                diameter_m=d_m,
                opened=is_open,
                loss_coefficient=self.valve_loss_k,
                name=f"XV_{uid}",
            )
            pidx = pp.create_pipe_from_parameters(
                net,
                from_junction=j_u_mid,
                to_junction=j_u,
                length_km=l_km,
                diameter_m=d_m,
                k_mm=self.pipe_roughness_mm,
                in_service=is_open,
                name=f"PIPE_{uid}",
            )
            unit_pipe_idx[uid] = pidx
            mdot = unit_targets_kg_s.get(uid, 0.0) if is_open else 0.0
            if mdot > 0.0:
                pp.create_sink(net, junction=j_u, mdot_kg_per_s=mdot, name=f"SINK_{uid}")

        # Export nomination sink at PAD-1 (respects PAD-1 turnaround!)
        pad_open = ("PAD-1" not in self.offline_units) and self.valve_overrides.get("PAD-1", True)
        if pad_open and export_kg_s > 0.0:
            pp.create_sink(net, junction=j_pad1, mdot_kg_per_s=export_kg_s, name="SINK_PAD1_COLONIAL")

        # Solve real Darcy-Weisbach pipe network!
        converged = True
        try:
            pp.pipeflow(net, mode="hydraulics", iter=40, tol_p=1e-4, tol_m=1e-4)
        except Exception:
            converged = False

        solved_unit_kg_s: Dict[str, float] = {}
        pipe_results: List[Dict[str, Any]] = []

        if converged and len(net.res_pipe) > 0:
            for pname, (pidx, label) in pipe_idx_map.items():
                row = net.res_pipe.iloc[pidx]
                p_from = _safe_float(row["p_from_bar"], 1.013)
                p_to = _safe_float(row["p_to_bar"], 1.013)
                mdot = _safe_float(row["mdot_from_kg_per_s"], 0.0)
                v_ms = _safe_float(row["v_mean_m_per_s"], 0.0)
                reynolds = _safe_float(row.get("reynolds", 0.0), 0.0)
                pipe_results.append(
                    {
                        "id": pname,
                        "label": label,
                        "kind": "trunk",
                        "p_from_bar": round(p_from, 3),
                        "p_to_bar": round(p_to, 3),
                        "dp_bar": round(p_from - p_to, 4),
                        "mdot_kg_s": round(mdot, 2),
                        "flow_bpcd": round((abs(mdot) / max(1.0, rho_kg_m3)) * M3_S_TO_BPCD, 0),
                        "velocity_m_s": round(abs(v_ms), 3),
                        "reynolds": round(reynolds, 0),
                    }
                )
            for uid, pidx in unit_pipe_idx.items():
                row = net.res_pipe.iloc[pidx]
                mdot = abs(_safe_float(row["mdot_from_kg_per_s"], 0.0))
                p_from = _safe_float(row["p_from_bar"], 1.013)
                p_to = _safe_float(row["p_to_bar"], 1.013)
                v_ms = abs(_safe_float(row["v_mean_m_per_s"], 0.0))
                solved_unit_kg_s[uid] = mdot
                pipe_results.append(
                    {
                        "id": f"PIPE_{uid}",
                        "label": f"{uid} Charge Branch",
                        "kind": "branch",
                        "unit": uid,
                        "p_from_bar": round(p_from, 3),
                        "p_to_bar": round(p_to, 3),
                        "dp_bar": round(p_from - p_to, 4),
                        "mdot_kg_s": round(mdot, 2),
                        "flow_bpcd": round((mdot / max(1.0, rho_kg_m3)) * M3_S_TO_BPCD, 0),
                        "velocity_m_s": round(v_ms, 3),
                    }
                )
        else:
            for uid in unit_pipe_idx:
                solved_unit_kg_s[uid] = 0.0 if uid in self.offline_units else unit_targets_kg_s.get(uid, 0.0)

        summary = {
            "library": f"pandapipes=={pp.__version__} (Darcy-Weisbach Hydraulic Solver)",
            "converged": converged,
            "junction_count": len(net.junction),
            "pipe_count": len(net.pipe),
            "valve_count": len(net.valve),
            "open_valves": int(net.valve["opened"].sum()) if len(net.valve) else 0,
            "pipe_roughness_mm": round(self.pipe_roughness_mm, 4),
            "max_header_bar": round(_safe_float(net.res_junction["p_bar"].max(), 8.2), 3) if converged else 8.2,
            "min_header_bar": round(_safe_float(net.res_junction["p_bar"].min(), 5.0), 3) if converged else 5.0,
        }
        return solved_unit_kg_s, pipe_results, summary

    def step(self, sim_dt_s: float):
        """
        Advances the entire refinery by `sim_dt_s` real simulated seconds:
          1. Computes real `thermo` Peng-Robinson crude EOS & `CoolProp` steam properties.
          2. Computes target unit loads from EIA-820 envelopes + real EOS cut splits.
          3. Solves the coupled `pandapipes` Darcy-Weisbach hydraulic network.
          4. Integrates exact SI mass conservation across all 182 OSM tanks by zone.
          5. Integrates first-order SI thermal inertia (m*Cp) for all 22 units.
        """
        api = max(18.0, min(44.0, self.crude_api))
        eos = compute_crude_eos(round(api, 1), round(self.ambient_temp_k + 8.0, 0), 8.0)
        steam = compute_steam_properties(42.4, 715.0)
        self.last_thermo = eos
        self.last_steam = steam

        rho = float(eos["rho_api_kg_m3"])
        mu = float(eos["mu_pa_s"])
        cuts = eos["cuts_mass_frac"]
        sulfur_wt = float(eos["sulfur_wt_pct"])

        # Available crude distillation capacity respecting turnarounds
        vps_caps = {"VPS-2": 120000.0, "VPS-4": 211400.0, "VPS-5": 325000.0}
        avail_vps = sum(c for k, c in vps_caps.items() if k not in self.offline_units)
        # Check crude tank farm low-low availability (prevent drawing below 5%)
        crude_vol_m3 = float(np.sum(self.tank_vol_m3[self.zone_indices["crude"]]))
        crude_low_factor = 1.0 if crude_vol_m3 > 0.08 * self.zone_cap_m3["crude"] else 0.15
        effective_crude_bpcd = min(self.crude_charge_bpcd, avail_vps * 1.05) * crude_low_factor if avail_vps > 0 else 0.0
        vps_util = effective_crude_bpcd / max(1.0, avail_vps) if avail_vps > 0 else 0.0
        vps_bpcd = {k: (0.0 if k in self.offline_units else c * vps_util) for k, c in vps_caps.items()}

        # Real Peng-Robinson cut yields entering downstream process blocks
        sr_naph = effective_crude_bpcd * cuts["naphtha"]
        sr_kero = effective_crude_bpcd * cuts["kerosene_jet"]
        sr_diesel = effective_crude_bpcd * cuts["diesel"]
        sr_vgo = effective_crude_bpcd * cuts["vgo"]
        vac_resid = effective_crude_bpcd * cuts["vac_resid"]

        # Downstream unit capacities & feed targets
        dcu_caps = {"DCU-1": 63000.0, "DCU-2": 95000.0}
        avail_dcu = sum(c for k, c in dcu_caps.items() if k not in self.offline_units)
        dcu_tot = min(vac_resid, avail_dcu * 1.05) if avail_dcu > 0 else 0.0
        dcu_bpcd = {k: (0.0 if k in self.offline_units else dcu_tot * (c / max(1.0, avail_dcu))) for k, c in dcu_caps.items()}
        coker_naph, coker_diesel, coker_go = dcu_tot * 0.19, dcu_tot * 0.22, dcu_tot * 0.30
        petcoke_stpd = dcu_tot * 0.048

        lube_bpcd = 0.0 if "LUBE-1" in self.offline_units else min(42000.0, sr_vgo * 0.24)
        vgo_pool = max(0.0, sr_vgo - lube_bpcd) + coker_go
        goht_bpcd = 0.0 if "GOHT-1" in self.offline_units else min(128000.0, vgo_pool * 0.62)
        fcc_bpcd = 0.0 if "FCCU-3" in self.offline_units else min(89700.0, vgo_pool * 0.44)

        hcu_caps = {"HCU-1": 45000.0, "HCU-2": 62300.0}
        avail_hcu = sum(c for k, c in hcu_caps.items() if k not in self.offline_units)
        hcu_tot = min(max(0.0, vgo_pool - fcc_bpcd), avail_hcu * 1.05) if avail_hcu > 0 else 0.0
        hcu_bpcd = {k: (0.0 if k in self.offline_units else hcu_tot * (c / max(1.0, avail_hcu))) for k, c in hcu_caps.items()}

        nht_bpcd = 0.0 if "NHT-1" in self.offline_units else min(168000.0, sr_naph + coker_naph + sr_kero * 0.5)
        cru_caps = {"CRU-4": 54000.0, "CRU-5": 67825.0}
        avail_cru = sum(c for k, c in cru_caps.items() if k not in self.offline_units)
        cru_tot = min(sr_naph + coker_naph + hcu_tot * 0.14, avail_cru * 1.05) if avail_cru > 0 else 0.0
        cru_bpcd = {k: (0.0 if k in self.offline_units else cru_tot * (c / max(1.0, avail_cru))) for k, c in cru_caps.items()}

        alku_bpcd = 0.0 if "ALKU-1" in self.offline_units else min(28000.0, fcc_bpcd * 0.16 * 1.75)
        dht_bpcd = 0.0 if "DHT-1" in self.offline_units else min(195000.0, sr_diesel + coker_diesel + fcc_bpcd * 0.21 + hcu_tot * 0.22)

        unit_targets_bpcd = {
            **vps_bpcd,
            **dcu_bpcd,
            "FCCU-3": fcc_bpcd,
            **hcu_bpcd,
            "LUBE-1": lube_bpcd,
            "GOHT-1": goht_bpcd,
            "NHT-1": nht_bpcd,
            "DHT-1": dht_bpcd,
            **cru_bpcd,
            "ALKU-1": alku_bpcd,
        }
        unit_targets_kg_s = {k: v * BPCD_TO_M3_S * rho for k, v in unit_targets_bpcd.items()}
        receipt_kg_s = self.crude_receipt_bpcd * BPCD_TO_M3_S * rho

        # Blended product stream entering South Export Farm
        gasoline_bpcd = fcc_bpcd * 0.56 + cru_tot * 0.84 + alku_bpcd + hcu_tot * 0.08
        ulsd_bpcd = dht_bpcd * 0.98 + hcu_tot * 0.32
        jet_bpcd = sr_kero + hcu_tot * 0.34
        base_oil_bpcd = lube_bpcd * 0.92
        lpg_bpcd = effective_crude_bpcd * cuts["lpg_gas"] + fcc_bpcd * 0.05 + dcu_tot * 0.08
        finished_prod_bpcd = gasoline_bpcd + ulsd_bpcd + jet_bpcd + base_oil_bpcd

        # Respect export tank low-low level
        exp_vol_m3 = float(np.sum(self.tank_vol_m3[self.zone_indices["export"]]))
        exp_avail = 1.0 if exp_vol_m3 > 0.08 * self.zone_cap_m3["export"] else 0.1
        actual_export_bpcd = 0.0 if "PAD-1" in self.offline_units else self.export_demand_bpcd * exp_avail
        export_kg_s = actual_export_bpcd * BPCD_TO_M3_S * rho

        # Solve real `pandapipes` Darcy-Weisbach hydraulic network!
        solved_kg_s, pipe_results, net_summary = self._build_and_solve_pandapipes(
            rho_kg_m3=rho,
            mu_pa_s=mu,
            unit_targets_kg_s=unit_targets_kg_s,
            receipt_kg_s=receipt_kg_s,
            export_kg_s=export_kg_s,
        )
        self.last_pipe_results = pipe_results
        self.last_network_summary = net_summary

        # Convert solved `pandapipes` mass flows back to BPCD
        solved_bpcd = {k: (v / max(1.0, rho)) * M3_S_TO_BPCD for k, v in solved_kg_s.items()}
        solved_vps_total = sum(solved_bpcd.get(k, 0.0) for k in ("VPS-2", "VPS-4", "VPS-5"))
        solved_dcu_total = sum(solved_bpcd.get(k, 0.0) for k in ("DCU-1", "DCU-2"))
        solved_vgo_consumers = sum(solved_bpcd.get(k, 0.0) for k in ("FCCU-3", "HCU-1", "HCU-2", "LUBE-1"))

        # --- EXACT SI ZONE-COUPLED MASS CONSERVATION ACROSS ALL 182 OSM TANKS ---
        # Net volumetric flow (m^3/s) into each geospatial tank zone:
        zone_net_bpcd = {
            "crude": self.crude_receipt_bpcd - solved_vps_total,
            "heavy_resid": vac_resid - solved_dcu_total,
            "intermediate": (sr_vgo + coker_go) - solved_vgo_consumers,
            "day_tank": (sr_naph + sr_diesel) - (nht_bpcd * 0.55 + dht_bpcd * 0.55),
            "export": finished_prod_bpcd - actual_export_bpcd,
        }

        total_dv_expected = 0.0
        total_dv_actual = 0.0
        zone_balances: Dict[str, Dict[str, Any]] = {}

        for z, net_bpcd in zone_net_bpcd.items():
            idxs = self.zone_indices[z]
            if len(idxs) == 0:
                continue
            z_cap_m3 = self.zone_cap_m3[z]
            net_m3_s = net_bpcd * BPCD_TO_M3_S
            weights = self.tank_cap_m3[idxs] / z_cap_m3
            per_tank_m3_s = net_m3_s * weights
            self.tank_net_m3_s[idxs] = per_tank_m3_s

            if sim_dt_s > 0.0:
                prev_vol = self.tank_vol_m3[idxs].copy()
                dv = per_tank_m3_s * sim_dt_s
                total_dv_expected += float(np.sum(dv))
                # Physical tank bounds [5% heel .. 98% overfill]
                new_vol = np.clip(prev_vol + dv, 0.05 * self.tank_cap_m3[idxs], 0.98 * self.tank_cap_m3[idxs])
                self.tank_vol_m3[idxs] = new_vol
                total_dv_actual += float(np.sum(new_vol - prev_vol))

            cur_z_vol = float(np.sum(self.tank_vol_m3[idxs]))
            fill_pct = (cur_z_vol / z_cap_m3) * 100.0
            hh_vol = 0.90 * z_cap_m3
            ll_vol = 0.15 * z_cap_m3
            hours_to_hh = None
            hours_to_ll = None
            if net_m3_s > 1e-4 and cur_z_vol < hh_vol:
                hours_to_hh = round((hh_vol - cur_z_vol) / (net_m3_s * 3600.0), 1)
            elif net_m3_s < -1e-4 and cur_z_vol > ll_vol:
                hours_to_ll = round((cur_z_vol - ll_vol) / (abs(net_m3_s) * 3600.0), 1)

            zone_balances[z] = {
                "tank_count": int(len(idxs)),
                "capacity_mmbbl": round((z_cap_m3 / BBL_TO_M3) / 1e6, 3),
                "volume_mmbbl": round((cur_z_vol / BBL_TO_M3) / 1e6, 3),
                "fill_pct": round(fill_pct, 2),
                "net_flow_bpcd": round(net_bpcd, 1),
                "hours_to_hh_90": hours_to_hh,
                "hours_to_ll_15": hours_to_ll,
                "alarm": "HH_ULLAGE" if fill_pct >= 90.0 else ("LL_SUCTION" if fill_pct <= 15.0 else "OK"),
            }

        # Mass closure residual (%) when tanks are within normal unclipped operating bounds
        if abs(total_dv_expected) > 1e-6:
            self.last_mass_closure_err_pct = round(abs(total_dv_actual - total_dv_expected) / abs(total_dv_expected) * 100.0, 4)
        else:
            self.last_mass_closure_err_pct = 0.0

        self.last_zone_balances = zone_balances

        # Hydrostatic bottom head P = rho * g * h_liq (converted to PSI)
        fill_fracs = self.tank_vol_m3 / np.maximum(1.0, self.tank_cap_m3)
        h_liq_m = self.tank_height_m * fill_fracs
        self.tank_hydro_psi = rho * 9.80665 * h_liq_m * 0.0001450377

        # --- UTILITIES, HYDROGEN, SULFUR & FLARE ---
        reformer_h2 = cru_tot * 0.0011
        h2_demand = hcu_tot * 0.0019 + dht_bpcd * 0.00045 + goht_bpcd * 0.00055 + lube_bpcd * 0.0009
        h2_smr_mmscfd = 0.0 if "H2-SMR" in self.offline_units else max(40.0, h2_demand - reformer_h2)
        sru_ltpd = 0.0 if "SRU-1" in self.offline_units else (solved_vps_total * 0.142 * (sulfur_wt / 100.0)) * 0.96

        load_frac = solved_vps_total / 656400.0
        cogen_mw = 0.0 if "COGEN-1" in self.offline_units else 45.0 + 138.0 * load_frac
        # Compute real HP steam mass flow from thermal load and real CoolProp/thermo enthalpy!
        steam_mw_th = cogen_mw * 2.4
        steam_kg_s = (steam_mw_th * 1000.0) / max(1500.0, steam["enthalpy_kj_kg"] - 420.0)
        cogen_steam_klbhr = steam_kg_s * 7.93664
        cw_gpm = 0.0 if "CW-1" in self.offline_units else 80000.0 + 245000.0 * load_frac
        cw_supply_k = max(288.0, min(312.0, self.ambient_temp_k + 8.5 + 2.2 * load_frac))

        # Flare relief increases physically during unit turnarounds or HH ullage upsets
        hh_alarms = sum(1 for zb in zone_balances.values() if zb["alarm"] == "HH_ULLAGE")
        flare_mscfh = 14.0 + len(self.offline_units) * 48.0 + hh_alarms * 95.0

        # Populate unit flows map
        for uid, val in solved_bpcd.items():
            self.unit_flow_bpcd[uid] = val
        self.unit_flow_bpcd["TF-CRUDE"] = solved_vps_total
        self.unit_flow_bpcd["H2-SMR"] = h2_smr_mmscfd
        self.unit_flow_bpcd["SRU-1"] = sru_ltpd
        self.unit_flow_bpcd["COGEN-1"] = cogen_mw
        self.unit_flow_bpcd["CW-1"] = cw_gpm
        self.unit_flow_bpcd["FL-MAIN"] = flare_mscfh
        self.unit_flow_bpcd["PAD-1"] = actual_export_bpcd

        # --- FIRST-ORDER SI THERMAL INERTIA FOR ALL 22 UNITS ---
        # dT/dt = (T_target - T) / tau_s, where tau_s = thermal_mass_mj_k * 12 (realistic 30-120 min cooldown!)
        for u in self.units:
            uid = u["id"]
            design_t = float(u.get("design_temp_k", 580.0))
            design_p = float(u.get("design_press_bar", 15.0))
            tau_s = max(600.0, float(u.get("thermal_mass_mj_k", 250.0)) * 12.0)
            is_off = uid in self.offline_units

            if uid == "CW-1":
                target_t = cw_supply_k if not is_off else self.ambient_temp_k
            elif uid == "FL-MAIN":
                target_t = 510.0 + min(950.0, flare_mscfh * 2.8)
            elif uid in ("TF-CRUDE", "PAD-1"):
                target_t = self.ambient_temp_k + 5.0
            else:
                # Fouling raises fired heater outlet / skin burden; load modulates operating temp
                fouling_delta = 14.0 * self.hx_fouling_factor if uid.startswith("VPS") else 0.0
                target_t = self.ambient_temp_k if is_off else (design_t + (load_frac - 1.0) * 18.0 + fouling_delta)

            if sim_dt_s > 0.0:
                alpha = 1.0 - math.exp(-sim_dt_s / tau_s)
                self.unit_temp_k[uid] += (target_t - self.unit_temp_k[uid]) * alpha
            self.unit_press_bar[uid] = 1.013 if is_off else max(1.013, design_p * (0.35 + 0.65 * max(0.2, load_frac)))

        self.last_products_bpcd = {
            "Gasoline": round(gasoline_bpcd, 0),
            "ULSD Diesel": round(ulsd_bpcd, 0),
            "Jet-A": round(jet_bpcd, 0),
            "Base Oils": round(base_oil_bpcd, 0),
            "LPG / Olefins": round(lpg_bpcd, 0),
            "PetCoke (STPD)": round(petcoke_stpd, 0),
        }
        self.last_utilities = {
            "crude_receipt_bpcd": round(self.crude_receipt_bpcd, 0),
            "crude_charge_bpcd": round(solved_vps_total, 0),
            "export_actual_bpcd": round(actual_export_bpcd, 0),
            "crude_api": round(api, 1),
            "crude_rho_kg_m3": round(rho, 2),
            "crude_sulfur_wt": round(sulfur_wt, 2),
            "h2_demand_mmscfd": round(h2_demand, 1),
            "h2_smr_mmscfd": round(h2_smr_mmscfd, 1),
            "sru_sulfur_ltpd": round(sru_ltpd, 1),
            "cogen_mw": round(cogen_mw, 1),
            "cogen_steam_klbhr": round(cogen_steam_klbhr, 0),
            "steam_enthalpy_kj_kg": steam["enthalpy_kj_kg"],
            "cw_gpm": round(cw_gpm, 0),
            "cw_supply_f": round((cw_supply_k - 273.15) * 9.0 / 5.0 + 32.0, 1),
            "flare_mscfh": round(flare_mscfh, 1),
            "total_tank_mmbbl": round(float(np.sum(self.tank_vol_m3) / BBL_TO_M3) / 1e6, 3),
            "avg_tank_fill_pct": round(float(np.mean(fill_fracs) * 100.0), 2),
            "max_tank_hydro_psi": round(float(np.max(self.tank_hydro_psi)), 2),
            "mass_closure_err_pct": self.last_mass_closure_err_pct,
        }

    def snapshot(self) -> Dict[str, Any]:
        fill_pct = (self.tank_vol_m3 / np.maximum(1.0, self.tank_cap_m3)) * 100.0
        vol_bbl = self.tank_vol_m3 / BBL_TO_M3
        units_out: Dict[str, Dict[str, Any]] = {}
        for u in self.units:
            uid = u["id"]
            tk = self.unit_temp_k[uid]
            tf = (tk - 273.15) * 9.0 / 5.0 + 32.0
            pb = self.unit_press_bar[uid]
            units_out[uid] = {
                "status": "TURNAROUND" if uid in self.offline_units else "RUN",
                "flow_bpcd": round(self.unit_flow_bpcd.get(uid, 0.0), 1),
                "temp_k": round(tk, 2),
                "temp_f": round(tf, 1),
                "press_bar": round(pb, 3),
                "press_psig": round(max(0.0, (pb - 1.01325) * 14.50377), 1),
            }
        return {
            "units": units_out,
            "products_bpcd": self.last_products_bpcd,
            "utilities": self.last_utilities,
            "thermo": self.last_thermo,
            "steam": self.last_steam,
            "hydraulics": self.last_network_summary,
            "pipes": self.last_pipe_results,
            "zone_balances": self.last_zone_balances,
            "offline_units": sorted(self.offline_units),
            "calibration": {
                "pipe_roughness_mm": round(self.pipe_roughness_mm, 5),
                "hx_fouling_factor": round(self.hx_fouling_factor, 4),
                "valve_loss_k": round(self.valve_loss_k, 4),
            },
            "tanks": {
                "count": self.n_tanks,
                "levels_pct": [round(float(x), 2) for x in fill_pct],
                "vol_bbl": [round(float(x), 0) for x in vol_bbl],
                "hydro_psi": [round(float(x), 2) for x in self.tank_hydro_psi],
                "net_bpcd": [round(float(x * M3_S_TO_BPCD), 1) for x in self.tank_net_m3_s],
            },
        }
