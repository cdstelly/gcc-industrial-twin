"""NVIDIA Warp 1.20 Spatial Plume & Differentiable Calibration Microservice."""

from __future__ import annotations

import os
from typing import Dict, List, Optional

from fastapi import FastAPI
from pydantic import BaseModel

from calibrator import calibrate_hydraulics_with_warp
from plume_solver import WarpPlumeSolver

DEVICE_PREF = os.getenv("WARP_DEVICE_PREF", "auto")
solver = WarpPlumeSolver(device_pref=DEVICE_PREF)

app = FastAPI(title="Gulf Coast Cyber — NVIDIA Warp 1.20 Spatial Service", version="1.0.0")


class PlumeStepRequest(BaseModel):
    sim_dt_s: float = 10.0
    source_x_m: float = -680.0
    source_z_m: float = 22.0
    source_elev_m: float = 115.0
    domain_span_m: float = 4400.0
    meters_per_scene_unit: float = 25.0
    buoyancy_mode: str = "buoyant_flare"
    species: str = "H2S / SO2"
    color_hex: str = "#f97316"
    erpg2_ppm: float = 30.0
    idlh_ppm: float = 100.0
    emission_rate_mscfh: float = 25.0
    wind_mph: float = 10.0
    wind_dir_deg: float = 155.0
    ambient_temp_k: float = 295.0


class CalibrateRequest(BaseModel):
    observations: Optional[List[Dict[str, float]]] = None
    initial_roughness_mm: float = 0.045
    initial_valve_k: float = 0.35
    initial_fouling_factor: float = 0.08
    iterations: int = 100


@app.get("/health")
def health():
    return {
        "status": "ok",
        "warp_version": solver.warp_version,
        "device": solver.device,
        "last_kernel_us": solver.last_kernel_us,
    }


@app.post("/plume/step")
def step_plume(req: PlumeStepRequest):
    return solver.step(
        sim_dt_s=req.sim_dt_s,
        source_x_m=req.source_x_m,
        source_z_m=req.source_z_m,
        emission_rate_mscfh=req.emission_rate_mscfh,
        wind_mph=req.wind_mph,
        wind_dir_deg=req.wind_dir_deg,
        ambient_temp_k=req.ambient_temp_k,
        domain_span_m=req.domain_span_m,
        meters_per_scene_unit=req.meters_per_scene_unit,
        source_elev_m=req.source_elev_m,
        buoyancy_mode=req.buoyancy_mode,
        species=req.species,
        color_hex=req.color_hex,
        erpg2_ppm=req.erpg2_ppm,
        idlh_ppm=req.idlh_ppm,
    )


@app.post("/plume/reset")
def reset_plume():
    solver.reset()
    return {"status": "reset"}


@app.post("/calibrate")
def calibrate(req: CalibrateRequest):
    return calibrate_hydraulics_with_warp(
        observations=req.observations,
        initial_roughness_mm=req.initial_roughness_mm,
        initial_valve_k=req.initial_valve_k,
        initial_fouling=req.initial_fouling_factor,
        iterations=req.iterations,
        device=solver.device,
    )
