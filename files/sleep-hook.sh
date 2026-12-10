#!/bin/sh
# systemd runs this around every sleep, however it was started.
case $1 in
    pre) /opt/pc-control/tell-router.sh sleep ;;
    # As a unit of its own: whatever this script leaves running is ended with it.
    post) systemd-run --quiet --collect --on-active=15 /opt/pc-control/tell-router.sh on ;;
esac
exit 0
