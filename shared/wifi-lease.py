#!/usr/bin/python3
import ipaddress
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def ip(*args):
    subprocess.run(["ip", "-4", *args], check=True)


def main():
    if os.environ.get("interface") != "wlan0":
        return
    event = sys.argv[1]
    if event == "deconfig":
        ip("addr", "flush", "dev", "wlan0", "scope", "global")
        return
    if event not in ("bound", "renew"):
        return
    addr = ipaddress.IPv4Interface(os.environ["ip"] + "/" + os.environ["subnet"])
    routers = [str(ipaddress.IPv4Address(x)) for x in os.environ.get("router", "").split()]
    dns = [str(ipaddress.IPv4Address(x)) for x in os.environ.get("dns", "").split()]
    ip("addr", "replace", str(addr), "dev", "wlan0")
    if routers:
        ip("route", "replace", "default", "via", routers[0], "dev", "wlan0", "metric", "600")
    if dns:
        with tempfile.NamedTemporaryFile(mode="w", dir="/etc", delete=False) as out:
            for server in dns[:3]:
                out.write(f"nameserver {server}\n")
        Path(out.name).chmod(0o644)
        os.replace(out.name, "/etc/resolv.conf")


if __name__ == "__main__":
    main()
