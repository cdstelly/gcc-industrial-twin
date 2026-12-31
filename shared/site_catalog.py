"""
Canonical Shared Facility Catalog (`shared/site_catalog.py`).

Single source of truth for registered industrial facilities consumed by both
`cosim-orchestrator` and `twin-mcp` (per-site MCP mounts + fleet comparison).
"""

from __future__ import annotations

from typing import Dict, List

SITE_CATALOG: List[Dict[str, str]] = [
    {
        "site_id": "motiva_port_arthur",
        "mcp_name": "gcc-motiva-port-arthur",
        "short_name": "Motiva Port Arthur",
        "facility_type": "Crude Refinery (656.4k BPCD)",
        "label": "Motiva Port Arthur Refinery (656.4k BPCD, 22 units, 182 OSM tanks, 4 Tier-2 skids / 44 assets)",
        "default_skid": "VPS-5",
    },
    {
        "site_id": "sabine_pass_lng",
        "mcp_name": "gcc-sabine-pass-lng",
        "short_name": "Sabine Pass LNG",
        "facility_type": "LNG Export Terminal (30 MTPA)",
        "label": "Cheniere Sabine Pass LNG Terminal (30 MTPA, 16 units, 5× 80m full-containment LNG tanks, 3 cryo skids / 30 assets)",
        "default_skid": "TRAIN-1",
    },
    {
        "site_id": "basf_geismar",
        "mcp_name": "gcc-basf-geismar",
        "short_name": "BASF Geismar Verbund",
        "facility_type": "Integrated Verbund Chemical Complex",
        "label": "BASF Geismar, LA Verbund Complex (600 kt/yr MDI + EO/EG + BDO/PolyTHF, 21 units, 160 OSM tanks, compiled C EO_Reactor.fmu, 3 skids / 30 assets)",
        "default_skid": "EO-EG-1",
    },
]
