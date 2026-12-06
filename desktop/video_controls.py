"""Touch controls for a video player whose decoder is restarted on seek."""

import json
import os
import socket
import subprocess
import threading
from pathlib import Path
from queue import Empty, Queue
from tempfile import TemporaryDirectory

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkX11", "3.0")
from gi.repository import Gdk, GdkX11, GLib, Gtk


def mpv_command(path, *command):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(0.2)
        try:
            connection.connect(str(path))
            connection.sendall(json.dumps({"command": command, "request_id": 1}).encode() + b"\n")
            with connection.makefile() as replies:
                for line in replies:
                    reply = json.loads(line)
                    if reply.get("request_id") == 1:
                        return reply.get("data") if reply.get("error") == "success" else None
        except (OSError, ValueError):
            return None


def elapsed(seconds):
    hours, seconds = divmod(max(0, int(seconds)), 3600)
    minutes, seconds = divmod(seconds, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


class Controls:
    def __init__(self, title, duration, aspect):
        language = os.environ.get("LANG", "en").split("_")[0]
        self.locale = 1 if language == "ru" else 2 if language == "zh" else 0
        self.commands = Queue()
        self.closed = threading.Event()
        self.failed = False
        self.duration = duration
        self.seek_timer = 0
        self.paused = False
        self.position = 0.0
        self.finished = False
        self.window = Gtk.Window(title=f"{title} · Venus")
        self.window.set_default_size(720, min(690, round(720 / aspect) + 116))
        self.window.connect("destroy", self.close)
        self.window.connect("key-press-event", self.keypress)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.window.add(box)
        self.video = Gtk.DrawingArea()
        self.video.set_has_window(True)
        self.video.set_size_request(320, 160)
        self.video.connect("draw", self.draw_background)
        box.pack_start(self.video, True, True, 0)
        bar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, border_width=8)
        box.pack_start(bar, False, False, 0)

        self.scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, duration, 0.1)
        self.scale.set_draw_value(False)
        self.scale.set_size_request(-1, 38)
        self.scale.connect("change-value", self.change_position)
        bar.pack_start(self.scale, False, False, 0)
        row = Gtk.Box(spacing=8)
        bar.pack_start(row, False, False, 0)
        self.pause_button = Gtk.Button(label=self.text("Pause", "Пауза", "暂停"))
        row.pack_start(self.pause_button, False, False, 0)
        self.pause_button.set_size_request(96, 48)
        self.pause_button.connect("clicked", lambda *_: self.toggle_pause())
        for offset in (-10, 10):
            button = Gtk.Button(label=f"{'−' if offset < 0 else '+'}10")
            button.set_size_request(65, 48)
            button.connect("clicked", lambda *_, delta=offset: self.seek(self.scale.get_value() + delta))
            row.pack_start(button, False, False, 0)
        self.time_label = Gtk.Label()
        self.time_label.set_xalign(0)
        row.pack_start(self.time_label, True, True, 0)
        button = Gtk.Button(label=self.text("Close", "Закрыть", "关闭"))
        button.set_size_request(90, 48)
        button.connect("clicked", lambda *_: self.window.destroy())
        row.pack_end(button, False, False, 0)
        self.show_position(0)

    def text(self, *values):
        return values[self.locale]

    @staticmethod
    def draw_background(_widget, context):
        context.set_source_rgb(0, 0, 0)
        context.paint()
        return False

    def show_position(self, position):
        self.position = min(position, self.duration)
        if not self.seek_timer and not self.closed.is_set():
            self.scale.set_value(self.position)
            self.time_label.set_text(f"{elapsed(self.position)} / {elapsed(self.duration)}")
        return False

    def change_position(self, _widget, _scroll, value):
        if self.seek_timer:
            GLib.source_remove(self.seek_timer)
        self.seek_timer = GLib.timeout_add(200, self.seek, value)
        self.time_label.set_text(f"{elapsed(value)} / {elapsed(self.duration)}")
        return False

    def seek(self, position):
        if self.seek_timer:
            GLib.source_remove(self.seek_timer)
            self.seek_timer = 0
        if self.finished:
            self.pause_button.set_label(self.text("Pause", "Пауза", "暂停"))
        self.finished = False
        position = min(max(position, 0), self.duration)
        self.commands.put(("seek", position))
        self.show_position(position)
        return False

    def toggle_pause(self):
        if self.finished:
            self.paused = False
            self.seek(0)
        else:
            self.paused = not self.paused
            self.commands.put(("pause", self.paused))
        self.pause_button.set_label(self.text("Play", "Играть", "播放") if self.paused
                                    else self.text("Pause", "Пауза", "暂停"))
        return False

    def keypress(self, _widget, event):
        if event.keyval == Gdk.KEY_Escape:
            self.window.destroy()
        elif event.keyval == Gdk.KEY_space:
            self.toggle_pause()
        elif event.keyval in (Gdk.KEY_Left, Gdk.KEY_Right):
            self.seek(self.scale.get_value() + (10 if event.keyval == Gdk.KEY_Right else -10))
        else:
            return False
        return True

    def at_end(self):
        if not self.closed.is_set():
            self.finished = True
            self.paused = False
            self.show_position(self.duration)
            self.pause_button.set_label(self.text("Replay", "Повторить", "重播"))
        return False

    def close(self, *_):
        self.closed.set()
        self.commands.put(("close", None))
        if self.seek_timer:
            GLib.source_remove(self.seek_timer)
            self.seek_timer = 0
        Gtk.main_quit()

    def fail(self):
        self.failed = True
        if not self.closed.is_set():
            self.window.destroy()
        return False

    def worker(self, window, segment, ipc, log):
        position, paused = 0.0, False
        try:
            while not self.closed.is_set():
                ipc.unlink(missing_ok=True)
                next_position = None
                with segment(position, paused, window, ipc) as (player, decoder, start):
                    applied_pause = paused
                    while not self.closed.is_set() and player.poll() is None:
                        try:
                            action, value = self.commands.get(timeout=0.15)
                        except Empty:
                            action = None
                        if action == "seek":
                            next_position = value
                        while action is not None:
                            if action == "close":
                                return
                            if action == "pause":
                                paused = value
                            if action == "seek":
                                next_position = value
                            try:
                                action, value = self.commands.get_nowait()
                            except Empty:
                                break
                        if next_position is not None:
                            break
                        offset = mpv_command(ipc, "get_property", "time-pos")
                        if isinstance(offset, (float, int)):
                            if applied_pause != paused:
                                mpv_command(ipc, "set_property", "pause", paused)
                                applied_pause = paused
                            GLib.idle_add(self.show_position, start + offset)
                    if self.closed.is_set():
                        return
                    if next_position is None and (player.returncode != 0 or decoder.poll() not in (0, None)):
                        raise RuntimeError("hardware playback pipeline failed")
                if next_position is None:
                    GLib.idle_add(self.at_end)
                    while next_position is None:
                        action, value = self.commands.get()
                        if action == "close":
                            return
                        if action == "seek":
                            next_position = value
                    paused = False
                position = next_position
        except (KeyError, OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
            print(f"Venus playback: {error}", file=log, flush=True)
            GLib.idle_add(self.fail)


def play(title, duration, aspect, segment, log):
    controls = Controls(title, duration, aspect)
    controls.window.show_all()
    drawable = controls.video.get_window()
    if not isinstance(drawable, GdkX11.X11Window):
        return False, 0
    with TemporaryDirectory(prefix="smt295-play-") as directory:
        worker = threading.Thread(target=controls.worker,
            args=(drawable.get_xid(), segment, Path(directory) / "mpv.sock", log))
        worker.start()
        Gtk.main()
        worker.join()
    return not controls.failed, controls.position
