#!/bin/sh
# Take pc-control off this computer, main PC or extra one:  ./uninstall.sh
cd "$(dirname "$0")" || exit 1
exec ./setup.sh uninstall
