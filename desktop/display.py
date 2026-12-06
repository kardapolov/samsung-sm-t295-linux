"""Copy the local Xvfb screen to Samsung MDSS and deliver primary touch to X11."""
import ctypes
import fcntl
import mmap
import os
from pathlib import Path
import select
import struct
import time

def main():
    x11 = ctypes.CDLL("libX11.so.6")
    xtst = ctypes.CDLL("libXtst.so.6")
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XOpenDisplay.restype = ctypes.c_void_p
    xtst.XTestFakeMotionEvent.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int,
                                          ctypes.c_int, ctypes.c_ulong]
    xtst.XTestFakeButtonEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
    x11.XFlush.argtypes = [ctypes.c_void_p]
    display = x11.XOpenDisplay(None)
    if not display:
        raise RuntimeError("Cannot connect to Xvfb")
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    rotation = None
    if os.environ.get("SM_T295_ROTATION") == "1":
        from screen_rotation import HEIGHT, WIDTH, RotatingScreen, logical_point
        width, height = WIDTH, HEIGHT
        rotation = RotatingScreen(display, x11)
    else:
        with (runtime / "frames/Xvfb_screen0").open("rb") as stream:
            source = mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ)
        header = struct.unpack_from(">25I", source)
        start = header[0] + header[19] * 12
        width, height = header[4:6]
        if (header[1:4], header[7], header[11:13], header[14:17]) != (
                (7, 2, 24), 0, (32, width * 4), (0xff0000, 0xff00, 0xff)):
            raise ValueError(f"Unknown XWD format: {header}")
    fd = os.open("/run/tablet-fb", os.O_RDWR)
    info = fcntl.ioctl(fd, 0x4600, bytes(160))
    var = struct.unpack_from("=18I", info)
    stride = int(Path("/sys/class/graphics/fb0/stride").read_text())
    if (var[:2], var[4:7], stride) != ((width, height), (0, 0, 32), width * 4):
        raise ValueError(f"Panel geometry differs from X server: {var}, {stride}")
    order = {(0, 8, 16): "RGBA", (16, 8, 0): "BGRA"}[var[8], var[11], var[14]]
    size = stride * height
    alpha = bytes([255]) * (width * height)
    target = mmap.mmap(fd, size, access=mmap.ACCESS_WRITE)
    touch = os.open("/run/tablet-touch", os.O_RDONLY | os.O_NONBLOCK)
    bounds = [struct.unpack("=6i", fcntl.ioctl(touch, 0x80184540 + axis, bytes(24)))[1:3]
              for axis in (53, 54)]
    event = struct.Struct("=qqHHi")
    x, y = 0, 0
    slot = 0
    down = sent = False
    last_frame = last_point = None
    deadline = 0.0
    active_interval = 1 / 35
    fast = time.monotonic() + 2
    print(f"MDSS {width}x{height}, {order}; touch {bounds}", flush=True)
    while True:
        now = time.monotonic()
        if now >= deadline:
            if rotation:
                rotation.update(down or sent)
                frame = rotation.frame(order)
            else:
                frame = source[start:start + size]
            if frame is not None and frame != last_frame:
                if rotation:
                    target[:] = frame
                else:
                    pixels = bytearray(frame)
                    if order == "RGBA":
                        pixels[0::4] = frame[2::4]
                        pixels[2::4] = frame[0::4]
                    pixels[3::4] = alpha
                    target[:] = pixels
                fcntl.ioctl(fd, 0x4606, info)  # FBIOPAN_DISPLAY commits the frame on MDSS.
                if last_frame is None:
                    (runtime / "desktop-visible").touch()
                last_frame = frame
                fast = now + .3
            deadline = now + (active_interval if now < fast else .18)
        if not select.select([touch], [], [], max(0, deadline - time.monotonic()))[0]:
            continue
        for _, _, kind, code, value in event.iter_unpack(os.read(touch, event.size * 128)):
            if kind == 3 and code == 47:
                slot = value
            elif kind == 3 and slot == 0 and code in (53, 54):
                low, high = bounds[code - 53]
                edge = (width if code == 53 else height) - 1
                coord = max(0, min(edge, (value - low) * edge // (high - low)))
                if code == 53:
                    x = coord
                else:
                    y = coord
            elif kind == 3 and slot == 0 and code == 57:
                down = value >= 0
            elif kind == 0 and code == 0:
                if down and ((x, y) != last_point or not sent):
                    tx, ty = logical_point(rotation.turn, x, y) if rotation else (x, y)
                    xtst.XTestFakeMotionEvent(display, -1, tx, ty, 0)
                    last_point = x, y
                if down != sent:
                    xtst.XTestFakeButtonEvent(display, 1, int(down), 0)
                    sent = down
                x11.XFlush(display)
                fast = time.monotonic() + .5
                deadline = min(deadline, time.monotonic() + .015)


if __name__ == "__main__":
    main()
