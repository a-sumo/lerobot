# lerobot-diagnose

A terminal-based diagnostic tool for SO-100/101 motor buses. It connects with `handshake=False` so it won't crash on missing motors, which is the whole point: finding out what's wrong before you try to teleoperate.

## Usage

```bash
lerobot-diagnose --port=/dev/tty.usbmodem58760431551
```

Optional flags:

| Flag | Description |
| ---- | ----------- |
| `--port` | Serial port for the primary bus (required) |
| `--compare-port` | Second serial port for leader/follower comparison (Screen 4) |
| `--calib-file` | Path to a calibration JSON file for EEPROM vs disk comparison (Screen 3) |
| `--log` | Write JSONL diagnostic log to a file (default: `/tmp/lerobot-diagnose.jsonl`) |

## Screens

Switch between screens with keys `1`-`4`.

### Screen 1: BUS (Electrical Health)

The default landing screen. Runs `broadcast_ping()` to discover which motor IDs respond, then polls each responding motor at ~20Hz for:

- Voltage (amber warning if outside 6-8.5V range)
- Temperature (amber warning above 55°C)
- Current draw
- Position
- Firmware version

Motors that were expected but didn't respond show up in red as `MISSING`. Unknown IDs found on the bus (motors with wrong IDs) are listed separately.

### Screen 2: MECH (Mechanical Responsiveness)

Requires pressing `Enter` to start. Configures each responding motor for position control (sets `Operating_Mode` to POSITION, `Acceleration` to 254), then tests one at a time:

1. Reads the current position and EEPROM min/max position limits
2. Enables torque
3. Commands +150 ticks (~13° of movement), choosing a direction that stays within the calibrated range
4. Polls position and load until the motor reaches the goal or times out (2s)
5. Returns the motor to its original position
6. Disables torque

Results table columns:

| Column | Meaning |
| ------ | ------- |
| Status | **OK** (green): reached goal. **STALLED** (amber): motor applied torque but couldn't move (mechanical blockage). **DEAD** (red): motor didn't generate any torque. |
| Load | Peak load observed during the test (indicates how hard the motor was trying) |
| Moved | Total ticks of movement observed |
| Latency | Time to reach the goal in milliseconds (only shown for OK status) |
| Return | Did the motor return to its starting position? |

### Screen 3: CALIB (Calibration Validation)

Reads calibration data from motor EEPROM via `read_calibration()`:

- Homing offset
- Min/max position limits
- Computed range

For each motor, a live position gauge shows where the motor currently sits within its calibrated range. Anomaly flags:

| Flag | Condition |
| ---- | --------- |
| `NARROW` | Calibrated range is less than 100 ticks |
| `OFFSET!` | Homing offset exceeds ±2000 |
| `OUT_OF_RANGE` | Current position is outside the calibrated min/max |

If `--calib-file` is provided, the bottom of the screen shows a per-motor comparison of EEPROM values vs the JSON file on disk.

### Screen 4: PAIR (Leader/Follower Comparison)

Only available when `--compare-port` is set. Reads positions from both buses simultaneously and shows per-joint deltas:

| Delta | Color | Status |
| ----- | ----- | ------ |
| < 20 ticks | Green | `MATCHED` |
| 20-100 ticks | Amber | `DRIFT` |
| > 100 ticks | Red | `MISMATCH` |

Each joint gets dual gauge bars (A for primary bus, B for compare bus).

## Key Bindings

| Key | Action |
| --- | ------ |
| `1` `2` `3` `4` | Switch screens |
| `r` | Rescan bus / refresh all data |
| `Enter` | Start mechanical test (Screen 2) |
| `q` | Quit |

## Logging

Pass `--log` to write a JSONL diagnostic log alongside the TUI:

```bash
lerobot-diagnose --port=/dev/tty.usbmodem58760431551 --log
# writes to /tmp/lerobot-diagnose.jsonl

lerobot-diagnose --port=/dev/tty.usbmodem58760431551 --log=/path/to/file.jsonl
# writes to a custom path
```

Each line is a JSON object with a timestamp and event type (`bus_scan`, `mech_results`, `calib_eeprom`, `session_start`, `session_end`). Useful for sharing diagnostic results or reading programmatically.
## Examples

Diagnose a follower arm with motors 4 and 5 not responding:

```bash
lerobot-diagnose --port=/dev/tty.usbmodem58760431551
# Screen 1 will show motors 4 and 5 as MISSING in red
```

Compare leader and follower positions:

```bash
lerobot-diagnose \
    --port=/dev/tty.usbmodem58760431551 \
    --compare-port=/dev/tty.usbmodem5AE70448551
# Switch to Screen 4 to see per-joint deltas
```

Validate calibration against a saved file:

```bash
lerobot-diagnose \
    --port=/dev/tty.usbmodem58760431551 \
    --calib-file=~/.cache/lerobot/calibration/so101_follower.json
# Screen 3 shows EEPROM vs disk comparison
```

## Error Handling

The tool is designed for partial connectivity. If a motor disappears mid-session or the USB cable gets disconnected, it degrades gracefully:

- Individual motor read failures mark that motor as not responding rather than crashing
- Full USB disconnect shows a `BUS DISCONNECTED` screen; press `r` to retry
- The bus connects with `handshake=False` so missing motors at startup are expected, not fatal
