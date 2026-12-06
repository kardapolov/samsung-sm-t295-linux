#!/usr/bin/env python3
"""Play local files with mpv and use Venus for compatible H.264 video."""

import json
import os
import subprocess
import sys
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path


MPV = (
    "/usr/bin/mpv", "--vo=x11", "--hwdec=no", "--force-window=yes", "--autofit=95%x85%",
    "--sws-scaler=fast-bilinear", "--sws-fast=yes", "--sws-allow-zimg=no",
)
FFMPEG = ("/usr/bin/ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error")
DEVICES = Path("/dev/sm-t295-video")


@dataclass(frozen=True)
class Video:
    width: int
    height: int
    rate: Fraction
    duration: Fraction
    start: Fraction


def choose_file():
    import gi

    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk

    dialog = Gtk.FileChooserNative.new("Samsung Video", None, Gtk.FileChooserAction.OPEN, None, None)
    if dialog.run() == Gtk.ResponseType.ACCEPT:
        return Path(dialog.get_filename())
    return None


def hardware_format(path):
    if not all(os.access(DEVICES / node, os.R_OK | os.W_OK) for node in ("decoder", "ion")):
        return None
    result = subprocess.run(
        ("/usr/bin/ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)),
        capture_output=True, check=True, timeout=8,
    )
    metadata = json.loads(result.stdout)
    video = next((stream for stream in metadata["streams"] if stream.get("codec_type") == "video"), {})
    if (video.get("codec_name") != "h264" or video.get("pix_fmt") != "yuv420p"
            or video.get("field_order") != "progressive" or video.get("sample_aspect_ratio") != "1:1"
            or video.get("disposition", {}).get("attached_pic") or video.get("side_data_list")
            or video.get("tags", {}).get("rotate") or not path.is_file()
            or "mov" not in metadata["format"]["format_name"].split(",")):
        return None
    width, height = video["width"], video["height"]
    rates = (video["avg_frame_rate"], video["r_frame_rate"])
    if "0/0" in rates:
        return None
    rate = Fraction(rates[0])
    start = Fraction(metadata["format"].get("start_time", "0"))
    video_start = Fraction(video.get("start_time", "0"))
    duration = Fraction(video.get("duration") or metadata["format"]["duration"])
    if (not 64 <= min(width, height) or max(width, height) > 1920
            or min(width, height) > 1080 or width % 2 or height % 2
            or not 1 <= rate <= 30 or Fraction(rates[1]) != rate
            or abs(video_start - start) > 1 / rate or duration <= 0):
        return None
    return Video(width, height, rate, duration, start)


def stop_process(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def seek_offsets(path, video, position):
    target = max(Fraction(0), min(Fraction(str(position)), video.duration - 1 / video.rate))
    if target == 0:
        return Fraction(0), 0, Fraction(0)
    result = subprocess.run(
        ("/usr/bin/ffprobe", "-v", "error", "-select_streams", "v:0", "-read_intervals",
         f"{float(video.start + target):.6f}%+#1", "-show_entries", "packet=pts_time,flags",
         "-of", "json", str(path)),
        capture_output=True, check=True, timeout=5,
    )
    packets = json.loads(result.stdout).get("packets", [])
    if not packets or "K" not in packets[0].get("flags", ""):
        raise ValueError("no suitable video keyframe at the seek position")
    keyframe = max(Fraction(0), Fraction(packets[0]["pts_time"]) - video.start)
    skip = max(0, round((target - keyframe) * video.rate))
    return keyframe, skip, keyframe + skip / video.rate


@contextmanager
def hardware_segment(path, fmt, log, position, paused, window, ipc):
    width, height, rate = fmt.width, fmt.height, fmt.rate
    keyframe, skip, actual = seek_offsets(path, fmt, position)
    if position:
        print(f"Seek {position:.3f}s: keyframe {float(keyframe):.3f}s, discard {skip}, "
              f"start {float(actual):.3f}s", file=log, flush=True)
    # Seek just past the indexed packet to avoid rounding to the previous GOP.
    input_seek = ("-ss", f"{float(keyframe + 1 / (4 * rate)):.6f}") if keyframe else ()
    audio_seek = ("-ss", f"{float(actual):.6f}") if actual else ()
    with ExitStack() as processes:
        demuxer = subprocess.Popen(
            FFMPEG + input_seek + ("-i", str(path), "-map", "0:v:0", "-c:v", "copy", "-bsf:v",
                      "h264_mp4toannexb,h264_metadata=aud=insert", "-f", "h264", "pipe:1"),
            stdout=subprocess.PIPE, stderr=log,
        )
        processes.callback(stop_process, demuxer)
        processes.enter_context(demuxer.stdout)
        decoder = subprocess.Popen(
            (sys.executable, str(Path(__file__).with_name("venus-decode.py")),
             str(width), str(height), str(rate), str(skip)),
            stdin=demuxer.stdout, stdout=subprocess.PIPE, stderr=log,
        )
        processes.callback(stop_process, decoder)
        processes.enter_context(decoder.stdout)
        demuxer.stdout.close()
        muxer = subprocess.Popen(
            FFMPEG + ("-f", "rawvideo", "-pixel_format", "nv12", "-video_size", f"{width}x{height}",
                      "-framerate", str(rate), "-i", "pipe:0") + audio_seek +
                     ("-i", str(path), "-map", "0:v:0", "-map", "1:a:0?", "-c:v", "copy", "-c:a", "pcm_s16le",
                      "-max_interleave_delta", "100000", "-f", "nut", "pipe:1"),
            stdin=decoder.stdout, stdout=subprocess.PIPE, stderr=log,
        )
        processes.callback(stop_process, muxer)
        processes.enter_context(muxer.stdout)
        decoder.stdout.close()
        player = subprocess.Popen(
            MPV + ("--cache=no", "--demuxer-readahead-secs=0.25", "--no-osc", "--no-input-default-bindings",
                   "--no-input-vo-keyboard", f"--wid={window}", f"--input-ipc-server={ipc}",
                   f"--pause={'yes' if paused else 'no'}", "-"),
            stdin=muxer.stdout, stdout=log, stderr=log,
        )
        processes.callback(stop_process, player)
        muxer.stdout.close()
        yield player, decoder, float(actual)


def main():
    software = len(sys.argv) > 1 and sys.argv[1] == "--software"
    args = sys.argv[2:] if software else sys.argv[1:]
    path = Path(args[0]) if args else choose_file()
    if path is None:
        return 0
    path = path.resolve()
    if not path.is_file():
        return 1
    log_path = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "sm-t295-video.log"
    with log_path.open("w") as log:
        position = 0
        if not software:
            try:
                fmt = hardware_format(path)
                if fmt:
                    from video_controls import play

                    print(f"Playing with Venus: {fmt.width}x{fmt.height} at {fmt.rate} fps", file=log, flush=True)
                    def segment(position, paused, window, ipc):
                        return hardware_segment(path, fmt, log, position, paused, window, ipc)

                    success, position = play(path.name, float(fmt.duration), fmt.width / fmt.height, segment, log)
                    if success:
                        return 0
                    print("Venus playback failed; retrying with software decoding", file=log, flush=True)
            except (KeyError, OSError, ValueError, subprocess.SubprocessError) as error:
                print(f"Venus unavailable: {error}", file=log, flush=True)
        print("Playing with software decoding", file=log, flush=True)
        return subprocess.call(MPV + (f"--start={position:.6f}", f"--title={path.name} · MPV", "--", str(path)),
                               stdout=log, stderr=log)


if __name__ == "__main__":
    sys.exit(main())
