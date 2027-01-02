# Gulf Coast Cyber — Multi-Site Industrial Digital Twin (`gcc-industrial-twin`)

[![Facilities](https://img.shields.io/badge/Gulf_Coast_Corridor-7_Live_Facilities-0ea5e9?style=flat-square)](#7-facility-fleet-scorecard)
[![Physics](https://img.shields.io/badge/Physics-NVIDIA_Warp_1.20_+_8_Native_FMUs-76b900?style=flat-square)](#realism-ledger-zero-hand-coded-process-equations)
[![Topology](https://img.shields.io/badge/Topology-OpenUSD_SimReady_+_224_DEXPI_Assets-6366f1?style=flat-square)](#architecture)
[![OT Protocols](https://img.shields.io/badge/OT_Protocols-Purdue_SIS_%2B_OPC--UA_%2B_Modbus-f97316?style=flat-square)](#cyber-physical-attack-lab--guided-demo-tour)
[![MCP Native](https://img.shields.io/badge/MCP-Fleet_%2B_7_Per--Site_Servers-10b981?style=flat-square)](#connect-mcp-clients-per-site-isolation--fleet-comparison)
[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0_No_Claude-ef4444?style=flat-square)](LICENSE)

A **physics-backed, multi-site OT/ICS cyber-physical digital twin** spanning **seven real TX–LA Gulf Coast industrial facilities** — combining **OpenUSD SimReady** topology, **typed Three.js 3D industrial geometry** (distillation columns, animated flares, cooling towers, Hortonspheres, HRSGs, marine jetties, elevated pipe racks), **8 compiled native C FMI 2.0 `.fmu` reactors, crackers, cokers, LNG trains & furnaces** (with live `C FMU` ↔ `Algebraic` settings toggles), **4 zero-key live external data feeds** (NOAA River/Tide gauges, **Open Waters live AIS marine vessel & berth tracking**, MISO bulk power grid load, and NWS/ambient air quality), **authentic Purdue Model `L1 SIS` vs `L2 BPCS` + `L3.5 OT DMZ`** with downloadable **SOC JSON & ArcSight CEF** exports, **real thermodynamic/hydraulic solvers** (`pandapipes`, `CoolProp`, `thermo`, `ht`, `fluids`), **NVIDIA Warp 3D dispersion PDEs**, live **OPC-UA & Modbus/TCP** gateways, **Physics-Residual IDS**, **28 thermal/CCTV camera loops**, **Gemini-powered Plant Operations AI**, and **8 Model Context Protocol (MCP) servers**.

Built **100% from non-NDA public data** (OpenStreetMap footprints, conformal `EPSG:3857` Esri satellite imagery, EIA/public process capacities). Runs locally on Apple Silicon (`arm64` Docker, Warp CPU) and deploys identically onto **GCP Cloud Run NVIDIA L4 GPU** (scale-to-zero with 5-minute idle auto-sleep) or a dedicated **GCP L4 VM** (`docker-compose.gcp-l4.yml`, Warp CUDA + PhysicsNeMo/Apollo CFD surrogates).

<p align="center">
  <img src="docs/media/demo-tour-hero.gif" alt="Gulf Coast Cyber 7-Chapter Guided Executive Demo Tour" width="100%" />
  <br />
  <em>7-Chapter Guided Executive Demo Tour (<code>http://127.0.0.1:3090/?tour=1</code>) — 7-Site Fleet Command &amp; Live AIS → Motiva Typed 3D &amp; VPS-5 P&amp;ID → Purdue L1 SIS &amp; FDI Spoof → Sabine Pass C3MR LNG Rollover → BASF Cl₂ Plume → ExxonMobil Baton Rouge FCCU Afterburn → Coordinated 7-Site ICS Campaign.</em>
</p>

---

## Visual Tour

<table>
  <tr>
    <td width="50%">
      <img src="docs/media/01-fleet-command.png" alt="Gulf Coast Fleet Command — 7-Facility TX-LA Corridor & Live AIS" />
      <br />
      <strong>🌐 Gulf Coast Fleet Command &amp; Live AIS</strong> — Live 7-facility TX–LA corridor map, 100+ live Open Waters AIS vessels, NOAA/MISO live corridor strip, regional disruptions (Cat-3 Hurricane, Pipeline Cut, Coordinated ICS, Heat Dome), and one-click Plant Operations AI Fleet Briefing.
    </td>
    <td width="50%">
      <img src="docs/media/02-motiva-3d-pid.png" alt="Motiva Port Arthur Typed 3D Refinery and VPS-5 Tier-2 P&ID" />
      <br />
      <strong>🛰️ Typed 3D Refinery + Tier-2 P&amp;ID</strong> — Conformal <code>EPSG:3857</code> Esri imagery with 182 OSM tanks, distillation columns, cooling towers, animated flare stack, pipe racks, and interactive ISA-75.01 / <code>VPS5HeaterCDU.fmu</code> equipment skid schematics.
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="docs/media/03-basf-cl2-plume.png" alt="BASF Geismar Toxic Cl2 Plume and Purdue L1 SIS" />
      <br />
      <strong>☣️ NVIDIA Warp 3D Dense-Vapor Plume &amp; Purdue SIS</strong> — BASF Geismar <code>PHOSGENE-1</code> caustic scrubber breach driving a yellow-green <code>Cl₂/COCl₂</code> plume (<code>ERPG-2: 3 ppm</code>), Siemens PCS 7 / HIMA <code>L1 SIS</code> status, and one-click SOC JSON/CEF export.
    </td>
    <td width="50%">
      <img src="docs/media/04-exxon-fccu-plant-ai.png" alt="ExxonMobil Baton Rouge 583 OSM Tanks, FCCU FLIR, and Plant Operations AI" />
      <br />
      <strong>🔥 ExxonMobil Baton Rouge 583 OSM Tanks + FCCU FLIR + Plant AI</strong> — Compiled C <code>FCCURiserRegen.fmu</code> regenerator afterburn (<code>&gt;760 °C</code>) with live <code>CAM-XOM-FCCU-IR</code> thermal video, live Mississippi River AIS dock traffic, and 17-tool Plant Operations AI.
    </td>
  </tr>
</table>

---

## 7-Facility Fleet Scorecard

All **7 facilities** run concurrently inside `SiteRegistry` with **0.0% SI mass-balance closure error**, sub-second pre-baked `EPSG:3857` site switching, and dedicated per-site MCP isolation:

| Facility | Location & Scale | Units | OSM Tanks / Spheres | Tier-2 Skids (DEXPI Assets) | Native FMU / Core Physics | Signature Cyber-Physical Drills |
| :--- | :--- | :---: | :---: | :---: | :--- | :--- |
| **Motiva Port Arthur Refinery** | Port Arthur, TX · `656,400 BPCD` | 22 | 182 | 4 (`44` assets) | **`VPS5HeaterCDU.fmu`**, **`FCCURiserRegen.fmu`**, `pandapipes`, `thermo` PRMIX, `CoolProp` | `K-101` surge, Tank FDI spoof (`IDS-FDI-001`), FCCU afterburn, HCU runaway |
| **Cheniere Sabine Pass LNG** | Cameron Parish, LA · `30 MTPA` | 16 | 11 *(5× 80 m LNG)* | 3 (`30` assets) | **`C3MRLiquefaction.fmu`**, `CoolProp` `-160 °C` CH₄, `ht` MCHE, SIL-3 `ESD-701` | MCHE warm-up, LNG tank rollover (`IDS-LNG-BOG-001`), Berth ESD bypass |
| **Sasol Lake Charles Cracker** | Westlake, LA · `1.54 Mt/yr C₂H₄` | 18 | 38 *(cryo spheres/silos)* | 3 (`30` assets) | **`EthaneCrackerFurnace.fmu`**, **`LDPETubularReactor.fmu`** (`2,600-bar`), Cryo `C2-SPLITTER` | Radiant tube creep (`>1075 °C`, `IDS-LC-TMT-001`), C2 refrig trip, LDPE decomp |
| **ExxonMobil Baton Rouge Refinery** | Baton Rouge, LA · `523,500 BPCD` | 18 | 583 | 3 (`30` assets) | **`VPS5HeaterCDU.fmu`**, **`FCCURiserRegen.fmu`**, **`DelayedCokerDrum.fmu`**, `thermo`/`CoolProp` | `PSLA-7` trip, `PCLA-3` afterburn (`IDS-XOM-FCCU-002`), Coker foamover, Crude FDI |
| **BASF Geismar Verbund** | Geismar, LA · `~600 kt/yr` MDI/EO | 21 | 160 | 3 (`30` assets) | **`EOReactorCSTR.fmu`**, `thermo` chemical EOS, 42-bar steam | EO Arrhenius runaway (`>278 °C`), `PHOSGENE-1` `Cl₂` breach (`IDS-BASF-CL2-002`), CW loss |
| **Shell Geismar Chemical** | Geismar, LA · `1.3+ Mt/yr` SHOP | 16 | 251 | 3 (`30` assets) | **`SHOPOligomerReactor.fmu`**, **`EOReactorCSTR.fmu`**, `NEODOL`, `DOCK-SHELL` | `SHOP-AO4` exotherm (`IDS-SH-AO4-001`), EO runaway (`IDS-SH-EO-002`), LAO FDI spoof |
| **St. James Crude Midstream Hub** | St. James, LA · `56 MMBBL` / `2.04 MMBPD` | 18 | 120 *(up to 108 m Ø)* | 3 (`30` assets) | Joukowsky `ΔP = ρ·a·Δv` surge, RTTM leak, LOCAP 48″ / Capline 40″ | Water-hammer MAOP breach (`>76 bar`, `IDS-SJ-SURGE-001`), 40″ rupture, Dock VRU/ESD |
| **Fleet Totals** | **TX–LA Gulf Coast Corridor** | **129** | **1,345** | **22 (`224` assets)** | **8 Compiled Native C FMUs + Warp 3D PDE** | **30 Single-Site + 4 Regional Multi-Site Scenarios** |

---

## Architecture

```mermaid
flowchart LR
    UI["web-ui (:3090)<br>Typed 3D Industrial Satellite HUD<br>Fleet Command + Guided Tour<br>28 MP4 FLIR/CCTV + Plant AI"]
    COSIM["cosim-orchestrator (:8090)<br>SiteRegistry (7 SitePacks) + Live AIS/NOAA/MISO<br>pandapipes, CoolProp, thermo, ht, fluids<br>8 Native C FMUs + Purdue SIS + 17-Tool Plant AI"]
    WARP["warp-spatial (:8091)<br>NVIDIA Warp 1.20.1<br>3D Advection-Diffusion PDE<br>wp.Tape Adjoint Calibration"]
    OT["ot-gateway (:4840 / :5025 / :8095)<br>OPC-UA (asyncua) + Modbus/TCP<br>FDI Spoofing + Physics-Residual IDS<br>OT Protocol Write Audit + SOC CEF"]
    MCP["twin-mcp (:8096)<br>Fleet /mcp (16 tools)<br>7x Isolated /sites/id/mcp (13 tools)"]
    USD["OpenUSD SimReady (.usda)<br>shared/usd_simready.py<br>129 Units, 1,345 Tanks, 224 DEXPI Assets"]
    GPU["physicsnemo-surrogate (:8092)<br>GCP NVIDIA L4 Profile<br>PhysicsNeMo / Apollo CFD + CHT"]

    UI <-->|"REST + WebSocket"| COSIM
    COSIM <-->|"3D Plume + Calibration"| WARP
    COSIM <-->|"Live Tags + IDS"| OT
    MCP <-->|"Tool Calls"| COSIM
    MCP <-->|"OT Audit + Alerts"| OT
    COSIM -.->|"Exports"| USD
    COSIM -.->|"Optional GPU Profile"| GPU
```

---

## Realism Ledger (Zero Hand-Coded Process Equations)

| Domain | External Open-Source / NVIDIA Library | What It Computes Live |
| :--- | :--- | :--- |
| **Pipe Networks & Hydraulics** | **`pandapipes 0.12.0`** | Real Darcy-Weisbach pressure drop, node pressures, and `0.0%` mass-balance closure across all 7 pipe networks |
| **Thermodynamics & Steam** | **`CoolProp 8.2.0`** + **`thermo`** | IAPWS-IF97 steam enthalpy, `-160 °C` cryogenic LNG properties, PRMIX crude flash vapor fraction, EO/aniline/Cl₂/ethylene EOS |
| **Dynamic Thermal / Chemical ODEs** | **8 Native C FMI 2.0 `.fmu`s (`FMPy`)** | Compiled C RK4 ODEs with live `C FMU` ↔ `Algebraic` Settings toggles: `VPS5HeaterCDU`, `FCCURiserRegen`, `C3MRLiquefaction`, `EOReactorCSTR`, `SHOPOligomerReactor`, `EthaneCrackerFurnace`, `DelayedCokerDrum`, `LDPETubularReactor` |
| **Live External Feeds & AIS** | **NOAA · Open Waters AIS · MISO · NWS** | Zero-key live Mississippi/Sabine hydrology + CW coupling, real TX–LA AIS vessels + marine berth proximity, MISO bulk grid stress, and NWS/Open-Meteo air quality |
| **Tier-2 Equipment Skids** | **`ht`** + **`fluids.control_valve`** | Real NTU-effectiveness heat exchanger fouling (`ht.hx`), ISA-75.01 / IEC 60534 control valve `Cv` sizing (`fluids`), compressor surge margin, and Joukowsky water-hammer |
| **3D Dispersion & Calibration** | **NVIDIA Warp `1.20.1`** | 3D finite-volume advection-diffusion PDE (buoyant flares, dense `CH₄`, ground-hugging yellow-green `Cl₂/COCl₂`, VOC ruptures) + `wp.Tape` adjoint calibration from historian CSVs |
| **OT Protocols, Purdue SIS & IDS** | **`asyncua`** + **`pymodbus`** + **`PurdueSIS`** | Live OPC-UA & Modbus/TCP server mapped dynamically to active site `ot_manifest`, authentic per-site `L1 SIS` keyswitch (`RUN`/`PROGRAM`/`BYPASS`), `L3.5 OT DMZ`, Physics-Residual IDS, and downloadable SOC JSON & ArcSight CEF exports |

---

## Cyber-Physical Attack Lab & Guided Demo Tour

Launch **`http://127.0.0.1:3090/?tour=1`** (or click **`🎬 Tour`** in the topbar) for a 7-chapter narrated executive walkthrough with manual `Prev/Next` (`←`/`→`), `▶ Auto` playback, and a Chapter 7 **`🤖 Run Executive AI Briefing`** button.

<details>
<summary><strong>View All Regional Fleet Disruptions &amp; Per-Site Cyber Drills</strong></summary>

#### Regional Multi-Site Disruptions (`🌐 Fleet Command` / `run_fleet_scenario`)
- **`fleet_cat3_hurricane`** — Category-3 Gulf Landfall across TX–LA (high winds, coastal dock/berth shutdowns, flaring surge, multi-site ullage drawdown).
- **`fleet_pipeline_cut`** — Bayou Bridge / Gulf Coast Corridor Supply Cut (crude & ethylene feed curtailment across Port Arthur, Lake Charles, and St. James).
- **`fleet_coordinated_cyber`** — Synchronized 5-Facility ICS Cyber Campaign (`VPS-5 K-101` surge + `BERTH-1` SIL-3 ESD bypass + `CRACKER-FURN` alloy creep + `PHOSGENE-1` `Cl₂` breach + `LOCAP-48` water-hammer surge).
- **`fleet_heat_dome`** — Gulf Coast Summer Heat Dome + Grid Trip (cooling-water degradation, MCHE warm-up, compressor load derating).

#### Per-Site Drills (`Cyber` Tab / `run_or_contain_cyber_drill`)
- **Motiva Port Arthur:** Tank FDI Sensor Spoof (`IDS-FDI-001`), `VPS-5` Compressor Surge / PSV Lift, `FCCU-3` Afterburn, `DCU-2` Drum Foamover, `HCU-2` Bed Runaway.
- **Sabine Pass LNG:** `TRAIN-1` MCHE Warm-Up, `BOG-1` LNG Tank Stratification Rollover (`IDS-LNG-BOG-001`), `BERTH-1` SIL-3 ESD Bypass (`IDS-LNG-ESD-003`).
- **Lake Charles Cracker:** `CRACKER-FURN` Radiant Tube Creep (`IDS-LC-TMT-001`), `C2-SPLITTER` Refrig Trip, `LDPE-1` `2,600-bar` Decomp (`IDS-LC-LDPE-003`), Sphere FDI Spoof.
- **BASF Geismar:** `EO-EG-1` Exothermic Reactor Runaway (`>278 °C`), `PHOSGENE-1` Caustic Scrubber Breach (`IDS-BASF-CL2-002`), `CW-CHEM-1` Verbund CW Loss, MDI FDI Spoof.
- **St. James Crude Hub:** `LOCAP-48` Joukowsky Water-Hammer Surge (`IDS-SJ-SURGE-001`), `CAPLINE-PS` 40-in RTTM Rupture (`IDS-SJ-LEAK-002`), `DOCK-PLAINS` SIL-3 ESD/VRU Trip, Tank FDI Spoof.

</details>

---

## Quick Start

### 1. Run Locally (Apple Silicon MacBook or Linux/x86 Docker)
```bash
git clone https://github.com/cdstelly/gcc-industrial-twin.git
cd gcc-industrial-twin
docker compose up -d --build
```
- **3D Web HUD:** `http://127.0.0.1:3090`
- **Guided Executive Demo Tour:** `http://127.0.0.1:3090/?tour=1`
- **Co-Sim API:** `http://127.0.0.1:8090/api/health`
- **OT Gateways:** OPC-UA `opc.tcp://127.0.0.1:4840` · Modbus/TCP `127.0.0.1:5025`

### 2. Connect MCP Clients (Per-Site Isolation + Fleet Comparison)
Connect AI assistants (Antigravity, Cursor, LM Studio, or any Streamable-HTTP MCP client) to either a single isolated facility or the fleet-wide cross-site endpoint:

```json
{
  "mcpServers": {
    "gcc-industrial-twin": { "url": "http://127.0.0.1:8096/mcp" },
    "gcc-motiva-port-arthur": { "url": "http://127.0.0.1:8096/sites/motiva_port_arthur/mcp" },
    "gcc-sabine-pass-lng": { "url": "http://127.0.0.1:8096/sites/sabine_pass_lng/mcp" },
    "gcc-lake-charles-cracker": { "url": "http://127.0.0.1:8096/sites/lake_charles_cracker/mcp" },
    "gcc-exxon-baton-rouge": { "url": "http://127.0.0.1:8096/sites/exxon_baton_rouge/mcp" },
    "gcc-basf-geismar": { "url": "http://127.0.0.1:8096/sites/basf_geismar/mcp" },
    "gcc-shell-geismar": { "url": "http://127.0.0.1:8096/sites/shell_geismar/mcp" },
    "gcc-st-james-crude-hub": { "url": "http://127.0.0.1:8096/sites/st_james_crude_hub/mcp" }
  }
}
```

### 3. Run the End-to-End Verification Suite (25 Tests)
```bash
python3 tests/test_industrial_twin.py
```

### 4. Deploy to GCP Cloud Run with Serverless NVIDIA L4 GPU (Scale-to-Zero)
Deploys all 5 containers as a single multi-container Cloud Run service with **1× NVIDIA L4 GPU** (`minScale: 0`, **\$0/hr when idle**) and **Gemini API** Plant Operations AI via Secret Manager:
```bash
GCP_PROJECT_ID=<your-gcp-project> ./infra/gcp/deploy_cloudrun.sh
# Optional: attach a Gemini API key for cloud Plant Operations AI
GCP_PROJECT_ID=<your-gcp-project> GEMINI_API_KEY=<key> ./infra/gcp/deploy_cloudrun.sh --skip-build
# Optional: CPU-only scale-to-zero fallback (Always-Free friendly)
GCP_PROJECT_ID=<your-gcp-project> ./infra/gcp/deploy_cloudrun.sh --cpu-only
```

### 5. Deploy Dedicated GCP NVIDIA L4 VM (PhysicsNeMo + External OPC-UA/Modbus)
```bash
./infra/gcp/provision_l4_vm.sh
docker compose -f docker-compose.yml -f docker-compose.gcp-l4.yml --profile gpu up -d --build
```

> Companion lightweight single-site laptop demo: [`cdstelly/gcc-digital-twin`](https://github.com/cdstelly/gcc-digital-twin) (port `3080`).

---

## License

Licensed under the **[MIT + NO CLAUDE License (MITNC-1.0)](LICENSE)** (`SPDX-License-Identifier: LicenseRef-MITNC-1.0`, Source-Available). Free to use, modify, distribute, and build on for everyone except Excluded Parties defined in Section 2 of [`LICENSE`](LICENSE).
