#!/bin/sh
# SPDX-License-Identifier: MIT
# The rabbit's own wake-up and sleep times (the web page's Clock, lapinlibre/clock_set), run by
# cron every minute as root. At today's wake-up or sleep minute in /usr/etc/conf/web/clock.conf,
# it runs the web API's wakeup or sleep endpoint as the user web, as the page would: the same
# ears, LED, sound and sleep flag. Nothing to do otherwise.
CLOCK=/usr/etc/conf/web/clock.conf
WWW=/usr/www/cgi-bin

[ -r $CLOCK ] || exit 0
now=$(date '+%w %H:%M')
day=${now%% *}
hm=${now#* }
action=""
while IFS= read -r line || [ -n "$line" ]; do
    case $line in
    "wake_$day=$hm") action=wakeup ;;
    "sleep_$day=$hm") action=sleep ;;
    esac
done < $CLOCK
[ -n "$action" ] || exit 0

logger -t clock "$action at $hm (the rabbit's own times)"
# As httpd would run it, from this machine, as the web user (who owns the API's state).
user=$(sed -n 's/^WEB_USER=//p' /usr/share/lapinlibre/web.sh)
setuidgid web env -i PATH=/bin:/sbin:/usr/bin:/usr/sbin REQUEST_METHOD=POST REMOTE_ADDR=127.0.0.1 \
    REMOTE_USER="${user:-admin}" SCRIPT_NAME=/cgi-bin/$action HTTP_HOST=127.0.0.1 \
    /bin/sh $WWW/$action < /dev/null > /dev/null 2>&1 || logger -t clock "$action failed"
