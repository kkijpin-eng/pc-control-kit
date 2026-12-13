#!/bin/sh
# shellcheck shell=dash
# shellcheck disable=SC2015
# Runs ON THE ROUTER, as root, from setup.sh over ssh:  sh -s VERSION < router/setup-on-router.sh
# setup.sh has already left the new updater and the list of keys beside where they go (pc-wake-update.setup and
# release-keys.pub.setup in /etc/pc-wake). This puts them in place, in an order in which the updater never finds
# a half-made install, and then lets cron run it. It can be run again at any time and does the same.
#
# Tests only: PC_WAKE_ROOT puts / somewhere else, PC_WAKE_PATH replaces the programs' folders.

PATH=${PC_WAKE_PATH:-/usr/sbin:/usr/bin:/sbin:/bin}
export PATH
umask 022

ROOT=${PC_WAKE_ROOT:-}
ETC=$ROOT/etc/pc-wake
RUN=$ROOT/var/run/pc-wake
CRON=$ROOT/etc/crontabs/root
LINE='* * * * * /etc/pc-wake/pc-wake-update'

fail() {
	echo "$*" >&2
	exit 1
}

main() {
	local version=${1:-} new=$ETC/pc-wake-update.setup keys=$ETC/release-keys.pub.setup
	[ -f "$new" ] && [ -f "$keys" ] || fail "The updater or the list of keys did not arrive."
	# the new updater has to read and pass its own checks, and agree that the version and the keys are fine, before anything is replaced
	sh -n "$new" && sh "$new" selftest > /dev/null || fail "The updater did not pass its own checks."
	sh "$new" version-ok "$version" || fail "That is not a version number: $version"
	sh "$new" check-keys "$keys" > /dev/null || fail "The list of keys is not valid."
	chmod 755 "$new"
	mv -f "$new" "$ETC/pc-wake-update" || fail "Could not put the updater on."
	# the keys: the updater's own rules split the list into a folder with one file for each key
	sh "$ETC/pc-wake-update" install-keys "$keys" || fail "The keys could not be put on."
	rm -f "$keys"
	# the version the router has, after the program it belongs to is there; a person doing this has chosen to try again
	printf '%s\n' "$version" > "$ETC/version.new" && mv -f "$ETC/version.new" "$ETC/version" || fail "Could not write the version."
	rm -f "$ETC/failed_version" "$RUN/available" "$RUN/stamp" "$RUN/update-status"
	# cron last: one line for this program and a newline at the end (any other line of ours is replaced; nothing is written if it is right)
	mkdir -p "$ROOT/etc/crontabs"
	if ! { [ "$(grep -c pc-wake-update "$CRON" 2> /dev/null)" = 1 ] && grep -qxF "$LINE" "$CRON" && [ -z "$(tail -c 1 "$CRON")" ]; }; then
		{ grep -v pc-wake-update "$CRON" 2> /dev/null || :; echo "$LINE"; } > "$CRON.new" && chmod 600 "$CRON.new" && mv -f "$CRON.new" "$CRON" ||
			fail "Could not write the crontab."
	fi
	chmod 600 "$CRON"
	[ -x "$ROOT/etc/init.d/cron" ] || fail "This router has no cron."
	"$ROOT/etc/init.d/cron" enable && "$ROOT/etc/init.d/cron" start || fail "Cron could not be started."
	echo "The router will look for updates by itself."
}

main "$@"
exit
