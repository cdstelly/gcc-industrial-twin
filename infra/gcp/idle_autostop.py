"""
Idle Auto-Shutdown Guardrail for GCP NVIDIA L4 VM.
Polls cosim-orchestrator's /api/health endpoint for last client activity timestamp;
if idle for > IDLE_MINUTES, powers down the VM cleanly so GPU credits never burn overnight.
"""

import os
import subprocess
import time
import urllib.request
import json

COSIM_HEALTH_URL = os.getenv("COSIM_HEALTH_URL", "http://127.0.0.1:8090/api/health")
IDLE_MINUTES = float(os.getenv("IDLE_MINUTES", "45"))
CHECK_INTERVAL_SEC = int(os.getenv("CHECK_INTERVAL_SEC", "60"))
DRY_RUN = os.getenv("DRY_RUN", "true").lower() == "true"


def main():
    last_active = time.time()
    while True:
        try:
            with urllib.request.urlopen(COSIM_HEALTH_URL, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                ws_clients = int(data.get("ws_clients", 0))
                last_req_age = float(data.get("seconds_since_last_request", 0.0))
                if ws_clients > 0 or last_req_age < IDLE_MINUTES * 60.0:
                    last_active = time.time()
        except Exception:
            pass

        idle_sec = time.time() - last_active
        if idle_sec >= IDLE_MINUTES * 60.0:
            msg = f"[idle-autostop] Idle for {idle_sec/60:.1f} min >= {IDLE_MINUTES} min."
            if DRY_RUN:
                print(f"{msg} DRY_RUN=true, skipping poweroff.")
            else:
                print(f"{msg} Powering off GCP VM.")
                subprocess.run(["sudo", "poweroff"], check=False)
                break
        time.sleep(CHECK_INTERVAL_SEC)


if __name__ == "__main__":
    main()
