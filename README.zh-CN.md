# 在 Samsung Galaxy Tab A 8.0 LTE（2019）上运行 Ubuntu

[English](README.md) · [Русский](README.ru.md) · 简体中文

在搭载 Snapdragon 429 的 Samsung **SM-T295** 上原生运行 Ubuntu 24.04。本仓库包含为这款 LTE 平板开发的 XFCE 桌面组件和硬件集成代码，测试使用 T295XXU4CUK4 固件中的原厂 Samsung 4.9.227 内核。

## 已在平板上验证的功能

- 800×1280 触摸桌面，支持四种屏幕方向和自动旋转。系统通过 Qualcomm ADSP 读取 Kionix KXTJ3 加速度计，并在实体平板上验证了竖屏和横屏切换。
- 在平板上搜索并连接 Wi-Fi，使用屏幕键盘输入密码，以及 DHCP、通过 Wi-Fi 使用 SSH 和通过 APT 更新已签名的 Ubuntu 软件包。
- 内置扬声器和麦克风。Ubuntu 播放了测试音，并通过内置麦克风检测到了该信号。
- 内置 Pronto 控制器支持搜索 BLE 和经典蓝牙设备。实体 Oklick 845M 已成功配对。在平板上使用两个模拟 BLE 设备验证了键盘与鼠标的同时输入和独立断开。蓝牙耳机音频仍在开发中。
- 首次启动向导支持英语、俄语和简体中文。系统组件的翻译取决于 Ubuntu 根文件系统中的区域设置和语言包。

## 开发环境

测试环境使用原厂内核启动只读 Ubuntu 根文件系统，并从 `/tmp/t295-data/sm-t295-ubuntu/root` 中可写的 arm64 Ubuntu 根文件系统启动 XFCE。可写根文件系统保存在平板现有 ext4 userdata 分区的独立目录中。冷启动后自动进入 XFCE 仍需验证。这些源码适用于已经能在该型号上启动 Ubuntu 的测试环境。

| 文件 | 目标位置 |
|---|---|
| `desktop/start-desktop`、`desktop/start-platform`、`desktop/serve-firmware` | `/tmp/t295-data/sm-t295-ubuntu/launch/`，所有者为 root，权限为 0755 |
| `desktop/` 中除桌面快捷方式以外的文件 | 可写根文件系统的 `/opt/sm-t295/` |
| `shared/` 中的 Python 和 Shell 脚本 | 可写根文件系统的 `/opt/k800/` |
| 两个目录中的桌面快捷方式 | 可写根文件系统的 `/usr/share/applications/` |

基础目录需要包含属于 root 的 `.installation` 文件，内容为 `sm-t295-ubuntu-v1`。主系统需要在 `/usr/local/bin/busybox` 提供 BusyBox，并正确挂载 `/proc`、`/sys` 和 `/dev`。在可写根文件系统中安装 XFCE、TigerVNC、Xvfb、xauth、x11-xserver-utils、Python 3、PyGObject、Pillow、Onboard、PulseAudio、ALSA 工具、wpa_supplicant、udhcpc 和 OpenSSH。为 Shell 启动脚本和 `wifi-lease.py` 设置执行权限。将蓝牙依赖安装到 `/opt/sm-t295/bluetooth-env`，创建虚拟环境时使用 `--system-site-packages` 以访问 GTK。首次启动向导和屏幕键盘启动器沿用 [K800 桌面环境](https://github.com/kardapolov/daje-k800-linux)。

使用 Wi-Fi 前，创建属于 root 且权限为 0600 的 `/home/.k800-wifi/wpa_supplicant.conf`，分别写入 `ctrl_interface=DIR=/run/wpa_supplicant GROUP=tablet` 和 `update_config=1`。如需使用 SSH，请生成服务器密钥并授权自己的公钥。原厂内核要求桌面应用加入组 ID 3003 才能使用普通网络套接字。音频设备使用组 ID 29。测试环境先启动桌面，再运行 `start-platform` 初始化硬件。

脚本会检查目标分区名称，从平板自身分区读取原厂固件和传感器注册表，并应用原厂混音器配置中的音频路由。本阶段发布源码。仓库排除了固件镜像、应用安装包、备份和单台设备的配置。

## 许可证

项目代码采用 [MIT](LICENSE)。SSC 注册表分组数据保留 [GPL-2.0-only](COPYING.GPL-2.0) 和上游作者署名。[Qualcomm 传感器注册表源码](https://github.com/yarons/linux_msm89x7/blob/gtowifi/android-7.2.8-r21/drivers/soc/qcom/qcom_sns_reg.c)
