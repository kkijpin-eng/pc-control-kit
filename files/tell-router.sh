#!/bin/bash
# Tells the router why the PC is about to disappear, so the page can say so.
# Usage: tell-router.sh sleep|shutdown|on
if [ "$1" = shutdown ]; then
    # Not on a reboot, or when the service is merely restarted.
    systemctl list-jobs --no-legend | grep -qE '(poweroff|halt)\.target' || exit 0
fi
url=$(python3 -I -c 'import json; print(json.load(open("/etc/pc-control/config.json"))["wake_url"])') || exit 0
curl -s -m 2 -o /dev/null -X POST -H 'X-PC-Control: 1' "${url%/}/power/$1" || true
