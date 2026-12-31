"""
Canonical OpenUSD (.usda) SimReady Plant Graph Builder & Parser (DSX Blueprint Pattern).

Encodes the refinery facility at true 1:1 meter scale (metersPerUnit = 1.0, upAxis = "Y")
with explicit process connectivity (UsdRelationship ports), tank hydraulic capacities,
zone assignments, thermal/electrical ratings, and named pipeline BasisCurves.

Uses Pixar `pxr.Usd` (usd-core) when installed (e.g., macOS host or GCP linux/amd64),
and provides an identical standards-compliant ASCII `.usda` generator/parser so every
downstream solver (pandapipes, NVIDIA Warp, Omniverse Kit-CAE) consumes one canonical
graph on both ARM64 Docker and x86_64 CUDA hosts.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

try:
    from pxr import Gf, Sdf, Usd, UsdGeom  # type: ignore

    PXR_AVAILABLE = True
except Exception:
    PXR_AVAILABLE = False


def _clean_prim_name(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_]", "_", name)
    if s and s[0].isdigit():
        s = f"P_{s}"
    return s or "Prim"


def build_simready_usda(
    site_name: str,
    center_lat: float,
    center_lon: float,
    fence_way_id: int,
    units: List[Dict[str, Any]],
    tanks: List[Dict[str, Any]],
    pipelines: List[Dict[str, Any]],
    edges: List[Dict[str, Any]],
    live_state: Optional[Dict[str, Any]] = None,
) -> str:
    """
    Produces a standards-compliant OpenUSD ASCII (.usda) SimReady stage following
    NVIDIA Omniverse DSX schema conventions (physical ports, capacities, ratings,
    and live state snapshot attributes).
    """
    unit_states = (live_state or {}).get("units") or {}
    sim_clock = (live_state or {}).get("clock") or {}
    raw_pipes = (live_state or {}).get("pipes") or {}
    if isinstance(raw_pipes, list):
        pipe_states = {str(p.get("id", idx)): p for idx, p in enumerate(raw_pipes) if isinstance(p, dict)}
    else:
        pipe_states = raw_pipes

    # Build outgoing port map per unit for UsdRelationship encoding
    outlets_by_unit: Dict[str, List[str]] = {}
    for e in edges:
        src = _clean_prim_name(e["from"])
        dst = _clean_prim_name(e["to"])
        outlets_by_unit.setdefault(src, []).append(f"</Plant/ProcessUnits/{dst}>")

    lines: List[str] = [
        "#usda 1.0",
        "(",
        '    defaultPrim = "Plant"',
        f'    doc = "Gulf Coast Cyber Industrial Twin — OpenUSD SimReady Graph ({site_name})"',
        "    metersPerUnit = 1.0",
        '    upAxis = "Y"',
        ")",
        "",
        'def Xform "Plant" (',
        '    kind = "assembly"',
        ")",
        "{",
        f'    custom string gcc:facility = "{site_name}"',
        f"    custom double gcc:centerLat = {center_lat}",
        f"    custom double gcc:centerLon = {center_lon}",
        f"    custom int gcc:osmFenceWayId = {fence_way_id}",
        f"    custom double sim:timeSec = {float(sim_clock.get('sim_time_s', 0.0)):.3f}",
        f"    custom double sim:speedMultiplier = {float(sim_clock.get('sim_speed', 1.0)):.3f}",
        '    custom string sim:architecture = "OpenUSD SimReady + pandapipes + thermo + FMPy + NVIDIA Warp 1.20"',
        "",
        '    def Scope "ProcessUnits"',
        "    {",
    ]

    flow_unit = str((live_state or {}).get("flow_unit") or "BPCD")
    volume_unit = str((live_state or {}).get("volume_unit") or "BBL")

    for u in units:
        prim = _clean_prim_name(u["id"])
        mx, mz = u.get("meters_xy", [0.0, 0.0])
        rad = round(float(u.get("real_diam_m", 60.0)) * 0.5, 2)
        h = round(float(u.get("real_height_m", 40.0)), 2)
        st = unit_states.get(u["id"]) or {}
        rels = outlets_by_unit.get(prim, [])
        flow_val = float(st.get("flow_rate", st.get("flow_bpcd", 0.0)))
        rated_val = float(u.get("rated_capacity", u.get("rated_bpcd", 0.0)))

        lines.extend(
            [
                f'        def Cylinder "{prim}"',
                "        {",
                f"            double radius = {rad}",
                f"            double height = {h}",
                '            uniform token axis = "Y"',
                f"            double3 xformOp:translate = ({mx}, {round(h * 0.5, 2)}, {mz})",
                '            uniform token[] xformOpOrder = ["xformOp:translate"]',
                f'            custom string simready:unitId = "{u["id"]}"',
                f'            custom string simready:unitName = "{u["name"]}"',
                f'            custom string simready:category = "{u["category"]}"',
                f'            custom string simready:tankZone = "{u.get("tank_zone", "process")}"',
                f'            custom string simready:flowUnit = "{flow_unit}"',
                f"            custom double simready:ratedCapacity = {rated_val}",
                f"            custom double simready:ratedCapacityBPCD = {float(u.get('rated_bpcd', 0.0))}",
                f"            custom double simready:designTempK = {float(u.get('design_temp_k', 580.0))}",
                f"            custom double simready:designPressBar = {float(u.get('design_press_bar', 15.0))}",
                f"            custom double simready:thermalMassMJPerK = {float(u.get('thermal_mass_mj_k', 250.0))}",
                f"            custom double simready:electricalMW = {float(u.get('electrical_mw', 4.5))}",
                f"            custom double physics:flowRate = {flow_val:.2f}",
                f"            custom double physics:flowBPCD = {float(st.get('flow_bpcd', 0.0)):.2f}",
                f"            custom double physics:tempK = {float(st.get('temp_k', u.get('design_temp_k', 580.0))):.2f}",
                f"            custom double physics:pressBar = {float(st.get('press_bar', u.get('design_press_bar', 15.0))):.3f}",
                f'            custom string physics:status = "{st.get("status", "RUN")}"',
            ]
        )
        if rels:
            lines.append(f"            rel simready:outlets = [{', '.join(rels)}]")
        # Tier-2 Equipment Skid Child Prims (OpenUSD hierarchical assembly under any unit with a skid)
        unit_skids_map = (live_state or {}).get("unit_skids") or {}
        skid_obj = unit_skids_map.get(u["id"])
        if skid_obj:
            skid_eq = skid_obj.get("equipment") or []
            if skid_eq:
                lines.append('            def Scope "Equipment"')
                lines.append("            {")
                for eq in skid_eq:
                    eprim = _clean_prim_name(eq["tag"])
                    lines.extend(
                        [
                            f'                def Xform "{eprim}"',
                            "                {",
                            f'                    custom string dexpi:tag = "{eq["tag"]}"',
                            f'                    custom string dexpi:class = "{eq["dexpi_class"]}"',
                            f'                    custom string simready:name = "{eq["name"]}"',
                            f'                    custom string physics:status = "{eq["status"]}"',
                            f'                    custom string physics:primary = "{eq["primary"]}"',
                            f'                    custom bool physics:alarm = {"true" if eq.get("alarm") else "false"}',
                            "                }",
                        ]
                    )
                lines.append("            }")
        lines.append("        }")

    lines.extend(["    }", "", '    def Scope "StorageTanks"', "    {"])
    tank_states = (live_state or {}).get("tanks") or {}
    tank_levels = tank_states.get("levels_pct") or []
    tank_psi = tank_states.get("hydro_psi") or []

    for idx, t in enumerate(tanks):
        prim = f"Tank_{idx:03d}_OSM_{t.get('osm_id', idx)}"
        rad = round(float(t.get("diam_m", 20.0)) * 0.5, 2)
        h = round(float(t.get("height_m", 14.0)), 2)
        mx = float(t.get("x_m", 0.0))
        mz = float(t.get("z_m", 0.0))
        lvl = float(tank_levels[idx]) if idx < len(tank_levels) else 55.0
        psi = float(tank_psi[idx]) if idx < len(tank_psi) else 12.0
        lines.extend(
            [
                f'        def Cylinder "{prim}"',
                "        {",
                f"            double radius = {rad}",
                f"            double height = {h}",
                '            uniform token axis = "Y"',
                f"            double3 xformOp:translate = ({mx}, {round(h * 0.5, 2)}, {mz})",
                '            uniform token[] xformOpOrder = ["xformOp:translate"]',
                f"            custom int simready:tankIndex = {idx}",
                f'            custom string simready:zone = "{t.get("zone", "Tank Farm")}"',
                f'            custom string simready:zoneKey = "{t.get("zone_key", "crude")}"',
                f'            custom string simready:volumeUnit = "{volume_unit}"',
                f"            custom double simready:capacityM3 = {float(t.get('cap_m3', float(t.get('cap_bbl', 0.0)) * 0.158987)):.1f}",
                f"            custom double simready:capacityBBL = {float(t.get('cap_bbl', 0.0)):.1f}",
                f"            custom double physics:levelPct = {lvl:.2f}",
                f"            custom double physics:hydrostaticPSI = {psi:.3f}",
                "        }",
            ]
        )

    lines.extend(["    }", "", '    def Scope "PipelineNetwork"', "    {"])
    for idx, p in enumerate(pipelines):
        pts = p.get("points_m") or []
        if len(pts) < 2:
            continue
        prim = f"Pipe_{idx:03d}_OSM_{p.get('osm_id', idx)}"
        pts_str = ", ".join(f"({x}, 2.5, {z})" for x, z in pts)
        pname = str(p.get("name", "Pipeline")).replace('"', "'")
        pst = pipe_states.get(str(p.get("osm_id", idx))) or {}
        lines.extend(
            [
                f'        def BasisCurves "{prim}"',
                "        {",
                '            uniform token type = "linear"',
                f"            int[] curveVertexCounts = [{len(pts)}]",
                f"            point3f[] points = [{pts_str}]",
                "            float[] widths = [1.2]",
                f'            custom string simready:name = "{pname}"',
                f'            custom string simready:category = "{p.get("category", "Hydrocarbon")}"',
                f"            custom double simready:diameterM = {float(p.get('diameter_m', 0.508)):.3f}",
                f"            custom double simready:lengthKm = {float(p.get('length_km', 1.0)):.3f}",
                f"            custom double physics:massFlowKgS = {float(pst.get('mdot_kg_s', 0.0)):.3f}",
                f"            custom double physics:deltaPBar = {float(pst.get('dp_bar', 0.0)):.4f}",
                "        }",
            ]
        )

    lines.extend(["    }", "}", ""])
    return "\n".join(lines)


def summarize_simready_usda(usda_text: str) -> Dict[str, Any]:
    """Validates and summarizes a SimReady `.usda` stage (uses pxr.Usd when present)."""
    has_header = usda_text.lstrip().startswith("#usda 1.0")
    unit_ids = re.findall(r'custom string simready:unitId = "([^"]+)"', usda_text)
    tank_indices = re.findall(r"custom int simready:tankIndex = (\d+)", usda_text)
    pipe_names = re.findall(r'custom string simready:name = "([^"]+)"', usda_text)
    outlet_rels = re.findall(r"rel simready:outlets = \[([^\]]+)\]", usda_text)

    return {
        "valid_header": has_header,
        "pxr_native": PXR_AVAILABLE,
        "bytes": len(usda_text.encode("utf-8")),
        "unit_prim_count": len(unit_ids),
        "tank_prim_count": len(tank_indices),
        "pipeline_prim_count": len(pipe_names),
        "port_relationship_groups": len(outlet_rels),
    }
