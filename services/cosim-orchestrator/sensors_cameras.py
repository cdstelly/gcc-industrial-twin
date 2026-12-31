"""
Spatial Camera, Thermal IR (FLIR), and Non-DCS Edge Sensor Feed Registry (Spinoff #8).

Anchors clickable 3D camera & edge-sensor beacons directly onto Motiva Port Arthur's
tanks, walkways, fired heaters, flares, and export racks — computing live telemetry
overlays, alarm-driven camera cues, and RTSP/WebRTC swap-in stream URLs.
"""

from __future__ import annotations

from typing import Any, Dict, List


def build_spatial_feeds(
    units: List[Dict[str, Any]],
    tanks: List[Dict[str, Any]],
    live_state: Dict[str, Any],
) -> Dict[str, Any]:
    units_by_id = {u["id"]: u for u in units}
    live_units = live_state.get("units") or {}
    zb = live_state.get("zone_balances") or {}
    util = live_state.get("utilities") or {}
    plume = live_state.get("plume") or {}
    heater = (live_state.get("fmu") or {}).get("vps5_fired_heater") or {}
    pipes = live_state.get("pipes") or []
    offline = set(live_state.get("offline_units") or [])

    def _xy(uid: str, dx: float = 0.0, dz: float = 0.0):
        u = units_by_id.get(uid)
        if not u:
            return [dx, dz]
        return [round(u["scene_xy"][0] + dx, 2), round(u["scene_xy"][1] + dz, 2)]

    # Anchor North Crude walkway camera to the largest real OSM crude tank!
    crude_tanks = [t for t in tanks if t.get("zone_key") == "crude"]
    top_crude = crude_tanks[0] if crude_tanks else None
    crude_cam_xy = [round(top_crude["scene_x"] + 0.8, 2), round(top_crude["scene_z"], 2)] if top_crude else _xy("TF-CRUDE")

    crude_z = zb.get("crude") or {}
    export_z = zb.get("export") or {}
    trunk_crude = next((p for p in pipes if p.get("id") == "PIPE_TF_TO_VPS_HDR"), {})

    flare_mscfh = float(util.get("flare_mscfh", 14.0))
    plume_ppm = float(plume.get("max_conc_ppm", 0.0))
    tube_skin_f = float(heater.get("tube_skin_f", 745.0))
    trunk_vel = float(trunk_crude.get("velocity_m_s", 1.2))

    # Realistic ISO-10816 vibration (~2.3 mm/s nominal healthy; >=5.5 mm/s alarm on overload/trip/fouling)
    trunk_dp = float(trunk_crude.get("dp_bar", 1.5))
    overload_vib = max(0.0, trunk_vel - 6.0) * 2.2 + max(0.0, trunk_dp - 1.8) * 1.8
    trip_surge = 3.8 if ("VPS-5" in offline or "VPS-4" in offline) else 0.0
    pump_vib_mms = round(1.15 + trunk_vel * 0.21 + overload_vib + trip_surge, 2)
    fence_h2s_ppm = round(min(45.0, plume_ppm * 0.22 + (0.4 if flare_mscfh < 30 else 2.8)), 2)

    feeds: List[Dict[str, Any]] = [
        {
            "id": "CAM-FLARE-IR",
            "name": "FL-MAIN Optical + FLIR Flare Camera",
            "kind": "camera_flir",
            "mount": "West Relief Derrick Walkway (EL +38m)",
            "unit_id": "FL-MAIN",
            "scene_pos": [round(_xy("FL-MAIN", 2.2, 1.4)[0], 2), 8.2, round(_xy("FL-MAIN", 2.2, 1.4)[1], 2)],
            "stream_url": "rtsp://ot-nvr.motiva.local/cam/fl-main-flir",
            "video_url": "/media/cam-flare-ir.mp4",
            "poster_url": "/media/cam-flare-ir.jpg",
            "render_mode": "flir_flare",
            "alarm": flare_mscfh >= 60.0 or plume_ppm >= 15.0,
            "alarm_reason": "Elevated Relief Flaring / Plume" if flare_mscfh >= 60.0 else "",
            "primary_metric": f"{flare_mscfh:.0f} MSCFH · {plume_ppm:.1f} ppm",
            "flir_range": ["80°F", f"{float((live_units.get('FL-MAIN') or {}).get('temp_f', 520.0)):.0f}°F"],
            "hud_strip": f"FLARE {flare_mscfh:.0f} MSCFH · PLUME {plume_ppm:.1f} ppm · WIND {(live_state.get('weather') or {}).get('active_wind_mph', 10.0)} mph @ {(live_state.get('weather') or {}).get('active_wind_dir_deg', 155.0)}°",
            "telemetry": {
                "flare_mscfh": flare_mscfh,
                "flare_temp_f": (live_units.get("FL-MAIN") or {}).get("temp_f", 520.0),
                "plume_max_ppm": plume_ppm,
                "plume_extent_m": plume.get("plume_extent_m", 0),
                "wind_mph": (live_state.get("weather") or {}).get("active_wind_mph", 10.0),
                "wind_dir_deg": (live_state.get("weather") or {}).get("active_wind_dir_deg", 155.0),
            },
        },
        {
            "id": "CAM-CRUDE-WALK",
            "name": "North Crude Tank Farm Catwalk PTZ",
            "kind": "camera_cctv",
            "mount": f"Tank OSM #{top_crude['osm_id']} Spiral Stair Walkway" if top_crude else "North Crude Walkway",
            "unit_id": "TF-CRUDE",
            "scene_pos": [crude_cam_xy[0], 4.4, crude_cam_xy[1]],
            "stream_url": "rtsp://ot-nvr.motiva.local/cam/north-crude-ptz01",
            "video_url": "/media/cam-crude-walk.mp4",
            "poster_url": "/media/cam-crude-walk.jpg",
            "render_mode": "cctv_tank_walkway",
            "alarm": crude_z.get("alarm") in ("HH_ULLAGE", "LL_SUCTION") or float(crude_z.get("net_flow_bpcd", 0)) > 120000,
            "alarm_reason": "Rapid Ullage Rise / HH Approach" if float(crude_z.get("net_flow_bpcd", 0)) > 120000 else "",
            "primary_metric": f"Fill {crude_z.get('fill_pct', 58)}% · {crude_z.get('net_flow_bpcd', 0):+.0f} BPCD",
            "hud_strip": f"CRUDE ZONE {crude_z.get('fill_pct', 58)}% ({crude_z.get('volume_mmbbl', 3.5)} MMBBL) · NET {crude_z.get('net_flow_bpcd', 0):+,.0f} BPCD · HEAD {util.get('max_tank_hydro_psi', 18.0)} PSI",
            "telemetry": {
                "zone_fill_pct": crude_z.get("fill_pct", 58.0),
                "zone_mmbbl": crude_z.get("volume_mmbbl", 3.5),
                "net_flow_bpcd": crude_z.get("net_flow_bpcd", 0.0),
                "hours_to_hh_90": crude_z.get("hours_to_hh_90"),
                "max_hydro_psi": util.get("max_tank_hydro_psi", 18.0),
            },
        },
        {
            "id": "CAM-VPS5-HEATER",
            "name": "VPS-5 Radiant Firebox IR Thermogram",
            "kind": "camera_flir",
            "mount": "VPS-5 Mega-CDU Heater Peep-Door #3",
            "unit_id": "VPS-5",
            "scene_pos": [round(_xy("VPS-5", 2.0, 0.5)[0], 2), 6.2, round(_xy("VPS-5", 2.0, 0.5)[1], 2)],
            "stream_url": "rtsp://ot-nvr.motiva.local/cam/vps5-firebox-ir",
            "video_url": "/media/cam-vps5-heater.mp4",
            "poster_url": "/media/cam-vps5-heater.jpg",
            "render_mode": "flir_heater",
            "alarm": bool(heater.get("coking_alarm")) or ("VPS-5" in offline),
            "alarm_reason": "Tube-Skin Coking Risk" if heater.get("coking_alarm") else ("Turnaround Cooldown" if "VPS-5" in offline else ""),
            "primary_metric": f"Skin {tube_skin_f:.0f}°F · {heater.get('duty_mw', 0):.0f} MW",
            "flir_range": ["80°F", f"{tube_skin_f:.0f}°F"],
            "hud_strip": f"COIL {heater.get('coil_out_f', 684.0)}°F · SKIN {tube_skin_f:.0f}°F · DUTY {heater.get('duty_mw', 0):.1f} MW · FOUL {(live_state.get('calibration') or {}).get('hx_fouling_factor', 0.08)}",
            "telemetry": {
                "online": heater.get("online", True),
                "coil_out_f": heater.get("coil_out_f", 684.0),
                "tube_skin_f": tube_skin_f,
                "duty_mw": heater.get("duty_mw", 0.0),
                "thermal_eff": heater.get("thermal_eff", 0.85),
                "fouling_factor": (live_state.get("calibration") or {}).get("hx_fouling_factor", 0.08),
            },
        },
        {
            "id": "CAM-PAD1-RACK",
            "name": "PAD-1 Custody Transfer & Export Rack",
            "kind": "camera_cctv",
            "mount": "South Export Manifold Gantry",
            "unit_id": "PAD-1",
            "scene_pos": [round(_xy("PAD-1", 2.4, -0.8)[0], 2), 4.0, round(_xy("PAD-1", 2.4, -0.8)[1], 2)],
            "stream_url": "rtsp://ot-nvr.motiva.local/cam/pad1-export-gantry",
            "video_url": "/media/cam-pad1-rack.mp4",
            "poster_url": "/media/cam-pad1-rack.jpg",
            "render_mode": "cctv_manifold",
            "alarm": ("PAD-1" in offline) or export_z.get("alarm") != "OK",
            "alarm_reason": "Export Manifold Isolated" if "PAD-1" in offline else "",
            "primary_metric": f"Export {util.get('export_actual_bpcd', 0):,.0f} BPCD",
            "hud_strip": f"EXPORT {util.get('export_actual_bpcd', 0):,.0f} BPCD · SOUTH TANK FARM {export_z.get('fill_pct', 58.0)}%",
            "telemetry": {
                "export_bpcd": util.get("export_actual_bpcd", 0.0),
                "export_fill_pct": export_z.get("fill_pct", 58.0),
                "hours_to_hh_90": export_z.get("hours_to_hh_90"),
                "hours_to_ll_15": export_z.get("hours_to_ll_15"),
            },
        },
        {
            "id": "SNS-H2S-FENCE",
            "name": "Downwind Fence-Line H₂S / SO₂ Sniffer",
            "kind": "sensor_gas",
            "mount": "West Perimeter Fence Post #14 (IIoT LoRaWAN)",
            "unit_id": "FL-MAIN",
            "scene_pos": [round(_xy("FL-MAIN", -6.5, -5.0)[0], 2), 2.8, round(_xy("FL-MAIN", -6.5, -5.0)[1], 2)],
            "stream_url": "mqtt://iiot-gw.motiva.local/fence/h2s-14",
            "render_mode": "sensor_waveform",
            "alarm": fence_h2s_ppm >= 10.0,
            "alarm_reason": "OSHA PEL Alert (>= 10 ppm)" if fence_h2s_ppm >= 10.0 else "",
            "primary_metric": f"H₂S {fence_h2s_ppm} ppm",
            "telemetry": {
                "h2s_ppm": fence_h2s_ppm,
                "plume_max_ppm": plume_ppm,
                "wind_mph": (live_state.get("weather") or {}).get("active_wind_mph", 10.0),
            },
        },
        {
            "id": "SNS-VIB-PUMP",
            "name": "Main Crude Charge Pump Vibration Node",
            "kind": "sensor_vibration",
            "mount": "TF-CRUDE → VPS Spine Pump P-101A Bearing",
            "unit_id": "TF-CRUDE",
            "scene_pos": [round(_xy("VPS-4", -3.0, -5.5)[0], 2), 3.0, round(_xy("VPS-4", -3.0, -5.5)[1], 2)],
            "stream_url": "opc.tcp://iiot-gw.motiva.local/vib/p101a",
            "render_mode": "sensor_waveform",
            "alarm": pump_vib_mms >= 5.5,
            "alarm_reason": "High RMS Bearing Vibration" if pump_vib_mms >= 5.5 else "",
            "primary_metric": f"{pump_vib_mms} mm/s RMS",
            "telemetry": {
                "rms_mm_s": pump_vib_mms,
                "trunk_velocity_m_s": trunk_vel,
                "trunk_dp_bar": trunk_crude.get("dp_bar", 0.0),
                "trunk_mdot_kg_s": trunk_crude.get("mdot_kg_s", 0.0),
            },
        },
    ]

    active_alarms = [f["id"] for f in feeds if f["alarm"]]
    return {
        "count": len(feeds),
        "active_alarm_feeds": active_alarms,
        "recommended_cue_feed": active_alarms[0] if active_alarms else "CAM-FLARE-IR",
        "feeds": feeds,
    }
