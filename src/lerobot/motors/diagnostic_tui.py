"""Curses-based motor diagnostic TUI for SO-100/101 arms.

Four tabbed screens:
  [1] BUS   — Electrical health (broadcast ping, voltage, temp, current)
  [2] MECH  — Mechanical responsiveness (torque test per joint)
  [3] CALIB — Calibration validation (EEPROM vs disk, live gauges)
  [4] PAIR  — Leader ↔ Follower comparison (dual-bus position deltas)
"""

import curses
import json
import time
from datetime import datetime
from pathlib import Path

from .feetech import FeetechMotorsBus, OperatingMode

MAX_POS = 4095

# Log file handle — set by run_diagnostic_tui when --log is used
_log_file = None


def _log(event: str, data: dict) -> None:
    """Append a timestamped JSON line to the log file."""
    if _log_file is None:
        return
    entry = {"t": datetime.now().isoformat(), "event": event, **data}
    _log_file.write(json.dumps(entry) + "\n")
    _log_file.flush()

# Color pair IDs
C_AMBER = 1
C_RED = 2
C_GREEN = 3
C_CYAN = 4

TAB_NAMES = ["BUS", "MECH", "CALIB", "PAIR"]


def safe_addstr(stdscr: curses.window, r: int, c: int, text: str, attr: int = 0) -> None:
    h, w = stdscr.getmaxyx()
    if r >= h or r < 0 or c >= w:
        return
    max_len = max(0, w - c)
    if len(text) > max_len:
        text = text[:max_len]
    if text:
        try:
            stdscr.addstr(r, c, text, attr)
        except curses.error:
            pass


def draw_gauge(stdscr: curses.window, row: int, x: int, w: int,
               pos: int, lo: int = 0, hi: int = MAX_POS,
               color: int = C_AMBER) -> None:
    """Draw a position gauge bar. pos/lo/hi are raw tick values in [0, MAX_POS]."""
    h_scr, w_scr = stdscr.getmaxyx()
    if row >= h_scr or row < 0:
        return
    for i in range(w):
        if x + i >= w_scr:
            break
        frac = i / max(w - 1, 1)
        tick = int(frac * MAX_POS)
        pos_i = max(0, min(w - 1, round(pos / MAX_POS * (w - 1))))
        in_range = lo <= tick <= hi
        try:
            if abs(i - pos_i) <= 1:
                stdscr.addstr(row, x + i, "█",
                              curses.color_pair(color) | curses.A_BOLD)
            elif in_range:
                stdscr.addstr(row, x + i, "━", curses.color_pair(color))
            else:
                stdscr.addstr(row, x + i, "░", curses.A_DIM)
        except curses.error:
            pass


def _read_safe(bus: FeetechMotorsBus, reg: str, motor: str, normalize: bool = False):
    """Read a register, returning None on any communication failure."""
    try:
        return bus.read(reg, motor, normalize=normalize)
    except Exception:
        return None


def _read_safe_by_id(bus: FeetechMotorsBus, reg: str, motor_id: int, motor_name: str, normalize: bool = False):
    """Read a register by temporarily using motor name, returning None on failure."""
    try:
        return bus.read(reg, motor_name, normalize=normalize)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Screen 1: BUS — Electrical Health
# ---------------------------------------------------------------------------

def _scan_bus(bus: FeetechMotorsBus) -> dict[int, int] | None:
    """Run broadcast_ping, return {id: model} or None."""
    try:
        return bus.broadcast_ping(num_retry=2)
    except Exception:
        return None


def _poll_motor(bus: FeetechMotorsBus, name: str) -> dict:
    """Read electrical telemetry for one motor. Returns dict with values or None."""
    return {
        "voltage": _read_safe(bus, "Present_Voltage", name),
        "temp": _read_safe(bus, "Present_Temperature", name),
        "current": _read_safe(bus, "Present_Current", name),
        "position": _read_safe(bus, "Present_Position", name),
        "velocity": _read_safe(bus, "Present_Velocity", name),
        "load": _read_safe(bus, "Present_Load", name),
        "status": _read_safe(bus, "Status", name),
        "moving": _read_safe(bus, "Moving", name),
    }


def _read_firmware(bus: FeetechMotorsBus, motor_ids: list[int]) -> dict[int, str]:
    """Read firmware versions, return {id: version_str}."""
    try:
        return bus._read_firmware_version(motor_ids)
    except Exception:
        return {}


def draw_bus_screen(stdscr: curses.window, bus: FeetechMotorsBus,
                    state: dict) -> None:
    """Render Screen 1: BUS electrical health."""
    h, w = stdscr.getmaxyx()
    row = 3

    expected_ids = {m.id: name for name, m in bus.motors.items()}

    # Run scan if needed
    if state.get("needs_scan", True):
        state["ping_result"] = _scan_bus(bus)
        state["needs_scan"] = False
        resp = list((state["ping_result"] or {}).keys())
        state["firmware"] = _read_firmware(bus, resp)
        _log("bus_scan", {
            "responding": resp,
            "expected": list(expected_ids.keys()),
            "firmware": state["firmware"],
        })

    ping = state.get("ping_result")
    firmware = state.get("firmware", {})
    responding_ids = set((ping or {}).keys())

    # Header
    safe_addstr(stdscr, row, 3, "Motor ID  Name              Status     Volt   Temp   Curr   Pos    FW",
                curses.A_DIM)
    row += 1
    safe_addstr(stdscr, row, 3, "─" * min(72, w - 6), curses.A_DIM)
    row += 1

    # Per expected motor
    for motor_id, motor_name in sorted(expected_ids.items()):
        if row >= h - 3:
            break
        if motor_id in responding_ids:
            telemetry = _poll_motor(bus, motor_name)
            volt = telemetry["voltage"]
            temp = telemetry["temp"]
            curr = telemetry["current"]
            pos = telemetry["position"]
            fw = firmware.get(motor_id, "?")

            # Anomaly detection
            volt_warn = volt is not None and (volt < 6 or volt > 8.5)  # typical 7.4V nominal
            temp_warn = temp is not None and temp > 55
            status_ok = volt is not None  # got a reading = responding

            volt_s = f"{volt:>5}" if volt is not None else "  ERR"
            temp_s = f"{temp:>4}°" if temp is not None else " ERR"
            curr_s = f"{curr:>5}" if curr is not None else "  ERR"
            pos_s = f"{pos:>5}" if pos is not None else "  ERR"

            color = C_GREEN
            status_s = "   OK  "
            if volt_warn or temp_warn:
                color = C_AMBER
                status_s = "  WARN "
            if not status_ok:
                color = C_RED
                status_s = " ERROR "

            safe_addstr(stdscr, row, 3, f"  {motor_id:<6}", curses.color_pair(color) | curses.A_BOLD)
            safe_addstr(stdscr, row, 13, f"{motor_name:<18}", curses.color_pair(color))
            safe_addstr(stdscr, row, 31, status_s, curses.color_pair(color) | curses.A_BOLD)
            safe_addstr(stdscr, row, 41, volt_s,
                        curses.color_pair(C_AMBER if volt_warn else 0))
            safe_addstr(stdscr, row, 48, temp_s,
                        curses.color_pair(C_AMBER if temp_warn else 0))
            safe_addstr(stdscr, row, 55, curr_s, curses.A_DIM)
            safe_addstr(stdscr, row, 62, pos_s, curses.A_DIM)
            safe_addstr(stdscr, row, 69, f"{fw:>5}", curses.A_DIM)
        else:
            safe_addstr(stdscr, row, 3, f"  {motor_id:<6}", curses.color_pair(C_RED) | curses.A_BOLD)
            safe_addstr(stdscr, row, 13, f"{motor_name:<18}", curses.color_pair(C_RED))
            safe_addstr(stdscr, row, 31, "MISSING", curses.color_pair(C_RED) | curses.A_BOLD)
        row += 1

    # Unknown IDs on bus
    unknown_ids = responding_ids - set(expected_ids.keys())
    if unknown_ids:
        row += 1
        safe_addstr(stdscr, row, 3, "Unknown IDs on bus:", curses.color_pair(C_AMBER))
        row += 1
        for uid in sorted(unknown_ids):
            if row >= h - 3:
                break
            model = ping.get(uid, "?") if ping else "?"
            safe_addstr(stdscr, row, 5, f"ID {uid}  (model: {model})",
                        curses.color_pair(C_AMBER))
            row += 1

    # Summary
    row = h - 3
    n_ok = len(responding_ids & set(expected_ids.keys()))
    n_total = len(expected_ids)
    summary = f"{n_ok}/{n_total} motors responding"
    color = C_GREEN if n_ok == n_total else (C_AMBER if n_ok > 0 else C_RED)
    safe_addstr(stdscr, row, 3, summary, curses.color_pair(color) | curses.A_BOLD)
    safe_addstr(stdscr, row, 3 + len(summary) + 3, "Polling ~20Hz   [r] rescan",
                curses.A_DIM)


# ---------------------------------------------------------------------------
# Screen 2: MECH — Mechanical Responsiveness
# ---------------------------------------------------------------------------

MECH_TEST_TICKS = 150  # ~13° movement


def draw_mech_screen(stdscr: curses.window, bus: FeetechMotorsBus,
                     state: dict) -> None:
    """Render Screen 2: MECH mechanical test."""
    h, w = stdscr.getmaxyx()
    row = 3

    results = state.get("mech_results", {})
    testing = state.get("mech_testing", False)
    current_motor = state.get("mech_current_motor")
    phase = state.get("mech_phase", "idle")  # idle, confirming, running, done

    motor_names = list(bus.motors.keys())

    if phase == "idle":
        safe_addstr(stdscr, row, 3,
                    "Mechanical responsiveness test",
                    curses.color_pair(C_AMBER) | curses.A_BOLD)
        row += 2
        safe_addstr(stdscr, row, 3,
                    "This will briefly enable torque on each motor, one at a time,",
                    curses.A_DIM)
        row += 1
        safe_addstr(stdscr, row, 3,
                    f"commanding +{MECH_TEST_TICKS} ticks (~13°) and measuring response.",
                    curses.A_DIM)
        row += 2
        safe_addstr(stdscr, row, 3,
                    "Press ENTER to start, or switch tabs to skip.",
                    curses.color_pair(C_CYAN))

    elif phase == "running":
        safe_addstr(stdscr, row, 3,
                    f"Testing: {current_motor}...",
                    curses.color_pair(C_AMBER) | curses.A_BOLD)
        row += 2
        safe_addstr(stdscr, row, 3, "Please keep hands clear of the arm.", curses.A_DIM)

    elif phase == "done":
        safe_addstr(stdscr, row, 3,
                    "Mechanical Test Results",
                    curses.color_pair(C_AMBER) | curses.A_BOLD)
        row += 2
        safe_addstr(stdscr, row, 3,
                    "Motor             Status    Load   Moved  Latency  Return",
                    curses.A_DIM)
        row += 1
        safe_addstr(stdscr, row, 3, "─" * min(62, w - 6), curses.A_DIM)
        row += 1

        for name in motor_names:
            if row >= h - 3:
                break
            r = results.get(name)
            if r is None:
                safe_addstr(stdscr, row, 3, f"{name:<18}", curses.A_DIM)
                safe_addstr(stdscr, row, 21, "SKIPPED", curses.A_DIM)
            elif r.get("error"):
                safe_addstr(stdscr, row, 3, f"{name:<18}", curses.color_pair(C_RED))
                safe_addstr(stdscr, row, 21, f"ERROR: {r['error']}", curses.color_pair(C_RED))
            else:
                reached = r.get("reached", False)
                latency = r.get("latency_ms", 0)
                peak_load = r.get("peak_load", 0)
                moved = r.get("moved", 0)
                returned = r.get("returned", False)

                # Status: OK (reached), STALLED (torque but no move), DEAD (no torque)
                if reached:
                    status, sc = "OK", C_GREEN
                elif abs(peak_load) > 100:
                    status, sc = "STALLED", C_AMBER
                else:
                    status, sc = "DEAD", C_RED

                safe_addstr(stdscr, row, 3, f"{name:<18}", curses.color_pair(sc))
                safe_addstr(stdscr, row, 21, f"{status:<8}",
                            curses.color_pair(sc) | curses.A_BOLD)
                safe_addstr(stdscr, row, 31, f"{peak_load:>5}", curses.A_DIM)
                safe_addstr(stdscr, row, 38, f"{moved:>5}", curses.A_DIM)
                if reached:
                    safe_addstr(stdscr, row, 45, f"{latency:>5.0f}ms", curses.A_DIM)
                else:
                    safe_addstr(stdscr, row, 45, "   n/a", curses.A_DIM)
                safe_addstr(stdscr, row, 54,
                            "YES" if returned else "NO ",
                            curses.color_pair(C_GREEN if returned else C_AMBER))
            row += 1

        row += 1
        safe_addstr(stdscr, row, 3, "Press ENTER to re-run, or switch tabs.",
                    curses.A_DIM)


def _run_mech_test_motor(bus: FeetechMotorsBus, motor_name: str) -> dict:
    """Run mechanical test on a single motor. Returns result dict."""
    result = {}
    try:
        # Read starting position
        start_pos = bus.read("Present_Position", motor_name, normalize=False)
        if start_pos is None:
            return {"error": "cannot read position"}

        # Read EEPROM range limits so we stay within the calibrated range
        pos_min = _read_safe(bus, "Min_Position_Limit", motor_name) or 0
        pos_max = _read_safe(bus, "Max_Position_Limit", motor_name) or MAX_POS

        # Pick a direction that stays within limits
        if start_pos + MECH_TEST_TICKS <= pos_max:
            goal = start_pos + MECH_TEST_TICKS
        elif start_pos - MECH_TEST_TICKS >= pos_min:
            goal = start_pos - MECH_TEST_TICKS
        else:
            # Range is very narrow; move toward the midpoint of the range
            mid = (pos_min + pos_max) // 2
            goal = mid

        # Configure motor for position control
        bus.disable_torque(motor_name)
        bus.write("Operating_Mode", motor_name, OperatingMode.POSITION.value, normalize=False)
        bus.write("Acceleration", motor_name, 254, normalize=False)
        bus.enable_torque(motor_name)
        time.sleep(0.05)
        t0 = time.monotonic()
        bus.write("Goal_Position", motor_name, goal, normalize=False)

        # Poll until reached or timeout, tracking load
        reached = False
        peak_load = 0
        max_pos_seen = start_pos
        min_pos_seen = start_pos
        timeout = 2.0  # seconds
        threshold = 20  # ticks tolerance

        while time.monotonic() - t0 < timeout:
            pos = bus.read("Present_Position", motor_name, normalize=False)
            load = _read_safe(bus, "Present_Load", motor_name)
            if load is not None and abs(load) > abs(peak_load):
                peak_load = load
            if pos is not None:
                max_pos_seen = max(max_pos_seen, pos)
                min_pos_seen = min(min_pos_seen, pos)
                if abs(pos - goal) <= threshold:
                    reached = True
                    break
            time.sleep(0.01)

        latency_ms = (time.monotonic() - t0) * 1000
        moved = max_pos_seen - min_pos_seen

        # Return to original position
        bus.write("Goal_Position", motor_name, start_pos, normalize=False)
        time.sleep(0.5)
        return_pos = bus.read("Present_Position", motor_name, normalize=False)
        returned = return_pos is not None and abs(return_pos - start_pos) <= threshold

        result = {
            "reached": reached,
            "latency_ms": latency_ms,
            "peak_load": peak_load,
            "moved": moved,
            "returned": returned,
        }

    except Exception as e:
        result = {"error": str(e)}
    finally:
        try:
            bus.disable_torque(motor_name)
        except Exception:
            pass

    return result


def run_mech_tests(bus: FeetechMotorsBus, state: dict,
                   responding_ids: set[int]) -> None:
    """Run mechanical tests on all responding motors sequentially."""
    results = {}
    expected_ids = {m.id: name for name, m in bus.motors.items()}

    for motor_id, motor_name in sorted(expected_ids.items()):
        if motor_id not in responding_ids:
            results[motor_name] = None
            continue
        state["mech_current_motor"] = motor_name
        results[motor_name] = _run_mech_test_motor(bus, motor_name)

    state["mech_results"] = results
    state["mech_phase"] = "done"
    state["mech_current_motor"] = None
    _log("mech_results", {"results": results})


# ---------------------------------------------------------------------------
# Screen 3: CALIB — Calibration Validation
# ---------------------------------------------------------------------------

def draw_calib_screen(stdscr: curses.window, bus: FeetechMotorsBus,
                      state: dict, calib_file: Path | None = None) -> None:
    """Render Screen 3: CALIB calibration validation."""
    h, w = stdscr.getmaxyx()
    row = 3
    bar_w = max(20, min(40, w - 45))

    # Read calibration from EEPROM if not cached
    if "eeprom_calib" not in state:
        try:
            state["eeprom_calib"] = bus.read_calibration()
        except Exception:
            state["eeprom_calib"] = {}

    # Load disk calibration if available
    if "disk_calib" not in state and calib_file is not None:
        try:
            with open(calib_file) as f:
                state["disk_calib"] = json.load(f)
        except Exception:
            state["disk_calib"] = None

    eeprom_calib = state.get("eeprom_calib", {})
    disk_calib = state.get("disk_calib")

    if not state.get("_calib_logged") and eeprom_calib:
        _log("calib_eeprom", {
            name: {"offset": c.homing_offset, "min": c.range_min, "max": c.range_max}
            for name, c in eeprom_calib.items()
        })
        state["_calib_logged"] = True

    safe_addstr(stdscr, row, 3,
                "Motor             Offset   Min    Max    Range  Live Pos  Status",
                curses.A_DIM)
    row += 1
    safe_addstr(stdscr, row, 3, "─" * min(70, w - 6), curses.A_DIM)
    row += 1

    for motor_name in bus.motors:
        if row >= h - 6:
            break
        cal = eeprom_calib.get(motor_name)
        if cal is None:
            safe_addstr(stdscr, row, 3, f"{motor_name:<18}", curses.color_pair(C_RED))
            safe_addstr(stdscr, row, 21, "NO CALIBRATION DATA", curses.color_pair(C_RED))
            row += 1
            continue

        offset = cal.homing_offset
        rmin = cal.range_min
        rmax = cal.range_max
        rng = rmax - rmin

        # Read live position
        pos = _read_safe(bus, "Present_Position", motor_name)

        # Anomaly flags
        flags = []
        degenerate = rng < 100
        offset_extreme = abs(offset) > 2000
        pos_outside = pos is not None and (pos < rmin or pos > rmax)

        if degenerate:
            flags.append("NARROW")
        if offset_extreme:
            flags.append("OFFSET!")
        if pos_outside:
            flags.append("OUT_OF_RANGE")

        color = C_GREEN if not flags else (C_AMBER if len(flags) == 1 else C_RED)
        flag_str = " ".join(flags) if flags else "OK"

        safe_addstr(stdscr, row, 3, f"{motor_name:<18}", curses.color_pair(color))
        safe_addstr(stdscr, row, 21, f"{offset:>+5}", curses.A_DIM)
        safe_addstr(stdscr, row, 28, f"{rmin:>5}", curses.A_DIM)
        safe_addstr(stdscr, row, 35, f"{rmax:>5}", curses.A_DIM)
        safe_addstr(stdscr, row, 42, f"{rng:>5}", curses.A_DIM)

        pos_s = f"{pos:>5}" if pos is not None else "  ERR"
        safe_addstr(stdscr, row, 49, pos_s,
                    curses.color_pair(C_AMBER if pos_outside else 0))
        safe_addstr(stdscr, row, 57, flag_str,
                    curses.color_pair(color) | curses.A_BOLD)
        row += 1

        # Draw gauge on next line
        if pos is not None and row < h - 4:
            draw_gauge(stdscr, row, 5, bar_w, pos, rmin, rmax, color)
            # Scale labels
            safe_addstr(stdscr, row, 5 + bar_w + 2,
                        f"{rmin}─{rmax}", curses.A_DIM)
            row += 1

        row += 1

    # Disk comparison
    if disk_calib is not None:
        row += 1
        if row < h - 3:
            safe_addstr(stdscr, row, 3, "EEPROM vs Disk Comparison:",
                        curses.color_pair(C_CYAN) | curses.A_BOLD)
            row += 1
            for motor_name in bus.motors:
                if row >= h - 2:
                    break
                cal = eeprom_calib.get(motor_name)
                dcal = disk_calib.get(motor_name)
                if cal is None or dcal is None:
                    safe_addstr(stdscr, row, 5, f"{motor_name}: missing data",
                                curses.color_pair(C_RED))
                else:
                    # Compare fields
                    d_offset = dcal.get("homing_offset", dcal.get("Homing_Offset"))
                    d_rmin = dcal.get("range_min", dcal.get("Min_Position_Limit"))
                    d_rmax = dcal.get("range_max", dcal.get("Max_Position_Limit"))
                    match = (d_offset == cal.homing_offset and
                             d_rmin == cal.range_min and
                             d_rmax == cal.range_max)
                    if match:
                        safe_addstr(stdscr, row, 5, f"{motor_name}: MATCH",
                                    curses.color_pair(C_GREEN))
                    else:
                        safe_addstr(stdscr, row, 5,
                                    f"{motor_name}: MISMATCH  "
                                    f"disk=({d_offset},{d_rmin},{d_rmax}) "
                                    f"eeprom=({cal.homing_offset},{cal.range_min},{cal.range_max})",
                                    curses.color_pair(C_RED))
                row += 1


# ---------------------------------------------------------------------------
# Screen 4: PAIR — Leader ↔ Follower Comparison
# ---------------------------------------------------------------------------

def draw_pair_screen(stdscr: curses.window, bus: FeetechMotorsBus,
                     compare_bus: FeetechMotorsBus | None,
                     state: dict) -> None:
    """Render Screen 4: PAIR leader/follower comparison."""
    h, w = stdscr.getmaxyx()
    row = 3
    bar_w = max(20, min(40, w - 50))

    if compare_bus is None:
        safe_addstr(stdscr, row, 3,
                    "No --compare-port specified. This screen requires two buses.",
                    curses.color_pair(C_AMBER))
        row += 2
        safe_addstr(stdscr, row, 3,
                    "Usage: lerobot-diagnose --port=... --compare-port=...",
                    curses.A_DIM)
        return

    safe_addstr(stdscr, row, 3,
                "Motor             Primary   Compare   Delta   Status",
                curses.A_DIM)
    row += 1
    safe_addstr(stdscr, row, 3, "─" * min(60, w - 6), curses.A_DIM)
    row += 1

    for motor_name in bus.motors:
        if row >= h - 5:
            break

        pos_a = _read_safe(bus, "Present_Position", motor_name)
        # compare_bus may have same motor names
        pos_b = _read_safe(compare_bus, "Present_Position", motor_name)

        if pos_a is None and pos_b is None:
            safe_addstr(stdscr, row, 3, f"{motor_name:<18}", curses.color_pair(C_RED))
            safe_addstr(stdscr, row, 21, "BOTH OFFLINE", curses.color_pair(C_RED))
            row += 1
            continue

        pos_a_s = f"{pos_a:>5}" if pos_a is not None else "  ERR"
        pos_b_s = f"{pos_b:>5}" if pos_b is not None else "  ERR"

        if pos_a is not None and pos_b is not None:
            delta = abs(pos_a - pos_b)
            if delta < 20:
                status = "MATCHED"
                color = C_GREEN
            elif delta < 100:
                status = "DRIFT"
                color = C_AMBER
            else:
                status = "MISMATCH"
                color = C_RED
            delta_s = f"{delta:>5}"
        else:
            delta_s = "    ?"
            status = "PARTIAL"
            color = C_AMBER

        safe_addstr(stdscr, row, 3, f"{motor_name:<18}", curses.color_pair(color))
        safe_addstr(stdscr, row, 21, pos_a_s, curses.A_DIM)
        safe_addstr(stdscr, row, 31, pos_b_s, curses.A_DIM)
        safe_addstr(stdscr, row, 41, delta_s,
                    curses.color_pair(color) | curses.A_BOLD)
        safe_addstr(stdscr, row, 49, status,
                    curses.color_pair(color) | curses.A_BOLD)
        row += 1

        # Dual gauge
        if row < h - 4:
            if pos_a is not None:
                draw_gauge(stdscr, row, 5, bar_w, pos_a, color=C_AMBER)
            safe_addstr(stdscr, row, 5 + bar_w + 1, "A", curses.A_DIM)
            row += 1
        if row < h - 4:
            if pos_b is not None:
                draw_gauge(stdscr, row, 5, bar_w, pos_b, color=C_CYAN)
            safe_addstr(stdscr, row, 5 + bar_w + 1, "B", curses.A_DIM)
            row += 1
        row += 1


# ---------------------------------------------------------------------------
# Tab bar + main loop
# ---------------------------------------------------------------------------

def draw_tab_bar(stdscr: curses.window, active: int,
                 has_compare: bool) -> None:
    """Draw the tab bar at the top of the screen."""
    h, w = stdscr.getmaxyx()
    row = 0
    col = 2

    for i, name in enumerate(TAB_NAMES):
        label = f" {i + 1}:{name} "
        if i == 3 and not has_compare:
            # Dim the PAIR tab when no compare bus
            attr = curses.A_DIM
        elif i == active:
            attr = curses.color_pair(C_AMBER) | curses.A_BOLD | curses.A_REVERSE
        else:
            attr = curses.A_DIM
        safe_addstr(stdscr, row, col, label, attr)
        col += len(label) + 1

    # Right-aligned help
    help_str = "[q] quit  [r] refresh  [1-4] tabs"
    safe_addstr(stdscr, row, w - len(help_str) - 2, help_str, curses.A_DIM)

    # Separator
    safe_addstr(stdscr, 1, 2, "━" * (w - 4), curses.color_pair(C_RED))


def run_diagnostic_tui(
    bus: FeetechMotorsBus,
    compare_bus: FeetechMotorsBus | None = None,
    calib_file: Path | None = None,
    log_path: Path | None = None,
) -> None:
    """Main entry point: launch the diagnostic TUI."""
    global _log_file
    if log_path is not None:
        _log_file = open(log_path, "a")
        _log("session_start", {"port": bus.port})

    def run(stdscr: curses.window) -> None:
        curses.curs_set(0)
        stdscr.nodelay(True)
        stdscr.timeout(50)
        curses.start_color()
        curses.use_default_colors()
        curses.init_pair(C_AMBER, curses.COLOR_YELLOW, -1)
        curses.init_pair(C_RED, curses.COLOR_RED, -1)
        curses.init_pair(C_GREEN, curses.COLOR_GREEN, -1)
        curses.init_pair(C_CYAN, curses.COLOR_CYAN, -1)

        active_tab = 0  # 0=BUS, 1=MECH, 2=CALIB, 3=PAIR
        has_compare = compare_bus is not None

        # Per-screen state dicts
        bus_state: dict = {"needs_scan": True}
        mech_state: dict = {"mech_phase": "idle"}
        calib_state: dict = {}
        pair_state: dict = {}
        disconnected = False

        while True:
            stdscr.erase()
            h, w = stdscr.getmaxyx()

            if disconnected:
                safe_addstr(stdscr, h // 2, (w - 20) // 2,
                            "BUS DISCONNECTED",
                            curses.color_pair(C_RED) | curses.A_BOLD)
                safe_addstr(stdscr, h // 2 + 2, (w - 30) // 2,
                            "Press [r] to retry connection",
                            curses.A_DIM)
                stdscr.refresh()
                key = stdscr.getch()
                if key == ord('q'):
                    return
                if key == ord('r'):
                    try:
                        if not bus.is_connected:
                            bus._connect(handshake=False)
                        disconnected = False
                        bus_state["needs_scan"] = True
                    except Exception:
                        pass
                continue

            # Draw tab bar
            draw_tab_bar(stdscr, active_tab, has_compare)

            # Draw active screen
            try:
                if active_tab == 0:
                    draw_bus_screen(stdscr, bus, bus_state)
                elif active_tab == 1:
                    draw_mech_screen(stdscr, bus, mech_state)
                elif active_tab == 2:
                    draw_calib_screen(stdscr, bus, calib_state, calib_file)
                elif active_tab == 3:
                    draw_pair_screen(stdscr, bus, compare_bus, pair_state)
            except (OSError, ConnectionError):
                disconnected = True
                continue

            stdscr.refresh()

            # Handle input
            key = stdscr.getch()
            if key == ord('q'):
                return
            elif key == ord('1'):
                active_tab = 0
            elif key == ord('2'):
                active_tab = 1
            elif key == ord('3'):
                active_tab = 2
            elif key == ord('4') and has_compare:
                active_tab = 3
            elif key == ord('4') and not has_compare:
                # Allow switching but show the "no compare port" message
                active_tab = 3
            elif key == ord('r'):
                # Refresh / rescan
                bus_state["needs_scan"] = True
                calib_state.pop("eeprom_calib", None)
                calib_state.pop("disk_calib", None)
                if active_tab == 1:
                    mech_state["mech_phase"] = "idle"
            elif key in (curses.KEY_ENTER, 10, 13):
                if active_tab == 1:
                    phase = mech_state.get("mech_phase", "idle")
                    if phase in ("idle", "done"):
                        mech_state["mech_phase"] = "running"
                        # Get responding IDs
                        ping = bus_state.get("ping_result")
                        if ping is None:
                            ping = _scan_bus(bus) or {}
                        responding = set(ping.keys())
                        # Run tests (blocking but renders status after)
                        run_mech_tests(bus, mech_state, responding)

    try:
        curses.wrapper(run)
    finally:
        if _log_file is not None:
            _log("session_end", {})
            _log_file.close()
            _log_file = None
