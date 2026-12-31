# Gulf Coast Cyber — Multi-Site Full-Industrial Digital Twin (`gcc-industrial-twin`)

Production-architecture **Multi-Site Industrial Co-Simulation Digital Twin** (`SitePack` plugin architecture) built with external open-source process/hydraulic libraries and NVIDIA's 2025–2026 industrial digital twin stack (OpenUSD SimReady / DSX pattern, NVIDIA Warp 1.20, PhysicsNeMo/Apollo on GCP NVIDIA L4).

Includes five live, conformal `EPSG:3857` satellite-aligned Gulf Coast facilities switchable in real time from the topbar and united in **🌐 Gulf Coast Fleet Command**:
- **Motiva Port Arthur Refinery** (`motiva_port_arthur`, Port Arthur, TX · `656,400 BPCD` · 22 units · 182 OSM tanks · `VPS5HeaterCDU.fmu` · 4 skids / 44 DEXPI assets)
- **Cheniere Sabine Pass LNG Terminal** (`sabine_pass_lng`, Cameron Parish, LA · `30 MTPA` · 16 units · 5× 80 m full-containment LNG tanks + 6 aux · 3 cryo skids / 30 DEXPI assets)
- **Sasol Lake Charles Ethane Cracker** (`lake_charles_cracker`, Westlake, LA · `1.54 Mt/yr C₂H₄` + LDPE/LLDPE/EO-EG · 18 units · 38 cryo spheres/silos · `EthaneCrackerFurnace.fmu` · 3 olefins skids / 30 DEXPI assets)
- **BASF Geismar Verbund Complex** (`basf_geismar`, Geismar, LA · `~600 kt/yr` MDI + EO/EG + BDO/PolyTHF · 21 units · 160 OSM tanks · `EOReactorCSTR.fmu` · 3 chemical skids / 30 DEXPI assets)
- **St. James Crude Oil Midstream Hub** (`st_james_crude_hub`, St. James, LA · `36+ MMBBL` LOCAP 48-in / Capline 40-in / Bayou Bridge 24-in · 18 stations/docks · 120 OSM mega-tanks · Joukowsky surge & RTTM · 3 midstream skids / 30 DEXPI assets)

Runs **100% locally on Apple Silicon MacBook** (Docker `arm64`, Warp CPU) and deploys identically onto a **GCP NVIDIA L4 GPU VM** (`docker-compose.gcp-l4.yml`, Warp CUDA + PhysicsNeMo/Apollo CFD/CHT surrogates).

> Keeps the companion [`gcc-digital-twin`](../gcc-digital-twin) (`v0.2-prospect-ready`, port `3080`) completely untouched as a lightweight laptop demo.

---

## Architecture (Zero Hand-Coded Process Equations)

| Layer | Service | Port | Technology & Capabilities |
| :--- | :--- | :--- | :--- |
| **Canonical Topology** | `shared/usd_simready.py` | — | **OpenUSD (`.usda`) SimReady** (DSX-style ports, ratings, thermal/electrical/hydraulic metadata, plus `/Equipment/*` child prims for all **16 Tier-2 skids / 164 DEXPI sub-assets**) |
| **Site-Agnostic Orchestrator + `SitePack` Solvers** | `cosim-orchestrator` | `127.0.0.1:8090` | **`SiteRegistry`** + **`fleet_manager.py`** (`GET /api/fleet/overview`, `POST /api/fleet/scenario`, `POST /api/fleet/reset`) · **Real SI `SimClock`** · **`pandapipes 0.12.0`** · **`thermo`** + **`CoolProp 8.2.0`** · **3 Native Compiled C FMI 2.0 `.fmu`s** (`VPS5HeaterCDU.fmu`, `EOReactorCSTR.fmu`, `EthaneCrackerFurnace.fmu`) · **`ht` + `fluids.control_valve`** ISA-75.01 skids · **16-tool Agentic Copilot** |
| **NVIDIA Spatial & Differentiable Physics** | `warp-spatial` | `127.0.0.1:8091` | **NVIDIA Warp `1.20.1`**: Parameterized 3D advection-diffusion PDE supporting buoyant flares, dense cryogenic `CH₄`, ground-hugging yellow-green toxic **`Cl₂ / COCl₂`** (ERPG-2 `3 ppm`), crude VOC/H₂S pipeline ruptures, and LDPE decomp plumes + **`wp.Tape`** differentiable CSV calibration |
| **OT Protocol Gateway & Physics-Residual IDS** | `ot-gateway` | `4840` (OPC-UA) / `5025` (Modbus) / `8095` (HTTP) | Bi-directional **`asyncua`** OPC-UA (`ActiveFacility` canonical namespace + site aliases) + **`pymodbus`** Modbus/TCP driven dynamically by active site `ot_manifest`, `/audit` write log, live FDI sensor spoofing, and merged **Physics-Residual IDS** across all 5 sites |
| **Multi-Site Twin-Native MCP Server** | `twin-mcp` | `127.0.0.1:8096` | **5 Per-Site Isolated MCP Servers** (`/sites/<site_id>/mcp` — 13 tools each) + **Fleet / Cross-Site Comparison & Regional Scenario MCP Server** (`/mcp`, 16 tools including `list_and_compare_sites`, `run_fleet_scenario`, & `switch_active_site`) |
| **Schema-Driven Web HUD + 🌐 Fleet Command** | `web-ui` | `127.0.0.1:3090` | Air-gapped `three@0.164.1` 3D viewport with topbar **Site Switcher** + **🌐 Fleet Command** (5-facility TX–LA corridor SVG map, 5 pipeline/waterway corridors, 4 regional multi-site disruption scenarios, state-preserving *"Enter 3D Twin →"*), conformal **`EPSG:3857`** Esri satellite alignment, glowing 3D skid halos, **20 Nano Banana 5s looping MP4 camera/FLIR feeds** (4 per site), and Markdown Agentic Chat |
| **GPU Surrogates (GCP L4 Profile)** | `physicsnemo-surrogate` | `127.0.0.1:8092` | **NVIDIA PhysicsNeMo + Apollo** real-time CFD/CHT surrogate service (`docker-compose.gcp-l4.yml`) |

---

## Tier-2 Equipment Skids (16 Skids · 164 DEXPI Sub-Assets Across 5 Sites)

| Facility | Unit Skid | Assets | Key Physics (`ht` / `fluids.control_valve` / `FMPy`) | Faults / Drills & IDS |
| :--- | :--- | :---: | :--- | :--- |
| **Motiva Port Arthur** | `VPS-5` / `FCCU-3` / `DCU-2` / `HCU-2` | 44 | `VPS5HeaterCDU.fmu`, `ht`, `fluids` ISA-75.01 | `K-101 Surge`, `PSV-101`, `Afterburn`, `Foamover`, `Runaway` |
| **Sabine Pass LNG** | `TRAIN-1` / `BOG-1` / `BERTH-1` | 30 | `CoolProp` `-160 °C` CH₄, `ht` MCHE, SIL-3 `ESD-701` | `MCHE Warm-Up`, `Tank Rollover`, `ESD Bypass` |
| **Lake Charles Cracker** | `CRACKER-FURN` / `C2-SPLITTER` / `LDPE-1` | 30 | Native C `EthaneCrackerFurnace.fmu`, Cryo C2, `2,600-bar` LDPE | `Tube Creep TMT >1075 °C`, `C2 Refrig Trip`, `LDPE Decomp` |
| **BASF Geismar** | `EO-EG-1` / `PHOSGENE-1` / `CW-CHEM-1` | 30 | Native C `EOReactorCSTR.fmu`, `SCRUB-901`, Verbund CW | `EO Runaway`, `Cl₂ Scrubber Breach`, `Verbund CW Loss` |
| **St. James Crude Hub** | `LOCAP-48` / `CAPLINE-PS` / `DOCK-PLAINS` | 30 | Joukowsky `ΔP = ρ·a·Δv` surge, RTTM leak, Marine VRU | `Water-Hammer MAOP Breach`, `40-in Rupture`, `Dock ESD/VRU` |

---

## Quick Start (Local MacBook)

```bash
docker compose up -d --build
```

Open **http://127.0.0.1:3090** in your browser (or **http://127.0.0.1:3090/?tour=1** to auto-launch the **7-Chapter Guided Executive Demo Tour** across all 5 facilities).

### Connect MCP Clients (Per-Site Isolation + Cross-Site Fleet Comparison)
```json
{
  "mcpServers": {
    "gcc-industrial-twin": {
      "url": "http://127.0.0.1:8096/mcp"
    },
    "gcc-motiva-port-arthur": {
      "url": "http://127.0.0.1:8096/sites/motiva_port_arthur/mcp"
    },
    "gcc-sabine-pass-lng": {
      "url": "http://127.0.0.1:8096/sites/sabine_pass_lng/mcp"
    },
    "gcc-basf-geismar": {
      "url": "http://127.0.0.1:8096/sites/basf_geismar/mcp"
    },
    "gcc-st-james-crude-hub": {
      "url": "http://127.0.0.1:8096/sites/st_james_crude_hub/mcp"
    },
    "gcc-lake-charles-cracker": {
      "url": "http://127.0.0.1:8096/sites/lake_charles_cracker/mcp"
    }
  }
}
```
- Connect a site-scoped agent to `/sites/<site_id>/mcp` for strict facility isolation without disturbing the active 3D HUD.
- Connect a fleet/executive analyst agent to `/mcp` for `list_and_compare_sites`, `run_fleet_scenario`, and `switch_active_site`.

### Run End-to-End Verification Suite (20 Tests)
```bash
python3 tests/test_industrial_twin.py
```

### Deploy on GCP NVIDIA L4 (Phase 2 — Google GPU Credits)
```bash
./infra/gcp/provision_l4_vm.sh
docker compose -f docker-compose.yml -f docker-compose.gcp-l4.yml --profile gpu up -d --build
```
