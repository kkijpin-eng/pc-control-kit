#!/bin/sh
# Runs inside the terminal the panel opens.
#   $1 directory recording phone-opened sessions, $2 folder to work in,
#   $3 advisor ("off" disables it), the rest is passed to claude.
# exec keeps this pid (and start time) for claude, so the panel can find it again.
mine=$1 folder=$2 advisor=$3
shift 3
awk '{print $22}' "/proc/$$/stat" > "$mine/$$"
cd "$folder" || exit 1
[ "$advisor" = off ] && export CLAUDE_CODE_DISABLE_ADVISOR_TOOL=1
exec "$HOME/.local/bin/claude" "$@"
