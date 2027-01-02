#!/usr/bin/env bash
# Deploy Gulf Coast Cyber Multi-Site Digital Twin to Google Cloud Run (Scale-to-Zero).
# Defaults to Serverless NVIDIA L4 GPU in us-central1 (0$/hr when idle).
#
# Usage:
#   GCP_PROJECT_ID=my-project ./infra/gcp/deploy_cloudrun.sh
#   GCP_PROJECT_ID=my-project GEMINI_API_KEY=AIza... ./infra/gcp/deploy_cloudrun.sh
#   GCP_PROJECT_ID=my-project ./infra/gcp/deploy_cloudrun.sh --cpu-only
#   GCP_PROJECT_ID=my-project ./infra/gcp/deploy_cloudrun.sh --skip-build
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"

if ! command -v gcloud >/dev/null 2>&1 && [ -x "$HOME/google-cloud-sdk/bin/gcloud" ]; then
  export PATH="$HOME/google-cloud-sdk/bin:$PATH"
fi
if [ -z "${CLOUDSDK_PYTHON:-}" ] && [ -x "$HOME/.local/share/uv/python/cpython-3.12-macos-aarch64-none/bin/python3.12" ]; then
  export CLOUDSDK_PYTHON="$HOME/.local/share/uv/python/cpython-3.12-macos-aarch64-none/bin/python3.12"
fi

PROJECT_ID="${GCP_PROJECT_ID:-$(gcloud config get-value project 2>/dev/null || true)}"
if [ -z "$PROJECT_ID" ] || [ "$PROJECT_ID" = "(unset)" ]; then
  echo "ERROR: Set GCP_PROJECT_ID or run 'gcloud config set project <PROJECT_ID>'." >&2
  exit 1
fi

REGION="${GCP_REGION:-us-central1}"
SERVICE_NAME="${CLOUDRUN_SERVICE:-gcc-industrial-twin}"
AR_REPO="${AR_REPO:-gcc-industrial-twin}"
TAG="${IMAGE_TAG:-$(git -C "$REPO_ROOT" rev-parse --short HEAD 2>/dev/null || echo latest)}"
GEMINI_MODEL="${GEMINI_MODEL:-gemini-flash-latest}"
GEMINI_SECRET_NAME="${GEMINI_SECRET_NAME:-gcc-gemini-api-key}"
USE_GPU="true"
SKIP_BUILD="false"

for arg in "$@"; do
  case "$arg" in
    --cpu-only) USE_GPU="false" ;;
    --skip-build) SKIP_BUILD="true" ;;
    *) echo "Unknown flag: $arg" >&2; exit 1 ;;
  esac
done

echo "==> Project: $PROJECT_ID | Region: $REGION | Service: $SERVICE_NAME | GPU(L4): $USE_GPU | Tag: $TAG"

echo "==> [1/5] Enabling required GCP APIs..."
gcloud services enable \
  run.googleapis.com \
  cloudbuild.googleapis.com \
  artifactregistry.googleapis.com \
  secretmanager.googleapis.com \
  compute.googleapis.com \
  --project="$PROJECT_ID" --quiet

PROJECT_NUM="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')"
COMPUTE_SA="${PROJECT_NUM}-compute@developer.gserviceaccount.com"
CB_SA="${PROJECT_NUM}@cloudbuild.gserviceaccount.com"
for role in roles/artifactregistry.writer roles/logging.logWriter roles/storage.objectViewer; do
  gcloud projects add-iam-policy-binding "$PROJECT_ID" \
    --member="serviceAccount:${COMPUTE_SA}" \
    --role="$role" --quiet >/dev/null 2>&1 || true
done
gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:${CB_SA}" \
  --role="roles/artifactregistry.writer" --quiet >/dev/null 2>&1 || true

echo "==> [2/5] Ensuring Artifact Registry repository '$AR_REPO' exists..."
if ! gcloud artifacts repositories describe "$AR_REPO" --location="$REGION" --project="$PROJECT_ID" >/dev/null 2>&1; then
  gcloud artifacts repositories create "$AR_REPO" \
    --repository-format=docker \
    --location="$REGION" \
    --description="Gulf Coast Cyber Industrial Digital Twin images" \
    --project="$PROJECT_ID" --quiet
fi

GEMINI_SECRET_BLOCK=""
if [ -n "${GEMINI_API_KEY:-}" ]; then
  echo "==> [2b] Storing GEMINI_API_KEY in Secret Manager ('$GEMINI_SECRET_NAME')..."
  if ! gcloud secrets describe "$GEMINI_SECRET_NAME" --project="$PROJECT_ID" >/dev/null 2>&1; then
    gcloud secrets create "$GEMINI_SECRET_NAME" --replication-policy="automatic" --project="$PROJECT_ID" --quiet
  fi
  printf '%s' "$GEMINI_API_KEY" | gcloud secrets versions add "$GEMINI_SECRET_NAME" --data-file=- --project="$PROJECT_ID" --quiet

  PROJECT_NUM="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')"
  COMPUTE_SA="${PROJECT_NUM}-compute@developer.gserviceaccount.com"
  gcloud secrets add-iam-policy-binding "$GEMINI_SECRET_NAME" \
    --member="serviceAccount:${COMPUTE_SA}" \
    --role="roles/secretmanager.secretAccessor" \
    --project="$PROJECT_ID" --quiet >/dev/null

  GEMINI_SECRET_BLOCK="            - name: GEMINI_API_KEY
              valueFrom:
                secretKeyRef:
                  name: ${GEMINI_SECRET_NAME}
                  key: latest"
elif gcloud secrets describe "$GEMINI_SECRET_NAME" --project="$PROJECT_ID" >/dev/null 2>&1; then
  echo "==> [2b] Binding existing Secret Manager secret '$GEMINI_SECRET_NAME'..."
  GEMINI_SECRET_BLOCK="            - name: GEMINI_API_KEY
              valueFrom:
                secretKeyRef:
                  name: ${GEMINI_SECRET_NAME}
                  key: latest"
else
  echo "==> [2b] No GEMINI_API_KEY provided (Plant Operations AI will use deterministic live telemetry; re-run with GEMINI_API_KEY=... anytime to enable Gemini)."
fi

if [ "$SKIP_BUILD" = "false" ]; then
  echo "==> [3/5] Building all 5 linux/amd64 images in Cloud Build..."
  gcloud builds submit "$REPO_ROOT" \
    --project="$PROJECT_ID" \
    --region="$REGION" \
    --config="$SCRIPT_DIR/cloudbuild.yaml" \
    --substitutions="_REGION=${REGION},_REPO=${AR_REPO},_TAG=${TAG}"
else
  echo "==> [3/5] Skipping Cloud Build (--skip-build); reusing tag '$TAG'."
fi

TEMPLATE="$SCRIPT_DIR/cloudrun-l4.yaml"
if [ "$USE_GPU" = "false" ]; then
  TEMPLATE="$SCRIPT_DIR/cloudrun-cpu.yaml"
fi

RENDERED="$(mktemp /tmp/gcc-cloudrun-XXXXXX.yaml)"
trap 'rm -f "$RENDERED"' EXIT

IMAGE_PREFIX="${REGION}-docker.pkg.dev/${PROJECT_ID}/${AR_REPO}"
python3 - "$TEMPLATE" "$RENDERED" "$SERVICE_NAME" "$IMAGE_PREFIX" "$TAG" "$GEMINI_MODEL" "$GEMINI_SECRET_BLOCK" <<'PY'
import sys
tpl, out, svc, prefix, tag, model, sec = sys.argv[1:]
txt = open(tpl).read()
txt = (
    txt.replace("__SERVICE_NAME__", svc)
       .replace("__IMAGE_PREFIX__", prefix)
       .replace("__TAG__", tag)
       .replace("__GEMINI_MODEL__", model)
)
if sec:
    txt = txt.replace("__GEMINI_SECRET_BLOCK__", sec)
else:
    txt = txt.replace("__GEMINI_SECRET_BLOCK__\n", "")
open(out, "w").write(txt)
PY

echo "==> [4/5] Deploying multi-container Cloud Run service from $(basename "$TEMPLATE")..."
gcloud run services replace "$RENDERED" \
  --region="$REGION" \
  --project="$PROJECT_ID"

echo "==> [5/5] Enabling public HTTPS access (allUsers invoker)..."
gcloud run services add-iam-policy-binding "$SERVICE_NAME" \
  --region="$REGION" \
  --project="$PROJECT_ID" \
  --member="allUsers" \
  --role="roles/run.invoker" --quiet >/dev/null

URL="$(gcloud run services describe "$SERVICE_NAME" --region="$REGION" --project="$PROJECT_ID" --format='value(status.url)')"
echo ""
echo "================================================================="
echo "  Gulf Coast Cyber Industrial Twin LIVE on GCP Cloud Run!"
echo "  Web HUD:     ${URL}"
echo "  Guided Tour: ${URL}/?tour=1"
echo "  Health API:  ${URL}/api/health"
echo "================================================================="
