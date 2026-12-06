"""Map the Samsung panel to the local X display, including quarter-turns."""

import array
import ctypes as C
import mmap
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


class SharedCapture:
    """Read the Xvnc root image into a memfd using MIT-SHM 1.2."""

    def __init__(self, x11, display):
        xcb = C.CDLL("libxcb.so.1")
        shm = C.CDLL("libxcb-shm.so.0")
        libc = C.CDLL(None)
        pointer, integer, xid = C.c_void_p, C.c_int, C.c_uint32

        def bind(library, name, result, *args):
            function = getattr(library, name)
            function.restype, function.argtypes = result, args
            return function

        connect = bind(xcb, "xcb_connect", pointer, C.c_char_p, C.POINTER(integer))
        self.disconnect = bind(xcb, "xcb_disconnect", None, pointer)
        connection_error = bind(xcb, "xcb_connection_has_error", integer, pointer)
        generate_id = bind(xcb, "xcb_generate_id", xid, pointer)
        request_check = bind(xcb, "xcb_request_check", pointer, pointer, xid)
        attach = bind(shm, "xcb_shm_attach_fd_checked", xid, pointer, xid, integer, C.c_uint8)
        self.get_image = bind(shm, "xcb_shm_get_image", xid, pointer, xid, C.c_int16, C.c_int16,
                              C.c_uint16, C.c_uint16, xid, C.c_uint8, xid, xid)
        self.get_reply = bind(shm, "xcb_shm_get_image_reply", pointer, pointer, xid, C.POINTER(pointer))
        self.free = bind(libc, "free", None, pointer)

        x11.XDefaultRootWindow.argtypes = [pointer]
        x11.XDefaultRootWindow.restype = C.c_ulong
        self.root = x11.XDefaultRootWindow(display)
        self.connection = connect(None, None)
        self.memory = None
        try:
            if not self.connection or connection_error(self.connection):
                raise RuntimeError("could not connect to Xvnc for shared capture")
            self.segment = generate_id(self.connection)
            fd = os.memfd_create("sm-t295-x11", os.MFD_CLOEXEC)
            try:
                size = WIDTH * HEIGHT * 4
                os.ftruncate(fd, size)
                self.memory = mmap.mmap(fd, size)
                error = request_check(self.connection, attach(self.connection, self.segment, os.dup(fd), 0))
                if error:
                    self.free(error)
                    raise RuntimeError("Xvnc rejected shared memory attachment")
            finally:
                os.close(fd)
        except (AttributeError, OSError, RuntimeError):
            self.close()
            raise

    def close(self):
        if self.connection:
            self.disconnect(self.connection)
            self.connection = None
        if self.memory is not None:
            self.memory.close()
            self.memory = None

    def image(self, size):
        width, height = size
        request = self.get_image(self.connection, self.root, 0, 0, width, height,
                                 0xffffffff, 2, self.segment, 0)
        error = C.c_void_p()
        reply = self.get_reply(self.connection, request, C.byref(error))
        if error:
            self.free(error)
        if not reply:
            raise RuntimeError("Xvnc shared image capture failed")
        self.free(reply)
        # Xvnc stores pixels as BGRX. Pack the channels in panel order after rotation.
        return Image.frombuffer("RGBA", size, self.memory, "raw", "RGBA", 0, 1)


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
        try:
            self.shared = SharedCapture(x11, display)
            print("X11 capture uses MIT-SHM with a file descriptor", flush=True)
        except (AttributeError, OSError, RuntimeError):
            self.shared = None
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

    def frame(self, order):
        ptr = self.get_cursor(self.display)
        cursor_position = None
        if ptr:
            try:
                cur = ptr.contents
                if cur.serial != self.cursor_serial:
                    pixels = array.array("I", (v & 0xffffffff for v in cur.pixels[:cur.width * cur.height])).tobytes()
                    self.cursor = Image.frombytes("RGBA", (cur.width, cur.height), pixels, "raw", "BGRA")
                    self.shared_cursor = Image.frombytes("RGBA", (cur.width, cur.height), pixels, "raw", "RGBA")
                    self.cursor_visible = self.cursor.getchannel("A").getbbox() is not None
                    self.cursor_serial = cur.serial
                if self.cursor_visible:
                    cursor_position = (cur.x - cur.xhot, cur.y - cur.yhot)
            finally:
                self.free(ptr)
        state = (self.turn, cursor_position, self.cursor_serial)
        if self.damage and not self.damage.changed() and state == self.previous_state:
            return None
        expected = (HEIGHT, WIDTH) if self.turn & 1 else (WIDTH, HEIGHT)
        if self.shared is not None:
            try:
                image = self.shared.image(expected)
            except RuntimeError as error:
                print(f"{error}. Using standard X11 capture.", flush=True)
                self.shared.close()
                self.shared = None
        if self.shared is None:
            image = ImageGrab.grab(xdisplay=os.environ["DISPLAY"])
        if image.size != expected:
            self.previous_state = None
            return None
        self.previous_state = state
        if cursor_position is not None:
            cursor = self.shared_cursor if self.shared is not None else self.cursor
            image.paste(cursor, cursor_position, self.cursor)
        if self.turn:
            image = image.transpose(ROTATE[self.turn])
        if self.shared is not None:
            image.putalpha(255)
            return image.tobytes("raw", "BGRA" if order == "RGBA" else "RGBA")
        return image.convert("RGBA").tobytes("raw", order)
