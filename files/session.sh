#!/bin/sh
# Started by XDG autostart in the Cinnamon session. $1 = launcher or blackout.
case "$1" in
launcher | blackout)
    # Restart on crash; stop when the X session is gone.
    while xrandr --current >/dev/null 2>&1; do
        /usr/bin/python3 "/opt/pc-control/$1.py"
        sleep 2
    done
    ;;
esac
