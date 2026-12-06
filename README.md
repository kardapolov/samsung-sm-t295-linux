# Ubuntu on the Samsung Galaxy Tab A 8.0 LTE (2019)

English · [Русский](README.ru.md) · [简体中文](README.zh-CN.md)

Native Ubuntu 24.04 on the Samsung **SM-T295** with a Snapdragon 429. This repository contains the XFCE desktop overlay and hardware integration developed on the LTE tablet with Samsung's 4.9.227 kernel from T295XXU4CUK4.

## What works on the tablet

- The 800×1280 touchscreen desktop, with four orientations and automatic rotation. The Kionix KXTJ3 is read through the Qualcomm ADSP. Portrait-to-landscape rotation was confirmed on the physical tablet.
- Local desktop icons and application menu icons. The local session starts `xfdesktop` and waits for XFCE settings before starting the panel.
- Wi-Fi discovery and connection from the tablet, a touch keyboard for the password field, DHCP, SSH over Wi-Fi and signed Ubuntu package updates through APT.
- The internal speakers and microphone. Ubuntu played a test tone and captured it through the built-in microphone.
- Bluetooth LE and Classic discovery on the built-in Pronto controller. The physical Oklick 845M paired successfully. Simultaneous keyboard and mouse input, including independent disconnect, was verified with two emulated BLE peripherals on the tablet. Previously paired BLE input devices can reconnect from the background service. Bluetooth headset audio is pending.
- A first-run wizard with English, Russian and Simplified Chinese options. System component translations depend on the locales and language packs installed in the Ubuntu root.
- Touch-friendly shutdown from XFCE. Unplug USB power before confirming shutdown.
- Hardware decoding of compatible local H.264 MP4 files through Qualcomm Venus, with sound, pause and seeking in Samsung Video. Decoded 720p and 1080p test frames matched the software reference. The desktop and display output still use software rendering, which limits playback smoothness.

## Development setup

The tested installation boots a read-only Ubuntu root with the stock kernel and runs XFCE from a writable Ubuntu arm64 root at `/tmp/t295-data/sm-t295-ubuntu/root`. The latter lives in a dedicated directory on the tablet's existing ext4 userdata partition. Automatic XFCE startup was verified from a cold boot on battery. Use these sources with an already bootable Ubuntu setup for this model.

| Files | Destination inside the setup |
|---|---|
| `desktop/start-desktop`, `desktop/start-platform`, `desktop/serve-firmware`, `desktop/poweroff` | `/tmp/t295-data/sm-t295-ubuntu/launch/`, owner root and mode 0755 |
| Other files in `desktop/` except desktop entries | `/opt/sm-t295/` in the writable root |
| Python and shell files in `shared/` | `/opt/k800/` in the writable root |
| Desktop entries from both directories | `/usr/share/applications/` in the writable root |

The base directory requires a root-owned `.installation` containing `sm-t295-ubuntu-v1`. The host needs BusyBox at `/usr/local/bin/busybox` and working `/proc`, `/sys` and `/dev`. In the writable root, install XFCE with `xfdesktop4`, TigerVNC, Xvfb, xauth, x11-xserver-utils, Python 3 with PyGObject, Pillow and `python3-xlib`, Onboard, PulseAudio, ALSA utilities, wpa_supplicant, udhcpc and OpenSSH. Make the shell launchers and `wifi-lease.py` executable. Install the Bluetooth requirements into a Python virtual environment at `/opt/sm-t295/bluetooth-env` using `--system-site-packages` for GTK. The first-run wizard and keyboard launcher use the [K800 desktop base](https://github.com/kardapolov/daje-k800-linux).

Before trying Wi-Fi, create a root-owned `/home/.k800-wifi/wpa_supplicant.conf` with mode 0600 and set `ctrl_interface=DIR=/run/wpa_supplicant GROUP=tablet` and `update_config=1` on separate lines. Generate your own SSH host keys and authorize your public key if using SSH. The stock kernel requires group ID 3003 for ordinary desktop network sockets. The audio devices use group ID 29. The host starts the desktop first, then runs `start-platform` to initialize hardware.

The hardware scripts check the target partition names, load firmware and sensor registry data from the tablet's own partitions and apply routes from Samsung's stock mixer configuration. The repo provides source at this stage. Firmware images, application packages, backups and local device configuration are excluded.

## Remote desktop and applications

- **RDP.** Install `xrdp`, `tigervnc-standalone-server`, `xfce4-session` and `xterm` in the writable root. Configure an Ubuntu user password for RDP. In `/etc/xrdp/xrdp.ini`, set `autorun=Xvnc` under `[Globals]` and `xserverbpp=24` under `[Xvnc]`. Create `/etc/sm-t295/xrdp-enabled` to start the service at boot. The stock kernel lacks System V IPC, which the tested Xorg backend needed. A 24-bit Xvnc session fixes the transparent terminal background. [xrdp documentation](https://github.com/neutrinolabs/xrdp/blob/devel/docs/man/xrdp.ini.5.in)
- **Samsung Video.** Install `ffmpeg` and `mpv`. Make `/opt/sm-t295/video-player.py` and `/opt/sm-t295/video-devices` executable. Run `sudo /opt/sm-t295/video-devices` once for the current boot or let `start-platform` run it at boot. The player uses Venus for compatible progressive 8-bit H.264 MP4 files up to 1080p at 30 fps. It falls back to software decoding for other files.
- **Firefox.** The official Mozilla arm64 Debian package works in XFCE. Follow Mozilla's APT instructions in the writable root, then select Firefox as XFCE's preferred browser. The Russian interface uses `firefox-l10n-ru`. [Mozilla installation guide](https://support.mozilla.org/en-US/kb/install-firefox-linux)
- **Power off.** The launcher calls the host shutdown helper through `sudo`. Keep the helper and its parent directories writable only by trusted administrators. If delegating shutdown to the desktop user, authorize only the exact command `/usr/sbin/chroot /proc/1/root /tmp/t295-data/sm-t295-ubuntu/launch/poweroff`.

## Licensing

Project code is under [MIT](LICENSE). The SSC registry group table retains [GPL-2.0-only](COPYING.GPL-2.0) and its upstream attribution. [Qualcomm sensor registry source](https://github.com/yarons/linux_msm89x7/blob/gtowifi/android-7.2.8-r21/drivers/soc/qcom/qcom_sns_reg.c)
