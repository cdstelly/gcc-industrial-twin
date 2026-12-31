"""
Abstract `SitePack` Interface for Site-Agnostic Industrial Digital Twin Orchestration.

Every facility (Crude Refinery, LNG Export Terminal, Petrochemical Complex, Midstream
Tank Farm) implements `SitePack` inside `sites/<site_id>/` so `cosim-orchestrator`,
`ot-gateway`, `warp-spatial`, `twin-mcp`, and `web-ui` operate with zero hardcoded
facility assumptions.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from core.geo_loader import GeoSiteProjection


class SitePack(ABC):
    """Contract implemented by every industrial facility pack."""

    site_id: str
    site_name: str
    short_name: str
    facility_type: str
    location: str
    fence_way_id: int
    projection: GeoSiteProjection

    def __init__(self):
        self.initialized: bool = False
        self.units: List[Dict[str, Any]] = []
        self.edges: List[Dict[str, str]] = []
        self.geo: Dict[str, Any] = {}
        self.weather: Dict[str, Any] = {}

    def site_summary(self) -> Dict[str, Any]:
        return {
            "site_id": self.site_id,
            "site_name": self.site_name,
            "short_name": self.short_name,
            "facility_type": self.facility_type,
            "location": self.location,
            "center_lat": self.projection.center_lat,
            "center_lon": self.projection.center_lon,
            "initialized": self.initialized,
        }

    @abstractmethod
    async def initialize(self, cache_dir: Path) -> None:
        """Load geospatial assets, live weather, and initialize domain physics solvers."""

    @abstractmethod
    def step(
        self,
        sim_dt_s: float,
        n_sub: int,
        sim_time_s: float,
        wind_override_mph: Optional[float],
        wind_override_dir_deg: Optional[float],
        flare_override_mscfh: Optional[float],
    ) -> Dict[str, Any]:
        """Advance domain solvers by `sim_dt_s`; return plume & optional GPU surrogate request args."""

    @abstractmethod
    def reset(self) -> None:
        """Reset inventories, outages, FMUs, skids, and process controls to nominal baseline."""

    @abstractmethod
    def apply_controls(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        """Apply site-specific control changes (rates, quality, outages, roughness, fouling)."""

    @abstractmethod
    def get_offline_units(self) -> set[str]:
        """Return set of currently offline/turnaround unit IDs."""

    @abstractmethod
    def get_calibration_params(self) -> Dict[str, float]:
        """Return initial hydraulic/thermal calibration parameters for Warp wp.Tape."""

    @abstractmethod
    def apply_calibration_result(self, res: Dict[str, Any]) -> None:
        """Apply fitted roughness / valve K / fouling parameters from Warp calibrator."""

    @abstractmethod
    def get_solver_health(self) -> Dict[str, Any]:
        """Return solver health block (`hydraulics`, `thermo`, `fmu`) for `/api/health`."""

    @abstractmethod
    def get_ui_schema(self) -> Dict[str, Any]:
        """Return complete schema driving Web HUD controls, outages, zones, trends, skids, and chat chips."""

    @abstractmethod
    def build_profile(self, live_state: Dict[str, Any]) -> Dict[str, Any]:
        """Return `/api/plant/profile` payload including OpenUSD summary and `ui_schema`."""

    @abstractmethod
    def build_openusd(self, live_state: Dict[str, Any]) -> Tuple[str, str]:
        """Return `(usda_text, download_filename)`."""

    @abstractmethod
    async def fetch_satellite_tile(self, cache_dir: Path) -> Tuple[bytes, bool]:
        """Return `(jpeg_bytes, cache_hit)` for the site's conformal EPSG:3857 tile."""

    @abstractmethod
    def build_history_point(self, sim_h: float, plume: Dict[str, Any]) -> Dict[str, float]:
        """Return rolling history point with both site keys and generic `s1`/`s2`/`s3`/`plume_ppm`."""

    @abstractmethod
    def build_state_payload(
        self,
        *,
        clock_dict: Dict[str, Any],
        wind_override_mph: Optional[float],
        wind_override_dir_deg: Optional[float],
        flare_override_mscfh: Optional[float],
        plume: Dict[str, Any],
        physicsnemo: Dict[str, Any],
        history: List[Dict[str, float]],
        active_cyber_drill: Optional[Dict[str, Any]],
        cyber_ids: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Return full `/api/sim/state` payload including `ui_cards`, `ot_manifest`, and `site_ids_alerts`."""

    @abstractmethod
    def list_skids(self) -> Dict[str, Any]:
        """Return `/api/skids` payload."""

    @abstractmethod
    def get_skid(self, unit_id: str) -> Optional[Dict[str, Any]]:
        """Return single Tier-2 equipment skid snapshot."""

    @abstractmethod
    def apply_skid_controls(self, unit_id: str, patch: Dict[str, Any]) -> bool:
        """Apply control patch to a registered Tier-2 equipment skid."""

    @abstractmethod
    def get_cyber_scenarios(self) -> List[Dict[str, Any]]:
        """Return site-specific Cyber Lab attack scenarios."""

    @abstractmethod
    async def execute_cyber_scenario(
        self,
        scenario_id: str,
        *,
        step_fn: Callable[[float, int, bool], Awaitable[None]],
        set_overrides_fn: Callable[[Optional[float], Optional[float], Optional[float]], None],
    ) -> Dict[str, Any]:
        """Execute a site-specific Cyber Lab drill and return scenario metadata."""

    @abstractmethod
    async def restore_after_containment(self) -> None:
        """Perform any site-specific OT coil restore before reset on containment."""
