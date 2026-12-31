# Gulf Coast Cyber — Full-Industrial Digital Twin (`gcc-industrial-twin`)

Production-architecture **Industrial Co-Simulation Digital Twin** built with external open-source process/hydraulic libraries and NVIDIA's 2025–2026 industrial digital twin stack (OpenUSD SimReady / DSX pattern, NVIDIA Warp 1.20, PhysicsNeMo/Apollo on GCP NVIDIA L4).

Runs **100% locally on Apple Silicon MacBook** (Docker `arm64`, Warp CPU) and deploys identically onto a **GCP NVIDIA L4 GPU VM** (`docker-compose.gcp-l4.yml`, Warp CUDA + PhysicsNeMo/Apollo CFD/CHT surrogates).

> Keeps the companion [`gcc-digital-twin`](../gcc-digital-twin) (`v0.2-prospect-ready`, port `3080`) completely untouched as a lightweight laptop demo.

---

## Architecture (Zero Hand-Coded Refinery Equations)

| Layer | Service | Port | Technology & Capabilities |
| :--- | :--- | :--- | :--- |
| **Canonical Topology** | `shared/usd_simready.py` | — | **OpenUSD (`.usda`) SimReady** (DSX-style ports, ratings, thermal/electrical/hydraulic metadata, plus `/Equipment/*` child prims for all 4 Tier-2 skids / 44 sub-assets) |
| **Co-Sim Orchestrator + Process Solvers** | `cosim-orchestrator` | `127.0.0.1:8090` | **Real SI `SimClock`** (`Pause / 1x..3600x / +1h Step`) · **`pandapipes 0.12.0`** Darcy-Weisbach hydraulics + 182 zone-coupled OSM tanks · **`thermo`** 5-stage `PRMIX` VLE + **`CoolProp 8.2.0`** IAPWS-95 steam · native compiled C FMI 2.0 `VPS5HeaterCDU.fmu` via **`FMPy 0.3.32`** · **4 Tier-2 Equipment Skids (44 DEXPI assets)** via **`ht`** + **`fluids.control_valve`** (ISA-75.01) · **Cyber Lab** 4-drill runner · **14-tool Agentic Copilot** (LM Studio `google/gemma-4-31b-qat`) |
| **NVIDIA Spatial & Differentiable Physics** | `warp-spatial` | `127.0.0.1:8091` | **NVIDIA Warp `1.20.1`**: 3D wind-driven advection-diffusion flare/H₂S plume over Port Arthur (`~155 µs/step` CPU; auto-CUDA on GCP L4, coupled to combined flare relief across all 4 skids) + **`wp.Tape`** differentiable historian CSV calibration |
| **OT Protocol Gateway & Physics-Residual IDS** | `ot-gateway` | `4840` (OPC-UA) / `5025` (Modbus) / `8095` (HTTP) | Bi-directional **`asyncua`** OPC-UA + **`pymodbus`** Modbus/TCP server with writable coils/registers, `/audit` write log, live FDI sensor spoofing (`POST /spoof`), and independent **10-rule Physics-Residual IDS** (`GET /ids`, MITRE ATT&CK for ICS: `IDS-FDI-001`..`005`, `IDS-SURGE-006`, `IDS-PSV-007`, `IDS-FCC-008`, `IDS-HCU-009`, `IDS-DCU-010`) |
| **Twin-Native MCP Server** | `twin-mcp` | `127.0.0.1:8096` (`/mcp`) | **FastMCP Streamable HTTP** exposing **13 live plant, cyber, and multi-skid equipment tools** (`get_plant_overview`, `get_tank_ullage_horizons`, `inspect_tank`, `inspect_unit`, `get_pipe_hydraulics`, `get_process_history`, `get_ot_protocol_audit`, `get_camera_and_sensor_feeds`, `run_whatif_simulation`, `get_cyber_ids_status`, `run_or_contain_cyber_drill`, `inspect_vps5_skid`, `control_vps5_equipment`) |
| **Industrial Engineering Web HUD** | `web-ui` | `127.0.0.1:3090` | Air-gapped local `three@0.164.1` 3D viewport over conformal **`EPSG:3857`** Esri satellite imagery (182 OSM tanks & 22 Motiva units aligned to real pads), glowing cyan/red **3D skid halos**, unified **4-skid P&ID modal switcher**, **🛡 Cyber Lab** tab + `#ids-banner` + 1-click **🤖 Triage with Copilot**, **6 spatial camera/FLIR/IIoT feeds** (4 Nano Banana 5s MP4 loops + 2 oscilloscopes), and Markdown Agentic Chat drawer |
| **GPU Surrogates (GCP L4 Profile)** | `physicsnemo-surrogate` | `127.0.0.1:8092` | **NVIDIA PhysicsNeMo + Apollo** real-time CFD/CHT surrogate service (`docker-compose.gcp-l4.yml`) |

---

## Tier-2 Unit Equipment Skids (4 Skids · 44 DEXPI Sub-Assets)

| Unit Skid | Assets | Physics & Sub-Equipment (`ht` / `fluids.control_valve`) | One-Click Fault / Drill | IDS Alert |
| :--- | :---: | :--- | :--- | :--- |
| **`VPS-5`** Mega-CDU | 14 | `E-101/E-102` preheat train → `H-101` FMU heater, `C-101`, `K-101` WGC, `PSV-101`, ISA-75.01 valves | `⚡ K-101 Surge` / `🔥 PSV-101 Lift` | `IDS-SURGE-006`, `IDS-PSV-007` |
| **`FCCU-3`** Cat Cracker | 10 | Riser `R-301`, Regenerator `REG-301`, Main Air Blower `K-301`, WGC `K-302`, Slide Valves `SV-301/302`, `PSV-301` | `🔥 Afterburn` | `IDS-FCC-008` (`CRITICAL`) |
| **`DCU-2`** Delayed Coker | 10 | 4-Drum Switching Coker (`D-201A/B/C/D`), Coker Furnace `F-201`, Fractionator `C-201`, `XV-201`, `PSV-201` | `🌋 Foamover` | `IDS-DCU-010` (`HIGH`) |
| **`HCU-2`** Hydrocracker | 10 | 149-bar Reactor `R-401` (quench beds), Recycle `K-401`, H₂ Makeup `K-402`, Quench `TV-401`, `BDV-401` | `☢ Runaway` | `IDS-HCU-009` (`CRITICAL`) |

---

## Quick Start (Local MacBook)

```bash
docker compose up -d --build
```

Open **http://127.0.0.1:3090** in your browser.

### Optional: Local Agentic Copilot via LM Studio
Run **LM Studio** on your host (`127.0.0.1:1234`, e.g., `google/gemma-4-31b-qat`). `cosim-orchestrator` connects over `http://host.lima.internal:1234/v1` (Rancher Desktop) or `host.docker.internal:1234/v1` with native multi-turn OpenAI tool calling across 14 live plant/cyber/skid tools, falling back deterministically if LM Studio is offline.

### Connect an MCP Client (Antigravity / Claude Desktop / Cursor)
Point any Streamable HTTP MCP client at **`http://127.0.0.1:8096/mcp`** (or inspect `GET http://127.0.0.1:8096/tools`):
```json
{
  "mcpServers": {
    "gcc-industrial-twin": {
      "url": "http://127.0.0.1:8096/mcp"
    }
  }
}
```

### Run End-to-End Verification Suite (13 Tests)
```bash
python3 tests/test_industrial_twin.py
```

### Deploy on GCP NVIDIA L4 (Phase 2 — Google GPU Credits)
```bash
# 1. Provision g2-standard-8 (1x NVIDIA L4 24GB) + Tailscale + idle auto-stop
./infra/gcp/provision_l4_vm.sh

# 2. On the GCP VM: start with CUDA Warp + PhysicsNeMo/Apollo profile
docker compose -f docker-compose.yml -f docker-compose.gcp-l4.yml --profile gpu up -d --build
```
