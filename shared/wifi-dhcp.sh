#!/bin/sh
set -eu
[ "$1" = wlan0 ] || exit 0
exec 9>/run/k800-wlan-dhcp.lock
flock 9
state=/run/k800-wlan-dhcp.state
id=$(wpa_cli -i wlan0 status | sed -n 's/^id=//p')
connected=$(wpa_cli -i wlan0 status | sed -n 's/^wpa_state=//p')
if [ -f "$state" ]; then
    read -r previous pid <"$state"
    if [ "$(cat "/proc/$pid/comm" 2>/dev/null || :)" = udhcpc ]; then
        if [ "$connected" = COMPLETED ] && [ "$previous" = "$id" ]; then exit 0; fi
        kill "$pid" 2>/dev/null || :
        for n in $(seq 1 20); do
            [ -e "/proc/$pid" ] || break
            sleep .05
        done
    fi
    rm -f "$state"
fi
ip -4 addr flush dev wlan0 scope global
if [ "$connected" = COMPLETED ] && [ -n "$id" ]; then
    udhcpc -f -i wlan0 -s /opt/k800/wifi-lease.py -t 3 -T 3 -A 5 9>&- </dev/null >/run/k800-wlan-dhcp.log 2>&1 &
    echo "$id $!" >"$state"
fi
