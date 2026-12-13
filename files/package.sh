#!/bin/sh
# The work of installing and removing the package that files cannot do: the pcctl user, the services, and clearing
# out what an older setup.sh put in other places. The package's own scripts (files/debian/) call this and do nothing
# else, so a new release can change how this works.
#   package.sh configure OLD_VERSION     after the files are in place (OLD_VERSION is empty the first time)
#   package.sh remove                    before the files are taken away
# PC_CONTROL_ROOT is a folder that stands for / and is for the tests only.
set -eu
R=${PC_CONTROL_ROOT:-}
[ -n "$R" ] || PATH=/usr/sbin:/usr/bin:/sbin:/bin
export PATH
UNITS="pc-state.service pc-login.service pc-panel.service pc-control-update.timer"
LISTED=$R/var/lib/pc-control/enabled  # units this package has enabled once: one you disable later stays off
CODE=$R/opt/pc-control

stop_helpers() {  # the ones in the desktop session: session.sh starts them again, now with the new files
    pkill -f '^/usr/bin/python3 /opt/pc-control/(launcher|blackout)\.py$' || true
}

# Where an older setup.sh put things, which now come from the package. Only these exact paths, and never a folder.
migrate() {
    for unit in pc-state pc-login pc-panel; do
        old=$R/etc/systemd/system/$unit.service
        if [ -f "$old" ] && [ ! -L "$old" ]; then
            systemctl disable "$unit" || true  # while the old file is there, so its links go too
            rm -f "$old"
        fi
    done
    # the sleep settings now come from /usr/lib/systemd/sleep.conf.d
    old=$R/etc/systemd/sleep.conf.d/50-pc-control.conf
    if [ -f "$old" ] && [ ! -L "$old" ]; then rm -f "$old"; fi
}

enable_new() {  # each unit once: a package update does not undo what you turned off
    mkdir -p "$(dirname "$LISTED")"
    touch "$LISTED"
    for unit in $UNITS; do
        [ -f "$R/usr/lib/systemd/system/$unit" ] || continue
        if ! grep -qxF "$unit" "$LISTED"; then
            systemctl enable "$unit"
            echo "$unit" >> "$LISTED"
        fi
    done
}

case ${1:-} in
configure)
    rm -rf "$CODE/__pycache__"  # what a run as root may have left; nothing else belongs to nobody here
    id pcctl >/dev/null 2>&1 || useradd --system --user-group --no-create-home --shell /usr/sbin/nologin pcctl
    migrate
    systemctl daemon-reload
    if [ -f "$R/etc/tmpfiles.d/pc-control.conf" ]; then systemd-tmpfiles --create /etc/tmpfiles.d/pc-control.conf; fi
    enable_new
    if [ -f "$R/etc/pc-control/config.json" ]; then  # set up: use the new files now
        systemctl start pc-state
        systemctl restart pc-login pc-panel
        # the update timer is only enabled for the next boot until it is started; starting one that runs is no change
        if [ -f "$R/usr/lib/systemd/system/pc-control-update.timer" ]; then systemctl start pc-control-update.timer; fi
        stop_helpers
    fi
    ;;
remove)
    systemctl disable --now pc-panel pc-login pc-state || true
    systemctl disable pc-control-update.timer || true  # not stopped here: it may be what is running this
    pkill -f '^/bin/sh /opt/pc-control/session\.sh (launcher|blackout)$' || true  # or it would start them again
    stop_helpers
    rm -f "$LISTED"  # installed again later, the units are enabled again
    ;;
*) echo "package.sh: nothing to do for '${1:-}'" >&2 ;;
esac
