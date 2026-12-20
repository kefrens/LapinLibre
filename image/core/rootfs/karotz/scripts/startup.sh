#!/bin/sh
# SPDX-License-Identifier: MIT
# The start, run once by init: the time zone, cron, the Wi-Fi (network.sh; new settings from the
# web page are tried and put back when they fail; without a network, the setup Wi-Fi for 15
# minutes, setup_ap.sh), then the services
# (/etc/init.d/S??*), the clock and the ready signal. The nose pulses cyan while it waits for the
# Wi-Fi and the clock. Without a network the nose turns solid red and the Wi-Fi is retried in the background until
# it comes up; the services start then. init's other lines (SSH, telnet, power) don't wait for it.
PATH=/bin:/sbin:/usr/bin:/usr/sbin:/karotz/bin:/usr/karotz/bin
export PATH
LED=/karotz/bin/led
NETWORK_WAIT=60
RETRY_EVERY=30
INITD=/etc/init.d
IMMORTALDOG=/usr/karotz/bin/immortaldog
NTPD_PID=/var/run/karotz/ntpd.pid
NTP_SERVER=pool.ntp.org
CONF=/usr/etc/conf
# A new Wi-Fi network from the web page's settings (applysettings.sh --pending): it gets this long
# to give an address, else the old settings come back and the rabbit restarts with them.
TRIAL=$CONF/network.trial
TRIAL_WAIT=120
# Without a network: the setup Wi-Fi stays open this long (minutes), then the retries go on.
SETUP_AP_MINUTES=15
RESULT=$CONF/web/pending.result
# Before this time (2026-01-01) the clock counts as not set, as karotzVM's HTTPS counts it.
CLOCK_SET_AFTER=1767225600

log() {
    echo "startup: $*"
    logger -t startup "$*" 2> /dev/null
}

# The nose, from the led tool (led-daemon isn't running yet): any running led is stopped first.
nose_waiting() {
    killall led 2> /dev/null
    $LED -l 00FFFF -p 000000 -d 400 &
}
nose_red() {
    killall led 2> /dev/null
    $LED -l FF0000
}

# nose_pulse COLOR SPEED: the nose pulsing between COLOR and black for good, from led-daemon.
nose_pulse() {
    dbus-send --system --print-reply --dest=com.mindscape.karotz.Led /com/mindscape/karotz/Led \
        com.mindscape.karotz.KarotzInterface.pulse string:"" string:"$1" string:000000 int32:"$2" int32:-1 \
        > /dev/null 2>&1
}

# Is the clock set (by ntpd)?
clock_set() {
    [ "$(date +%s)" -ge $CLOCK_SET_AFTER ]
}

# Is led-daemon on the system bus?
led_daemon_up() {
    dbus-send --system --print-reply --dest=org.freedesktop.DBus / org.freedesktop.DBus.NameHasOwner \
        string:com.mindscape.karotz.Led 2> /dev/null | grep -q 'boolean true'
}

# The first try at the network. On a trial of new Wi-Fi settings: kept when they work, else the
# old ones (.prev) are put back and the rabbit restarts.
network_first() {
    [ -e $TRIAL ] || { /karotz/scripts/network.sh $NETWORK_WAIT; return; }
    if /karotz/scripts/network.sh $TRIAL_WAIT; then
        rm -f $TRIAL $CONF/wpa.conf.prev $CONF/network.conf.prev
        log "the new Wi-Fi settings work"
        return 0
    fi
    log "no address with the new Wi-Fi settings in $TRIAL_WAIT s: the old ones are back, restarting"
    for f in wpa.conf network.conf; do
        [ -f $CONF/$f.prev ] && mv -f $CONF/$f.prev $CONF/$f
    done
    rm -f $TRIAL
    [ -d $CONF/web ] && echo "network reverted" > $RESULT
    reboot
    exit 0
}

# Everything that needs the network: the services, the clock, the ready signal.
services() {
    # Buildroot's rcS convention: every executable S??* in name order, with `start`. D-Bus
    # (S30dbus-daemon), the core's daemons (S40lapinlibre), then any later ones (50 and up).
    for script in "$INITD"/S??*; do
        [ -x "$script" ] && "$script" start
    done
    # led-daemon takes the nose from the led tool as soon as it owns its name (at most 30 s), so
    # the web API and the tag listener, which set the nose through led-daemon only, never meet the
    # tool. It goes on pulsing cyan while the clock is set.
    i=0
    while [ $i -lt 30 ] && ! led_daemon_up; do
        sleep 1
        i=$((i + 1))
    done
    killall led 2> /dev/null
    nose_pulse 00FFFF 400 || log "led-daemon didn't take the waiting pulse"
    # The clock: ntpd keeps it set for as long as the rabbit runs (immortaldog restarts it), and
    # tries again until a time server answers. The ready signal waits for it at most 30 s.
    $IMMORTALDOG $NTPD_PID /bin/busybox ntpd -n -p $NTP_SERVER
    i=0
    while [ $i -lt 30 ] && ! clock_set; do
        sleep 1
        i=$((i + 1))
    done
    if clock_set; then
        log "the clock is set"
    else
        log "the clock isn't set yet: ntpd keeps trying $NTP_SERVER"
    fi
    # Ready: led-daemon pulses the nose green for good.
    nose_pulse 00FF00 700 || log "led-daemon didn't take the ready pulse"
    /usr/bin/karotz-player /usr/karotz/sounds/boot-ready.wav > /dev/null 2>&1
    log "end"
}

log "start"
[ -e /etc/TZ ] || echo UTC0 > /etc/TZ
# The rabbit's own time zone (the web page's Clock) wins over one an app server set; the page
# (group web) may change it.
zone=$(sed -n 's/^zone=//p' $CONF/web/clock.conf 2> /dev/null)
if [ -n "$zone" ]; then
    rule=$(grep -m 1 "^$zone;" /etc/timezone.list 2> /dev/null)
    [ -n "$rule" ] && echo "${rule#*;}" > /etc/TZ
fi
chgrp web /etc/TZ && chmod 664 /etc/TZ

# cron, with root's (possibly empty) table.
mkdir -p /usr/spool/cron/crontabs
[ -e /usr/spool/cron/crontabs/root ] || : > /usr/spool/cron/crontabs/root
# The rabbit's own wake-up and sleep times (the web page's Clock): checked every minute.
grep -q clock_tick.sh /usr/spool/cron/crontabs/root ||
    echo "* * * * * /karotz/scripts/clock_tick.sh" >> /usr/spool/cron/crontabs/root
# An update asked for on the web page: checked every minute.
grep -q update_tick.sh /usr/spool/cron/crontabs/root ||
    echo "* * * * * /karotz/scripts/update_tick.sh" >> /usr/spool/cron/crontabs/root
crond -c /usr/spool/cron/crontabs

nose_waiting
if network_first; then
    services
else
    nose_red
    log "no network"
    (
        # Once per start: the setup Wi-Fi (setup_ap.sh), so a phone can give the rabbit its network.
        /karotz/scripts/setup_ap.sh $SETUP_AP_MINUTES || log "no setup Wi-Fi"
        while :; do
            sleep $RETRY_EVERY
            nose_waiting
            /karotz/scripts/network.sh $NETWORK_WAIT && break
            nose_red
        done
        log "network up"
        services
    ) &
fi
exit 0
