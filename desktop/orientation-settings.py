#!/usr/bin/python3
import fcntl
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk

from screen_rotation import PREFERENCE


def main():
    prefs = Path.home() / ".config/k800/language"
    try:
        language = prefs.read_text().strip()
    except OSError:
        language = "en"

    def t(en, ru, zh):
        return {"ru": ru, "zh_CN": zh}.get(language, en)

    labels = (
        t("Portrait", "Книжная", "竖屏"),
        t("Landscape, top edge on the right", "Альбомная, верхний край справа", "横屏，顶边在右"),
        t("Upside down", "Книжная, вверх ногами", "倒置竖屏"),
        t("Landscape, top edge on the left", "Альбомная, верхний край слева", "横屏，顶边在左"),
    )
    automatic = t("Automatic", "Автоматически", "自动旋转")
    mode = PREFERENCE.with_name("orientation-mode")
    applied = Path(os.environ["XDG_RUNTIME_DIR"]) / "sm-t295-orientation"
    app = Gtk.Application(application_id="org.smt295.Orientation")

    def activate(app):
        if window := app.get_active_window():
            window.present()
            return
        window = Gtk.ApplicationWindow(application=app, title=t("Screen orientation", "Ориентация экрана", "屏幕方向"))
        window.set_default_size(445, 140)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, border_width=16)
        window.add(box)
        choice = Gtk.ComboBoxText()
        for label in labels:
            choice.append_text(label)
        choice.append_text(automatic)
        choice.set_size_request(-1, 50)
        box.add(choice)
        status = Gtk.Label(xalign=0, wrap=True)
        box.add(status)
        row = Gtk.Box(spacing=8, homogeneous=True)
        box.add(row)
        apply = Gtk.Button(label=t("Apply", "Применить", "应用"))
        close = Gtk.Button(label=t("Close", "Закрыть", "关闭"))
        for button in (apply, close):
            button.set_size_request(-1, 50)
            row.add(button)
        request = None

        def update():
            nonlocal request
            try:
                state = applied.read_text().strip()
            except OSError:
                state = ""
            if state.startswith("error "):
                status.set_text(t("The orientation could not be changed.", "Не удалось изменить ориентацию.", "无法更改方向。"))
                request = None
            elif state in ("0", "1", "2", "3"):
                if request is None or request == state:
                    auto = mode.exists() and mode.read_text().strip() == "auto"
                    prefix = automatic if auto else t("Current", "Сейчас", "当前")
                    status.set_text(prefix + " · " + labels[int(state)])
                    if choice.get_active() == -1:
                        choice.set_active(4 if auto else int(state))
                    request = None
            else:
                status.set_text(t("Orientation is unavailable in this session.", "Поворот недоступен в этом сеансе.", "当前会话无法旋转屏幕。"))
            apply.set_sensitive((state.isdigit() or state.startswith("error ")) and request is None)
            return True

        def save(*_):
            nonlocal request
            selection = choice.get_active()
            if selection < 0:
                return
            PREFERENCE.parent.mkdir(parents=True, exist_ok=True)
            with PREFERENCE.with_name("orientation.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                mode.write_text("auto\n" if selection == 4 else "manual\n")
                if selection != 4:
                    request = str(selection)
                    with NamedTemporaryFile(mode="w", dir=PREFERENCE.parent, delete=False) as staged:
                        staged.write(request + "\n")
                    os.replace(staged.name, PREFERENCE)
            update()

        timer = GLib.timeout_add(200, update)
        window.connect("destroy", lambda *_: GLib.source_remove(timer))
        apply.connect("clicked", save)
        close.connect("clicked", lambda *_: window.close())
        update()
        window.show_all()

    app.connect("activate", activate)
    return app.run([])


if __name__ == "__main__":
    raise SystemExit(main())
