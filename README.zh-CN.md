# 在 Samsung Galaxy Tab A 8.0 LTE（2019）上运行 Ubuntu

[English](README.md) · [Русский](README.ru.md) · 简体中文

在搭载 Snapdragon 429 的 Samsung **SM-T295** 上原生运行 Ubuntu 24.04。本仓库包含为这款 LTE 平板开发的 XFCE 桌面组件和硬件集成代码，测试使用 T295XXU4CUK4 固件中的原厂 Samsung 4.9.227 内核。

## 已在平板上验证的功能

- 800×1280 触摸桌面，支持四种屏幕方向和自动旋转。系统通过 Qualcomm ADSP 读取 Kionix KXTJ3 加速度计，并在实体平板上验证了竖屏和横屏切换。
- 本地桌面和应用菜单均显示图标。本地会话启动 `xfdesktop`，并在应用 XFCE 设置后启动面板。
- 在平板上搜索并连接 Wi-Fi，使用屏幕键盘输入密码，以及 DHCP、通过 Wi-Fi 使用 SSH 和通过 APT 更新已签名的 Ubuntu 软件包。
- 内置扬声器和麦克风。Ubuntu 播放了测试音，并通过内置麦克风检测到了该信号。
- 内置 Pronto 控制器支持搜索 BLE 和经典蓝牙设备。实体 Oklick 845M 已成功配对。在平板上使用两个模拟 BLE 设备验证了键盘与鼠标的同时输入和独立断开。后台服务可以重新连接已配对的 BLE 输入设备。蓝牙耳机音频仍在开发中。
- 首次启动向导支持英语、俄语和简体中文。系统组件的翻译取决于 Ubuntu 根文件系统中的区域设置和语言包。
- 可从 XFCE 的大按钮对话框关机。确认关机前请拔下 USB 线。
- 通过 Qualcomm Venus 硬件解码兼容的本地 H.264 MP4 文件。三星视频播放器支持音频、暂停和跳转。720p 和 1080p 测试视频的解码帧与软件解码结果一致。桌面和显示输出仍使用软件渲染，因此播放流畅度受到限制。

## 开发环境

测试环境使用原厂内核启动只读 Ubuntu 根文件系统，并从 `/tmp/t295-data/sm-t295-ubuntu/root` 中可写的 arm64 Ubuntu 根文件系统启动 XFCE。可写根文件系统保存在平板现有 ext4 userdata 分区的独立目录中。已验证仅使用电池冷启动时会自动进入 XFCE。这些源码适用于已经能在该型号上启动 Ubuntu 的安装环境。

| 文件 | 目标位置 |
|---|---|
| `desktop/start-desktop`、`desktop/start-platform`、`desktop/serve-firmware`、`desktop/poweroff` | `/tmp/t295-data/sm-t295-ubuntu/launch/`，所有者为 root，权限为 0755 |
| `desktop/` 中除桌面快捷方式以外的文件 | 可写根文件系统的 `/opt/sm-t295/` |
| `shared/` 中的 Python 和 Shell 脚本 | 可写根文件系统的 `/opt/k800/` |
| 两个目录中的桌面快捷方式 | 可写根文件系统的 `/usr/share/applications/` |

基础目录需要包含属于 root 的 `.installation` 文件，内容为 `sm-t295-ubuntu-v1`。主系统需要在 `/usr/local/bin/busybox` 提供 BusyBox，并正确挂载 `/proc`、`/sys` 和 `/dev`。在可写根文件系统中安装 XFCE（含 `xfdesktop4`）、TigerVNC、Xvfb、xauth、x11-xserver-utils、Python 3、PyGObject、Pillow、`python3-xlib`、Onboard、PulseAudio、ALSA 工具、wpa_supplicant、udhcpc 和 OpenSSH。为 Shell 启动脚本和 `wifi-lease.py` 设置执行权限。将蓝牙依赖安装到 `/opt/sm-t295/bluetooth-env`，创建虚拟环境时使用 `--system-site-packages` 以访问 GTK。首次启动向导和屏幕键盘启动器沿用 [K800 桌面环境](https://github.com/kardapolov/daje-k800-linux)。

使用 Wi-Fi 前，创建属于 root 且权限为 0600 的 `/home/.k800-wifi/wpa_supplicant.conf`，分别写入 `ctrl_interface=DIR=/run/wpa_supplicant GROUP=tablet` 和 `update_config=1`。如需使用 SSH，请生成服务器密钥并授权自己的公钥。原厂内核要求桌面应用加入组 ID 3003 才能使用普通网络套接字。音频设备使用组 ID 29。测试环境先启动桌面，再运行 `start-platform` 初始化硬件。

脚本会检查目标分区名称，从平板自身分区读取原厂固件和传感器注册表，并应用原厂混音器配置中的音频路由。本阶段发布源码。仓库排除了固件镜像、应用安装包、备份和单台设备的配置。

## 远程桌面和应用

- **RDP。** 在可写根文件系统中安装 `xrdp`、`tigervnc-standalone-server`、`xfce4-session` 和 `xterm`。为用于 RDP 登录的 Ubuntu 帐户设置密码。在 `/etc/xrdp/xrdp.ini` 的 `[Globals]` 段设置 `autorun=Xvnc`，在 `[Xvnc]` 段设置 `xserverbpp=24`。创建 `/etc/sm-t295/xrdp-enabled` 以在开机时启动服务。原厂内核缺少测试过的 Xorg 后端所需的 System V IPC。24 位 Xvnc 会话可修复终端背景透明的问题。[xrdp 文档](https://github.com/neutrinolabs/xrdp/blob/devel/docs/man/xrdp.ini.5.in)
- **三星视频播放器。** 安装 `ffmpeg` 和 `mpv`。为 `/opt/sm-t295/video-player.py` 和 `/opt/sm-t295/video-devices` 设置执行权限。系统已启动时可运行 `sudo /opt/sm-t295/video-devices`；开机时由 `start-platform` 调用。Venus 用于解码兼容 MP4 中最高 1080p、30 帧/秒的逐行 8 位 H.264 视频。其他文件使用软件解码。
- **Firefox。** Mozilla 官方 arm64 Debian 软件包可在 XFCE 中运行。按照 Mozilla 的说明在可写根文件系统中配置 APT 软件源，再将 Firefox 设为 XFCE 的默认浏览器。俄语界面使用 `firefox-l10n-ru`。[Mozilla 安装指南](https://support.mozilla.org/zh-CN/kb/install-firefox-linux)
- **关机。** 快捷方式通过 `sudo` 调用主系统的关机脚本。脚本及其上级目录应仅允许受信任的管理员写入。若授权桌面用户关机，请仅授权这一条明确的命令 `/usr/sbin/chroot /proc/1/root /tmp/t295-data/sm-t295-ubuntu/launch/poweroff`。

## 许可证

项目代码采用 [MIT](LICENSE)。SSC 注册表分组数据保留 [GPL-2.0-only](COPYING.GPL-2.0) 和上游作者署名。[Qualcomm 传感器注册表源码](https://github.com/yarons/linux_msm89x7/blob/gtowifi/android-7.2.8-r21/drivers/soc/qcom/qcom_sns_reg.c)
