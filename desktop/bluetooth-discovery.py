#!/opt/sm-t295/bluetooth-env/bin/python
import asyncio
from contextlib import ExitStack
import fcntl
import json
import os
from pathlib import Path
import sys
import threading
import time
import tty

from bumble.core import AdvertisingData
from bumble.transport.common import BaseSource
from keyboard_link import connected_session, device_for


class Pronto(BaseSource):
    """Qualcomm SMD carries events and ACL packets on separate byte streams."""

    def __init__(self, resources):
        super().__init__()
        self.ports = {}
        loop = asyncio.get_running_loop()
        for node, packet_type in (("smd3", 4), ("smd2", 2)):
            fd = os.open("/dev/" + node, os.O_RDWR | os.O_NONBLOCK | os.O_NOCTTY)
            resources.callback(os.close, fd)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            tty.setraw(fd)
            self.ports[packet_type] = fd
            loop.add_reader(fd, self.receive, fd, packet_type, bytearray())
            resources.callback(loop.remove_reader, fd)

    def receive(self, fd, packet_type, buf):
        try:
            data = os.read(fd, 65536)
        except BlockingIOError:
            return
        if not data:
            asyncio.get_running_loop().remove_reader(fd)
            self.on_transport_lost()
            return
        buf.extend(data)
        header = 2 if packet_type == 4 else 4
        while len(buf) >= header:
            size = header + (buf[1] if packet_type == 4 else int.from_bytes(buf[2:4], "little"))
            if len(buf) < size:
                break
            packet = bytes([packet_type]) + bytes(buf[:size])
            del buf[:size]
            if self.sink:
                self.sink.on_packet(packet)

    def on_packet(self, packet):
        fd = self.ports[{1: 4, 2: 2}[packet[0]]]
        if os.write(fd, packet[1:]) != len(packet) - 1:
            raise OSError("Incomplete SMD packet")


async def discover(dev, report, stage, stop):
    async def wait(seconds):
        for _ in range(round(seconds * 10)):
            if stop.is_set():
                break
            await asyncio.sleep(.1)

    def found(address, data, kind):
        name = (data.get(AdvertisingData.COMPLETE_LOCAL_NAME, raw=True) or
                data.get(AdvertisingData.SHORTENED_LOCAL_NAME, raw=True) or b"")
        name = "".join(c for c in name.decode("utf-8", "replace") if c.isprintable())
        report(str(address), name, kind)

    def advertisement(adv):
        found(adv.address, adv.data, "BLE")

    def inquiry(address, cod, data, rssi):
        found(address, data, "Classic")

    dev.on(dev.EVENT_ADVERTISEMENT, advertisement)
    dev.on(dev.EVENT_INQUIRY_RESULT, inquiry)
    try:
        await dev.start_scanning(legacy=True, scan_interval=50, scan_window=40)
        try:
            stage("BLE")
            await wait(7)
        finally:
            await dev.stop_scanning(legacy=True)
        if stop.is_set():
            return
        await dev.start_discovery(auto_restart=False)
        try:
            stage("Classic")
            await wait(10)
        finally:
            await dev.stop_discovery()
    finally:
        dev.remove_listener(dev.EVENT_ADVERTISEMENT, advertisement)
        dev.remove_listener(dev.EVENT_INQUIRY_RESULT, inquiry)


class Radio:
    """Own one live Pronto transport and controller for the entire application."""
    def __init__(self):
        self.resources = ExitStack()
        self.device = None
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever)
        self.thread.start()

    async def run(self, operation, args):
        # The UI serializes discovery and connection setup. Established links
        # stay on this loop while the next operation uses the same controller.
        if self.device is None:
            with ExitStack() as stack:
                transport = Pronto(stack)
                await asyncio.sleep(.55)
                dev = device_for(transport)
                await asyncio.wait_for(dev.power_on(), 12)
                self.resources = stack.pop_all()
                self.device = dev
        return await operation(self.device, *args)

    def submit(self, op, *args):
        return asyncio.run_coroutine_threadsafe(self.run(op, args), self.loop)

    def close(self):
        async def shutdown():
            pending = asyncio.all_tasks() - {asyncio.current_task()}
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            self.resources.close()
        try:
            asyncio.run_coroutine_threadsafe(shutdown(), self.loop).result()
        finally:
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join()
            self.loop.close()


async def link_until_stopped(dev, address, kind, status, stop, automatic=False):
    link = asyncio.create_task(connected_session(dev, address, kind, status, automatic))
    try:
        while not link.done() and not stop.is_set():
            await asyncio.sleep(.1)
        if not stop.is_set():
            await link
    finally:
        if not link.done():
            link.cancel()
        await asyncio.gather(link, return_exceptions=True)


async def find_bonded(dev, eligible, found):
    def advertisement(adv):
        if not adv.is_connectable:
            return
        address = adv.address
        if address.is_resolvable and dev.address_resolver:
            address = dev.address_resolver.resolve(address) or address
        name = str(address)
        if name in eligible:
            found.add(name)

    dev.on(dev.EVENT_ADVERTISEMENT, advertisement)
    try:
        await dev.start_scanning(legacy=True, scan_interval=50, scan_window=40)
        try:
            await asyncio.sleep(2.4)
        finally:
            await dev.stop_scanning(legacy=True)
    finally:
        dev.remove_listener(dev.EVENT_ADVERTISEMENT, advertisement)


def desktop():
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gio, GLib, Gtk

    prefs = Path.home() / ".config/k800/language"
    lang = prefs.read_text().strip() if prefs.exists() else "en"

    def t(en, ru, zh):
        return {"ru": ru, "zh_CN": zh}.get(lang, en)

    app = Gtk.Application(application_id="org.smt295.BluetoothDiscovery",
                          flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
    saved_path = Path.home() / ".local/share/sm-t295/bluetooth/input-devices.json"

    radio = Radio()

    def activate(app, show=True):
        if windows := app.get_windows():
            if show:
                windows[0].show_all()
                windows[0].present()
            return
        win = Gtk.ApplicationWindow(application=app, title="Bluetooth")
        win.set_default_size(540, 510)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, border_width=12)
        win.add(box)
        status = Gtk.Label(xalign=0, wrap=True)
        box.pack_start(status, False, False, 0)
        store = Gtk.ListStore(str, str, str, str, str)
        store.set_sort_column_id(3, Gtk.SortType.ASCENDING)
        table = Gtk.TreeView(model=store)
        for index, title in enumerate((t("Name", "Имя", "名称"), t("Address", "Адрес", "地址"), t("Type", "Тип", "类型"), t("Status", "Связь", "状态"))):
            col = Gtk.TreeViewColumn(title, Gtk.CellRendererText(), text=4 if index == 3 else index)
            col.set_resizable(True)
            table.append_column(col)
        scroll = Gtk.ScrolledWindow()
        scroll.add(table)
        box.pack_start(scroll, True, True, 0)
        buttons = Gtk.Box(spacing=8, homogeneous=True)
        box.pack_start(buttons, False, False, 0)
        scan = Gtk.Button(label=t("Search again", "Искать снова", "重新搜索"))
        connect = Gtk.Button()
        close = Gtk.Button(label=t("Close", "Закрыть", "关闭"))
        for button in (scan, connect, close):
            button.set_size_request(-1, 52)
            buttons.add(button)
        scan_stop = threading.Event()
        selected = table.get_selection()
        rows = {}
        links = {}
        scanning = False
        probing = False
        pending = None
        retry_at = {}
        retry_delay = {}
        try:
            data = json.loads(saved_path.read_text())
            remembered = {key: value for key, value in data.items() if isinstance(value, str)}
        except (OSError, ValueError, AttributeError):
            remembered = {}

        def persist():
            saved_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            temporary = saved_path.with_suffix(".new")
            temporary.write_text(json.dumps(remembered, ensure_ascii=False) + "\n")
            temporary.replace(saved_path)

        def peer_key():
            model, row = selected.get_selected()
            if row is not None:
                return tuple(model.get(row, 1, 2))

        def controls():
            key = peer_key()
            state = links[key]["state"] if key in links else None
            busy = probing or any(link["state"] != "connected" for link in links.values())
            connect.set_label(t("Disconnect", "Отключить", "断开") if state else
                              t("Connect", "Подключить", "连接"))
            connect.set_sensitive(bool(key and (state in ("connected", "connecting") or
                                                (not state and not busy and not pending))))
            scan.set_sensitive(not scanning and not busy and not pending)
            close.set_label(t("Hide", "Скрыть", "隐藏") if links else t("Close", "Закрыть", "关闭"))

        def submit(operation, args, done):
            def completed(future):
                try:
                    future.result()
                    error = ""
                except Exception as exc:
                    error = str(exc) or type(exc).__name__
                GLib.idle_add(done, error)
            radio.submit(operation, *args).add_done_callback(completed)

        def link_status(key, code, detail):
            if key not in links or links[key]["state"] == "disconnecting":
                return
            messages = {
                "pairing": t("Pairing…", "Сопряжение…", "正在配对…"),
                "passkey": t("Type on the physical keyboard, then press Enter", "Наберите на физической клавиатуре и нажмите Enter", "在实体键盘上输入并按回车"),
                "keyboard": t("Keyboard connected", "Клавиатура подключена", "键盘已连接"),
                "mouse": t("Mouse connected", "Мышь подключена", "鼠标已连接"),
                "connected": t("Bluetooth link connected", "Соединение Bluetooth установлено", "蓝牙已连接"),
            }
            if code in ("keyboard", "mouse", "connected"):
                links[key]["state"] = "connected"
                store.set_value(rows[key], 4, t("Connected", "Подключено", "已连接"))
                print(f"{links[key]['name']}: {code} connected", flush=True)
                if code in ("keyboard", "mouse") and not links[key]["automatic"]:
                    links[key]["identity"] = detail or key[0]
                    remembered[links[key]["identity"]] = links[key]["name"]
                    persist()
                retry_delay.pop(links[key]["identity"], None)
            status.set_text(messages[code] + " · " + (detail if code == "passkey" else links[key]["name"]))
            controls()

        def begin_link(key, automatic=False):
            row = rows[key]
            name = store[row][0]
            if name == "—":
                name = key[0]
            stop = threading.Event()
            links[key] = dict(state="connecting", stop=stop, name=name, identity=key[0], automatic=automatic)
            store.set_value(row, 4, t("Connecting…", "Подключение…", "正在连接…"))
            controls()
            status.set_text(t("Connecting", "Подключение", "正在连接") + " · " + name)
            def finished(error):
                identity = links.pop(key)["identity"]
                store.set_value(rows[key], 4, "")
                if identity in remembered:
                    delay = retry_delay.get(identity, 3)
                    retry_at[identity] = time.monotonic() + delay
                    retry_delay[identity] = min(45, delay * 2)
                    print(f"Reconnect pending for {name}: {error or 'link closed'}", flush=True)
                if automatic:
                    message = t("Waiting for device", "Ожидание устройства", "等待设备")
                elif error:
                    message = t("Connection failed", "Ошибка подключения", "连接失败") + " · " + error
                else:
                    message = t("Disconnected", "Отключено", "已断开")
                status.set_text(message + " · " + name)
                controls()
            submit(link_until_stopped, (*key, lambda *args: GLib.idle_add(link_status, key, *args), stop, automatic), finished)

        def reconnect():
            nonlocal probing
            if probing or scanning or pending or any(link["state"] != "connected" for link in links.values()):
                return True
            now = time.monotonic()
            active = {link["identity"] for link in links.values()}
            eligible = [address for address in remembered
                        if address not in active and now >= retry_at.get(address, 0)]
            if not eligible:
                return True
            probing = True
            controls()
            found = set()

            def after_probe(error):
                nonlocal probing
                probing = False
                if error:
                    print(f"Reconnect scan: {error}", flush=True)
                now = time.monotonic()
                for address in eligible:
                    if address not in found:
                        retry_at[address] = now + 5
                address = next((address for address in eligible if address in found), None)
                if address in remembered:
                    result(address, remembered[address], "BLE")
                    begin_link((address, "BLE"), automatic=True)
                else:
                    controls()

            submit(find_bonded, (eligible, found), after_probe)
            return True

        def clicked(*_):
            nonlocal pending
            key = peer_key()
            if not key:
                return
            if key in links:
                identity = links[key]["identity"]
                if identity in remembered:
                    remembered.pop(identity)
                    persist()
                links[key]["state"] = "disconnecting"
                links[key]["stop"].set()
                store.set_value(rows[key], 4, t("Disconnecting…", "Отключение…", "正在断开…"))
                controls()
            elif scanning:
                pending = key
                scan_stop.set()
                controls()
            else:
                begin_link(key)

        def result(address, name, kind):
            key = address, kind
            if key not in rows:
                rows[key] = store.append(("", address, kind, "", ""))
            row = rows[key]
            if name or not store[row][0]:
                store.set(row, 0, name or "—", 3, ("0" + name.casefold()) if name else ("1" + address))

        def scan_finished(error):
            nonlocal scanning, pending
            scanning = False
            if pending:
                key, pending = pending, None
                begin_link(key)
                return
            status.set_text((t("Search failed", "Ошибка поиска", "搜索失败") + " · " + error) if error
                            else t("Found", "Найдено", "已发现") + f" · {len(rows)}")
            controls()

        def start(*_):
            nonlocal scanning
            scanning = True
            scan_stop.clear()
            for key in list(rows):
                if key not in links and not (key[1] == "BLE" and key[0] in remembered):
                    store.remove(rows.pop(key))
            controls()
            status.set_text(t("Starting Bluetooth…", "Включение Bluetooth…", "正在启动蓝牙…"))
            submit(discover, (lambda *args: GLib.idle_add(result, *args),
                             lambda mode: GLib.idle_add(status.set_text, t("Searching", "Идёт поиск", "正在搜索") + " · " + mode),
                             scan_stop), scan_finished)

        def close_window(*_):
            scan_stop.set()
            win.hide()
            return True

        win.connect("delete-event", close_window)
        win.connect("map", lambda *_: start() if not rows and not scanning else None)
        selected.connect("changed", lambda *_: controls())
        connect.connect("clicked", clicked)
        close.connect("clicked", lambda *_: win.close())
        scan.connect("clicked", start)
        for address, name in remembered.items():
            result(address, name, "BLE")
        controls()
        GLib.timeout_add(800, reconnect)
        if show:
            win.show_all()

    def command_line(app, command):
        args = command.get_arguments()[1:]
        if args == ["--background"]:
            activate(app, show=False)
        elif not args:
            app.activate()
        else:
            return 2
        return 0

    app.connect("activate", activate)
    app.connect("command-line", command_line)
    try:
        return app.run(sys.argv)
    finally:
        radio.close()


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1:] == ["--check"]:
        seen = {"BLE": set(), "Classic": set()}
        radio = Radio()
        try:
            radio.submit(discover, lambda a, n, k: seen[k].add(a), lambda k: print("scanning", k, flush=True),
                         threading.Event()).result(42)
        finally:
            radio.close()
        print({k: len(v) for k, v in seen.items()})
    else:
        sys.exit(desktop())
