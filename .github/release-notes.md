Wake, control and watch a Linux PC from your phone, privately, over Tailscale.

## What it does
- Turn on (Wake-on-LAN), sleep, shut down, restart, lock and blank the screen
- The SSH command and ways to disconnect, if the PC has an OpenSSH server
- Open, watch, update and close Claude Code sessions, and Claude Desktop
- Project folders: open, add, clone, safely delete, and start an Ultrareview
- Claude Code token stats by day to all time, by model and by project, with your own grouping, from all your computers
- `./update.sh` fetches and installs the latest version; `./uninstall.sh` removes it
- Release notes on the page, under Settings › What's new

<!-- what changed -->

## Needs
A Linux Mint, Ubuntu or Debian PC with Cinnamon on X11 and a wired network, an OpenWrt router, and your own Tailscale tailnet.

## Install
Download the source archive below (or clone the repository), then follow **Set up** in the README:

    ./setup.sh

Read `setup.sh` first: it uses `sudo`, changes system settings and installs files on your router.
Read the README's **Security** section before relying on it.
