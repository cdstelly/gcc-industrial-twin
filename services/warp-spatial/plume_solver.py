"""
NVIDIA Warp 1.20 3D Atmospheric Advection-Diffusion Plume Solver.

Solves the 3D advection-diffusion PDE over the real 4,400 m x 4,400 m x 360 m
Motiva Port Arthur Refinery domain using compiled `@wp.kernel` threads (runs on
Apple Silicon CPU locally and switches automatically to CUDA on GCP NVIDIA L4):

    dC/dt + u_x * dC/dx + u_z * dC/dz + w_buoy * dC/dy
        = K_h * (d2C/dx2 + d2C/dz2) + K_z * d2C/dy2 + S_flare(x, y, z) - lambda * C

Driven directly by live Open-Meteo Port Arthur wind speed & direction and
live flare/relief mass rate from `cosim-orchestrator`.
"""

from __future__ import annotations

import math
import time
from typing import Any, Dict, List

import numpy as np
import warp as wp

wp.init()

# Domain geometry (true 1:1 meters centered on Motiva Port Arthur)
NX, NY, NZ = 48, 12, 48
DOMAIN_SPAN_M = 4400.0
DOMAIN_HEIGHT_M = 360.0
DX = DOMAIN_SPAN_M / NX        # ~91.67 m
DZ = DOMAIN_SPAN_M / NZ        # ~91.67 m
DY = DOMAIN_HEIGHT_M / NY      # 30.0 m
METERS_PER_SCENE_UNIT = 25.0


@wp.kernel
def advect_diffuse_3d_kernel(
    c_in: wp.array3d(dtype=float),
    c_out: wp.array3d(dtype=float),
    ux: float,
    uy: float,
    uz: float,
    kh: float,
    kz: float,
    dx: float,
    dy: float,
    dz: float,
    dt: float,
    src_ix: int,
    src_iy: int,
    src_iz: int,
    src_rate: float,
    decay: float,
):
    ix, iy, iz = wp.tid()
    nx = c_in.shape[0]
    ny = c_in.shape[1]
    nz = c_in.shape[2]

    # Open outflow boundaries on lateral & top faces
    if ix == 0 or ix == nx - 1 or iz == 0 or iz == nz - 1 or iy == ny - 1:
        c_out[ix, iy, iz] = 0.0
        return

    c = c_in[ix, iy, iz]
    cx_m = c_in[ix - 1, iy, iz]
    cx_p = c_in[ix + 1, iy, iz]
    cz_m = c_in[ix, iy, iz - 1]
    cz_p = c_in[ix, iy, iz + 1]
    # Zero-flux ground reflection at iy == 0
    cy_m = c if iy == 0 else c_in[ix, iy - 1, iz]
    cy_p = c_in[ix, iy + 1, iz]

    # First-order upwind advection (unconditionally monotone under CFL)
    adv_x = (ux * (c - cx_m) / dx) if ux >= 0.0 else (ux * (cx_p - c) / dx)
    adv_z = (uz * (c - cz_m) / dz) if uz >= 0.0 else (uz * (cz_p - c) / dz)
    adv_y = (uy * (c - cy_m) / dy) if uy >= 0.0 else (uy * (cy_p - c) / dy)

    # Central-difference 3D turbulent eddy diffusion
    diff_x = kh * (cx_p - 2.0 * c + cx_m) / (dx * dx)
    diff_z = kh * (cz_p - 2.0 * c + cz_m) / (dz * dz)
    diff_y = kz * (cy_p - 2.0 * c + cy_m) / (dy * dy)

    src = src_rate if (ix == src_ix and iy == src_iy and iz == src_iz) else 0.0
    c_new = c + dt * (-adv_x - adv_y - adv_z + diff_x + diff_y + diff_z + src - decay * c)
    c_out[ix, iy, iz] = wp.max(0.0, c_new)


class WarpPlumeSolver:
    def __init__(self, device_pref: str = "auto"):
        if device_pref == "auto":
            self.device = "cuda:0" if wp.is_cuda_available() else "cpu"
        else:
            self.device = device_pref if (device_pref == "cpu" or wp.is_cuda_available()) else "cpu"

        self.warp_version = getattr(wp, "__version__", "1.20.x")
        self._c_a = wp.zeros((NX, NY, NZ), dtype=float, device=self.device)
        self._c_b = wp.zeros((NX, NY, NZ), dtype=float, device=self.device)
        self.last_kernel_us: float = 0.0
        self.total_sim_s: float = 0.0

    def reset(self):
        self._c_a.zero_()
        self._c_b.zero_()
        self.total_sim_s = 0.0

    def step(
        self,
        sim_dt_s: float,
        source_x_m: float,
        source_z_m: float,
        emission_rate_mscfh: float,
        wind_mph: float,
        wind_dir_deg: float,
        ambient_temp_k: float = 295.0,
        domain_span_m: float = DOMAIN_SPAN_M,
        meters_per_scene_unit: float = METERS_PER_SCENE_UNIT,
        source_elev_m: float = 115.0,
        buoyancy_mode: str = "buoyant_flare",
        species: str = "H2S / SO2",
        color_hex: str = "#f97316",
        erpg2_ppm: float = 30.0,
        idlh_ppm: float = 100.0,
    ) -> Dict[str, Any]:
        # Convert meteorological wind direction (degrees FROM North clockwise) into velocity vector (ux East, uz South)
        wind_ms = max(0.5, wind_mph * 0.44704)
        blow_to_rad = math.radians((wind_dir_deg + 180.0) % 360.0)
        ux = wind_ms * math.sin(blow_to_rad)      # +X = East
        uz = -wind_ms * math.cos(blow_to_rad)     # -Z = North, +Z = South
        # Buoyant flare rises (+uy) while cold cryogenic dense vapor (e.g., -162°C LNG/CH4) stays low / slumps
        if buoyancy_mode == "dense_vapor":
            uy = -0.14
        else:
            uy = min(2.2, 0.35 + 0.004 * max(0.0, emission_rate_mscfh))

        span_m = max(400.0, float(domain_span_m))
        mpu = max(1.0, float(meters_per_scene_unit))
        dx = span_m / NX
        dz = span_m / NZ
        dy = DY

        # Atmospheric Pasquill-Gifford neutral/slightly unstable eddy diffusivities (m^2/s)
        kh = 32.0 + 2.8 * wind_ms
        kz = (3.2 + 0.35 * wind_ms) if buoyancy_mode == "dense_vapor" else (6.5 + 0.6 * wind_ms)
        decay = 0.00045

        # Map emission source (flare tip or cryogenic release elevation) to grid indices
        src_ix = max(2, min(NX - 3, int((source_x_m + span_m * 0.5) / dx)))
        src_iz = max(2, min(NZ - 3, int((source_z_m + span_m * 0.5) / dz)))
        src_iy = max(1, min(NY - 3, int(max(10.0, source_elev_m) / dy)))

        # Convert emission rate (MSCFH) to normalized ppm/s source term in cell
        src_rate = max(0.0, emission_rate_mscfh) * 0.085

        # Compute CFL-safe timestep
        inv_cfl = (
            abs(ux) / dx
            + abs(uy) / dy
            + abs(uz) / dz
            + 2.0 * kh / (dx * dx)
            + 2.0 * kh / (dz * dz)
            + 2.0 * kz / (dy * dy)
        )
        dt_max = 0.45 / max(1e-5, inv_cfl)
        eff_dt = max(2.0, min(180.0, sim_dt_s if sim_dt_s > 0.0 else 4.0))
        n_steps = max(1, min(28, int(math.ceil(eff_dt / dt_max))))
        dt_sub = min(dt_max, eff_dt / n_steps)

        t0 = time.perf_counter()
        for _ in range(n_steps):
            wp.launch(
                kernel=advect_diffuse_3d_kernel,
                dim=(NX, NY, NZ),
                inputs=[
                    self._c_a,
                    self._c_b,
                    float(ux),
                    float(uy),
                    float(uz),
                    float(kh),
                    float(kz),
                    float(dx),
                    float(dy),
                    float(dz),
                    float(dt_sub),
                    int(src_ix),
                    int(src_iy),
                    int(src_iz),
                    float(src_rate),
                    float(decay),
                ],
                device=self.device,
            )
            self._c_a, self._c_b = self._c_b, self._c_a
        wp.synchronize_device(self.device)
        self.last_kernel_us = round((time.perf_counter() - t0) * 1e6, 1)
        self.total_sim_s += dt_sub * n_steps

        grid = self._c_a.numpy()
        max_ppm = float(np.max(grid))

        # Extract sparse active voxels above threshold for lightweight 3D WebGL rendering
        thresh = max(0.35, max_ppm * 0.06)
        coords = np.argwhere(grid >= thresh)
        voxels: List[Dict[str, float]] = []
        max_dist_m = 0.0
        # Cap returned voxels to keep WebSocket payloads compact (< 400 active cells)
        if len(coords) > 360:
            vals = grid[coords[:, 0], coords[:, 1], coords[:, 2]]
            top_idx = np.argsort(vals)[-360:]
            coords = coords[top_idx]

        for ix, iy, iz in coords:
            val = float(grid[ix, iy, iz])
            xm = (ix + 0.5) * dx - span_m * 0.5
            ym = (iy + 0.5) * dy
            zm = (iz + 0.5) * dz - span_m * 0.5
            dist = math.hypot(xm - source_x_m, zm - source_z_m)
            if dist > max_dist_m:
                max_dist_m = dist
            voxels.append(
                {
                    "sx": round(xm / mpu, 2),
                    "sy": round(ym / mpu, 2),
                    "sz": round(zm / mpu, 2),
                    "ppm": round(val, 2),
                }
            )

        return {
            "available": True,
            "solver": f"NVIDIA Warp {self.warp_version} 3D Advection-Diffusion PDE",
            "device": self.device,
            "buoyancy_mode": buoyancy_mode,
            "species": species,
            "color_hex": color_hex,
            "erpg2_ppm": erpg2_ppm,
            "idlh_ppm": idlh_ppm,
            "source_xy_m": [round(source_x_m, 1), round(source_z_m, 1)],
            "source_elev_m": round(source_elev_m, 1),
            "domain_span_m": span_m,
            "grid_dims": [NX, NY, NZ],
            "kernel_us": self.last_kernel_us,
            "substeps": n_steps,
            "wind_ms": round(wind_ms, 2),
            "wind_dir_deg": round(wind_dir_deg, 1),
            "emission_rate_mscfh": round(emission_rate_mscfh, 1),
            "max_conc_ppm": round(max_ppm, 2),
            "plume_extent_m": round(max_dist_m, 0),
            "active_voxels": len(voxels),
            "voxels": voxels,
        }
