#!/bin/sh
# systemd runs this around every sleep, however it was started.
case $1 in
    pre) /opt/pc-control/tell-router.sh sleep ;;
    post) (sleep 15; /opt/pc-control/tell-router.sh on) >/dev/null 2>&1 & ;;
esac
exit 0
