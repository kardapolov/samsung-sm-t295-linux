#!/usr/bin/python3
import locale
import os
from pathlib import Path
import subprocess
import sys
import tempfile


LANGUAGES = {"en": "English", "ru": "Русский", "zh_CN": "简体中文"}
PREFERENCE = Path.home() / ".config/k800/language"


def zones():
    rows = Path("/usr/share/zoneinfo/zone.tab").read_text().splitlines()
    return sorted({"Etc/UTC", *(row.split("\t")[2] for row in rows if row and not row.startswith("#"))})


def write_file(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
        f.write(data + "\n")
    os.replace(f.name, path)


def set_zone(name):
    if name not in zones():
        raise ValueError("Unknown time zone")
    with tempfile.TemporaryDirectory(dir="/etc") as directory:
        link = Path(directory) / "localtime"
        link.symlink_to(Path("/usr/share/zoneinfo") / name)
        os.replace(link, "/etc/localtime")
    write_file(Path("/etc/timezone"), name)
    os.chmod("/etc/timezone", 0o644)


def preferences():
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk

    current_language = (locale.getlocale()[0] or "en").split("_")[0]
    def text(en, ru, zh):
        return {"ru": ru, "zh": zh}.get(current_language, en)

    window = Gtk.Window(title=text("Language & Time", "Язык и время", "语言和时间"))
    window.set_border_width(16)
    grid = Gtk.Grid(row_spacing=10, column_spacing=12)
    window.add(grid)
    language = Gtk.ComboBoxText()
    for code, label in LANGUAGES.items():
        language.append(code, label)
    saved = PREFERENCE.read_text().strip() if PREFERENCE.exists() else "en"
    language.set_active_id(saved if saved in LANGUAGES else "en")
    zone = Gtk.ComboBoxText()
    options = zones()
    current = Path("/etc/timezone").read_text().strip()
    for name in sorted(set(options) | {current}):
        zone.append(name, name)
    zone.set_active_id(current)
    status = Gtk.Label(xalign=0, wrap=True)
    apply = Gtk.Button(label=text("Save", "Сохранить", "保存"))

    def save(*_):
        try:
            selected = zone.get_active_id()
            if selected != Path("/etc/timezone").read_text().strip():
                subprocess.run(["sudo", "-n", "/usr/bin/python3", "-I", "/opt/k800/region.py",
                                "--set-zone", selected], check=True)
            write_file(PREFERENCE, language.get_active_id())
        except (OSError, subprocess.SubprocessError):
            status.set_text(text("Could not save settings", "Ошибка сохранения", "无法保存设置"))
            return
        status.set_text(text("Saved. The language takes effect the next time Ubuntu starts.",
                             "Сохранено. Язык применится при следующем запуске Ubuntu.",
                             "设置已保存。下次启动 Ubuntu 时，新的显示语言将生效。"))

    for row, (label, control) in enumerate([
        (text("Display language", "Язык интерфейса", "显示语言"), language),
        (text("Time zone", "Часовой пояс", "时区"), zone),
    ]):
        grid.attach(Gtk.Label(label=label, xalign=0), 0, row, 1, 1)
        grid.attach(control, 1, row, 1, 1)
    grid.attach(apply, 1, 2, 1, 1)
    grid.attach(status, 0, 3, 2, 1)
    apply.connect("clicked", save)
    window.connect("destroy", Gtk.main_quit)
    window.show_all()
    Gtk.main()


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--set-zone":
        set_zone(sys.argv[2])
    else:
        preferences()
