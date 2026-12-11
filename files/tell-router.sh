#!/bin/bash
# Tells the router why the PC is about to disappear, so the page can say so.
# Usage: tell-router.sh sleep|shutdown|restart|on
if [ "$1" = shutdown ]; then
    # The service stops for a restart too, however that was started. And it may merely be restarted itself.
    case $(systemctl list-jobs --no-legend) in
        *reboot.target*|*kexec.target*) set -- restart ;;
        *poweroff.target*|*halt.target*) ;;
        *) exit 0 ;;
    esac
fi
url=$(python3 -I -c 'import json; print(json.load(open("/etc/pc-control/config.json"))["wake_url"])') || exit 0
curl -s -m 2 -o /dev/null -X POST -H 'X-PC-Control: 1' "${url%/}/power/$1" || true
