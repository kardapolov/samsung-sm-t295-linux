#!/usr/bin/python3
import hashlib
import fcntl
import os
from pathlib import Path
import re
import subprocess
import threading
import time

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gio, GLib, Gtk

from station import run


def label(en, ru, zh):
    language = GLib.get_language_names()[0].split("_")[0].split(".")[0]
    return {"ru": ru, "zh": zh}.get(language, en)


def security(flags):
    if "PSK" in flags:
        return "WPA-PSK", "WPA/WPA2"
    if "SAE" in flags:
        return "SAE", "WPA3"
    if set(re.findall(r"\[([^]]+)\]", flags)) <= {"ESS", "WPS"} and "[ESS]" in flags:
        return "NONE", label("open", "открытая", "开放网络")
    return None, label("unsupported security", "неподдерживаемая защита", "不支持的安全类型")


def has_typing_keyboard():
    if runtime := os.environ.get("XDG_RUNTIME_DIR"):
        try:
            with (Path(runtime) / "sm-t295-keyboard").open("r") as marker:
                fcntl.flock(marker, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        except FileNotFoundError:
            pass
    # Linux input key codes 16..25 are Q through P. They are in the
    # rightmost word on both 32-bit and 64-bit kernels.
    letters = ((1 << 10) - 1) << 16
    for path in Path("/sys/class/input").glob("event*/device/capabilities/key"):
        try:
            low = int(path.read_text().split()[-1], 16)
        except (OSError, ValueError, IndexError):
            continue
        if low & letters == letters:
            return True
    return False


class WifiWindow(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Wi-Fi")
        self.set_border_width(12)
        self.set_default_size(540, 230)
        self.move(230, 46)
        self.rows = []
        self.busy = False
        self.keyboard_requested = False
        grid = Gtk.Grid(column_spacing=8, row_spacing=8)
        self.add(grid)
        self.network = Gtk.ComboBoxText(hexpand=True)
        self.network.connect("changed", self.selection)
        refresh = self.refresh = Gtk.Button(label=label("Find networks", "Найти сети", "搜索网络"))
        refresh.connect("clicked", self.scan)
        self.password = Gtk.Entry(visibility=False)
        self.password.set_input_purpose(Gtk.InputPurpose.PASSWORD)
        self.password.set_icon_from_icon_name(Gtk.EntryIconPosition.SECONDARY, "view-reveal-symbolic")
        self.password.connect("icon-release", lambda e, *_: e.set_visibility(not e.get_visibility()))
        self.password.connect("activate", lambda *_: self.connect_network())
        self.password.connect("button-release-event", self.password_tapped)
        self.keybutton = Gtk.Button(label=label("Keyboard", "Клавиатура", "键盘"))
        self.keybutton.connect("clicked", self.open_keyboard)
        self.join = Gtk.Button(label=label("Connect", "Подключиться", "连接"))
        self.join.connect("clicked", lambda *_: self.connect_network())
        self.status = Gtk.Label(xalign=0, wrap=True)
        grid.attach(Gtk.Label(label=label("Network", "Сеть", "网络"), xalign=0), 0, 0, 1, 1)
        grid.attach(self.network, 1, 0, 1, 1)
        grid.attach(refresh, 2, 0, 1, 1)
        grid.attach(Gtk.Label(label=label("Password", "Пароль", "密码"), xalign=0), 0, 1, 1, 1)
        grid.attach(self.password, 1, 1, 1, 1)
        grid.attach(self.keybutton, 2, 1, 1, 1)
        grid.attach(self.join, 1, 2, 2, 1)
        grid.attach(self.status, 0, 3, 3, 1)
        close = Gtk.Button(label=label("Close", "Закрыть", "关闭"))
        close.set_size_request(-1, 54)
        close.connect("clicked", lambda *_: self.close())
        grid.attach(close, 0, 4, 3, 1)
        self.connect("delete-event", self.close_window)
        self.show_all()
        self.scan()

    def close_window(self, *_):
        if self.keyboard_requested:
            subprocess.Popen(["dbus-send", "--session", "--type=method_call",
                              "--dest=org.onboard.Onboard", "/org/onboard/Onboard/Keyboard",
                              "org.onboard.Onboard.Keyboard.Hide"])
            self.keyboard_requested = False
        if self.busy:
            self.hide()
            return True
        return False

    def open_keyboard(self, *_):
        self.password.grab_focus()
        self.keyboard_requested = True
        subprocess.Popen(["/usr/local/bin/k800-keyboard"])

    def password_tapped(self, *_):
        if not has_typing_keyboard():
            self.open_keyboard()
        return False

    def selected(self):
        index = self.network.get_active()
        return self.rows[index] if 0 <= index < len(self.rows) else None

    def controls(self):
        item = self.selected()
        personal = bool(item and item["mode"] in ("SAE", "WPA-PSK"))
        self.network.set_sensitive(not self.busy and bool(self.rows))
        self.refresh.set_sensitive(not self.busy)
        self.password.set_sensitive(not self.busy and personal)
        self.keybutton.set_sensitive(not self.busy and personal)
        self.join.set_sensitive(not self.busy and bool(item and item["mode"]))

    def selection(self, *_):
        item = self.selected()
        self.password.set_text("")
        self.password.set_visibility(False)
        self.password.set_placeholder_text(label("Saved password", "Сохранённый пароль", "已保存的密码") if item and item["profile"]
                                           else label("Network password", "Пароль сети", "网络密码"))
        self.controls()

    def background(self, task, done, failure):
        self.busy = True
        self.controls()
        def finish(value, failed):
            self.busy = False
            if failed:
                self.status.set_text(failure)
            else:
                done(value)
            self.controls()
            if not self.get_visible():
                self.destroy()
            return GLib.SOURCE_REMOVE
        def worker():
            try:
                result = task()
            except (OSError, ValueError, TimeoutError):
                GLib.idle_add(finish, None, True)
            else:
                GLib.idle_add(finish, result, False)
        threading.Thread(target=worker, daemon=True).start()

    def scan(self, *_):
        self.status.set_text(label("Searching for networks…", "Идёт поиск сетей…", "正在搜索网络…"))
        self.background(lambda: (run({"action": "scan"}), run({"action": "status"})),
                        self.scanned, label("Scan failed. Check Wi-Fi and try again.", "Поиск не удался. Проверьте Wi-Fi и повторите поиск.", "搜索失败。请检查 Wi-Fi 后重试。"))

    def scanned(self, result):
        rows, state = result
        self.rows = []
        self.network.remove_all()
        seen = set()
        selected = 0
        for row in sorted(rows, key=lambda x: -x["dbm"]):
            mode, security_name = security(row["security"])
            key = row["ssid"], mode
            if not row["ssid"] or key in seen:
                continue
            seen.add(key)
            name = bytes.fromhex(row["ssid"]).decode("utf-8", "replace")
            profile = row["saved"].get(mode)
            if state["connected"] and state["ssid"] == row["ssid"]:
                selected = len(self.rows)
            self.rows.append(dict(ssid=row["ssid"], name=name, mode=mode, profile=profile))
            self.network.append_text(f"{name} · {security_name}" + (label(" · saved", " · сохранена", " · 已保存") if profile else ""))
        if self.rows:
            self.network.set_active(selected)
        if state["connected"]:
            name = bytes.fromhex(state["ssid"]).decode("utf-8", "replace")
            self.status.set_text(label("Connected to ", "Подключено к ", "已连接到 ") + name + (f" · {state['address']}" if state["address"] else ""))
        else:
            self.status.set_text(label("Choose a network.", "Выберите сеть.", "请选择网络。") if self.rows else label("No networks found.", "Сети не найдены.", "未找到网络。"))

    def connect_network(self):
        item = self.selected()
        if self.busy or not item or not item["mode"]:
            return
        req = {"action": "connect", "ssid": item["ssid"], "mode": item["mode"]}
        password = self.password.get_text().encode()
        if not password and item["profile"]:
            req["profile"] = item["profile"]
        elif item["mode"] == "WPA-PSK":
            if re.fullmatch(rb"[0-9A-Fa-f]{64}", password):
                req["key"] = password.decode().lower()
            elif 8 <= len(password) <= 63:
                req["key"] = hashlib.pbkdf2_hmac("sha1", password, bytes.fromhex(item["ssid"]), 4096, 32).hex()
            else:
                self.status.set_text(label("Enter a WPA/WPA2 password of 8 to 63 bytes.", "Введите пароль WPA/WPA2 длиной от 8 до 63 байт.", "请输入长度为 8 至 63 字节的 WPA/WPA2 密码。"))
                return
        elif item["mode"] == "SAE":
            if not 1 <= len(password) <= 63:
                self.status.set_text(label("Enter a WPA3 password of up to 63 bytes.", "Введите пароль WPA3 длиной до 63 байт.", "请输入不超过 63 字节的 WPA3 密码。"))
                return
            req["key"] = password.hex()
        self.status.set_text(label("Connecting…", "Подключение…", "正在连接…"))
        def associate():
            profile = run(req)["profile"]
            for attempt in range(20):
                state = run({"action": "status"})
                if state["connected"] and state["ssid"] == item["ssid"] and state["address"]:
                    return profile, state["address"]
                time.sleep(0.5)
            return profile, None
        def completed(result):
            item["profile"], address = result
            self.password.set_text("")
            self.password.set_visibility(False)
            self.password.set_placeholder_text(label("Saved password", "Сохранённый пароль", "已保存的密码"))
            self.status.set_text(label("Connected to ", "Подключено к ", "已连接到 ") + f"{item['name']} · {address}" if address
                                 else label("Connected. Waiting for an IP address.", "Связь установлена. IP-адрес пока не получен.", "已连接。正在等待分配 IP 地址。"))
        self.background(associate, completed, label("Could not connect. Check the network and password.",
                                                   "Не удалось подключиться. Проверьте пароль и выбранную сеть.", "连接失败。请检查网络和密码。"))


def activate(app):
    window = app.get_active_window()
    if window:
        window.present()
    else:
        WifiWindow(app)


if __name__ == "__main__":
    application = Gtk.Application(application_id="org.k800.Wifi", flags=Gio.ApplicationFlags.FLAGS_NONE)
    application.connect("activate", activate)
    application.run()
