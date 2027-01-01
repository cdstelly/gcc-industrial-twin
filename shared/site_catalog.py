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
    {
        "site_id": "st_james_crude_hub",
        "mcp_name": "gcc-st-james-crude-hub",
        "short_name": "St. James Crude Hub",
        "facility_type": "Midstream Pipeline & Crude Hub (36+ MMBBL)",
        "label": "St. James, LA Crude Oil Midstream Hub (LOCAP 48-in / Capline 40-in / Bayou Bridge 24-in, 18 stations/docks, 124 OSM mega-tanks, Joukowsky surge & RTTM, 3 skids / 30 assets)",
        "default_skid": "LOCAP-48",
    },
    {
        "site_id": "lake_charles_cracker",
        "mcp_name": "gcc-lake-charles-cracker",
        "short_name": "Lake Charles Cracker",
        "facility_type": "World-Scale Ethane Cracker (1.54 Mt/yr)",
        "label": "Sasol Lake Charles Ethane Cracker Complex (1.54 Mt/yr C2H4 + LDPE/LLDPE/EO-EG, 18 units, 38 cryo spheres/silos, compiled C EthaneCrackerFurnace.fmu, 3 skids / 30 assets)",
        "default_skid": "CRACKER-FURN",
    },
    {
        "site_id": "exxon_baton_rouge",
        "mcp_name": "gcc-exxon-baton-rouge",
        "short_name": "Exxon Baton Rouge",
        "facility_type": "Integrated Refinery & Chemical (523.5k BPCD)",
        "label": "ExxonMobil Baton Rouge Refinery & Chemical Complex (523.5k BPCD, 18 units, 583 OSM tanks, PSLA-7 FMU + historic PCLA-3 FCCU + COKER-2, 3 skids / 30 assets)",
        "default_skid": "PSLA-7",
    },
    {
        "site_id": "shell_geismar",
        "mcp_name": "gcc-shell-geismar",
        "short_name": "Shell Geismar",
        "facility_type": "Alpha Olefins (1.3+ Mt/yr SHOP) & EO/NEODOL",
        "label": "Shell Geismar Chemical Complex (1.3+ Mt/yr SHOP Alpha Olefins AO-1..AO-4, EO/MEG C FMU, NEODOL alcohols, 16 units, 251 OSM tanks, 3 skids / 30 assets)",
        "default_skid": "SHOP-AO4",
    },
]
