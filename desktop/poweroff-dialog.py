#!/usr/bin/python3
"""Request the Samsung host's poweroff from the XFCE session."""
from pathlib import Path
import subprocess

import gi
gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GLib, Gtk


USB = Path("/sys/class/power_supply/usb/present")
POWEROFF = [
    "/usr/bin/sudo", "-n", "/usr/sbin/chroot", "/proc/1/root",
    "/tmp/t295-data/sm-t295-ubuntu/launch/poweroff",
]


def main():
    prefs = Path.home() / ".config/k800/language"
    language = prefs.read_text().strip() if prefs.exists() else "en"

    def t(en, ru, zh):
        return {"ru": ru, "zh_CN": zh}.get(language, en)

    title = t("Power off", "Выключить", "关机")
    app = Gtk.Application(application_id="org.smt295.PowerOff")

    def activate(app):
        if window := app.get_active_window():
            window.present()
            return
        window = Gtk.ApplicationWindow(application=app, title=title)
        window.set_position(Gtk.WindowPosition.CENTER)
        window.set_default_size(520, -1)
        window.set_resizable(False)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, border_width=26)
        window.add(box)
        heading = Gtk.Label(label=t("Turn off the tablet?", "Выключить планшет?", "关闭平板电脑？"), xalign=0)
        heading.get_style_context().add_class("poweroff-heading")
        box.add(heading)
        label = Gtk.Label(xalign=0, wrap=True)
        label.get_style_context().add_class("poweroff-message")
        label.set_size_request(-1, 44)
        box.add(label)
        actions = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=26)
        box.add(actions)
        cancel = Gtk.Button(label=t("Cancel", "Отмена", "取消"))
        poweroff = Gtk.Button(label=title)
        poweroff.get_style_context().add_class("destructive-action")
        css = Gtk.CssProvider()
        css.load_from_data(b"""
            .poweroff-heading { font-size: 23px; font-weight: bold; }
            .poweroff-message { font-size: 18px; }
            .poweroff-target { font-size: 21px; font-weight: bold; }
        """)
        for widget in (heading, label, cancel, poweroff):
            widget.get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        for button in (cancel, poweroff):
            button.set_size_request(-1, 80)
            button.get_style_context().add_class("poweroff-target")
            actions.add(button)
        cancel.connect("clicked", lambda *_: window.close())
        requested = False
        failed = False
        armed_at = GLib.get_monotonic_time() + 550_000

        def escape(_, event):
            if event.keyval == Gdk.KEY_Escape and not requested:
                window.close()
                return True
            return False

        window.connect("key-press-event", escape)

        def usb_connected():
            try:
                return USB.read_text().strip() != "0"
            except OSError:
                return True

        def refresh():
            if requested or failed:
                return True
            connected = usb_connected()
            poweroff.set_sensitive(not connected and GLib.get_monotonic_time() >= armed_at)
            if connected:
                label.set_text(t("Unplug USB, then tap Power off.", "Отсоедините USB, затем нажмите «Выключить».", "拔下 USB 线后，点击“关机”。"))
            else:
                label.set_text(t("Save your work before turning off the tablet.", "Сохраните работу перед выключением планшета.", "关机前请保存您的工作。"))
            return True

        def shutdown(*_):
            nonlocal requested, failed
            if requested or failed or GLib.get_monotonic_time() < armed_at or usb_connected():
                refresh()
                return
            try:
                result = subprocess.run(POWEROFF, capture_output=True, timeout=5)
                if result.returncode == 2:
                    refresh()
                    return
                result.check_returncode()
            except (OSError, subprocess.SubprocessError):
                failed = True
                label.set_text(t("Could not start shutdown. Close this window and try again.",
                                 "Не удалось начать выключение. Закройте окно и повторите попытку.",
                                 "无法开始关机。请关闭此窗口后重试。"))
            else:
                requested = True
                label.set_text(t("Shutting down…", "Выключаю планшет…", "正在关机…"))
                cancel.set_sensitive(False)
            poweroff.set_sensitive(False)

        timer = GLib.timeout_add(150, refresh)
        window.connect("destroy", lambda *_: GLib.source_remove(timer))
        poweroff.connect("clicked", shutdown)
        window.show_all()
        refresh()
        cancel.grab_focus()

    app.connect("activate", activate)
    return app.run([])


if __name__ == "__main__":
    raise SystemExit(main())
