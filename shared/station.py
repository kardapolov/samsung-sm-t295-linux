"""Use the Ubuntu station control socket as the desktop user. Input/output is JSON over SSH."""
import json
import os
import re
import socket
import sys
import tempfile
import time


def ssid_bytes(escaped):
    escapes = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"e": b"\x1b",
               b'"': b'"', b"\\": b"\\"}
    return re.sub(rb'\\(x[0-9a-fA-F]{2}|.)',
                  lambda m: (bytes.fromhex(m[1][1:].decode()) if m[1][:1] == b"x"
                             else escapes.get(m[1], m[0])), escaped)


def run(req):
    with tempfile.TemporaryDirectory(dir="/run/user/1000") as d, socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as ctrl:
        ctrl.bind(d + "/ctrl")
        ctrl.connect("/run/wpa_supplicant/wlan0")
        ctrl.settimeout(8)

        def command(line):
            ctrl.send(line.encode("ascii"))
            return ctrl.recv(65535).rstrip(b"\n")

        def ok(line):
            if command(line) != b"OK":
                raise ValueError("station rejected " + line.split()[0])

        def status():
            return dict(x.split(b"=", 1) for x in command("STATUS").splitlines() if b"=" in x)

        if req["action"] == "status":
            state = status()
            return {"connected": state.get(b"wpa_state") == b"COMPLETED",
                    "ssid": ssid_bytes(state.get(b"ssid", b"")).hex(),
                    "address": state.get(b"ip_address", b"").decode("ascii")}

        def profiles():
            return [row.split(b"\t", 3) for row in command("LIST_NETWORKS").splitlines()[1:]
                    if row.count(b"\t") >= 3]

        if req["action"] == "scan":
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as events:
                events.bind(d + "/events")
                events.connect("/run/wpa_supplicant/wlan0")
                events.settimeout(18)
                events.send(b"ATTACH")
                if events.recv(128).strip() != b"OK" or command("SCAN") not in (b"OK", b"FAIL-BUSY"):
                    raise ValueError("scan request failed")
                deadline = time.monotonic() + 18
                while time.monotonic() < deadline:
                    if b"CTRL-EVENT-SCAN-RESULTS" in events.recv(4096):
                        break
                else:
                    raise TimeoutError("scan timed out")
            saved = {}
            for ident, name, _, _ in profiles():
                modes = command("GET_NETWORK " + ident.decode() + " key_mgmt").decode().split()
                for mode in modes:
                    saved[(ssid_bytes(name), mode)] = ident.decode()
            rows = []
            for line in command("SCAN_RESULTS").splitlines()[1:]:
                fields = line.split(b"\t", 4)
                if len(fields) == 5:
                    _, freq, level, flags, name = fields
                    ssid = ssid_bytes(name)
                    rows.append(dict(ssid=ssid.hex(), mhz=int(freq), dbm=int(level),
                                     security=flags.decode("ascii"), saved={mode: ident for (s, mode), ident
                                                                          in saved.items() if s == ssid}))
            return rows

        if req["action"] != "connect":
            raise ValueError("unknown request")
        ssid = bytes.fromhex(req["ssid"])
        if not 1 <= len(ssid) <= 32:
            raise ValueError("invalid SSID")
        mode = req["mode"]
        if mode not in ("WPA-PSK", "SAE", "NONE"):
            raise ValueError("unsupported authentication")
        key = req.get("key", "")
        reuse = req.get("profile")
        before = profiles()
        if reuse is not None and not any(
                row[0].decode() == reuse and ssid_bytes(row[1]) == ssid and
                mode in command("GET_NETWORK " + row[0].decode() + " key_mgmt").decode().split()
                for row in before):
            raise ValueError("saved profile changed")
        if reuse is None and mode == "WPA-PSK" and not re.fullmatch("[0-9a-f]{64}", key):
            raise ValueError("invalid PSK")
        if reuse is None and mode == "SAE" and not 1 <= len(bytes.fromhex(key)) <= 63:
            raise ValueError("invalid SAE password")
        enabled = [row[0].decode() for row in before if b"[DISABLED]" not in row[3]]
        current = status()
        if reuse is not None and current.get(b"wpa_state") == b"COMPLETED" and current.get(b"id") == reuse.encode():
            return {"associated": True, "profile": reuse}
        net = reuse if reuse is not None else command("ADD_NETWORK").decode()
        if not net.isdigit():
            raise ValueError("could not create profile")
        try:
            prefix = "SET_NETWORK " + net + " "
            if reuse is None:
                ok(prefix + "ssid " + ssid.hex())
                ok(prefix + "key_mgmt " + mode)
            if reuse is None and mode == "WPA-PSK":
                ok(prefix + "psk " + key)
            elif reuse is None and mode == "SAE":
                ok(prefix + "sae_password " + key)
                ok(prefix + "ieee80211w 2")
            ok("SELECT_NETWORK " + net)
            deadline = time.monotonic() + 35
            while time.monotonic() < deadline:
                state = status()
                if state.get(b"wpa_state") == b"COMPLETED" and state.get(b"id") == net.encode():
                    break
                time.sleep(0.5)
            else:
                raise ValueError("association failed")
            for prev in enabled:
                ok("ENABLE_NETWORK " + prev + " no-connect")
            ok("SAVE_CONFIG")
        except Exception:
            if reuse is None:
                command("REMOVE_NETWORK " + net)
            elif reuse not in enabled:
                command("DISABLE_NETWORK " + reuse)
            previous = current.get(b"id", b"").decode()
            if previous in enabled:
                command("SELECT_NETWORK " + previous)
            for prev in enabled:
                command("ENABLE_NETWORK " + prev)
            raise
        return {"associated": True, "profile": net}


if __name__ == "__main__":
    try:
        print(json.dumps(run(json.load(sys.stdin))))
    except (OSError, ValueError) as err:
        print(json.dumps({"error": str(err)}))
        sys.exit(1)
