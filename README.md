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
| **OT Protocol Gateway & Residual IDS** | `ot-gateway` | `4840` (OPC-UA) / `5025` (Modbus) | **`asyncua`** OPC-UA server + **`pymodbus`** Modbus/TCP server + independent SI mass-balance residual monitor |
| **Industrial Engineering Web HUD** | `web-ui` | `127.0.0.1:3090` | Air-gapped local `three@0.164.1` 3D viewport with `SimClock` timescale bar, live `pandapipes` pipeline P/Q telemetry, tank ullage horizon curves, and 3D Warp plume rendering |
| **GPU Surrogates (GCP L4 Profile)** | `physicsnemo-surrogate` | `127.0.0.1:8092` | **NVIDIA PhysicsNeMo + Apollo** real-time CFD/CHT surrogate service (`docker-compose.gcp-l4.yml`) |

---

## Quick Start (Local MacBook)

```bash
docker compose up -d --build
```

Open **http://127.0.0.1:3090** in your browser.

### Run Verification Suite
```bash
pytest tests/test_industrial_twin.py -v
```

### Deploy on GCP NVIDIA L4 (Phase 2 — Google GPU Credits)
```bash
# 1. Provision g2-standard-8 (1x NVIDIA L4 24GB) + Tailscale + idle auto-stop
./infra/gcp/provision_l4_vm.sh

# 2. On the GCP VM: start with CUDA Warp + PhysicsNeMo/Apollo profile
docker compose -f docker-compose.yml -f docker-compose.gcp-l4.yml --profile gpu up -d --build
```
