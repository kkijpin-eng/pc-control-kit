# pc-control

Wake, control and watch your Linux PC from your phone, privately, over Tailscale.

- Wake (Wake-on-LAN), sleep, shut down, lock, blank the screen
- Open, watch and close Claude Code and Claude Desktop, and change a session's settings while it runs
- Claude Code token stats by day, week, month, year and all time, from all your computers, with your own project names and grouping

## What you need

| | |
|---|---|
| Main PC | Debian, Ubuntu or Linux Mint with Cinnamon on X11, wired network, Wake-on-LAN enabled in BIOS/UEFI, Claude Code |
| Router | OpenWrt (GL.iNet routers qualify), on the same network as the PC, reachable with `ssh root@router`. The page lives here so it works while the PC is off. |
| Account | Your own Tailscale tailnet, with the router, PC and phone signed in |
| Extra computers | Any Linux with systemd and Claude Code (optional) |

## Set up

Everything runs from a terminal:

```bash
git clone <this repository> pc-control && cd pc-control
./setup.sh
```

Pick **1** on the main PC, or **2** on a laptop or other extra computer. Tailscale may print a link to open once.
RustDesk's own password and 2FA are set in its window.

**Adding a laptop.** On the main PC run `sudo python3 /opt/pc-control/devices.py pair` to get a one-time code, then run
`./setup.sh` on the laptop, choose 2 and type the code.
`devices.py list` and `devices.py remove NAME` manage them. `./setup.sh remove` on the laptop stops it.

**Updating.** `git pull && ./setup.sh`, choose 1. Add the router page with `./setup.sh page`.
`./setup.sh uninstall` removes it from the main PC.

## Security

- Nothing is exposed to the internet and no ports are forwarded. Both sides are reachable only inside your tailnet,
  and only by your own Tailscale login.
- In a browser, requests that change anything must come from the page itself. Any program on a device signed in with
  your Tailscale login is trusted as you, so protect those devices.
- To change settings in place, sessions opened from the phone run inside `session_wrap.py`. It can type only
  `/model`, `/effort`, `/advisor`, `/rename` and `/remote-control` with checked values, never over half typed text, and
  it confirms Claude Code's "uses more tokens" question for a change you asked for. Claude Code saves a model,
  effort or advisor choice as your default.
- A laptop proves itself with its own long token, handed out for a ten minute, single use code. It can only add
  token counts: dates, numbers, model names, project folder names and shortened session ids. No prompts, code or file
  names leave it.
- Read `setup.sh` before running it. It uses `sudo`, changes system settings and installs files on your router.

Run the tests with `for t in tests/test_*.py; do python3 -B "$t"; done`.
