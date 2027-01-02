"""
Authentic ISA-95 / Purdue Model Security Architecture (`core/purdue_sis.py`).

Separates:
  - Level 3.5 OT DMZ / Historian Data Diode (IT <-> OT boundary)
  - Level 2 BPCS (Basic Process Control System: Experion / DeltaV / CENTUM / PCS 7)
  - Level 1 SIS (SIL-3 Safety Instrumented System: Triconex / ProSafe-RS / DeltaV SIS / HIMA)
    with physical keyswitch state (`RUN` | `PROGRAM` | `BYPASS`).

Provides real enforcement telemetry and downloadable SIEM / SOC event bundles
in both JSON (Zeek/ELK-ready) and ArcSight CEF (`CEF:0|GulfCoastCyber|...`).
"""

from __future__ import annotations

import time
from collections import deque
from typing import Any, Deque, Dict, List, Optional

SITE_OT_STACKS: Dict[str, Dict[str, str]] = {
    "motiva_port_arthur": {
        "bpcs": "Honeywell Experion PKS (L2)",
        "sis": "Schneider Triconex SIL-3 (L1)",
        "dmz": "Palo Alto OT Firewall + OPC Data Diode (L3.5)",
    },
    "sabine_pass_lng": {
        "bpcs": "Yokogawa CENTUM VP (L2)",
        "sis": "Yokogawa ProSafe-RS SIL-3 (L1)",
        "dmz": "Cryo Terminal Historian DMZ (L3.5)",
    },
    "lake_charles_cracker": {
        "bpcs": "Emerson DeltaV DCS (L2)",
        "sis": "Emerson DeltaV SIS SIL-3 (L1)",
        "dmz": "Petrochem Jump-Host & Diode (L3.5)",
    },
    "exxon_baton_rouge": {
        "bpcs": "Honeywell Experion PKS (L2)",
        "sis": "Schneider Triconex SIL-3 (L1)",
        "dmz": "Refinery-Chem OT DMZ (L3.5)",
    },
    "basf_geismar": {
        "bpcs": "Siemens SIMATIC PCS 7 (L2)",
        "sis": "HIMA HIMax SIL-3 Toxic SIS (L1)",
        "dmz": "Verbund Segmented OT DMZ (L3.5)",
    },
    "shell_geismar": {
        "bpcs": "Yokogawa CENTUM VP (L2)",
        "sis": "Yokogawa ProSafe-RS SIL-3 (L1)",
        "dmz": "Geismar Chemical OT DMZ (L3.5)",
    },
    "st_james_crude_hub": {
        "bpcs": "Midstream SCADA / CygNet (L2)",
        "sis": "Triconex Surge & Pipeline ESD (L1)",
        "dmz": "PHMSA Control-Room DMZ (L3.5)",
    },
}


class PurdueSISController:
    def __init__(self):
        self.sis_keyswitch: str = "RUN"      # "RUN" (locked), "PROGRAM" (TRITON/maint), "BYPASS"
        self.dmz_enforced: bool = True       # L3.5 firewall / data diode enforced
        self.bpcs_write_lock: bool = False
        self.blocked_writes: int = 0
        self.events: Deque[Dict[str, Any]] = deque(maxlen=120)

    def reset(self, site_id: str = ""):
        self.sis_keyswitch = "RUN"
        self.dmz_enforced = True
        self.bpcs_write_lock = False
        self.log_event(
            site_id=site_id or "fleet",
            level="L1-SIS",
            severity="INFO",
            mitre_ics="M0801",
            action="SIS_RESTORED",
            detail="L1 SIS keyswitch returned to RUN and L3.5 OT DMZ re-enforced.",
        )

    def log_event(
        self,
        *,
        site_id: str,
        level: str,
        severity: str,
        mitre_ics: str,
        action: str,
        detail: str,
    ) -> None:
        self.events.append(
            {
                "ts": round(time.time(), 3),
                "iso_time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "site_id": site_id,
                "purdue_level": level,
                "severity": severity,
                "mitre_ics": mitre_ics,
                "action": action,
                "detail": detail,
            }
        )

    def update(
        self,
        *,
        site_id: str,
        sis_keyswitch: Optional[str] = None,
        dmz_enforced: Optional[bool] = None,
    ) -> Dict[str, Any]:
        if sis_keyswitch is not None:
            mode = str(sis_keyswitch).strip().upper()
            if mode in ("RUN", "PROGRAM", "BYPASS") and mode != self.sis_keyswitch:
                prev = self.sis_keyswitch
                self.sis_keyswitch = mode
                self.log_event(
                    site_id=site_id,
                    level="L1-SIS",
                    severity="CRITICAL" if mode in ("PROGRAM", "BYPASS") else "INFO",
                    mitre_ics="T0836 / T0858" if mode != "RUN" else "M0801",
                    action=f"SIS_KEYSWITCH_{mode}",
                    detail=f"L1 Safety Instrumented System keyswitch changed {prev} -> {mode}.",
                )
        if dmz_enforced is not None:
            val = bool(dmz_enforced)
            if val != self.dmz_enforced:
                self.dmz_enforced = val
                self.log_event(
                    site_id=site_id,
                    level="L3.5-DMZ",
                    severity="HIGH" if not val else "INFO",
                    mitre_ics="T0886" if not val else "M0930",
                    action="DMZ_BREACHED" if not val else "DMZ_ENFORCED",
                    detail="L3.5 OT DMZ firewall bypassed (IT->OT lateral path open)!" if not val else "L3.5 OT DMZ data diode re-enforced.",
                )
        return self.snapshot(site_id)

    def check_sis_write_allowed(self, site_id: str, tag_action: str) -> bool:
        """Return True if L1 SIS allows a safety override; logs BLOCKED event when keyswitch is RUN."""
        if self.sis_keyswitch in ("PROGRAM", "BYPASS"):
            self.log_event(
                site_id=site_id,
                level="L1-SIS",
                severity="CRITICAL",
                mitre_ics="T0831 / T0858",
                action="SIS_SAFETY_OVERRIDE_EXECUTED",
                detail=f"L1 SIS accepted '{tag_action}' while keyswitch in {self.sis_keyswitch} mode!",
            )
            return True
        self.blocked_writes += 1
        self.log_event(
            site_id=site_id,
            level="L1-SIS",
            severity="HIGH",
            mitre_ics="T0831",
            action="SIS_WRITE_BLOCKED",
            detail=f"L1 SIS hardware keyswitch (RUN) BLOCKED unauthorized safety write '{tag_action}'.",
        )
        return False

    def active_alerts(self, site_id: str) -> List[Dict[str, Any]]:
        alerts: List[Dict[str, Any]] = []
        stack = SITE_OT_STACKS.get(site_id, SITE_OT_STACKS["motiva_port_arthur"])
        if self.sis_keyswitch in ("PROGRAM", "BYPASS"):
            alerts.append(
                {
                    "id": f"IDS-SIS-{self.sis_keyswitch}",
                    "severity": "CRITICAL",
                    "mitre_ics": "T0858 / T0836",
                    "title": f"L1 SIS Keyswitch in {self.sis_keyswitch} Mode ({stack['sis']})",
                    "detail": f"Hardware safety controller is unlocked in {self.sis_keyswitch} mode — TRITON-class SIS logic modification or ESD bypass possible.",
                    "recommended_action": "Immediately return L1 SIS physical keyswitch to RUN and audit engineering workstation sessions.",
                }
            )
        if not self.dmz_enforced:
            alerts.append(
                {
                    "id": "IDS-DMZ-BYPASS",
                    "severity": "HIGH",
                    "mitre_ics": "T0886",
                    "title": f"L3.5 OT DMZ Firewall Bypassed ({stack['dmz']})",
                    "detail": "Direct corporate IT -> L2 BPCS network pivot detected across Purdue Level 3.5 boundary.",
                    "recommended_action": "Re-enforce L3.5 OT DMZ firewall and isolate compromised jump host.",
                }
            )
        return alerts

    def snapshot(self, site_id: str) -> Dict[str, Any]:
        stack = SITE_OT_STACKS.get(site_id, SITE_OT_STACKS["motiva_port_arthur"])
        return {
            "site_id": site_id,
            "stack": stack,
            "sis_keyswitch": self.sis_keyswitch,
            "sis_locked": self.sis_keyswitch == "RUN",
            "dmz_enforced": self.dmz_enforced,
            "blocked_writes": self.blocked_writes,
            "posture": (
                "CRITICAL (SIS UNLOCKED)"
                if self.sis_keyswitch != "RUN"
                else ("DEGRADED (DMZ OPEN)" if not self.dmz_enforced else "HARDENED (ISA-95)")
            ),
            "recent_events": list(self.events)[-10:],
        }

    def export_soc_bundle(
        self,
        *,
        site_id: str,
        site_name: str,
        ids_alerts: List[Dict[str, Any]],
        ot_audit_events: List[Dict[str, Any]],
        fmt: str = "json",
    ) -> tuple[str, str, str]:
        """Return (content, media_type, filename) for SIEM / SOC analyst ingestion."""
        bundle = {
            "schema": "gcc-ot-soc-bundle/1.0",
            "generated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "site_id": site_id,
            "site_name": site_name,
            "purdue_sis": self.snapshot(site_id),
            "ids_alerts": ids_alerts,
            "ot_protocol_audit": ot_audit_events[-40:],
            "purdue_events": list(self.events)[-40:],
        }
        if fmt.strip().lower() == "cef":
            lines: List[str] = []
            for a in ids_alerts:
                sev_n = 10 if str(a.get("severity")).upper() == "CRITICAL" else (7 if str(a.get("severity")).upper() == "HIGH" else 4)
                msg = str(a.get("detail") or a.get("title") or "").replace("|", "\\|").replace("\n", " ")
                title = str(a.get("title") or a.get("id") or "OT_ALERT").replace("|", "\\|")
                lines.append(
                    f"CEF:0|GulfCoastCyber|IndustrialTwin|1.3|{a.get('id', 'IDS')}|{title}|{sev_n}|"
                    f"cs1Label=Site cs1={site_id} cs2Label=MITRE_ICS cs2={a.get('mitre_ics', 'ICS')} msg={msg}"
                )
            for ev in list(self.events)[-25:]:
                sev_n = 9 if ev["severity"] == "CRITICAL" else (6 if ev["severity"] == "HIGH" else 3)
                lines.append(
                    f"CEF:0|GulfCoastCyber|PurdueSIS|1.3|{ev['action']}|{ev['purdue_level']} {ev['action']}|{sev_n}|"
                    f"rt={ev['iso_time']} cs1Label=Site cs1={ev['site_id']} cs2Label=MITRE_ICS cs2={ev['mitre_ics']} msg={ev['detail']}"
                )
            if not lines:
                lines.append(
                    f"CEF:0|GulfCoastCyber|IndustrialTwin|1.3|NOMINAL|Site Nominal|{2}|cs1Label=Site cs1={site_id} msg=No active ICS/SIS alerts"
                )
            return "\n".join(lines) + "\n", "text/plain", f"gcc-soc-{site_id}.cef"

        import json
        return json.dumps(bundle, indent=2), "application/json", f"gcc-soc-{site_id}.json"


purdue_sis = PurdueSISController()
