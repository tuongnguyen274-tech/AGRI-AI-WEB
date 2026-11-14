"""AGRI-AI Stage 1 MQTT ESP32 simulator (telemetry only; no actuator commands).

Install: py -m pip install 'paho-mqtt>=2,<3'
Run:     py esp32_simulator.py --scenario normal --interval 5
Uses individually provisioned MQTT username and password requested interactively.
This does NOT pair a device or insert records into PostgreSQL on its own.
"""
import argparse
import getpass
import json
import math
import random
import time
import uuid
from datetime import datetime, timezone

import paho.mqtt.client as mqtt


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def make_metrics(scenario, rng):
    temp = round(rng.uniform(25.5, 29.5), 2)
    rh = round(rng.uniform(60, 77), 2)
    soil = round(rng.uniform(45, 70), 2)
    light = round(rng.uniform(3500, 14000), 2)
    soil_temp = round(temp - rng.uniform(1, 3), 2)
    mq_raw = rng.randint(900, 1800)
    if scenario == "warning":
        temp, soil = 32.0, 28.0
    elif scenario == "critical":
        temp, soil, rh = 38.0, 9.0, 88.0
    metrics = {
        "air_temp_c": {"value": temp, "unit": "C", "quality": "OK"},
        "rh_pct": {"value": rh, "unit": "%", "quality": "OK"},
        "soil_moisture_pct": {"value": soil, "unit": "%", "quality": "OK"},
        "light_lux": {"value": light, "unit": "lux", "quality": "OK"},
        "soil_temp_c": {"value": soil_temp, "unit": "C", "quality": "OK"},
        "mq135_raw": {"value": mq_raw, "unit": "ADC", "quality": "OK"},
    }
    if scenario == "invalid":
        metrics["air_temp_c"] = {"value": None, "unit": "C", "quality": "INVALID"}
        metrics["soil_moisture_pct"] = {"value": None, "unit": "%", "quality": "MISSING"}
    return metrics


def main():
    parser = argparse.ArgumentParser(description="AGRI-AI simulated ESP32 MQTT telemetry")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=1883)
    parser.add_argument("--username", default="agri_sim_001")
    parser.add_argument("--device-id", default="ESP32-SIM-001")
    parser.add_argument("--zones", type=int, default=2)
    parser.add_argument("--plots-per-zone", type=int, default=2)
    parser.add_argument("--interval", type=float, default=5)
    parser.add_argument("--count", type=int, default=0, help="Cycles; 0 = until Ctrl+C")
    parser.add_argument("--scenario", choices=["normal", "warning", "critical", "invalid", "disconnected"], default="normal")
    args = parser.parse_args()
    if args.zones < 1 or args.plots_per_zone < 1 or args.interval <= 0 or args.count < 0:
        parser.error("zones and plots-per-zone must be >= 1, interval > 0, count >= 0")
    if not args.device_id or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for c in args.device_id):
        parser.error("device-id must contain only letters, numbers, underscore, hyphen")
    password = getpass.getpass("MQTT password (hidden): ")
    rng = random.Random()
    run_id = uuid.uuid4().hex[:12]
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"agri-sim-{run_id}")
    client.username_pw_set(args.username, password)
    client.reconnect_delay_set(min_delay=1, max_delay=30)
    client.connect(args.host, args.port, keepalive=30)
    client.loop_start()
    topic = f"agri/v1/devices/{args.device_id}/telemetry"
    print(f"Publishing SIMULATED telemetry to {topic}; Ctrl+C to stop")
    seq = 0
    try:
        cycle = 0
        while args.count == 0 or cycle < args.count:
            cycle += 1
            if args.scenario == "disconnected":
                print("DISCONNECTED simulation: publishing paused; subscriber should observe stale readings")
                time.sleep(args.interval)
                continue
            for zone_no in range(1, args.zones + 1):
                for plot_no in range(1, args.plots_per_zone + 1):
                    seq += 1
                    msg = {
                        "schema": 1,
                        "message_id": f"{run_id}-{seq}",
                        "device_id": args.device_id,
                        "timestamp": utc_now(),
                        "sequence": seq,
                        "simulated": True,
                        "zone_id": f"zone-{zone_no}",
                        "plot_id": f"plot-{plot_no}",
                        "metrics": make_metrics(args.scenario, rng),
                    }
                    payload = json.dumps(msg, separators=(",", ":"), allow_nan=False)
                    result = client.publish(topic, payload, qos=1, retain=False)
                    result.wait_for_publish(timeout=10)
                    if result.rc != mqtt.MQTT_ERR_SUCCESS or not result.is_published():
                        raise RuntimeError(f"MQTT publish failed: {result.rc}")
                    print(f"PUBLISHED {msg['message_id']} {msg['zone_id']}/{msg['plot_id']} simulated=true scenario={args.scenario}")
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("Stopped simulator")
    finally:
        client.disconnect()
        client.loop_stop()


if __name__ == "__main__":
    main()
