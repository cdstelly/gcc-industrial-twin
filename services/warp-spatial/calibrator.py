"""
NVIDIA Warp 1.20 Differentiable Historian Parameter Calibrator (`wp.Tape`).

Jointly fits uncertain brownfield plant parameters using reverse-mode automatic
differentiation through compiled `@wp.kernel` physics residuals:
  1. Hydraulic trunk friction: `pipe_roughness_mm` (Darcy-Weisbach Swamee-Jain) & `valve_loss_k`
  2. Fired-heater thermal degradation: `hx_fouling_factor` (when `tube_skin_k`, `coil_out_k`,
     and `duty_mw` columns are present in the historian CSV)
"""

from __future__ import annotations

import math
import time
from typing import Any, Dict, List, Optional

import numpy as np
import warp as wp

wp.init()


@wp.kernel
def joint_physics_loss_kernel(
    params: wp.array(dtype=float),         # [roughness_mm, valve_loss_k, hx_fouling_factor]
    flows_kg_s: wp.array(dtype=float),
    measured_dp_bar: wp.array(dtype=float),
    measured_skin_delta_k: wp.array(dtype=float),
    measured_duty_mw: wp.array(dtype=float),
    has_thermal: int,
    rho: float,
    mu: float,
    length_m: float,
    diam_m: float,
    n_obs: float,
    loss_hyd_out: wp.array(dtype=float),
    loss_tot_out: wp.array(dtype=float),
):
    i = wp.tid()
    rough_mm = wp.clamp(params[0], 0.005, 3.0)
    k_valve = wp.clamp(params[1], 0.05, 5.0)
    foul = wp.clamp(params[2], 0.0, 0.85)
    mdot = flows_kg_s[i]

    # 1. Darcy-Weisbach + valve minor loss (Swamee-Jain Colebrook-White approximation)
    area = 0.78539816 * diam_m * diam_m
    vel = mdot / (rho * area)
    re = wp.max(4000.0, rho * vel * diam_m / wp.max(1e-5, mu))
    rel_rough = (rough_mm * 0.001) / diam_m
    denom = wp.log(rel_rough / 3.7 + 5.74 / wp.pow(re, 0.9)) / 2.30258509
    f_d = 0.25 / (denom * denom)
    dyn_p = 0.5 * rho * vel * vel
    pred_dp_bar = (f_d * (length_m / diam_m) + k_valve) * dyn_p * 1e-5

    err_dp = pred_dp_bar - measured_dp_bar[i]
    wp.atomic_add(loss_hyd_out, 0, (err_dp * err_dp) / n_obs)

    tot_err = err_dp * err_dp
    # 2. Radiant tube film resistance model matching VPS5HeaterCDU FMU:
    #    q_rad = eff * duty_mw * 1e6 = ua_film * (T_skin - T_coil)
    if has_thermal == 1:
        ua_film = 3.9e6 * (1.0 - 0.52 * foul)
        eff = wp.clamp(0.86 - 0.14 * foul, 0.62, 0.90)
        pred_delta_k = (measured_duty_mw[i] * 1.0e6 * eff) / wp.max(1.0e5, ua_film)
        err_th = (pred_delta_k - measured_skin_delta_k[i]) / 100.0  # normalized to bar scale
        tot_err = tot_err + err_th * err_th

    wp.atomic_add(loss_tot_out, 0, tot_err / n_obs)


def _synthetic_historian_dataset(
    true_rough_mm: float = 0.24,
    true_valve_k: float = 1.15,
    true_fouling: float = 0.34,
    rho: float = 868.0,
    mu: float = 0.0045,
    length_m: float = 1450.0,
    diam_m: float = 0.914,
) -> List[Dict[str, float]]:
    rng = np.random.default_rng(7)
    area = 0.78539816 * diam_m * diam_m
    ua_film = 3.9e6 * (1.0 - 0.52 * true_fouling)
    eff = max(0.62, min(0.90, 0.86 - 0.14 * true_fouling))
    obs = []
    for mdot in np.linspace(450.0, 1150.0, 24):
        vel = mdot / (rho * area)
        re = max(4000.0, rho * vel * diam_m / mu)
        rel = (true_rough_mm * 0.001) / diam_m
        f_d = 0.25 / (math.log10(rel / 3.7 + 5.74 / (re ** 0.9)) ** 2)
        dp_bar = (f_d * (length_m / diam_m) + true_valve_k) * 0.5 * rho * vel * vel * 1e-5
        dp_bar += float(rng.normal(0.0, 0.0025))

        duty_mw = 95.0 + (mdot - 450.0) * 0.11
        coil_k = 635.0
        delta_k = (duty_mw * 1e6 * eff) / ua_film + float(rng.normal(0.0, 0.6))
        obs.append(
            {
                "flow_kg_s": round(float(mdot), 2),
                "dp_bar": round(float(dp_bar), 5),
                "duty_mw": round(float(duty_mw), 2),
                "coil_out_k": round(coil_k, 2),
                "tube_skin_k": round(coil_k + delta_k, 2),
            }
        )
    return obs


def calibrate_hydraulics_with_warp(
    observations: Optional[List[Dict[str, float]]] = None,
    initial_roughness_mm: float = 0.045,
    initial_valve_k: float = 0.35,
    initial_fouling: float = 0.08,
    iterations: int = 100,
    device: str = "cpu",
) -> Dict[str, Any]:
    used_synthetic = not observations
    data = observations if observations else _synthetic_historian_dataset()
    n = len(data)
    flows_np = np.array([float(d["flow_kg_s"]) for d in data], dtype=np.float32)
    dp_np = np.array([float(d["dp_bar"]) for d in data], dtype=np.float32)

    has_thermal = int(all(("tube_skin_k" in d and "coil_out_k" in d and "duty_mw" in d) for d in data))
    if has_thermal:
        skin_dk_np = np.array([float(d["tube_skin_k"]) - float(d["coil_out_k"]) for d in data], dtype=np.float32)
        duty_np = np.array([float(d["duty_mw"]) for d in data], dtype=np.float32)
    else:
        skin_dk_np = np.zeros(n, dtype=np.float32)
        duty_np = np.zeros(n, dtype=np.float32)

    rho, mu, length_m, diam_m = 868.0, 0.0045, 1450.0, 0.914

    params = wp.array(
        [float(initial_roughness_mm), float(initial_valve_k), float(initial_fouling)],
        dtype=float,
        requires_grad=True,
        device=device,
    )
    flows_wp = wp.array(flows_np, dtype=float, device=device)
    dp_wp = wp.array(dp_np, dtype=float, device=device)
    skin_wp = wp.array(skin_dk_np, dtype=float, device=device)
    duty_wp = wp.array(duty_np, dtype=float, device=device)
    loss_hyd_wp = wp.zeros(1, dtype=float, requires_grad=True, device=device)
    loss_tot_wp = wp.zeros(1, dtype=float, requires_grad=True, device=device)

    m_vec = np.zeros(3, dtype=np.float64)
    v_vec = np.zeros(3, dtype=np.float64)
    beta1, beta2, eps = 0.9, 0.999, 1e-8
    lr = np.array([0.02, 0.04, 0.02], dtype=np.float64)
    initial_rmse = 0.0
    final_rmse = 0.0

    t0 = time.perf_counter()
    for step_idx in range(1, max(10, min(300, iterations)) + 1):
        loss_hyd_wp.zero_()
        loss_tot_wp.zero_()
        tape = wp.Tape()
        with tape:
            wp.launch(
                kernel=joint_physics_loss_kernel,
                dim=n,
                inputs=[
                    params,
                    flows_wp,
                    dp_wp,
                    skin_wp,
                    duty_wp,
                    has_thermal,
                    rho,
                    mu,
                    length_m,
                    diam_m,
                    float(n),
                    loss_hyd_wp,
                    loss_tot_wp,
                ],
                device=device,
            )
        tape.backward(loss_tot_wp)
        mse = float(loss_hyd_wp.numpy()[0])
        rmse = math.sqrt(max(0.0, mse))
        if step_idx == 1:
            initial_rmse = rmse
        final_rmse = rmse

        grad = params.grad.numpy().astype(np.float64)
        cur = params.numpy().astype(np.float64)
        m_vec = beta1 * m_vec + (1.0 - beta1) * grad
        v_vec = beta2 * v_vec + (1.0 - beta2) * (grad * grad)
        m_hat = m_vec / (1.0 - beta1 ** step_idx)
        v_hat = v_vec / (1.0 - beta2 ** step_idx)
        upd = cur - lr * m_hat / (np.sqrt(v_hat) + eps)
        new_r = float(np.clip(upd[0], 0.005, 2.5))
        new_k = float(np.clip(upd[1], 0.05, 4.5))
        new_f = float(np.clip(upd[2], 0.0, 0.85)) if has_thermal else float(initial_fouling)
        params.assign(np.array([new_r, new_k, new_f], dtype=np.float32))
        tape.zero()

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    fitted = params.numpy()
    err_reduction = round((1.0 - final_rmse / max(1e-9, initial_rmse)) * 100.0, 1)

    return {
        "solver": f"NVIDIA Warp {getattr(wp, '__version__', '1.20.x')} Reverse-Mode Autodiff (wp.Tape + Adam)",
        "device": device,
        "used_synthetic_historian": used_synthetic,
        "thermal_calibrated": bool(has_thermal),
        "observation_count": n,
        "iterations": iterations,
        "elapsed_ms": elapsed_ms,
        "initial_roughness_mm": round(initial_roughness_mm, 4),
        "initial_valve_k": round(initial_valve_k, 4),
        "initial_fouling_factor": round(initial_fouling, 4),
        "fitted_roughness_mm": round(float(fitted[0]), 4),
        "fitted_valve_k": round(float(fitted[1]), 4),
        "fitted_fouling_factor": round(float(fitted[2]), 4),
        "initial_rmse_bar": round(initial_rmse, 5),
        "final_rmse_bar": round(final_rmse, 5),
        "error_reduction_pct": err_reduction,
    }
