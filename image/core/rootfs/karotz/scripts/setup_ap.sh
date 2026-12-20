#!/bin/sh
# SPDX-License-Identifier: MIT
# The setup Wi-Fi: an open network named LapinLibre-XXXX (the last 4 digits of the rabbit's MAC
# address) for MINUTES minutes (default 15), when the rabbit can't join its own (startup.sh). A
# phone or computer that joins it gets an address (udhcpd), every name answers 192.168.4.1
# (dnsd), and the rabbit's web page is there: its Settings take the Wi-Fi and the app server, and
# restart the rabbit. The nose pulses blue meanwhile. The network is open because the rabbit has
# no screen to show a password; it offers only the web page, which keeps its own password.
# wpa_supplicant makes the access point (mode=2: Buildroot's WPA_SUPPLICANT_AP_SUPPORT, nl80211).
MINUTES=${1:-15}
RUN=/var/run/setup-ap
ON=/var/run/setup-ap.on
ADDR=192.168.4.1
LED=/karotz/bin/led

log() {
    logger -t setup-ap "$*"
}

stop() {
    for pid in $RUN/*.pid; do
        [ -f "$pid" ] && kill "$(cat "$pid")" 2> /dev/null
    done
    killall led 2> /dev/null
    ifconfig wlan0 0.0.0.0 down 2> /dev/null
    rm -rf $RUN $ON
}

mac=$(cat /sys/class/net/wlan0/address 2> /dev/null | tr -d ':' | tr a-f A-F)
[ ${#mac} -ge 4 ] || { log "no wlan0: no setup Wi-Fi"; exit 1; }
ssid="LapinLibre-${mac#"${mac%????}"}"

killall wpa_supplicant udhcpc 2> /dev/null
sleep 1
rm -rf $RUN
mkdir -p $RUN /var/lib/misc
ifconfig wlan0 $ADDR netmask 255.255.255.0 up || { log "wlan0 can't take $ADDR"; stop; exit 1; }

cat > $RUN/wpa.conf << END
ctrl_interface=$RUN/ctrl
ap_scan=2
network={
    ssid="$ssid"
    mode=2
    frequency=2437
    key_mgmt=NONE
}
END
cat > $RUN/udhcpd.conf << END
start 192.168.4.10
end 192.168.4.60
interface wlan0
lease_file $RUN/leases
pidfile $RUN/udhcpd.pid
option subnet 255.255.255.0
option router $ADDR
option dns $ADDR
option lease 600
END
echo "* $ADDR" > $RUN/dnsd.conf
: > $RUN/leases

if ! wpa_supplicant -B -iwlan0 -Dnl80211 -c$RUN/wpa.conf -P$RUN/wpa.pid; then
    log "the Wi-Fi can't make an access point (driver or wpa_supplicant without AP mode)"
    stop
    exit 1
fi
udhcpd $RUN/udhcpd.conf || log "udhcpd didn't start"
dnsd -d -c $RUN/dnsd.conf -i $ADDR -t 60 && pidof dnsd > $RUN/dnsd.pid
echo "$ssid" > $ON
killall led 2> /dev/null
$LED -l 0000FF -p 000000 -d 900 &
echo $! > $RUN/led.pid
log "setup Wi-Fi $ssid open for $MINUTES minutes: join it and open http://$ADDR"

# Until the time is up. The web page's settings restart the rabbit themselves.
left=$((MINUTES * 60))
while [ $left -gt 0 ] && [ ! -e $RUN/stop ]; do
    sleep 5
    left=$((left - 5))
done
log "setup Wi-Fi closed"
stop
exit 0
