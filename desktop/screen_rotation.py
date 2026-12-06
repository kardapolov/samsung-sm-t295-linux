"""Map the Samsung panel to the local X display, including quarter-turns."""

import array
import ctypes as C
import os
from pathlib import Path
import subprocess

from PIL import Image, ImageGrab


WIDTH, HEIGHT = 800, 1280
ROTATE = (None, Image.Transpose.ROTATE_90, Image.Transpose.ROTATE_180, Image.Transpose.ROTATE_270)
PREFERENCE = Path.home() / ".config/sm-t295/orientation"


def logical_point(turn, x, y):
    return ((x, y), (HEIGHT - 1 - y, x), (WIDTH - 1 - x, HEIGHT - 1 - y), (y, WIDTH - 1 - x))[turn]


# X11 damage and cursor handling shared with the K800 framebuffer approach.
class Cursor(C.Structure):
    _fields_ = [("x", C.c_short), ("y", C.c_short), ("width", C.c_ushort),
                ("height", C.c_ushort), ("xhot", C.c_ushort), ("yhot", C.c_ushort),
                ("serial", C.c_ulong), ("pixels", C.POINTER(C.c_ulong))]


class Damage:
    """Track changes to the root window without copying an idle desktop."""
    def __init__(self, x11, display):
        self.display = display
        self.event = (C.c_long * 24)()
        self.check = x11.XCheckTypedEvent
        self.check.argtypes = [C.c_void_p, C.c_int, C.c_void_p]
        x11.XDefaultRootWindow.argtypes = [C.c_void_p]
        x11.XDefaultRootWindow.restype = C.c_ulong
        lib = C.CDLL("libXdamage.so.1")
        base, error = C.c_int(), C.c_int()
        args = [C.c_void_p, C.POINTER(C.c_int), C.POINTER(C.c_int)]
        lib.XDamageQueryExtension.argtypes = lib.XDamageQueryVersion.argtypes = args
        if not lib.XDamageQueryExtension(display, C.byref(base), C.byref(error)):
            raise RuntimeError("XDamage unavailable")
        self.event_type = base.value
        if not lib.XDamageQueryVersion(display, C.byref(base), C.byref(error)):
            raise RuntimeError("XDamage version unavailable")
        lib.XDamageCreate.argtypes = [C.c_void_p, C.c_ulong, C.c_int]
        lib.XDamageCreate.restype = C.c_ulong
        self.handle = lib.XDamageCreate(display, x11.XDefaultRootWindow(display), 3)
        self.subtract = lib.XDamageSubtract
        self.subtract.argtypes = [C.c_void_p, C.c_ulong, C.c_ulong, C.c_ulong]

    def changed(self):
        if not self.check(self.display, self.event_type, C.byref(self.event)):
            return False
        self.subtract(self.display, self.handle, 0, 0)
        return True


class RotatingScreen:
    def __init__(self, display, x11):
        self.display = display
        self.get_cursor = C.CDLL("libXfixes.so.3").XFixesGetCursorImage
        self.get_cursor.argtypes, self.get_cursor.restype = [C.c_void_p], C.POINTER(Cursor)
        self.free = x11.XFree
        self.free.argtypes = [C.c_void_p]
        self.cursor_serial = None
        self.previous_state = None
        try:
            self.damage = Damage(x11, display)
        except (OSError, RuntimeError):
            self.damage = None
        self.turn = 0
        self.requested = None
        self.applied = Path(os.environ["XDG_RUNTIME_DIR"]) / "sm-t295-orientation"
        self.update(False)

    def update(self, touching):
        if touching:
            return
        try:
            turn = int(PREFERENCE.read_text())
        except (OSError, ValueError):
            turn = 0
        if not 0 <= turn < len(ROTATE):
            return
        if self.requested == turn:
            return
        self.requested = turn
        if (self.turn ^ turn) & 1:
            mode = "1280x800" if turn & 1 else "800x1280"
            try:
                subprocess.run(["xrandr", "--output", "VNC-0", "--mode", mode],
                               check=True, timeout=4)
            except (subprocess.SubprocessError, OSError):
                self.applied.write_text(f"error {self.turn}\n")
                return
        self.turn = turn
        self.applied.write_text(f"{turn}\n")
        print(f"Orientation {turn * 90} degrees", flush=True)

    def frame(self):
        ptr = self.get_cursor(self.display)
        cursor_position = None
        if ptr:
            try:
                cur = ptr.contents
                if cur.serial != self.cursor_serial:
                    pixels = array.array("I", (v & 0xffffffff for v in cur.pixels[:cur.width * cur.height])).tobytes()
                    self.cursor = Image.frombytes("RGBA", (cur.width, cur.height), pixels, "raw", "BGRA")
                    self.cursor_serial = cur.serial
                cursor_position = (cur.x - cur.xhot, cur.y - cur.yhot)
            finally:
                self.free(ptr)
        state = (self.turn, cursor_position, self.cursor_serial)
        if self.damage and not self.damage.changed() and state == self.previous_state:
            return None
        image = ImageGrab.grab(xdisplay=os.environ["DISPLAY"])
        expected = (HEIGHT, WIDTH) if self.turn & 1 else (WIDTH, HEIGHT)
        if image.size != expected:
            self.previous_state = None
            return None
        self.previous_state = state
        if cursor_position is not None:
            image.paste(self.cursor, cursor_position, self.cursor)
        if self.turn:
            image = image.transpose(ROTATE[self.turn])
        return image.tobytes("raw", "BGRX")
