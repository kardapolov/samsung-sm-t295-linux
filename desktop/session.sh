#!/bin/sh
set -eu
export DISPLAY=:57 XAUTHORITY="$HOME/.Xauthority" XDG_RUNTIME_DIR=/run/user/1000
export PATH=/usr/local/bin:/usr/bin:/bin:/usr/games:/usr/sbin:/sbin
export LANG=en_US.UTF-8 LANGUAGE=en XDG_CURRENT_DESKTOP=XFCE NO_AT_BRIDGE=1
case "$(cat "$HOME/.config/k800/language" 2>/dev/null || true)" in
    ru) LANG=ru_RU.UTF-8; LANGUAGE=ru ;;
    zh_CN) LANG=zh_CN.UTF-8; LANGUAGE=zh_CN ;;
esac
export LC_ALL="$LANG"
cd "$HOME"
if [ ! -s "$XAUTHORITY" ]; then
    touch "$XAUTHORITY"
    chmod 600 "$XAUTHORITY"
    xauth add "$DISPLAY" . "$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')"
fi
wait_x() {
    for attempt in $(seq 1 35); do
        timeout 1 xrandr >/dev/null 2>&1 && return 0
        kill -0 "$server" 2>/dev/null || return 1
        sleep .2
    done
    return 1
}
server=
auto_rotation=
bluetooth=
cleanup() {
    for pid in "$bluetooth" "$auto_rotation" "$server"; do
        if [ -n "$pid" ]; then kill "$pid" 2>/dev/null || true; fi
    done
}
trap cleanup EXIT
export SM_T295_ROTATION=0
rm -f "$XDG_RUNTIME_DIR/sm-t295-orientation"
if command -v Xtigervnc >/dev/null && python3 -c 'from PIL import ImageGrab'; then
    Xtigervnc "$DISPLAY" -geometry 800x1280 -depth 24 -noreset -nolisten tcp -localhost -rfbport -1 -auth "$XAUTHORITY" -extension GLX >"$XDG_RUNTIME_DIR/xserver.log" 2>&1 &
    server=$!
    if wait_x && xrandr | grep -qw 1280x800; then
        SM_T295_ROTATION=1
    else
        kill "$server" 2>/dev/null || true
        wait "$server" || true
    fi
fi
if [ "$SM_T295_ROTATION" = 0 ]; then
    Xvfb "$DISPLAY" -noreset -nolisten tcp -auth "$XAUTHORITY" -screen 0 800x1280x24 -extension GLX -extension MIT-SHM -fbdir "$XDG_RUNTIME_DIR/frames" >"$XDG_RUNTIME_DIR/xserver.log" 2>&1 &
    server=$!
    wait_x
fi
dbus-update-activation-environment DISPLAY XAUTHORITY HOME XDG_RUNTIME_DIR LANG LC_ALL LANGUAGE PATH
xset -dpms s off >/dev/null 2>&1 || true
xsetroot -solid '#30445a'
setxkbmap -layout us,ru -option '' -option grp:alt_shift_toggle -option grp:menu_toggle
xfsettingsd --no-daemon >"$XDG_RUNTIME_DIR/settings.log" 2>&1 &
xfwm4 --compositor=off >"$XDG_RUNTIME_DIR/wm.log" 2>&1 &
# The panel builds its menu using the GTK settings available at startup.
if ! timeout 5 python3 - <<'PY'
from contextlib import closing
from time import sleep
from Xlib import display

with closing(display.Display()) as connection:
    selection = connection.intern_atom(f"_XSETTINGS_S{connection.get_default_screen()}")
    settings = connection.intern_atom("_XSETTINGS_SETTINGS")
    while True:
        owner = connection.get_selection_owner(selection)
        if owner and owner.get_full_property(settings, settings) is not None:
            break
        sleep(0.1)
PY
then
    printf '%s\n' 'XFCE settings unavailable before panel startup' >&2
fi
xfce4-panel >"$XDG_RUNTIME_DIR/panel.log" 2>&1 &
xfdesktop >"$XDG_RUNTIME_DIR/xfdesktop.log" 2>&1 &
python3 /opt/k800/first-run.py --first-run >"$XDG_RUNTIME_DIR/setup.log" 2>&1 &
if [ -x /opt/sm-t295/bluetooth-discovery.py ]; then
    /opt/sm-t295/bluetooth-discovery.py --background >"$XDG_RUNTIME_DIR/bluetooth.log" 2>&1 &
    bluetooth=$!
fi
if [ "$SM_T295_ROTATION" = 1 ]; then
    /opt/sm-t295/auto-rotate.py >"$XDG_RUNTIME_DIR/auto-rotate.log" 2>&1 &
    auto_rotation=$!
fi
python3 -u /opt/sm-t295/display.py
