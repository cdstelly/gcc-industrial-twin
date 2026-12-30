"""
Unified SI-Unit Co-Simulation Master Clock (`SimClock`).

Drives multi-rate external solvers (pandapipes hydraulics, FMPy FMUs, tank mass balances,
and NVIDIA Warp spatial plumes) with physically consistent simulated time `sim_time_s`,
adaptive sub-stepping for numerical stability at high speeds (up to 3600x), pause/resume,
and deterministic single-step execution.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Tuple

ALLOWED_PRESETS = [0.0, 1.0, 10.0, 60.0, 600.0, 1440.0, 3600.0]


@dataclass
class SimClock:
    sim_time_s: float = 0.0
    sim_speed: float = 60.0  # Default: 60x (1 simulated minute per real second)
    paused: bool = False
    tick_count: int = 0
    max_substep_s: float = 60.0
    epoch_start_utc: float = field(default_factory=lambda: time.time())
    _last_wall_ts: float = field(default_factory=time.perf_counter)

    def set_speed(self, speed: float):
        speed = max(0.0, min(7200.0, float(speed)))
        if speed == 0.0:
            self.paused = True
        else:
            self.sim_speed = speed
            self.paused = False
        self._last_wall_ts = time.perf_counter()

    def set_paused(self, paused: bool):
        self.paused = bool(paused)
        self._last_wall_ts = time.perf_counter()

    def reset(self):
        self.sim_time_s = 0.0
        self.tick_count = 0
        self.epoch_start_utc = time.time()
        self._last_wall_ts = time.perf_counter()

    def compute_advance(self, wall_dt_override: float | None = None) -> Tuple[float, int, float]:
        """
        Returns (total_sim_dt_s, n_substeps, sub_dt_s) for the current loop cycle.
        When paused, returns (0.0, 0, 0.0).
        """
        now = time.perf_counter()
        wall_dt = wall_dt_override if wall_dt_override is not None else min(2.0, max(0.05, now - self._last_wall_ts))
        self._last_wall_ts = now

        if self.paused or self.sim_speed <= 0.0:
            return 0.0, 0, 0.0

        sim_dt = wall_dt * self.sim_speed
        n_sub = max(1, int(math.ceil(sim_dt / self.max_substep_s)))
        # Cap substeps per wall tick to keep loop latency predictable
        n_sub = min(n_sub, 60)
        sub_dt = sim_dt / n_sub
        return sim_dt, n_sub, sub_dt

    def commit_step(self, sim_dt_s: float):
        self.sim_time_s += sim_dt_s
        self.tick_count += 1

    def to_dict(self) -> Dict[str, Any]:
        sim_dt_utc = datetime.fromtimestamp(self.epoch_start_utc + self.sim_time_s, tz=timezone.utc)
        hours = self.sim_time_s / 3600.0
        return {
            "sim_time_s": round(self.sim_time_s, 2),
            "sim_hours": round(hours, 3),
            "sim_days": round(hours / 24.0, 4),
            "sim_iso_utc": sim_dt_utc.strftime("%Y-%m-%d %H:%M:%S UTC"),
            "sim_speed": 0.0 if self.paused else round(self.sim_speed, 2),
            "configured_speed": round(self.sim_speed, 2),
            "paused": self.paused,
            "tick_count": self.tick_count,
            "presets": ALLOWED_PRESETS,
        }
