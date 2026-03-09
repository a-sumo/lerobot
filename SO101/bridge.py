#!/usr/bin/env python3
"""Bidirectional WebSocket bridge for SO-101 throw & catch.

Modes:
  - READ:  Reads real arm positions at 30Hz, broadcasts to sim (digital twin)
  - WRITE: Accepts commands from sim to move the real arm to target poses

Usage:
    python bridge.py --port /dev/tty.usbmodem1234
    python bridge.py --dry-run
"""

import argparse
import asyncio
import glob
import json
import math
import time

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from contextlib import asynccontextmanager

# ---------------------------------------------------------------------------
# Motor config
# ---------------------------------------------------------------------------

MOTOR_NAMES = ["shoulder_pan", "shoulder_lift", "elbow_flex", "wrist_flex", "wrist_roll", "gripper"]
MOTOR_IDS = {
    "shoulder_pan": 1, "shoulder_lift": 2, "elbow_flex": 3,
    "wrist_flex": 4, "wrist_roll": 5, "gripper": 6,
}

# URDF joint limits in radians (from so101_new_calib.urdf)
URDF_LIMITS_RAD = {
    "shoulder_pan": (-1.91986, 1.91986),
    "shoulder_lift": (-1.74533, 1.74533),
    "elbow_flex": (-1.69, 1.69),
    "wrist_flex": (-1.65806, 1.65806),
    "wrist_roll": (-2.74385, 2.84121),
    "gripper": (-0.174533, 1.74533),
}

# URDF center offsets (non-zero for asymmetric limits like wrist_roll)
URDF_CENTER_DEG = {
    name: math.degrees((lo + hi) / 2) for name, (lo, hi) in URDF_LIMITS_RAD.items()
}

# ---------------------------------------------------------------------------
# Hardware
# ---------------------------------------------------------------------------

bus = None
dry_run = False
joints_deg = {name: 0.0 for name in MOTOR_NAMES}
read_loop_task = None


def find_port() -> str | None:
    for pattern in ["/dev/tty.usbmodem*", "/dev/tty.wchusbserial*", "/dev/ttyUSB*", "/dev/ttyACM*"]:
        matches = glob.glob(pattern)
        if matches:
            return matches[0]
    return None


def connect_hardware(port: str):
    global bus
    from lerobot.motors import Motor, MotorNormMode
    from lerobot.motors.feetech import FeetechMotorsBus

    motors = {
        name: Motor(mid, "sts3215", MotorNormMode.DEGREES)
        for name, mid in MOTOR_IDS.items()
    }
    motors["gripper"] = Motor(6, "sts3215", MotorNormMode.RANGE_0_100)
    bus = FeetechMotorsBus(port=port, motors=motors)
    bus.connect()

    # Load calibration from motor EEPROM (homing_offset, range_min, range_max)
    calibration = bus.read_calibration()
    bus.calibration = calibration
    for name, cal in calibration.items():
        print(f"[bridge]   {name}: offset={cal.homing_offset} range=[{cal.range_min}, {cal.range_max}]")

    print(f"[bridge] Connected to {port}, calibration loaded from EEPROM")
    read_hardware()
    print(f"[bridge] Current positions (deg): { {k: round(v,1) for k,v in joints_deg.items()} }")


def read_hardware():
    """Read motor positions using calibrated normalization → URDF degrees."""
    global joints_deg
    if not bus:
        return
    vals = bus.sync_read("Present_Position")  # normalize=True, uses EEPROM calibration
    for name in MOTOR_NAMES:
        if name not in vals:
            continue
        if name == "gripper":
            # vals[name] is [0, 100] percentage; map to URDF degrees
            lo, hi = URDF_LIMITS_RAD["gripper"]
            joints_deg[name] = math.degrees(lo + (vals[name] / 100) * (hi - lo))
        else:
            # vals[name] is degrees from calibrated center; add URDF center offset
            joints_deg[name] = vals[name] + URDF_CENTER_DEG[name]


def write_hardware(target_deg: dict[str, float]):
    """Write URDF degrees → calibrated motor positions."""
    if not bus:
        return
    goal = {}
    for name, deg in target_deg.items():
        if name not in MOTOR_NAMES:
            continue
        if name == "gripper":
            # Convert URDF degrees to [0, 100] normalized percentage
            lo, hi = URDF_LIMITS_RAD["gripper"]
            rad = math.radians(deg)
            t = (rad - lo) / (hi - lo)
            goal[name] = max(0.0, min(100.0, t * 100))
        else:
            # Convert URDF degrees to degrees from calibrated center
            goal[name] = deg - URDF_CENTER_DEG[name]
    bus.sync_write("Goal_Position", goal)  # normalize=True, uses EEPROM calibration


# ---------------------------------------------------------------------------
# FastAPI
# ---------------------------------------------------------------------------

ws_clients: set = set()


async def read_broadcast_loop():
    global ws_clients
    """Read real positions at 30Hz and broadcast to all WebSocket clients."""
    loop = asyncio.get_event_loop()
    print("[bridge] Broadcast loop started", flush=True)
    while True:
        try:
            if not dry_run and bus:
                await loop.run_in_executor(None, read_hardware)

            if ws_clients:
                joints_rad = {k: math.radians(v) for k, v in joints_deg.items()}
                msg = json.dumps({"event": "arm_state", "joints_rad": joints_rad, "t": time.time()})

                dead = set()
                for ws in ws_clients:
                    try:
                        await ws.send_text(msg)
                    except Exception:
                        dead.add(ws)
                ws_clients -= dead
        except Exception as e:
            print(f"[bridge] Broadcast error: {e}", flush=True)

        await asyncio.sleep(1.0 / 30)  # 30Hz


@asynccontextmanager
async def lifespan(app):
    global read_loop_task
    read_loop_task = asyncio.create_task(read_broadcast_loop())
    yield
    read_loop_task.cancel()
    if bus:
        print("[bridge] Disabling torque...")
        bus.disable_torque()
        bus.disconnect()


app = FastAPI(lifespan=lifespan)


@app.get("/health")
async def health():
    return {"status": "ok", "dry_run": dry_run, "joints_deg": joints_deg}


@app.post("/command")
async def command(body: dict):
    """Send arm to a target pose. Body: { joints_rad: {name: rad}, torque: bool }"""
    if body.get("torque") is True and bus:
        bus.enable_torque()
    elif body.get("torque") is False and bus:
        bus.disable_torque()

    if "joints_rad" in body and not dry_run:
        target = {k: math.degrees(v) for k, v in body["joints_rad"].items()}
        write_hardware(target)
        return {"status": "moving", "target_deg": target}

    return {"status": "ok"}


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await ws.accept()
    ws_clients.add(ws)
    print(f"[bridge] Client connected ({len(ws_clients)} total)")

    try:
        while True:
            data = await ws.receive_text()
            msg = json.loads(data)

            if msg.get("event") == "command" and not dry_run:
                loop = asyncio.get_event_loop()
                # Move arm to target pose
                if "joints_rad" in msg:
                    target = {k: math.degrees(v) for k, v in msg["joints_rad"].items()}
                    await loop.run_in_executor(None, write_hardware, target)

                if msg.get("torque") is True and bus:
                    await loop.run_in_executor(None, bus.enable_torque)
                elif msg.get("torque") is False and bus:
                    await loop.run_in_executor(None, bus.disable_torque)

            elif msg.get("event") == "ping":
                await ws.send_json({"event": "pong"})

    except WebSocketDisconnect:
        pass
    except Exception as e:
        print(f"[bridge] WS error: {e}")
    finally:
        ws_clients.discard(ws)
        print(f"[bridge] Client disconnected ({len(ws_clients)} total)")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    global dry_run

    parser = argparse.ArgumentParser(description="SO-101 throw-catch bridge (bidirectional)")
    parser.add_argument("--port", type=str, default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--host", type=str, default="0.0.0.0")
    parser.add_argument("--ws-port", type=int, default=8097)
    args = parser.parse_args()
    dry_run = args.dry_run

    if not dry_run:
        port = args.port or find_port()
        if not port:
            print("[bridge] No serial port found. Use --port or --dry-run")
            return
        connect_hardware(port)
        bus.enable_torque()
        print("[bridge] Torque enabled")
    else:
        print("[bridge] DRY RUN mode")

    print(f"[bridge] Serving on {args.host}:{args.ws_port}")
    uvicorn.run(app, host=args.host, port=args.ws_port, log_level="warning")


if __name__ == "__main__":
    main()
