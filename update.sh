#!/bin/sh
# Get the latest version and put it in place, on the main PC or an extra computer:  ./update.sh
# It asks for your sudo password, and for the router password only when the page has changed.
cd "$(dirname "$0")" || exit 1
# The whole line is read before git replaces this file.
if [ -d .git ]; then git pull --ff-only && exec ./setup.sh update; else exec ./setup.sh update; fi
