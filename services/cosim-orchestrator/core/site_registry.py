"""Site Registry managing active and available industrial facility `SitePack` instances."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List

from core.site_base import SitePack


class SiteRegistry:
    """Holds all registered industrial facility packs and manages active site selection."""

    def __init__(self, sites: List[SitePack], default_site_id: str):
        self._sites: Dict[str, SitePack] = {s.site_id: s for s in sites}
        self._order: List[str] = [s.site_id for s in sites]
        if default_site_id not in self._sites:
            raise ValueError(f"Default site '{default_site_id}' not registered.")
        self.active_site_id: str = default_site_id

    @property
    def active(self) -> SitePack:
        return self._sites[self.active_site_id]

    def get(self, site_id: str) -> SitePack | None:
        return self._sites.get(site_id)

    def list_sites(self) -> List[Dict]:
        return [
            {**self._sites[sid].site_summary(), "active": sid == self.active_site_id}
            for sid in self._order
        ]

    async def ensure_initialized(self, site_id: str, cache_dir: Path) -> SitePack:
        site = self._sites.get(site_id)
        if not site:
            raise KeyError(f"Unknown site_id '{site_id}'. Available: {self._order}")
        if not site.initialized:
            await site.initialize(cache_dir)
            site.initialized = True
        return site

    async def select(self, site_id: str, cache_dir: Path) -> SitePack:
        site = await self.ensure_initialized(site_id, cache_dir)
        self.active_site_id = site.site_id
        return site
