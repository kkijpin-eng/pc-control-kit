# pc-control

[![CI](https://github.com/kkijpin-eng/pc-control-kit/actions/workflows/ci.yml/badge.svg)](https://github.com/kkijpin-eng/pc-control-kit/actions/workflows/ci.yml)

Wake, control and watch a Linux PC from your phone, privately, over [Tailscale](https://tailscale.com).

## What it does

- **Power:** turn on (Wake-on-LAN), sleep, shut down, restart, lock, blank the screen.
- **Claude Code:** open, watch and close sessions; see their agents and shells; change model, effort, advisor, name or
  Remote Control. Most changes apply while the session runs ("Update"), the rest reopen the same conversation.
- **Projects:** open a session in a project folder, add or clone one, delete one that is safely online, start an
  Ultrareview.
- **Stats:** Claude Code tokens by day, week, month, year, YTD and all time, by model and by project, with your own
  project grouping, from all your computers.
- **Remote desktop:** shows your RustDesk ID and can log the PC in from the phone.
- **SSH:** if the PC has an OpenSSH server, shows the command to connect and ways to disconnect. The kit does not
  install or open one, and your tailnet's access rules must allow port 22.

## How it fits together

```
phone ──Tailscale──▶ router page (always on)  ──▶ Wake-on-LAN
   └───Tailscale──▶ panel on the PC ──▶ launcher in your desktop session ──▶ Claude Code
laptop ──Tailscale──▶ panel (token counts only)
```

| Part | Runs as | Job |
|---|---|---|
| `router/pc-wake.lua` | `nobody` on the router | Serves the page and wakes the PC, so it works while the PC is off |
| `files/panel.py` | its own unprivileged user | The only thing your phone talks to on the PC |
| `files/launcher.py` | you | Takes a fixed set of commands from the panel and hands each to the module that does it |
| `files/session_wrap.py` | you | Holds a session's terminal so settings can change while it runs |
| `files/pc-login.py` | root | Logs the desktop in from the phone, after checking your password |
| `files/report.py` | you, on a laptop | Sends that computer's token counts to the PC |

The launcher's work is in modules named after it: `claude_sessions.py` (sessions), `projects.py`, `stats.py`,
`transcripts.py` (what Claude Code wrote down), `display.py` (screen and lock), `plan.py` (plan usage), `procs.py`
(running programs), `masking.py` (hides secrets) and `models.py` (the choices on the page). The Claude models are
listed once, in `models.json`: when Anthropic changes its lineup, that file is all that changes. `router/build.py` puts
`page.html`, `page.css` and `app.js` into `pc-wake.lua`, the one file the router gets, with the same model list in it.

## Requirements

| | |
|---|---|
| Main PC | Debian, Ubuntu or Linux Mint with Cinnamon on X11, a wired network, Wake-on-LAN enabled in BIOS/UEFI, Claude Code |
| Router | OpenWrt (GL.iNet routers qualify), on the same network as the PC, reachable with `ssh root@router` |
| Account | Your own Tailscale tailnet, with the router, PC and phone signed in |
| Extra computers | Any Linux with systemd and Claude Code (optional) |

## Set up

Read `setup.sh` first: it uses `sudo`, changes system settings and installs files on your router.

Download the [latest release](https://github.com/kkijpin-eng/pc-control-kit/releases/latest), or clone:

```bash
git clone https://github.com/kkijpin-eng/pc-control-kit.git
cd pc-control-kit
./setup.sh
```

Pick **1** on the main PC. Tailscale may print a link to open once. At `Router address`, **press Enter** to accept the
address shown; the router password is asked on the line after. RustDesk's own password and 2FA are set in its window.

**Adding a laptop.** On the main PC run `sudo python3 /opt/pc-control/devices.py pair` for a one-time code, then run
`./setup.sh` on the laptop, choose **2** and type the code. `devices.py list` and `devices.py remove NAME` manage them.

## Updating

On the main PC or a laptop:

```bash
./update.sh
```

It fetches the latest version and puts it in place. On the main PC it asks for your `sudo` password, and for the router
password only when the page has changed (the first run counts as changed). The router password is never saved.

## Removing

```bash
./uninstall.sh
```

It works out whether this is the main PC or an extra computer, and asks before removing anything. On the main PC it
leaves RustDesk, Tailscale, the firewall and the router as they are, and says how to stop the page on the router.

## Releasing (for maintainers)

Write what changed under the top version in `CHANGELOG.md` as you go, and keep `VERSION` the same as that version.
The page shows these notes under Settings › What's new, and the release takes its text from them
(`python3 tools/changelog.py v1.2` prints it). To release, change the top version's "Not released yet" to the date,
then on GitHub open **Actions → Release → Run workflow**, keep the branch on `main` and type the version, such as
`v1.2`. From a terminal: `gh workflow run release.yml -f version=v1.2`. The tests run first, and the release is made
only if they pass and the version is the one in `VERSION`. `.github/release-notes.md` holds the parts every release
repeats.

## Security

- Nothing is exposed to the internet and no ports are forwarded. Everything is reachable only inside your tailnet, and
  only by your own Tailscale login.
- In a browser, requests that change anything must come from the page itself.
- A laptop proves itself with its own long token, handed out for a ten minute, single use code. It can only add token
  counts: dates, numbers, model names, project folder names and shortened session ids. No prompts, code or file names
  leave it.
- `session_wrap.py` types only `/model`, `/effort`, `/advisor`, `/rename` and `/remote-control` with checked values,
  never over half typed text. It confirms Claude Code's "uses more tokens" question for a change you asked for.

Know these before you use it:

- Any program on a device signed in with your Tailscale login is trusted as you.
- Another program on the router could send the page a forged login header, since the page listens on the router's
  loopback address.
- Other accounts on the PC can read the token counts a laptop sent.
- A compromised panel could press any button on the page, without the page's confirmations.
- Claude Code saves a model, advisor or effort change (except Max) as your default for new sessions.

## Limits

- Sessions started in a laptop's home folder cannot be filed under a project.
- Cloud sessions are not counted.
- A page refresh reuses what was last seen, so a project folder added outside the page can take about 15 seconds to
  show. Some work, such as the token totals, still grows with the number of session logs.
- Deleting a project asks its online copy what it has. If that does not answer, or has
  changes this PC has not fetched, the page says so before you confirm.

## Tests

```bash
for t in tests/test_*.py; do python3 -B "$t"; done
python3 -B tests/check_page.py   # needs node
# tests/test_router.py runs the router program and needs lua5.1; without it, it says so and skips
```

The tests use temporary folders and stand-ins: they start no Claude Code session and change nothing of yours.

---

[MIT license](LICENSE). Not affiliated with Anthropic, Tailscale, GL.iNet or RustDesk.
