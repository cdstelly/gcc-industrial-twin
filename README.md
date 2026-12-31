# Gulf Coast Cyber — Multi-Site Full-Industrial Digital Twin (`gcc-industrial-twin`)

Production-architecture **Multi-Site Industrial Co-Simulation Digital Twin** (`SitePack` plugin architecture) built with external open-source process/hydraulic libraries and NVIDIA's 2025–2026 industrial digital twin stack (OpenUSD SimReady / DSX pattern, NVIDIA Warp 1.20, PhysicsNeMo/Apollo on GCP NVIDIA L4).

Includes two live, conformal `EPSG:3857` satellite-aligned Gulf Coast facilities switchable in real time from the topbar:
- **Motiva Port Arthur Refinery** (`motiva_port_arthur`, Port Arthur, TX · `656,400 BPCD` · 22 units · 182 OSM tanks · 4 Tier-2 skids / 44 DEXPI assets)
- **Cheniere Sabine Pass LNG Terminal** (`sabine_pass_lng`, Cameron Parish, LA · `30 MTPA` · 16 units · 5× 80 m full-containment LNG tanks + 6 aux tanks · 3 cryogenic Tier-2 skids / 30 DEXPI assets)

Runs **100% locally on Apple Silicon MacBook** (Docker `arm64`, Warp CPU) and deploys identically onto a **GCP NVIDIA L4 GPU VM** (`docker-compose.gcp-l4.yml`, Warp CUDA + PhysicsNeMo/Apollo CFD/CHT surrogates).

> Keeps the companion [`gcc-digital-twin`](../gcc-digital-twin) (`v0.2-prospect-ready`, port `3080`) completely untouched as a lightweight laptop demo.

---

## Architecture (Zero Hand-Coded Process Equations)

| Layer | Service | Port | Technology & Capabilities |
| :--- | :--- | :--- | :--- |
| **Canonical Topology** | `shared/usd_simready.py` | — | **OpenUSD (`.usda`) SimReady** (DSX-style ports, ratings, thermal/electrical/hydraulic metadata, plus `/Equipment/*` child prims for all **7 Tier-2 skids / 74 DEXPI sub-assets**) |
| **Site-Agnostic Orchestrator + `SitePack` Solvers** | `cosim-orchestrator` | `127.0.0.1:8090` | **`SiteRegistry`** (`GET /api/sites`, `POST /api/sites/select`, `GET /api/sites/compare`, non-destructive `/api/sites/{site_id}/*`) · **Real SI `SimClock`** · **`pandapipes 0.12.0`** Darcy-Weisbach hydraulics · **`thermo`** 5-stage `PRMIX` VLE + **`CoolProp 8.2.0`** (IAPWS-95 steam + `-160 °C` cryogenic Methane LNG/BOG) · **`FMPy 0.3.32`** native C FMI 2.0 `VPS5HeaterCDU.fmu` · **`ht` + `fluids.control_valve`** ISA-75.01 skids · **16-tool Agentic Copilot** (LM Studio `google/gemma-4-31b-qat`) |
| **NVIDIA Spatial & Differentiable Physics** | `warp-spatial` | `127.0.0.1:8091` | **NVIDIA Warp `1.20.1`**: Parameterized 3D advection-diffusion PDE supporting both **`buoyant_flare`** (Motiva `FL-MAIN`) and **`dense_vapor`** (`-162 °C` cryogenic CH₄ cloud at Sabine Pass LNG) + **`wp.Tape`** differentiable historian calibration |
| **OT Protocol Gateway & Physics-Residual IDS** | `ot-gateway` | `4840` (OPC-UA) / `5025` (Modbus) / `8095` (HTTP) | Bi-directional **`asyncua`** OPC-UA + **`pymodbus`** Modbus/TCP driven dynamically by active site `ot_manifest`, `/audit` write log, live FDI sensor spoofing (`POST /spoof`), and independent **Physics-Residual IDS** (`GET /ids`, MITRE ATT&CK for ICS: `IDS-FDI-001`, `IDS-OT-WRITE-002` + site-specific rules `IDS-COKE-003`..`IDS-DCU-010` & `IDS-LNG-BOG-001`..`IDS-LNG-PLUME-004`) |
| **Multi-Site Twin-Native MCP Server** | `twin-mcp` | `127.0.0.1:8096` | **Per-Site Isolated MCP Servers** (`/sites/motiva_port_arthur/mcp` & `/sites/sabine_pass_lng/mcp`, 13 tools each) + **Fleet / Cross-Site Comparison MCP Server** (`/mcp`, 15 tools including `list_and_compare_sites` & `switch_active_site`) |
| **Schema-Driven Web HUD** | `web-ui` | `127.0.0.1:3090` | Air-gapped `three@0.164.1` 3D viewport with topbar **Site Switcher**, leak-free `disposeScene()`, conformal **`EPSG:3857`** Esri satellite alignment, glowing cyan/red **3D skid halos**, unified **P&ID modal switcher**, **🛡 Cyber Lab** + `#ids-banner` + 1-click **🤖 Triage**, **8 Nano Banana 5s looping MP4 camera/FLIR feeds** (4 per site) + IIoT oscilloscopes, and Markdown Agentic Chat |
| **GPU Surrogates (GCP L4 Profile)** | `physicsnemo-surrogate` | `127.0.0.1:8092` | **NVIDIA PhysicsNeMo + Apollo** real-time CFD/CHT surrogate service (`docker-compose.gcp-l4.yml`) |

---

## Tier-2 Equipment Skids (7 Skids · 74 DEXPI Sub-Assets Across 2 Sites)

| Facility | Unit Skid | Assets | Key Physics (`ht` / `fluids.control_valve`) | Faults / Drills & IDS |
| :--- | :--- | :---: | :--- | :--- |
| **Motiva Port Arthur** | `VPS-5` Mega-CDU | 14 | `E-101/E-102` → `H-101` FMU, `C-101`, `K-101`, `PSV-101` | `K-101 Surge` (`IDS-SURGE-006`), `PSV-101 Lift` (`IDS-PSV-007`) |
| **Motiva Port Arthur** | `FCCU-3` Cat Cracker | 10 | `R-301`, `REG-301`, `K-301/302`, `SV-301/302`, `PSV-301` | `Afterburn` (`IDS-FCC-008`) |
| **Motiva Port Arthur** | `DCU-2` Delayed Coker | 10 | 4-Drum `D-201A–D`, `F-201`, `C-201`, `XV-201`, `PSV-201` | `Foamover` (`IDS-DCU-010`) |
| **Motiva Port Arthur** | `HCU-2` Hydrocracker | 10 | 149-bar `R-401`, `K-401/402`, `TV-401`, `BDV-401` | `Runaway` (`IDS-HCU-009`) |
| **Sabine Pass LNG** | `TRAIN-1` C3MR Liquefaction | 10 | `ht` MCHE Cold-Box `E-501`, `K-502` MR Comp, `FV-501/502`, `PSV-501` | `MCHE Warm-Up` / `K-502 MR Surge` (`IDS-LNG-MCHE-002`) |
| **Sabine Pass LNG** | `BOG-1` Boil-Off Gas | 10 | `K-601A/B`, `K-602`, `ht` Recondenser `C-601`, `TI-601`, `PSV-601` | `Tank Rollover` / `BOG Trip` (`IDS-LNG-BOG-001`) |
| **Sabine Pass LNG** | `BERTH-1` Marine Loading ESD | 10 | `P-701A/B`, `FT-701`, `FV-701`, SIL-3 `ESD-701`, `PERC-701`, `MLA-701` | `ESD Bypass + Arm Surge` (`IDS-LNG-ESD-003`) |

---

## Quick Start (Local MacBook)

```bash
docker compose up -d --build
```

Open **http://127.0.0.1:3090** in your browser and switch facilities from the topbar dropdown.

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
    }
  }
}
```
- Connect a site-scoped agent to `/sites/<site_id>/mcp` for strict facility isolation without disturbing the active 3D HUD.
- Connect a fleet/executive analyst agent to `/mcp` for `list_and_compare_sites` cross-facility comparison questions and `switch_active_site`.

### Run End-to-End Verification Suite (16 Tests)
```bash
python3 tests/test_industrial_twin.py
```

### Deploy on GCP NVIDIA L4 (Phase 2 — Google GPU Credits)
```bash
./infra/gcp/provision_l4_vm.sh
docker compose -f docker-compose.yml -f docker-compose.gcp-l4.yml --profile gpu up -d --build
```
