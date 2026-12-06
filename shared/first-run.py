#!/usr/bin/python3
import os
from pathlib import Path
import subprocess
import sys

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gio, Gtk
from region import LANGUAGES, PREFERENCE, write_file


DONE = PREFERENCE.with_name("setup-complete")
PAGES = (
    ("Language", "Язык", "语言"),
    ("Wi-Fi", "Wi-Fi", "Wi-Fi"),
    ("Keyboard & mouse", "Клавиатура и мышь", "键盘和鼠标"),
    ("Time zone", "Часовой пояс", "时区"),
    ("Sound", "Звук", "声音"),
)


class Setup(Gtk.Application):
    def __init__(self):
        super().__init__(application_id="org.k800.TabletSetup", flags=Gio.ApplicationFlags.FLAGS_NONE)
        self.page = 0
        self.language = PREFERENCE.read_text().strip() if PREFERENCE.is_file() else "en"

    def text(self, en, ru, zh):
        return {"ru": ru, "zh_CN": zh}.get(self.language, en)

    def do_activate(self):
        if self.get_active_window():
            self.get_active_window().present()
            return
        self.window = Gtk.ApplicationWindow(application=self)
        self.window.set_default_size(710, 290)
        self.window.set_position(Gtk.WindowPosition.CENTER)
        self.window.connect("delete-event", self.close)
        self.render()

    def close(self, *_):
        write_file(DONE, "1")
        return False

    def finish(self, *_):
        self.close()
        self.window.destroy()

    def render(self):
        if self.window.get_child():
            self.window.get_child().destroy()
        t = self.text
        self.window.set_title(t("Tablet setup", "Настройка планшета", "平板电脑设置"))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, border_width=16)
        self.window.add(box)
        tabs = Gtk.Box(spacing=6)
        box.pack_start(tabs, False, False, 0)
        for i, labels in enumerate(PAGES):
            button = Gtk.Button(label=t(*labels))
            if i == self.page:
                button.get_style_context().add_class("suggested-action")
            button.connect("clicked", lambda _, n=i: self.goto(n))
            tabs.add(button)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.pack_start(body, True, True, 0)

        def action(label, callback):
            button = Gtk.Button(label=label)
            button.set_size_request(-1, 42)
            button.connect("clicked", callback)
            body.add(button)

        if self.page == 0:
            body.add(Gtk.Label(label=t("Choose your display language", "Выберите язык интерфейса", "选择显示语言")))
            row = Gtk.Box(spacing=8, homogeneous=True)
            body.add(row)
            for code, name in LANGUAGES.items():
                button = Gtk.Button(label=name)
                button.set_size_request(-1, 46)
                if code == self.language:
                    button.get_style_context().add_class("suggested-action")
                button.connect("clicked", lambda _, lang=code: self.set_language(lang))
                row.add(button)
            body.add(Gtk.Label(label=t("Desktop language changes at the next sign-in.",
                                       "Язык рабочего стола изменится при следующем входе.", "桌面语言将在下次登录时更改。")))
        elif self.page == 1:
            action(t("Find a Wi-Fi network", "Найти сеть Wi-Fi", "搜索 Wi-Fi 网络"),
                   lambda *_: self.launch("/usr/bin/python3", "/opt/k800/wifi-panel.py"))
        elif self.page == 2:
            finder = "/opt/sm-t295/bluetooth-discovery.py"
            if os.access(finder, os.X_OK):
                hint = t("Make the device discoverable, then open Bluetooth devices.",
                         "Включите на устройстве режим обнаружения и откройте «Устройства Bluetooth».",
                         "打开设备的可发现模式，然后打开“蓝牙设备”。")
            else:
                finder = "/usr/bin/blueman-manager"
                hint = t("Put your device in pairing mode. In Bluetooth Devices, select Search, then Pair.",
                         "Включите режим сопряжения. В окне Bluetooth нажмите «Поиск», выберите устройство и нажмите «Сопряжение».",
                         "让设备进入配对模式。在蓝牙设备窗口中搜索设备，然后选择配对。")
            body.add(Gtk.Label(label=hint, wrap=True))
            action(t("Bluetooth devices", "Устройства Bluetooth", "蓝牙设备"), lambda *_: self.launch(finder))
            action(t("Show on-screen keyboard", "Показать экранную клавиатуру", "显示屏幕键盘"),
                   lambda *_: self.launch("/usr/local/bin/k800-keyboard"))
        elif self.page == 3:
            action(t("Choose a time zone", "Выбрать часовой пояс", "选择时区"),
                   lambda *_: self.launch("/usr/bin/python3", "/opt/k800/region.py"))
        else:
            action(t("Speaker volume", "Громкость динамика", "扬声器音量"),
                   lambda *_: self.launch("/usr/bin/pavucontrol", "--tab=3"))
            action(t("Microphone level", "Уровень микрофона", "麦克风音量"),
                   lambda *_: self.launch("/usr/bin/pavucontrol", "--tab=4"))
        footer = Gtk.Box(spacing=8)
        box.pack_end(footer, False, False, 0)
        close = Gtk.Button(label=t("Finish setup", "Завершить настройку", "完成设置"))
        close.connect("clicked", self.finish)
        footer.pack_start(close, False, False, 0)
        if self.page < len(PAGES) - 1:
            nxt = Gtk.Button(label=t("Continue / Skip", "Далее / пропустить", "继续 / 跳过"))
            nxt.connect("clicked", lambda *_: self.goto(self.page + 1))
            footer.pack_end(nxt, False, False, 0)
        self.window.show_all()

    def goto(self, n):
        self.page = n
        self.render()

    def set_language(self, code):
        write_file(PREFERENCE, code)
        self.language = code
        self.render()

    def launch(self, *args):
        code = self.language if self.language in LANGUAGES else "en"
        locale = {"en": "en_US.UTF-8", "ru": "ru_RU.UTF-8", "zh_CN": "zh_CN.UTF-8"}[code]
        subprocess.Popen(args, env=dict(os.environ, LANG=locale, LC_ALL=locale, LANGUAGE=code))


if __name__ == "__main__":
    if "--first-run" in sys.argv and DONE.exists():
        sys.exit(0)
    sys.exit(Setup().run([sys.argv[0]]))
