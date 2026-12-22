# What's new

The page shows this file under Settings › What's new, and each GitHub release takes its text from here.
Each version starts with `## v…`. The line under it says when; lines starting with `>` say how to update;
`###` starts a group of changes. The top version is the one being worked on, and must match `VERSION`.

## v1.2.4
2026-12-22

> Updates arrive by themselves.

### Projects
- A project that cannot be deleted now has *Force delete…*, which skips every check, even with no online copy or something open in the folder
- It still asks you to type the project's name, and says the folder cannot be brought back

## v1.2.3
2026-12-17

> Updates arrive by themselves.

### Claude Code
- *Continue* reopens your last session that was not in a project, with the same options as New
- A project's menu has *Continue last session*, which reopens the last session had in that folder
- If that session is already open, the page says so and opens nothing

## v1.2.2
2026-12-13

> If the router could not reach GitHub when you updated to v1.2.1, run `./update.sh` on the main PC once more. It asks for the router password, because the router needs the updater that can get its files through the PC. After that, it updates by itself even when GitHub cannot be reached from it.
> If the router updated to v1.2.1 by itself, this one arrives by itself too.

### Updates
- A router that cannot reach GitHub gets its updates through the PC. The PC brings it the release's files when it asks it to update. The router still checks the signature and every file itself, and still installs only a newer version
- While the router's page is older than the PC's, the PC asks it again each hour

## v1.2.1
2026-12-13

> Run `./update.sh` on the main PC. It asks for the router password this one last time, because the router needs its new updater. After that, updates arrive by themselves.
> Then run it once on each extra computer.

### Updates
- The main PC updates itself from the project's GitHub releases: by itself overnight when no Claude session is busy, or when you choose, with no terminal and no password
- The page on the router updates when the PC does, and tells you when a newer one is waiting
- Settings › Updates: install automatically or when you tap, look now, and see which version each of your computers has
- Extra computers look for an update once a day and keep the version before, so one that goes wrong can be backed out
- Every update is signed by the project and checked before anything is installed. An older version is never installed, and a new one that does not start is replaced by the one before it
- If GitHub cannot be reached, nothing changes and it tries again later

## v1.2
2026-12-12

> Run `./update.sh` on the main PC. It asks for the router password, because the page changed.
> Then run it on each extra computer.

### New look
- The page is redesigned: tabs you can swipe on a phone, and everything on one screen on a tablet or computer
- Sleep, Restart and Shut down are in one Power sheet, and each asks you to slide to confirm
- Screen, Lock and Claude Desktop are switches at the top. Unlocking asks you to slide, and closing Claude Desktop asks you to tap again
- When the router can't reach the PC, the page says what is wrong and has a Try again button
- Short messages such as "Done" pop up at the bottom and go away by themselves
- Session cards show the folder, model, effort, Ultracode, advisor and Remote Control at a glance. Tap a card to see its agents and shells
- New session options use the new look, with older versions grouped by family and a field for a model's full ID
- Usage, Projects and Stats use the new look too. Point at or hold a bar in Stats to read it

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
- Stats that could not be read try again by themselves instead of waiting for you to come back to the page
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
