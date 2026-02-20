# SO-101 Setup

## Prerequisites

Activate the lerobot venv:

```bash
source /Users/armand/Documents/lerobot/.venv/bin/activate
```

## Hardware Notes

The Seeed Studio servo driver board has separate UART and USB configurations. For USB communication, the soldering jumper on the back of the board must bridge both pads:

![Jumper settings](jumper-settings.png)

References:
- https://wiki.seeedstudio.com/bus_servo_driver_board/
- https://www.jetson-ai-lab.com/archive/lerobot.html

---

## Leader Arm

Port: `/dev/tty.usbmodem5AE70448551`

### Step 1: Set Motor IDs

Connect one motor at a time to the controller board, starting with the gripper. The script prompts you through each motor in order:

1. gripper (ID 1)
2. wrist_roll (ID 2)
3. wrist_flex (ID 3)
4. elbow_flex (ID 4)
5. shoulder_lift (ID 5)
6. shoulder_pan (ID 6)

```bash
lerobot-setup-motors \
    --teleop.type=so101_leader \
    --teleop.port=/dev/tty.usbmodem5AE70448551
```

### Step 2: Calibrate

With all motors connected, a curses TUI guides you through per-joint calibration:

1. For each joint (shoulder_pan through gripper), move to one physical end and press ENTER, then the other end and press ENTER
2. For wrist_roll (360°), move to a comfortable center and press ENTER

The midpoint and range are computed automatically from the two endpoints.

```bash
lerobot-calibrate \
    --teleop.type=so101_leader \
    --teleop.port=/dev/tty.usbmodem5AE70448551
```

Calibration data is saved to `~/.cache/huggingface/lerobot/calibration/teleoperators/so_leader/{id}.json` and to motor EEPROM.

---

## Follower Arm

Port: `/dev/tty.usbmodem5AE70451941`

### Step 1: Set Motor IDs

Same process as leader. Connect one motor at a time starting with the gripper.

```bash
lerobot-setup-motors \
    --robot.type=so101_follower \
    --robot.port=/dev/tty.usbmodem5AE70451941
```

### Step 2: Calibrate

```bash
lerobot-calibrate \
    --robot.type=so101_follower \
    --robot.port=/dev/tty.usbmodem5AE70451941
```

---

## Teleoperation

Once both arms are set up and calibrated:

```bash
lerobot-teleoperate \
    --robot.type=so101_follower \
    --robot.port=/dev/tty.usbmodem5AE70451941 \
    --teleop.type=so101_leader \
    --teleop.port=/dev/tty.usbmodem5AE70448551
```
