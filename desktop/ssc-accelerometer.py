#!/usr/bin/python3
"""Publish the SM-T295 accelerometer exposed by Qualcomm's ADSP."""
import ctypes
import fcntl
import os
from pathlib import Path
import re
import select
import socket
import struct
import time


LIBC = ctypes.CDLL(None, use_errno=True)
AF_MSM_IPC = 27
CONFIG_RULES = 0x8010C305
LOOKUP_SERVER = 0xC014C302
QMI_HEADER = struct.Struct("<BHHH")
IPC_ADDRESS = struct.Struct("=H2xB3xII4x")
RULES_LOADED = Path("/run/sm-t295-ipc-ready")
SAMPLE = Path("/run/sm-t295-acceleration")
VENDOR = Path("/proc/1/root/tmp/t295-vendor-ro/etc")
REGISTRY = Path("/proc/1/root/tmp/t295-persist-ro/sensors/sns.reg")
SMGR, ADSP, ACCEL = 0x100, 5, 0
REPORT_ID = b"\x08"
BUFFERING, INDICATION = 0x21, 0x22


def syscall(result):
    if result < 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))
    return result


def ipc_socket():
    return syscall(LIBC.socket(AF_MSM_IPC, socket.SOCK_DGRAM | socket.SOCK_CLOEXEC, 0))


def load_factory_rules():
    if RULES_LOADED.exists():
        return
    rules = []
    for name in ("sec_config", "sec_config_oem"):
        config = re.sub(r"/\*.*?\*/", "", (VENDOR / name).read_text(), flags=re.S)
        for line in filter(str.strip, config.splitlines()):
            service, instance, *groups = map(int, line.split(":"))
            if not groups:
                raise ValueError(f"No groups in {name}")
            rules.append(struct.pack("=iIII" + "I" * len(groups), len(groups), service, instance, 0, *groups))
    if not rules:
        raise ValueError("Empty factory IPC policy")
    fd = ipc_socket()
    try:
        for rule in rules:
            fcntl.ioctl(fd, CONFIG_RULES, rule)
    finally:
        os.close(fd)
    RULES_LOADED.touch()


def tlv(tag, data):
    return struct.pack("<BH", tag, len(data)) + data


def fields(data):
    result = {}
    while len(data) >= 3:
        tag, length = struct.unpack_from("<BH", data)
        if length > len(data) - 3:
            raise ValueError("Truncated QMI field")
        result[tag] = data[3:3 + length]
        data = data[3 + length:]
    if data:
        raise ValueError("Truncated QMI message")
    return result


def send(fd, address, kind, transaction, message, data):
    packet = QMI_HEADER.pack(kind, transaction, message, len(data)) + data
    syscall(LIBC.sendto(fd, packet, len(packet), socket.MSG_DONTWAIT, address, len(address)))


def receive(fd):
    packet = ctypes.create_string_buffer(8192)
    source = ctypes.create_string_buffer(IPC_ADDRESS.size)
    addrlen = ctypes.c_uint(IPC_ADDRESS.size)
    count = syscall(LIBC.recvfrom(fd, packet, len(packet), socket.MSG_DONTWAIT, source, ctypes.byref(addrlen)))
    if addrlen.value != IPC_ADDRESS.size or count < QMI_HEADER.size:
        return None
    kind, transaction, message, size = QMI_HEADER.unpack_from(packet)
    if count != QMI_HEADER.size + size:
        return None
    try:
        return source.raw, kind, transaction, message, fields(packet.raw[QMI_HEADER.size:count])
    except ValueError:
        return None


def read_group(fd, message, groups, registry):
    address, kind, transaction, code, params = message
    if IPC_ADDRESS.unpack(address)[2] != ADSP or kind != 0 or code != 4 or len(params.get(1, b"")) != 2:
        return
    group_id = int.from_bytes(params[1], "little")
    first, size = groups.get(group_id, (0, 0))
    data = registry[first:first + size] if first + size <= len(registry) else b""
    payload = tlv(2, struct.pack("<H", int(not data))) + tlv(3, params[1]) + tlv(4, struct.pack("<H", len(data)) + data)
    send(fd, address, 2, transaction, code, payload)


def sensor_address(fd):
    capacity = 8
    data = bytearray(struct.pack("=IIiiI", SMGR, 0, capacity, 0, 0) + bytes(capacity * 16))
    fcntl.ioctl(fd, LOOKUP_SERVER, data)
    count = min(capacity, struct.unpack_from("=i", data, 12)[0])
    for i in range(count):
        node, port, _, _ = struct.unpack_from("=4I", data, 20 + i * 16)
        if node == ADSP:
            return IPC_ADDRESS.pack(AF_MSM_IPC, 2, node, port)
    return None


def subscribe(fd, address):
    payload = tlv(1, REPORT_ID) + tlv(2, b"\x01") + tlv(3, struct.pack("<I", 6 << 16))
    payload += tlv(4, struct.pack("<BBBHHH", 1, ACCEL, 0, 3, 12, 1))
    send(fd, address, 0, 1, BUFFERING, payload)


def publish(message):
    source, kind, transaction, code, params = message
    report = params.get(3, b"")
    if kind != 4 or code != INDICATION or params.get(1) != REPORT_ID or len(report) < 17:
        return False
    if report[0] == 0 or len(report) != 1 + 16 * report[0]:
        return False
    x, y, z = struct.unpack_from("<iii", report, len(report) - 16)
    temp = SAMPLE.with_suffix(".new")
    temp.write_text(f"{time.monotonic():.3f} {x / 65536:.3f} {y / 65536:.3f} {z / 65536:.3f}\n")
    temp.replace(SAMPLE)
    return True


def main():
    os.umask(0o022)
    with Path("/run/sm-t295-ssc.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        load_factory_rules()
        registry = REGISTRY.read_bytes()
        groups = {}
        for line in Path(__file__).with_name("ssc-registry-groups.txt").read_text().splitlines():
            if line and not line.startswith("#"):
                key, offset, size = (int(value, 0) for value in line.split())
                groups[key] = (offset, size)
        servers = []
        client = ipc_socket()
        try:
            for service, instance in ((0x10F, 2), (0x118, 0x3202)):
                fd = ipc_socket()
                servers.append(fd)
                address = IPC_ADDRESS.pack(AF_MSM_IPC, 1, service, instance)
                syscall(LIBC.bind(fd, address, len(address)))
            address = None
            last_sample = 0.0
            while True:
                now = time.monotonic()
                if now - last_sample >= 4:
                    replacement = sensor_address(client)
                    if replacement != address or (address and last_sample):
                        os.close(client)
                        client = ipc_socket()
                    address = replacement
                    if address:
                        subscribe(client, address)
                    last_sample = now
                for fd in select.select([client, *servers], [], [], .6)[0]:
                    message = receive(fd)
                    if message is None:
                        continue
                    if fd in servers:
                        read_group(fd, message, groups, registry)
                    elif message[0] == address and publish(message):
                        last_sample = time.monotonic()
        finally:
            for fd in [client, *servers]:
                os.close(fd)
            SAMPLE.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
