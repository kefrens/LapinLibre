#!/bin/sh
# SPDX-License-Identifier: MIT
# An update asked for on the web page (lapinlibre/update_start), run by cron every minute as root.
# With /usr/etc/conf/web/update.request (url=, build_id=), it reads the server's list of the build's
# files (<url>/updates/latest.txt), downloads them to the USB key's .lapinlibre-update folder,
# checks each one's MD5 against the list, moves them to the key's root (the key's lapinlibre.txt
# stays) and restarts the rabbit: linuxrc then runs the key's install, which checks install.conf's
# MD5s again before it writes the flash. Where it stands goes to update.state, one line:
# checking, downloading N/M, restarting, or failed: why.
WEB=/usr/etc/conf/web
REQUEST=$WEB/update.request
STATE=$WEB/update.state
KEY=/mnt/usbkey
WORK=$KEY/.lapinlibre-update
LOCK=/var/run/lapinlibre-update.lock
CONF=/usr/etc/conf

[ -f $REQUEST ] || exit 0
mkdir $LOCK 2> /dev/null || exit 0
trap 'rm -rf $LOCK' EXIT

state() {
    echo "$*" > $STATE
    logger -t update "$*"
}

fail() {
    rm -rf $WORK /tmp/update-list.txt
    state "failed: $*"
    exit 1
}

url=$(sed -n 's/^url=//p' $REQUEST)
want=$(sed -n 's/^build_id=//p' $REQUEST)
rm -f $REQUEST
case $url in http://*) ;; *) fail "no app server address" ;; esac
case $url in *[!A-Za-z0-9.:/_-]*) fail "the app server's address is damaged" ;; esac
case $want in [0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]) ;;
*) fail "the build's id is damaged" ;; esac
grep -q " $KEY " /proc/mounts || fail "no USB key"
state checking

# With a token (SERVER_TOKEN=), the rabbit's platform password is the token.
token=""
[ -e $CONF/server_token ] && token=$(sed -n 's/^pwd=//p' $CONF/account.conf 2> /dev/null)
get() { # URL FILE
    if [ -n "$token" ]; then
        curl -fsS -m 900 -H "X-LapinLibre-Token: $token" -o "$2" "$1"
    else
        curl -fsS -m 900 -o "$2" "$1"
    fi
}

get "$url/updates/latest.txt" /tmp/update-list.txt || fail "the server's list couldn't be read"
id=$(sed -n 's/^build_id //p' /tmp/update-list.txt)
size=$(sed -n 's/^size //p' /tmp/update-list.txt)
[ "$id" = "$want" ] || fail "the server offers another build now ($id)"
case $size in '' | *[!0-9]*) fail "the server's list is damaged" ;; esac
free=$(df -k $KEY | awk 'NR == 2 { print $4 }')
case $free in '' | *[!0-9]*) fail "the USB key's free space is unknown" ;; esac
[ $((free * 1024)) -gt $((size * 2 + 10485760)) ] ||
    fail "the USB key needs $((size * 2 / 1048576 + 10)) MB free (it has $((free / 1024)) MB)"
total=$(grep -c '^file ' /tmp/update-list.txt)
[ "$total" -gt 0 ] || fail "the server's list has no file"

rm -rf $WORK
mkdir -p $WORK || fail "the USB key can't be written"
n=0
while read -r kind sum bytes name; do
    [ "$kind" = file ] || continue
    case $name in '' | /* | *..* | *[!A-Za-z0-9._/-]*) fail "a file name in the list is damaged" ;; esac
    case $sum in *[!0-9a-f]*) fail "an MD5 in the list is damaged" ;; esac
    [ "$name" = lapinlibre.txt ] && continue
    n=$((n + 1))
    state "downloading $n/$total"
    mkdir -p "$WORK/$(dirname "$name")"
    get "$url/updates/files/$name" "$WORK/$name" || fail "$name couldn't be downloaded"
    [ "$(md5sum "$WORK/$name" | cut -d' ' -f1)" = "$sum" ] || fail "$name is damaged (MD5)"
done < /tmp/update-list.txt

# Every file is here and right: only now does the key's old build go.
while read -r kind sum bytes name; do
    [ "$kind" = file ] && [ "$name" != lapinlibre.txt ] || continue
    mkdir -p "$KEY/$(dirname "$name")"
    mv -f "$WORK/$name" "$KEY/$name" || fail "$name couldn't be put in place"
done < /tmp/update-list.txt
rm -rf $WORK /tmp/update-list.txt
sync
state restarting
reboot
