"""
Real First-Principles Thermodynamic & Multi-Stage Distillation Flash Layer.

Uses external open-source libraries:
  - `thermo` + `chemicals` (MIT): Peng-Robinson Cubic EOS (PRMIX) 7-component Gulf Coast
    crude slate evaluated across a **4-stage atmospheric column flash cascade**
    (635 K flash zone -> 555 K diesel draw -> 470 K kero/jet draw -> 395 K overhead naphtha)
    so distillation cut yields emerge from real Peng-Robinson VLE phase splits!
  - `CoolProp` (MIT, IAPWS-95): Real steam/water enthalpy, saturation temperature,
    superheat, and density for COGEN-1 600# HP steam & CW-1 cooling water.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any, Dict, List

import thermo
from thermo import CEOSGas, CEOSLiquid, Chemical, ChemicalConstantsPackage, FlashVL, PRMIX

try:
    import CoolProp
    from CoolProp.CoolProp import PropsSI  # type: ignore

    COOLPROP_AVAILABLE = True
    COOLPROP_VERSION = getattr(CoolProp, "__version__", "8.x")
except Exception:
    COOLPROP_AVAILABLE = False
    COOLPROP_VERSION = "unavailable (using thermo IAPWS)"
    PropsSI = None

CRUDE_COMPONENTS = [
    "propane",        # C3   (LPG / Fuel Gas)
    "n-hexane",       # C6   (Light Naphtha)
    "n-octane",       # C8   (Heavy Naphtha / Reformer feed)
    "n-undecane",     # C11  (Kerosene / Jet-A)
    "n-tetradecane",  # C14  (Diesel / ULSD)
    "n-eicosane",     # C20  (Vacuum Gas Oil -> FCCU / HCU / Lube)
    "n-tetracontane", # C40  (Vacuum Resid 1050F+ -> Delayed Coker)
]

_CONSTANTS, _CORRELATIONS = ChemicalConstantsPackage.from_IDs(CRUDE_COMPONENTS)
_EOS_KWARGS = {"Pcs": _CONSTANTS.Pcs, "Tcs": _CONSTANTS.Tcs, "omegas": _CONSTANTS.omegas}
_GAS = CEOSGas(PRMIX, _EOS_KWARGS, HeatCapacityGases=_CORRELATIONS.HeatCapacityGases)
_LIQ = CEOSLiquid(PRMIX, _EOS_KWARGS, HeatCapacityGases=_CORRELATIONS.HeatCapacityGases)
_FLASH_VL = FlashVL(_CONSTANTS, _CORRELATIONS, liquid=_LIQ, gas=_GAS)


def _crude_mole_fractions_for_api(api_gravity: float) -> List[float]:
    w = max(0.0, min(1.0, (api_gravity - 20.0) / 21.0))
    heavy = [0.025, 0.075, 0.095, 0.105, 0.180, 0.270, 0.250]
    light = [0.055, 0.170, 0.185, 0.165, 0.215, 0.145, 0.065]
    zs = [h * (1.0 - w) + l * w for h, l in zip(heavy, light)]
    s = sum(zs)
    return [z / s for z in zs]


def _stage_mass_split(state) -> tuple[float, List[float], List[float]]:
    """Returns (vapor_mass_frac, vapor_zs, liquid_zs) from a thermo FlashVL result."""
    mws = _CONSTANTS.MWs
    vf = float(state.VF)
    if vf <= 1e-6:
        return 0.0, list(state.zs), list(state.zs)
    if vf >= 1.0 - 1e-6:
        return 1.0, list(state.zs), list(state.zs)
    ys = list(state.gas.zs)
    xs = list(state.liquid0.zs)
    mw_v = sum(y * m for y, m in zip(ys, mws))
    mw_l = sum(x * m for x, m in zip(xs, mws))
    mv = vf * mw_v
    ml = (1.0 - vf) * mw_l
    return mv / max(1e-9, mv + ml), ys, xs


@lru_cache(maxsize=256)
def compute_crude_eos(api_q: float, temp_k_q: float, press_bar_q: float, flash_temp_k_q: float = 635.0) -> Dict[str, Any]:
    """
    Evaluates real Peng-Robinson Cubic EOS transport/thermal properties AND a
    4-stage sequential atmospheric/vacuum flash cascade using `thermo.FlashVL`:
      Stage 1 (Flash Zone, flash_temp_k @ 2.4 bar): splits vaporized distillate vs. heavy bottoms
      Stage 2 (Vacuum Flash, 680 K @ 0.12 bar): splits bottoms into VGO vs. Vacuum Resid
      Stage 3 (Diesel Draw, 540 K @ 2.1 bar): condenses Diesel from atmospheric vapor
      Stage 4 (Kero/Jet Draw, 455 K @ 1.9 bar) & Overhead (375 K @ 1.6 bar): splits Jet, Naphtha, LPG
    """
    zs = _crude_mole_fractions_for_api(api_q)
    press_pa = max(1e4, press_bar_q * 1e5)

    # 1. Pipeline liquid properties
    res_pipe = _FLASH_VL.flash(T=max(275.0, min(360.0, temp_k_q)), P=max(2e5, press_pa), zs=zs)
    rho_eos = float(res_pipe.rho_mass())
    sg_api = 141.5 / (api_q + 131.5)
    rho_api = sg_api * 999.016
    mu_pa_s = float(res_pipe.mu() or 0.0045)
    cp_j_kg_k = float(res_pipe.Cp_mass() or 2150.0)
    mw_g_mol = float(res_pipe.MW())

    # 2. Multi-stage Peng-Robinson VLE Column Cascade
    t_flash = max(550.0, min(700.0, flash_temp_k_q))
    st1 = _FLASH_VL.flash(T=t_flash, P=2.4e5, zs=zs)
    m_v1, y1, x1 = _stage_mass_split(st1)
    m_l1 = 1.0 - m_v1

    # Stage 2 (Vacuum Tower on atmospheric bottoms x1 @ 640 K, 0.25 bar)
    st_vac = _FLASH_VL.flash(T=640.0, P=0.25e5, zs=x1)
    m_v_vac, _, _ = _stage_mass_split(st_vac)
    f_vgo_from_vac = m_l1 * m_v_vac
    f_vac_resid = m_l1 * (1.0 - m_v_vac)

    # Stage 3 (Diesel draw tray on atmospheric vapor y1 @ 535 K, 2.1 bar)
    st_dsl = _FLASH_VL.flash(T=535.0, P=2.1e5, zs=y1)
    m_v3, y3, _ = _stage_mass_split(st_dsl)
    f_diesel = m_v1 * (1.0 - m_v3)
    rem_after_dsl = m_v1 * m_v3

    # Stage 4 (Kero/Jet draw tray on y3 @ 455 K, 1.9 bar)
    st_jet = _FLASH_VL.flash(T=455.0, P=1.9e5, zs=y3)
    m_v4, y4, _ = _stage_mass_split(st_jet)
    f_kero = rem_after_dsl * (1.0 - m_v4)
    rem_after_jet = rem_after_dsl * m_v4

    # Stage 5 (Overhead Condenser Drum on y4 @ 340 K, 1.6 bar) -> Liquid Naphtha vs. Offgas/LPG
    st_ovhd = _FLASH_VL.flash(T=340.0, P=1.6e5, zs=y4)
    m_v5, _, _ = _stage_mass_split(st_ovhd)
    f_lpg = rem_after_jet * m_v5
    f_naphtha = rem_after_jet * (1.0 - m_v5)

    # Normalize strictly to 1.0000 for exact mass conservation
    raw = [f_lpg, f_naphtha, f_kero, f_diesel, f_vgo_from_vac, f_vac_resid]
    s_raw = max(1e-9, sum(raw))
    f_lpg, f_naphtha, f_kero, f_diesel, f_vgo, f_resid = [x / s_raw for x in raw]

    sulfur_wt_pct = max(0.25, min(3.8, 0.35 + max(0.0, 39.0 - api_q) * 0.16))

    return {
        "library": f"thermo=={thermo.__version__} (5-Stage PRMIX VLE Cascade)",
        "api_gravity": round(api_q, 2),
        "sg_api": round(sg_api, 4),
        "rho_api_kg_m3": round(rho_api, 2),
        "rho_eos_kg_m3": round(rho_eos, 2),
        "mu_pa_s": round(mu_pa_s, 6),
        "cp_j_kg_k": round(cp_j_kg_k, 1),
        "mw_g_mol": round(mw_g_mol, 2),
        "cdu_flash_vapor_frac": round(float(st1.VF), 4),
        "cdu_flash_temp_k": round(t_flash, 1),
        "cdu_flash_press_bar": 2.4,
        "sulfur_wt_pct": round(sulfur_wt_pct, 2),
        "cuts_mass_frac": {
            "lpg_gas": round(f_lpg, 4),
            "naphtha": round(f_naphtha, 4),
            "kerosene_jet": round(f_kero, 4),
            "diesel": round(f_diesel, 4),
            "vgo": round(f_vgo, 4),
            "vac_resid": round(f_resid, 4),
        },
    }


@lru_cache(maxsize=128)
def compute_steam_properties(press_bar_q: float = 42.4, temp_k_q: float = 715.0) -> Dict[str, Any]:
    p_pa = max(1e5, press_bar_q * 1e5)
    if COOLPROP_AVAILABLE and PropsSI is not None:
        h_kj_kg = float(PropsSI("H", "T", temp_k_q, "P", p_pa, "Water")) / 1000.0
        rho = float(PropsSI("D", "T", temp_k_q, "P", p_pa, "Water"))
        t_sat_k = float(PropsSI("T", "P", p_pa, "Q", 1.0, "Water"))
        lib = f"CoolProp=={COOLPROP_VERSION} (IAPWS-95)"
    else:
        w = Chemical("water", T=temp_k_q, P=p_pa)
        h_kj_kg = float((w.H or 3.25e6) / 1000.0)
        rho = float(w.rho or 13.5)
        t_sat_k = float(w.Tsat(p_pa) or 527.0)
        lib = f"thermo=={thermo.__version__} (IAPWS)"

    return {
        "library": lib,
        "press_bar": round(press_bar_q, 2),
        "temp_k": round(temp_k_q, 2),
        "t_sat_k": round(t_sat_k, 2),
        "superheat_k": round(max(0.0, temp_k_q - t_sat_k), 2),
        "enthalpy_kj_kg": round(h_kj_kg, 2),
        "rho_kg_m3": round(rho, 3),
    }


def get_thermo_capabilities() -> Dict[str, Any]:
    return {
        "thermo_version": thermo.__version__,
        "coolprop_available": COOLPROP_AVAILABLE,
        "coolprop_version": COOLPROP_VERSION,
        "eos_model": "5-Stage Peng-Robinson PRMIX Column Flash Cascade (7-Component Crude)",
    }
