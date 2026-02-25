"""
Motor diagnostic TUI for SO-100/101 arms.

Connects to a robot or teleoperator via the standard config system and
launches a curses TUI with four diagnostic screens.

Usage:
    lerobot-diagnose --robot.type=so101_follower --robot.port=/dev/tty.usbmodem5AE70451941 --robot.id=my_arm
    lerobot-diagnose --teleop.type=so101_leader --teleop.port=/dev/tty.usbmodem5AE70448551 --teleop.id=my_leader
"""

import logging
from dataclasses import asdict, dataclass
from pathlib import Path
from pprint import pformat

import draccus

from lerobot.cameras.opencv.configuration_opencv import OpenCVCameraConfig  # noqa: F401
from lerobot.cameras.realsense.configuration_realsense import RealSenseCameraConfig  # noqa: F401
from lerobot.motors.diagnostic_tui import run_diagnostic_tui
from lerobot.robots import (  # noqa: F401
    RobotConfig,
    bi_openarm_follower,
    bi_so_follower,
    hope_jr,
    koch_follower,
    lekiwi,
    make_robot_from_config,
    omx_follower,
    openarm_follower,
    so_follower,
)
from lerobot.teleoperators import (  # noqa: F401
    TeleoperatorConfig,
    bi_openarm_leader,
    bi_so_leader,
    homunculus,
    koch_leader,
    make_teleoperator_from_config,
    omx_leader,
    openarm_leader,
    so_leader,
    unitree_g1,
)
from lerobot.utils.import_utils import register_third_party_plugins
from lerobot.utils.utils import init_logging

logger = logging.getLogger(__name__)


@dataclass
class DiagnoseConfig:
    teleop: TeleoperatorConfig | None = None
    robot: RobotConfig | None = None
    log: str | None = None

    def __post_init__(self):
        if not self.teleop and not self.robot:
            raise ValueError("Provide either --robot.type or --teleop.type.")

        self.device = self.robot if self.robot else self.teleop


@draccus.wrap()
def diagnose(cfg: DiagnoseConfig):
    init_logging()
    logging.info(pformat(asdict(cfg)))

    if isinstance(cfg.device, RobotConfig):
        device = make_robot_from_config(cfg.device)
    elif isinstance(cfg.device, TeleoperatorConfig):
        device = make_teleoperator_from_config(cfg.device)

    device.bus._connect(handshake=False)

    log_path = Path(cfg.log) if cfg.log else None

    try:
        run_diagnostic_tui(device.bus, log_path=log_path)
    finally:
        try:
            device.bus.disconnect(disable_torque=True)
        except Exception:
            pass


def main():
    register_third_party_plugins()
    diagnose()


if __name__ == "__main__":
    main()
