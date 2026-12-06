#!/usr/bin/env python3
"""Decode an Annex B H.264 stream using the Samsung 4.9 msm_vidc ABI."""

import ctypes
import fcntl
import mmap
import os
import re
import select
import struct
import sys
import time
from contextlib import ExitStack
from fractions import Fraction


CAPTURE, OUTPUT, USERPTR = 9, 10, 2
SET_FORMAT, GET_FORMAT, REQUEST_BUFFERS = 0xc0d05605, 0xc0d05604, 0xc0145608
PREPARE_BUFFER, QUEUE_BUFFER, DEQUEUE_BUFFER = 0xc058565d, 0xc058560f, 0xc0585611
START_STREAM, STOP_STREAM = 0x40045612, 0x40045613
DEVICE_DIR = "/dev/sm-t295-video"
AUD = re.compile(rb"\x00\x00(?:\x00)?\x01\x09")
NAL = re.compile(rb"\x00\x00(?:\x00)?\x01")


class Plane(ctypes.Structure):
    _fields_ = [
        ("used", ctypes.c_uint), ("length", ctypes.c_uint), ("pointer", ctypes.c_ulong),
        ("offset", ctypes.c_uint), ("reserved", ctypes.c_uint * 11),
    ]


class Timeval(ctypes.Structure):
    _fields_ = [("sec", ctypes.c_long), ("usec", ctypes.c_long)]


class Buffer(ctypes.Structure):
    _fields_ = [
        ("index", ctypes.c_uint), ("type", ctypes.c_uint), ("used", ctypes.c_uint),
        ("flags", ctypes.c_uint), ("field", ctypes.c_uint), ("timestamp", Timeval),
        ("timecode", ctypes.c_ubyte * 16), ("sequence", ctypes.c_uint),
        ("memory", ctypes.c_uint), ("planes", ctypes.POINTER(Plane)), ("length", ctypes.c_uint),
        ("reserved2", ctypes.c_uint), ("reserved", ctypes.c_uint),
    ]


def control(fd, request, argument, description):
    try:
        fcntl.ioctl(fd, request, argument, True)
    except OSError as error:
        raise OSError(error.errno, f"{description}: {error.strerror}") from error


def configure(fd, port, fourcc, width, height, count):
    fmt = bytearray(208)
    struct.pack_into("=I4xII4s", fmt, 0, port, width, height, fourcc)
    control(fd, SET_FORMAT, fmt, "set video format")
    control(fd, GET_FORMAT, fmt, "read video format")
    if struct.unpack_from("=II4s", fmt, 8) != (width, height, fourcc):
        raise ValueError("the driver changed the requested format")
    sizes = [struct.unpack_from("=I", fmt, 28 + 20 * n)[0] for n in range(fmt[188])]
    if not sizes or len(sizes) > 2 or any(size > 16 * 1024 * 1024 for size in sizes):
        raise ValueError("unexpected driver buffer layout")
    req = bytearray(struct.pack("=5I", count, port, USERPTR, 0, 0))
    control(fd, REQUEST_BUFFERS, req, "request video buffers")
    count = struct.unpack_from("=I", req)[0]
    if not 1 <= count <= 32:
        raise ValueError("unexpected driver buffer count")
    return sizes, count


def allocate(ion, size, resources):
    if size == 0:
        return None
    data = bytearray(struct.pack("=QQIIII", size, 4096, 1 << 25, 0, 0, 0))
    control(ion, 0xc0204900, data, "allocate ION memory")
    handle = struct.unpack_from("=I", data, 24)[0]
    shared = bytearray(struct.pack("=Ii", handle, -1))
    try:
        control(ion, 0xc0084904, shared, "share ION buffer")
        fd = struct.unpack_from("=i", shared, 4)[0]
        resources.callback(os.close, fd)
    finally:
        control(ion, 0xc0044901, bytearray(struct.pack("=I", handle)), "free ION handle")
    mapped = resources.enter_context(mmap.mmap(fd, size, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE))
    return fd, mapped


def make_buffer(port, index, num_planes):
    planes = (Plane * num_planes)()
    buf = Buffer(index=index, type=port, memory=USERPTR, planes=planes, length=num_planes)
    return buf, planes


def submit(fd, command, port, index, memory, payload=b"", timestamp=0, flags=0):
    buf, planes = make_buffer(port, index, len(memory))
    for plane, allocation in zip(planes, memory):
        if allocation is not None:
            dma, mapped = allocation
            plane.pointer = ctypes.addressof(ctypes.c_char.from_buffer(mapped))
            plane.length = len(mapped)
            plane.reserved[0] = dma
    if payload:
        mapped = memory[0][1]
        if len(payload) > len(mapped):
            raise ValueError("encoded frame is larger than a driver buffer")
        mapped[:len(payload)] = payload
        planes[0].used = len(payload)
    buf.flags = flags
    buf.timestamp = Timeval(*divmod(timestamp, 1_000_000))
    control(fd, command, buf, "submit video buffer")


def dequeue(fd, port, num_planes):
    buf, planes = make_buffer(port, 0, num_planes)
    try:
        fcntl.ioctl(fd, DEQUEUE_BUFFER, buf, True)
    except BlockingIOError:
        return None
    return buf, planes[0].used


def access_units(source):
    pending = bytearray()
    search = 5
    while chunk := source.read1(128 * 1024):
        pending.extend(chunk)
        if len(pending) >= 5 and not AUD.match(pending):
            raise ValueError("the H.264 stream does not start with an access unit delimiter")
        while delimiter := AUD.search(pending, search):
            yield bytes(pending[:delimiter.start()])
            del pending[:delimiter.start()]
            search = 5
        if len(pending) > 8 * 1024 * 1024:
            raise ValueError("an H.264 access unit exceeds the input limit")
        search = max(5, len(pending) - 5)
    if pending and AUD.match(pending):
        yield bytes(pending)
    elif pending:
        raise ValueError("invalid H.264 access unit")


def initial_config(packet):
    entries = [(match.start(), packet[match.end()] & 31)
               for match in NAL.finditer(packet) if match.end() < len(packet)]
    sps = next((pos for pos, kind in entries if kind == 7), -1)
    idr = next((pos for pos, kind in entries if kind == 5), -1)
    if not 0 <= sps < idr or not any(sps < pos < idr and kind == 8 for pos, kind in entries):
        raise ValueError("H.264 stream does not begin with SPS, PPS and IDR")
    return packet[sps:idr], packet[:sps] + packet[idr:]


def write_frame(mapped, output, width, height, pitch, uv_offset):
    with memoryview(mapped) as frame:
        if pitch == width:
            output.write(frame[:width * height])
            output.write(frame[uv_offset:uv_offset + width * (height // 2)])
        else:
            for start, rows in ((0, height), (uv_offset, height // 2)):
                for pos in range(start, start + rows * pitch, pitch):
                    output.write(frame[pos:pos + width])


def decode(source, output, width, height, rate, skip=0):
    units = access_units(source)
    config, first = initial_config(next(units, b""))
    with ExitStack() as memory_stack:
        ion = os.open(f"{DEVICE_DIR}/ion", os.O_RDWR | os.O_CLOEXEC)
        memory_stack.callback(os.close, ion)
        with ExitStack() as decoder_stack:
            fd = os.open(f"{DEVICE_DIR}/decoder", os.O_RDWR | os.O_NONBLOCK | os.O_CLOEXEC)
            decoder_stack.callback(os.close, fd)
            sizes_in, count_in = configure(fd, OUTPUT, b"H264", width, height, 6)
            sizes_out, count_out = configure(fd, CAPTURE, b"NV12", width, height, 13)
            control(fd, 0xc008561c, bytearray(struct.pack("=Ii", 0x992045, 1)), "enable continued decode")
            for code in (2, 3, 5, 8, 10):
                sub = bytearray(struct.pack("=I28x", 0x08001000 + code))
                control(fd, 0x4020565a, sub, "subscribe to decoder event")
            inputs = [[allocate(ion, size, memory_stack) for size in sizes_in] for _ in range(count_in)]
            images = [[allocate(ion, size, memory_stack) for size in sizes_out] for _ in range(count_out)]
            for port, group in ((OUTPUT, inputs), (CAPTURE, images)):
                for index, allocation in enumerate(group):
                    submit(fd, PREPARE_BUFFER, port, index, allocation)
            for index, allocation in enumerate(images):
                submit(fd, QUEUE_BUFFER, CAPTURE, index, allocation)

            control(fd, START_STREAM, bytearray(struct.pack("=I", CAPTURE)), "start capture queue")
            submit(fd, QUEUE_BUFFER, OUTPUT, 0, inputs[0], config, flags=0x20000)
            control(fd, START_STREAM, bytearray(struct.pack("=I", OUTPUT)), "start input queue")

            sent, received, done = 0, 0, False
            pitch = (width + 127) & ~127
            uv_offset = pitch * ((height + 31) & ~31)
            if uv_offset + pitch * (height // 2) > sizes_out[0]:
                raise ValueError("the NV12 allocation is smaller than the expected frame")

            def feed(index):
                nonlocal sent, done, first
                if done:
                    return
                packet = first or next(units, None)
                first = b""
                if packet is None:
                    submit(fd, QUEUE_BUFFER, OUTPUT, index, inputs[index], flags=0x02000000)
                    done = True
                    return
                submit(fd, QUEUE_BUFFER, OUTPUT, index, inputs[index], packet, int(sent * 1_000_000 / rate))
                sent += 1

            for index in range(1, count_in):
                feed(index)
            poller = select.poll()
            poller.register(fd, select.POLLIN | select.POLLOUT | select.POLLPRI | select.POLLERR)
            deadline = time.monotonic() + 8
            while not done or received < sent:
                if time.monotonic() > deadline:
                    raise TimeoutError(f"Venus decoded {received} of {sent} submitted frames")
                events = poller.poll(100)
                if any(flags & select.POLLPRI for _, flags in events):
                    event = bytearray(136)
                    control(fd, 0x80885659, event, "read decoder event")
                    signal = struct.unpack_from("=I", event)[0]
                    if signal != 0x08001002:
                        raise RuntimeError(f"Venus reported event {signal:#x}")
                while (result := dequeue(fd, CAPTURE, len(sizes_out))) is not None:
                    buf, used = result
                    if buf.flags & 0x40:
                        raise RuntimeError("Venus reported a damaged output frame")
                    if used:
                        if received >= skip:
                            write_frame(images[buf.index][0][1], output, width, height, pitch, uv_offset)
                        received += 1
                        deadline = time.monotonic() + 8
                    if not done or received < sent:
                        submit(fd, QUEUE_BUFFER, CAPTURE, buf.index, images[buf.index])
                while (result := dequeue(fd, OUTPUT, len(sizes_in))) is not None:
                    feed(result[0].index)
                time.sleep(0.001)
            output.flush()
            for port in (OUTPUT, CAPTURE):
                control(fd, STOP_STREAM, bytearray(struct.pack("=I", port)), "stop video queue")
    if received <= skip:
        raise ValueError("the seek position is beyond the available video frames")
    suffix = f" ({skip} frames skipped before the requested position)" if skip else ""
    print(f"Venus decoded {received}/{sent} H.264 frames at {width}x{height}{suffix}", file=sys.stderr)


if __name__ == "__main__":
    try:
        if ctypes.sizeof(Buffer) != 88 or ctypes.sizeof(Plane) != 64:
            raise RuntimeError("the Venus backend requires the ARM64 V4L2 ABI")
        width, height = (int(value) for value in sys.argv[1:3])
        skip = int(sys.argv[4]) if len(sys.argv) > 4 else 0
        if skip < 0:
            raise ValueError("negative seek offset")
        decode(sys.stdin.buffer, sys.stdout.buffer, width, height, Fraction(sys.argv[3]), skip)
    except BrokenPipeError:
        os._exit(0)
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Venus: {error}", file=sys.stderr)
        sys.exit(1)
