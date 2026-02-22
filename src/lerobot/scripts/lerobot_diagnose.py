"""
Motor diagnostic TUI for SO-100/101 arms.

Connects to a Feetech bus with handshake=False (tolerates missing motors)
and launches a curses TUI with four diagnostic screens.

Usage:
    lerobot-diagnose --port=/dev/tty.usbmodem5AE70451941
    lerobot-diagnose --port=/dev/tty.usbmodem5AE70451941 --compare-port=/dev/tty.usbmodem5AE70448551
"""

import argparse
import logging
from pathlib import Path

from lerobot.motors import Motor, MotorNormMode
from lerobot.motors.diagnostic_tui import run_diagnostic_tui
from lerobot.motors.feetech import FeetechMotorsBus

logger = logging.getLogger(__name__)

# Standard SO-101 6-motor layout
SO101_MOTORS = {
    "shoulder_pan": Motor(1, "sts3215", MotorNormMode.RANGE_M100_100),
    "shoulder_lift": Motor(2, "sts3215", MotorNormMode.RANGE_M100_100),
    "elbow_flex": Motor(3, "sts3215", MotorNormMode.RANGE_M100_100),
    "wrist_flex": Motor(4, "sts3215", MotorNormMode.RANGE_M100_100),
    "wrist_roll": Motor(5, "sts3215", MotorNormMode.RANGE_M100_100),
    "gripper": Motor(6, "sts3215", MotorNormMode.RANGE_0_100),
}


def make_bus(port: str) -> FeetechMotorsBus:
    """Create and connect a FeetechMotorsBus with handshake=False."""
    bus = FeetechMotorsBus(port=port, motors=dict(SO101_MOTORS))
    bus._connect(handshake=False)
    return bus


def main():
    parser = argparse.ArgumentParser(
        description="Motor diagnostic TUI for SO-100/101 arms",
    )
    parser.add_argument(
        "--port",
        required=True,
        help="Serial port for the primary bus (e.g. /dev/tty.usbmodem5AE70451941)",
    )
    parser.add_argument(
        "--compare-port",
        default=None,
        help="Optional second serial port for leader/follower comparison (Screen 4)",
    )
    parser.add_argument(
        "--calib-file",
        default=None,
        help="Path to calibration JSON file for EEPROM vs disk comparison",
    )
    parser.add_argument(
        "--log",
        default=None,
        help="Path to write JSONL diagnostic log (default: /tmp/lerobot-diagnose.jsonl)",
        nargs="?",
        const="/tmp/lerobot-diagnose.jsonl",
    )
    args = parser.parse_args()

    logging.basicConfig(level=logging.WARNING)

    bus = make_bus(args.port)
    compare_bus = None
    if args.compare_port:
        compare_bus = make_bus(args.compare_port)

    calib_file = Path(args.calib_file) if args.calib_file else None
    log_path = Path(args.log) if args.log else None

    try:
        run_diagnostic_tui(bus, compare_bus=compare_bus, calib_file=calib_file, log_path=log_path)
    finally:
        try:
            bus.disconnect(disable_torque=True)
        except Exception:
            pass
        if compare_bus is not None:
            try:
                compare_bus.disconnect(disable_torque=True)
            except Exception:
                pass


if __name__ == "__main__":
    main()
