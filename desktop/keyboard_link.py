"""Pair selected Bluetooth peers and deliver BLE HID input to the local X session."""
import asyncio
from contextlib import ExitStack
import fcntl
import os
from pathlib import Path
import secrets

from bumble import gatt
from bumble.core import PhysicalTransport
from bumble.device import Device, Peer
from bumble.hci import Address
from bumble.keys import JsonKeyStore
from bumble.pairing import PairingConfig, PairingDelegate
from hid_parser import ReportDescriptor
from Xlib import X, display
from Xlib.ext import xtest


# USB HID Keyboard/Keypad usage -> Linux evdev code in the Xvfb evdev keymap.
KEYS = dict(enumerate((30,48,46,32,18,33,34,35,23,36,37,38,50,49,24,25,16,19,31,20,22,47,17,45,21,44), 4))
KEYS.update(enumerate(range(2, 12), 30))
KEYS.update(enumerate((28,1,14,15,57,12,13,26,27,43,43,39,40,41,51,52,53,58), 40))
KEYS.update(enumerate((*range(59,69),87,88,99,70,119,110,102,104,111,107,109,106,105,108,103),58))
KEYS.update(enumerate((69,98,55,74,78,96,79,80,81,75,76,77,71,72,73,82,83,86,127,116,117),83))
KEYS.update(enumerate((29,42,56,125,97,54,100,126),224))


class Keyboard:
    def __init__(self):
        self.x = display.Display()
        self.reports = {}
        self.down = set()
        self.marker = None
        if runtime := os.environ.get("XDG_RUNTIME_DIR"):
            self.marker = (Path(runtime) / "sm-t295-keyboard").open("a")
            fcntl.flock(self.marker, fcntl.LOCK_SH)

    def update(self, report, usages):
        if usages.intersection({1, 2, 3}):  # HID rollover or error report.
            return
        self.reports[report] = usages
        keys = set().union(*self.reports.values()).intersection(KEYS)
        for usage in sorted(self.down - keys):
            xtest.fake_input(self.x, X.KeyRelease, KEYS[usage] + 8)
        for usage in sorted(keys - self.down, key=lambda u: (u < 224, u)):
            xtest.fake_input(self.x, X.KeyPress, KEYS[usage] + 8)
        self.x.flush()
        self.down = keys

    def boot(self, data):
        if len(data) == 8:
            mods = {224 + bit for bit in range(8) if data[0] & (1 << bit)}
            self.update(0, mods.union(data[2:]) - {0})

    def close(self):
        self.reports.clear()
        self.update(0, set())
        self.x.close()
        if self.marker:
            self.marker.close()


class Mouse:
    BUTTONS = {1: 1, 2: 3, 3: 2, 4: 8, 5: 9}

    def __init__(self):
        self.x = display.Display()
        self.reports = {}
        self.down = set()

    def update(self, report, buttons, dx, dy, wheel=0, pan=0):
        self.reports[report] = buttons
        held = set().union(*self.reports.values())
        if dx or dy:
            xtest.fake_input(self.x, X.MotionNotify, 1, x=max(-32768, min(dx, 32767)),
                             y=max(-32768, min(dy, 32767)))
        for button in sorted(self.down ^ held):
            event = X.ButtonPress if button in held else X.ButtonRelease
            xtest.fake_input(self.x, event, self.BUTTONS[button])
        self.down = held
        for delta, positive, negative in ((wheel, 4, 5), (pan, 7, 6)):
            for _ in range(min(abs(delta), 32)):
                button = positive if delta > 0 else negative
                xtest.fake_input(self.x, X.ButtonPress, button)
                xtest.fake_input(self.x, X.ButtonRelease, button)
        self.x.flush()

    def boot(self, data):
        if len(data) >= 3:
            buttons = {n for n in self.BUTTONS if data[0] & (1 << (n - 1))}
            dx, dy = (int.from_bytes(bytes([n]), "little", signed=True) for n in data[1:3])
            self.update(None, buttons, dx, dy)

    def report(self, report_id, data, fields):
        bits = int.from_bytes(data, "little")
        values = {}
        for item in fields:
            width, offset = int(item.size), int(item.offset)
            if offset + width > len(data) * 8 or width == 0:
                return
            value = (bits >> offset) & ((1 << width) - 1)
            if item.relative and value & (1 << (width - 1)):
                value -= 1 << width
            values[item.usage.page, item.usage.usage] = value
        buttons = {n for n in self.BUTTONS if values.get((9, n))}
        self.update(report_id, buttons, values.get((1, 48), 0), values.get((1, 49), 0),
                    values.get((1, 56), 0), values.get((12, 0x238), 0))

    def close(self):
        self.reports.clear()
        self.update(None, set(), 0, 0)
        self.x.close()


def device_for(transport):
    directory = Path.home() / ".local/share/sm-t295/bluetooth"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    identity = directory / "identity"
    if not identity.exists():
        with identity.open("x") as f:
            f.write(str(Address.generate_static_address()) + "\n" + secrets.token_hex(16))
    address, irk = identity.read_text().splitlines()
    dev = Device.with_hci("Galaxy Tab A", Address(address), transport, transport)
    dev.irk = bytes.fromhex(irk)
    dev.keystore = JsonKeyStore("sm-t295", str(directory / "bonds.json"))
    dev.classic_enabled = True
    dev.discoverable = dev.connectable = False
    return dev


async def enable_input(peer, resources):
    services = await peer.discover_services([gatt.GATT_HUMAN_INTERFACE_DEVICE_SERVICE])
    if not services:
        return False
    for service in services:
        await service.discover_characteristics()
        get = service.get_characteristics_by_uuid
        boot = get(gatt.GATT_BOOT_KEYBOARD_INPUT_REPORT_CHARACTERISTIC)
        boot_mouse = get(gatt.UUID.from_16_bits(0x2A33))
        modes = get(gatt.GATT_PROTOCOL_MODE_CHARACTERISTIC)
        if boot and modes and not boot_mouse:
            keyboard = Keyboard()
            resources.callback(keyboard.close)
            await modes[0].write_value(b'\x00')
            await peer.subscribe(boot[0], keyboard.boot)
            return "keyboard"

        maps = get(gatt.GATT_REPORT_MAP_CHARACTERISTIC)
        descriptor = ReportDescriptor(await maps[0].read_value()) if maps else None
        keyboard = None
        mouse = None
        for char in get(gatt.GATT_REPORT_CHARACTERISTIC) if descriptor else ():
            await char.discover_descriptors()
            ref = char.get_descriptor(gatt.GATT_REPORT_REFERENCE_DESCRIPTOR)
            if not ref:
                continue
            info = await ref.read_value()
            if len(info) != 2 or info[1] != 1:
                continue
            report_id = info[0] or None
            if report_id not in descriptor.input_report_ids:
                continue
            items = descriptor.get_input_items(report_id)
            pointer_fields = [item for item in items if hasattr(item, "usage") and
                              (item.usage.page == 9 or (item.relative and
                               (item.usage.page, item.usage.usage) in ((1,48),(1,49),(1,56),(12,0x238))))]
            has_keys = any(u.page == 7 for item in items for u in
                       (item.usages if hasattr(item, "usages") else
                        [item.usage] if hasattr(item, "usage") else []))
            if not has_keys and not pointer_fields:
                continue
            if pointer_fields and mouse is None:
                mouse = Mouse()
                resources.callback(mouse.close)
            if has_keys and keyboard is None:
                keyboard = Keyboard()
                resources.callback(keyboard.close)
            def forward(data, rid=report_id, keys=has_keys, fields=pointer_fields):
                if keys:
                    packet = bytes([rid]) + data if rid is not None else data
                    values = descriptor.parse_input_report(packet)
                    keyboard.update(rid, {u.usage for u, v in values.items() if u.page == 7 and v.value})
                if fields:
                    mouse.report(rid, data, fields)
            await peer.subscribe(char, forward)
        if keyboard:
            return "keyboard"
        if mouse:
            return "mouse"
        if boot_mouse and modes:
            mouse = Mouse()
            resources.callback(mouse.close)
            await modes[0].write_value(b'\x00')
            await peer.subscribe(boot_mouse[0], mouse.boot)
            return "mouse"
    return False


async def connected_session(dev, address, kind, status, automatic=False):
    class Delegate(PairingDelegate):
        async def accept(self):
            return not automatic

        async def display_number(self, number, digits=6):
            status("passkey", f"{number:0{digits}d}")

    delegate = Delegate(PairingDelegate.DISPLAY_OUTPUT_ONLY)
    le = kind == "BLE"
    transport = PhysicalTransport.LE if le else PhysicalTransport.BR_EDR
    if automatic and (not le or not await dev.keystore.get(address)):
        raise ValueError("No stored BLE pairing")
    if automatic:
        # Bound controller cancellation as well as the connection attempt.
        async with asyncio.timeout(16):
            conn = await dev.connect(Address(address), transport=transport, timeout=8)
    else:
        conn = await dev.connect(Address(address), transport=transport, timeout=15)
    if not hasattr(dev, "peer_delegates"):
        dev.peer_delegates = {}
        default_config = dev.pairing_config_factory
        dev.pairing_config_factory = lambda peer: (
            PairingConfig(delegate=dev.peer_delegates[peer], bonding=True)
            if peer in dev.peer_delegates else default_config(peer))
    dev.peer_delegates[conn] = delegate
    ended = asyncio.Event()
    conn.on(conn.EVENT_DISCONNECTION, lambda *_: ended.set())
    try:
        with ExitStack() as resources:
            async with asyncio.timeout(12 if automatic else 90):
                status("pairing", "")
                if le:
                    if await dev.keystore.get(str(conn.peer_address)):
                        await conn.encrypt()
                    elif automatic:
                        raise ValueError("No stored pairing for this address")
                    else:
                        await conn.pair()
                else:
                    await conn.authenticate()
                    await conn.encrypt()
                profile = le and await enable_input(Peer(conn), resources)
                if automatic and not profile:
                    raise ValueError("No BLE input service")
            status(profile or "connected", str(conn.peer_address))
            await ended.wait()
    finally:
        dev.peer_delegates.pop(conn, None)
        if not ended.is_set():
            await asyncio.wait_for(conn.disconnect(), 5)
