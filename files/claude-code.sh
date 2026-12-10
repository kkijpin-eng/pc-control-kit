#!/bin/sh
# Runs inside the terminal the panel opens.
#   $1 directory recording phone-opened sessions, $2 folder to work in,
#   $3 advisor ("off" disables it), the rest is passed to claude.
# The wrapper records claude's pid for the panel, and lets it change settings in place.
mine=$1 folder=$2 advisor=$3
shift 3
cd "$folder" || exit 1
[ "$advisor" = off ] && export CLAUDE_CODE_DISABLE_ADVISOR_TOOL=1
exec /usr/bin/python3 -I /opt/pc-control/session_wrap.py "$mine" "$HOME/.local/bin/claude" "$@"
