# What's new

The page shows this file under Settings › What's new, and each GitHub release takes its text from here.
Each version starts with `## v…`. The line under it says when; lines starting with `>` say how to update;
`###` starts a group of changes. The top version is the one being worked on, and must match `VERSION`.

## v1.2
Not released yet

> Run `./update.sh` on the main PC. It asks for the router password, because the page changed.
> Then run it on each extra computer.

### New
- Restart, next to Shut down. Turn on stays hidden while the PC restarts
- The SSH command under the RustDesk ID, hidden until you tap Show, with ways to disconnect behind More ways
- What's new: these notes in Settings, and a short note on the page after each update
- The page and Settings show which version the router page and the PC have

### Models
- The list of models lives in one file, so a new lineup is one change in a release
- A PC with a newer list sends it to the page, so new models show before the router page is updated
- A model newer than your version can be started by its full ID; a retired one is still named on sessions that run on it
- A session on a model PC Control doesn't know shows the model's name as it is
- Ultracode is a switch beside the effort level instead of standing in for Extra, and works at any level

### Fixed
- Deleting a project notices more kinds of unsaved work, and asks for a git fetch when the online copy changed
- One late answer no longer shows the PC as Off
- Lock no longer waits for a session that is being changed
- Stats keep going past bad data, and totals that could not be saved are made up for

### Faster
- A status check no longer costs more as processes, agents and shells add up
- The phone keeps the page's script and style until they change

## v1.1.1
10 December 2026

> Run `./update.sh` on the main PC. It asks for the router password, because the page changed.

### Changed
- Short messages such as "Done" show above the RustDesk card instead of squeezed under it, and their space is kept so nothing jumps
- The README no longer has a release badge that always said "no status"

### Fixed
- A test no longer fails when the panel refuses a request before reading all of it

## v1.1
10 December 2026

> This is the first version with `./update.sh`. To get it, download this release or run `git pull` once, then `./setup.sh`.
> From then on, `./update.sh` does it.

### New
- `./update.sh` gets the latest version and puts it in place, on the main PC or an extra computer
- `./uninstall.sh` removes PC Control, after asking

## v1
10 December 2026

### First release
- Turn on (Wake-on-LAN), sleep, shut down, lock and blank the screen
- Open, watch, update and close Claude Code sessions, and Claude Desktop
- Project folders: open, add, clone, safely delete, and start an Ultrareview
- Claude Code token stats by day to all time, by model and by project, from all your computers

### Needs
- A Linux Mint, Ubuntu or Debian PC with Cinnamon on X11 and a wired network, an OpenWrt router, and your own Tailscale tailnet
