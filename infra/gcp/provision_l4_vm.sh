#!/usr/bin/env bash
# Provisions a cost-controlled GCP NVIDIA L4 (24 GB VRAM) VM for Phase 2:
#   - Machine: g2-standard-8 (1x NVIDIA L4, 8 vCPU, 32 GB RAM, ~$0.80/hr on-demand or ~$0.30/hr spot)
#   - Private access via Tailscale only (no public HTTP/SSH firewall rules needed)
#   - Includes NVIDIA Container Toolkit + idle auto-shutdown guardrail
set -euo pipefail

PROJECT_ID="${GCP_PROJECT_ID:?Set GCP_PROJECT_ID first}"
ZONE="${GCP_ZONE:-us-central1-a}"
VM_NAME="${GCP_VM_NAME:-gcc-industrial-twin-l4}"
MACHINE_TYPE="${GCP_MACHINE_TYPE:-g2-standard-8}"
SPOT_FLAG="${GCP_USE_SPOT:-false}"

EXTRA_ARGS=()
if [ "$SPOT_FLAG" = "true" ]; then
  EXTRA_ARGS+=(--provisioning-model=SPOT --instance-termination-action=STOP)
fi

echo "Creating GCP L4 VM '$VM_NAME' in project '$PROJECT_ID' ($ZONE, $MACHINE_TYPE)..."
gcloud compute instances create "$VM_NAME" \
  --project="$PROJECT_ID" \
  --zone="$ZONE" \
  --machine-type="$MACHINE_TYPE" \
  --accelerator="type=nvidia-l4,count=1" \
  --maintenance-policy=TERMINATE \
  --image-family=ubuntu-2404-lts-amd64 \
  --image-project=ubuntu-os-cloud \
  --boot-disk-size=150GB \
  --boot-disk-type=pd-ssd \
  --scopes=https://www.googleapis.com/auth/compute \
  --metadata=startup-script='#!/bin/bash
set -euxo pipefail
if ! command -v docker >/dev/null 2>&1; then
  curl -fsSL https://get.docker.com | sh
fi
if ! command -v nvidia-ctk >/dev/null 2>&1; then
  curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey | gpg --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
  curl -s -L https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list | \
    sed "s#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g" | \
    tee /etc/apt/sources.list.d/nvidia-container-toolkit.list
  apt-get update && apt-get install -y nvidia-driver-550 nvidia-container-toolkit
  nvidia-ctk runtime configure --runtime=docker
  systemctl restart docker
fi
if ! command -v tailscale >/dev/null 2>&1; then
  curl -fsSL https://tailscale.com/install.sh | sh
fi
' \
  "${EXTRA_ARGS[@]}"

echo "Done. Next steps:"
echo "  1. gcloud compute ssh $VM_NAME --zone=$ZONE --project=$PROJECT_ID"
echo "  2. sudo tailscale up"
echo "  3. Clone gcc-industrial-twin and run:"
echo "     docker compose -f docker-compose.yml -f docker-compose.gcp-l4.yml --profile gpu up -d --build"
