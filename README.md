# Gulf Coast Cyber — Full-Industrial Digital Twin (`gcc-industrial-twin`)

Production-architecture **Industrial Co-Simulation Digital Twin** built with external open-source process/hydraulic libraries and NVIDIA's 2025–2026 industrial digital twin stack (OpenUSD SimReady / DSX pattern, NVIDIA Warp 1.20, PhysicsNeMo/Apollo on GCP NVIDIA L4).

Runs **100% locally on Apple Silicon MacBook** (Docker `arm64`, Warp CPU) and deploys identically onto a **GCP NVIDIA L4 GPU VM** (`docker-compose.gcp-l4.yml`, Warp CUDA + PhysicsNeMo/Apollo CFD/CHT surrogates).

> Keeps the companion [`gcc-digital-twin`](../gcc-digital-twin) (`v0.2-prospect-ready`, port `3080`) completely untouched as a lightweight laptop demo.

---

## Architecture (Zero Hand-Coded Refinery Equations)

| Layer | Service | Port | Technology |
| :--- | :--- | :--- | :--- |
| **Canonical Topology** | `shared/usd_simready.py` | — | **OpenUSD (`.usda`) SimReady** (DSX-style ports, ratings, thermal/electrical/hydraulic metadata) |
| **Co-Sim Orchestrator + Process Solvers** | `cosim-orchestrator` | `127.0.0.1:8090` | **Real SI `SimClock`** (`Pause / 1x / 10x / 60x / 600x / 1440x / Step`) + **`pandapipes`** (Darcy-Weisbach pipe/pump/valve hydraulics + 182 zone-coupled tanks) + **`thermo` / `CoolProp`** (real EOS fluid/steam properties) + **`FMPy`** (FMI 2.0/3.0 FMU runner) |
| **NVIDIA Spatial & Differentiable Physics** | `warp-spatial` | `127.0.0.1:8091` | **NVIDIA Warp `1.20.1`**: 3D wind-driven advection-diffusion flare/H₂S plume over Port Arthur (driven by Open-Meteo wind) + differentiable historian calibration (`wp.Tape`) |
| **OT Protocol Gateway & Residual IDS** | `ot-gateway` | `4840` (OPC-UA) / `5025` (Modbus) | **`asyncua`** OPC-UA server + **`pymodbus`** Modbus/TCP server (bi-directional writeback + `/audit`) + independent SI mass-balance residual monitor |
| **Twin-Native MCP Server** | `twin-mcp` | `127.0.0.1:8096` (`/mcp`) | **FastMCP Streamable HTTP** exposing 9 live tools (`get_plant_overview`, `get_tank_ullage_horizons`, `inspect_tank`, `inspect_unit`, `get_pipe_hydraulics`, `get_process_history`, `get_ot_protocol_audit`, `get_camera_and_sensor_feeds`, `run_whatif_simulation`) |
| **Industrial Engineering Web HUD** | `web-ui` | `127.0.0.1:3090` | Air-gapped local `three@0.164.1` 3D viewport with `SimClock` bar, live `pandapipes` pipeline P/Q telemetry, 3D Warp plume, **6 clickable 3D camera/FLIR/edge-sensor feeds**, and **Plant Operations Copilot Chat** (LM Studio + deterministic fallback) |
| **GPU Surrogates (GCP L4 Profile)** | `physicsnemo-surrogate` | `127.0.0.1:8092` | **NVIDIA PhysicsNeMo + Apollo** real-time CFD/CHT surrogate service (`docker-compose.gcp-l4.yml`) |

---

## Quick Start (Local MacBook)

```bash
docker compose up -d --build
```

Open **http://127.0.0.1:3090** in your browser.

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

### Run Verification Suite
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
