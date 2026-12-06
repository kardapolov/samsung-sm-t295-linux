#!/usr/bin/python3
import fcntl
import math
import os
from pathlib import Path
import time


PREFERENCES = Path.home() / ".config/sm-t295"
SAMPLE = Path("/run/sm-t295-acceleration")


def direction(x, y, z):
    length = math.hypot(x, y, z)
    if not 7 < length < 13:
        return None
    axis, other = (x, y) if abs(x) > abs(y) else (y, x)
    if abs(axis) < 6 or abs(axis) < 1.4 * max(abs(other), abs(z)):
        return None
    if abs(x) > abs(y):
        return 0 if x > 0 else 2
    return 3 if y > 0 else 1


def main():
    applied = Path(os.environ["XDG_RUNTIME_DIR"]) / "sm-t295-orientation"
    mode = PREFERENCES / "orientation-mode"
    orientation = PREFERENCES / "orientation"
    proposed = None
    since = 0.0
    with applied.with_name("sm-t295-auto-rotation.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        while True:
            time.sleep(.15)
            now = time.monotonic()
            candidate = None
            try:
                if mode.read_text().strip() == "auto" and applied.is_file():
                    when, x, y, z = map(float, SAMPLE.read_text().split())
                    if 0 <= now - when < 1:
                        candidate = direction(x, y, z)
            except (OSError, ValueError):
                pass
            if candidate != proposed:
                proposed, since = candidate, now
            if proposed is None or now - since < .65:
                continue
            try:
                with (PREFERENCES / "orientation.lock").open("a") as settings:
                    fcntl.flock(settings, fcntl.LOCK_EX)
                    if mode.read_text().strip() != "auto":
                        continue
                    if not orientation.exists() or orientation.read_text().strip() != str(proposed):
                        temp = orientation.with_suffix(".auto")
                        temp.write_text(f"{proposed}\n")
                        temp.replace(orientation)
            except FileNotFoundError:
                pass


if __name__ == "__main__":
    main()
