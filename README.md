# pc-control

[![CI](https://github.com/kkijpin-eng/pc-control-kit/actions/workflows/ci.yml/badge.svg)](https://github.com/kkijpin-eng/pc-control-kit/actions/workflows/ci.yml)

Wake, control and watch a Linux PC from your phone, privately, over [Tailscale](https://tailscale.com).

## What it does

- **Power:** turn on (Wake-on-LAN), sleep, shut down, restart, lock, blank the screen.
- **Claude Code:** open, continue, watch and close sessions; see their agents and shells; change model, effort, advisor, name or
  Remote Control. Most changes apply while the session runs ("Update"), the rest reopen the same conversation.
- **Projects:** open a session in a project folder or continue its last one, add or clone one, delete one that is safely online, start an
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
| `files/report.py` | you, on a laptop | Sends that computer's token counts to the PC, and updates itself from signed releases |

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

Once set up, the kit updates itself from this project's GitHub releases, with no terminal and no password:

| | How | When |
|---|---|---|
| Main PC | `files/updater.py`, as root, from systemd | Looks hourly; installs by itself between 01:00 and 06:00 when no Claude session is busy, or when you tap *Update now* |
| Router page | `router/pc-wake-update`, as root, from cron | Looks once a day; installs when the PC asks, after the PC has updated, or from the page |
| Extra computers | `files/report.py`, as you, from the 15 minute timer | Looks at most once a day and installs by itself |

Every one of them installs only a release that is signed with the project's key (see **Signed releases**), only if it is
newer than what is installed (never older), and only files whose sha256 is in the signed manifest. Nothing is run or
unpacked before that is checked. If a release is not signed, or GitHub cannot be reached, nothing changes.

The first time, and when you want to be sure you have the newest, run on the main PC or a laptop:

```bash
./update.sh
```

It fetches the latest version and puts it in place. On the main PC it asks for your `sudo` password, and for the router
password only when the page has changed (the first run counts as changed). The router password is never saved.

On the main PC everything is installed as one package, `pc-control`, which `setup.sh` builds from your checkout.
A package from a GitHub release can also update the PC by itself, with no terminal and no password:

- `files/updater.py` runs as root from systemd. Once an hour (`pc-control-update.timer`) it looks at the project's latest
  release, checks the signature (see **Signed releases**) and that the version is newer than the installed one, and
  keeps the package ready. Only the page's *Check now* and *Update now* buttons can start it too, through the panel,
  which may start exactly four units and can say nothing about what is fetched or installed.
- It installs by itself only if the mode is *Automatically* (the default), between 01:00 and 06:00, when no Claude Code
  session is busy (an update that has waited a week goes ahead at any idle time), and never a version that failed on
  this PC before. *When I tap* installs only on *Update now*.
- On the page, a card says when an update is ready, under way or did not finish, and Settings › Updates has the mode,
  *Check now*, *Update now* (*Try again* for a version that failed, which is never tried again by itself) and the list of
  computers with the version each runs. The page reloads by itself once the router has the new version.
- After installing it checks that the services and the panel work and that the new updater can still verify a release.
  If not, it puts the previous package back, once, and remembers that version as failed.
- Its state is in `/var/lib/pc-control-update` (`state.json` is what the page shows; `installed.deb` and `previous.deb`
  are what it goes back to). `systemctl status pc-control-update-check pc-control-update` and `journalctl -u
  pc-control-update` say what it did.

The router updates itself too (`router/pc-wake-update`, run as root by cron every minute, which `./setup.sh page` puts on):

- It never installs on its own. Once a day it only looks at the project's latest release and notes that a newer one is
  waiting. It installs only after the PC asks: the PC's updater does that (a `POST /update` to the router's page program,
  the same kind of request as Restart) once the PC itself has updated, and so does the page's *Update now*. The request
  carries nothing: the router takes the repository and the file names from its own signed code, never from a request.
- If the router cannot reach GitHub itself, the PC brings it the files. Each time the PC looks, it keeps the latest
  release's router files (`/var/lib/pc-control-update/router`, checked against the signed manifest). When it asks the
  router to update, it first posts them (`POST /release/<name>`, one request per file; the router's page program takes
  only those six names, each up to its size, and keeps them in its `req` folder). The updater uses them only in a run the
  PC asked for and only when GitHub fails. It first moves them out of `req`, into its own folder, then checks them exactly
  as it checks a download. The PC is only a courier: a copy it changed would not match the signature. The PC also asks
  again each hour while the router's page is older than its own, unless the router refused that version.
- It fetches the manifest and its signature, checks the signature with `usign` against the keys in `/etc/pc-wake/keys`
  (one file per trusted key; `release-keys.pub` is the list they come from) and that the version is newer, then fetches
  `pc-wake.lua`, `pc-wake.init` and `pc-wake-update` from that release and checks each one's sha256 against the manifest.
  Nothing is run before that. Each download is capped in size and in time.
- It checks the new files read as programs and that the new updater passes its own self-test, keeps the old ones as
  `.bak`, swaps them, restarts the server and asks it (`/health`, only from the router itself) which version it is. If it
  does not answer as the new version within 15 seconds, the old files are put back and that version is skipped until a
  newer one comes. `/update-status` (for the page) says what it did; `logread -e pc-wake-update` has the details.
- The router needs `usign`, and to be able to open `https://github.com` (`ca-bundle` and an SSL library such as
  `libustream-mbedtls`); `./setup.sh page` checks both, installs what is missing if you agree, and works with `opkg`
  (OpenWrt up to 24.10) or `apk` (25.12). If github.com cannot be reached the page still works, and updates come through
  the PC (above). If the router's clock is wrong (no battery), it waits until the clock is set.

Extra computers (`files/report.py`, started by the timer `pc-control-report.timer` every 15 minutes):

- It keeps one folder per version in `~/.local/share/pc-control` (`v1.2`, `v1.3`) and `current`, a link to the one in use;
  the timer runs `current/report.py`. A new version is put together in a side folder, checked (including that its
  `report.py` runs), and only then does `current` move, in one step, so a power cut leaves the old version or the new
  one and never a mix. The version before is kept (older ones are removed). To go back by hand:
  `ln -sfn v1.2 ~/.local/share/pc-control/current` (use the folder's name).
- Once a day (an hour after a try that could not finish) it fetches `manifest` and `manifest.sig` from the latest
  release, checks the signature with `release-keys.pub` from the version in use and that the version is newer, then
  fetches `report.py`, `stats.py`, `release.py`, `release.json` and `release-keys.pub` from that release and checks each
  one's sha256 against the manifest. `~/.local/share/pc-control/update.json` says what it found last.
  To look now: `python3 -I ~/.local/share/pc-control/current/report.py update`.
- If a release brings a different list of keys, it comes in with that version: that is how keys are replaced (see
  **If a key is lost or leaked**). Each report tells the main PC which version this computer runs.
- It needs `python3-cryptography` or OpenSSL 3 to check a signature. With neither it never installs anything.
- A laptop set up before updates existed needs `./update.sh` once: it moves the files into the folders above, and
  leaves a link where `report.py` was, so the old timer keeps working until it is rewritten.
- The main PC lists its computers with the version each runs: `GET /api/devices` on the panel, and
  `POST /api/device-remove/NAME` forgets one (Settings › Updates on the page, `devices.py list` and `devices.py remove NAME`
  do the same).

## Removing

```bash
./uninstall.sh
```

It works out whether this is the main PC or an extra computer, and asks before removing anything. On the main PC it
leaves RustDesk, Tailscale, the firewall and the router as they are, and says how to stop the page on the router.

## Releasing (for maintainers)

Write what changed under the top version in `CHANGELOG.md` as you go, and keep `VERSION` the same as that version.
The page shows these notes under Settings › What's new, and the release takes its text from them
(`python3 tools/changelog.py v1.2` prints it). To release, change the top version's "Not released yet" to the date
(as `2026-12-12`; the build stops until you do),
then on GitHub open **Actions → Release → Run workflow**, keep the branch on `main` and type the version, such as
`v1.2`. From a terminal: `gh workflow run release.yml -f version=v1.2`. The tests run first, and the release is made
only if they pass and the version is the one in `VERSION`. `.github/release-notes.md` holds the parts every release
repeats.

Every release is signed, and every install checks the signature before it uses anything (see **Signed releases**).
The workflow builds the files in a job that has no secrets, builds them again to check they are identical, signs only
the `manifest` file in a job that waits for your approval, and publishes last, so nobody fetching "latest" sees half a
release. Set these up once, in the repository's settings on GitHub. The workflow cannot do it for you, and without them
anyone who can push to the repository can get a file signed:

- **Environment `release`**: add yourself as a required reviewer, limit its deployments to `main` and tags `v*`, and
  add the secret `RELEASE_KEY` to it (not to the repository): `gh secret set RELEASE_KEY --env release < <(tail -n 1 release.sec)`.
  It is the one key line of the secret key file, not the whole file.
- **Tags**: a ruleset that lets only you create tags `v*`, and turn on immutable releases, so a tag and its files cannot
  be swapped after they are published.
- **The repository must be public for installs to update.** Every PC, router and laptop fetches the release from
  `github.com/.../releases/latest/download/...` without signing in, and GitHub answers a private repository with "not
  found". An installed copy takes that for "no release yet" and tries again later, so with a private repository nothing
  ever updates. Make the repository public before the first release (the signing key is not in it). Also check that your
  GitHub plan lets a private or public repository have required reviewers on an environment: if it does not, the
  reviewer step above cannot hold anything back, so sign by hand (below).
- **Before the first release**: make the two keys with `python3 tools/release_key.py new DIR` if you have not (the
  public halves go in `files/release-keys.pub`). The workflow's actions are pinned to commit hashes, which were
  checked against the actions' own releases (`checkout` v7.0.1, `upload-artifact` v7.0.2, `download-artifact` v8.0.2);
  `tests/test_workflows.py` checks that every one stays a full hash.
  Only a release made after this one can be installed by updates: set-up PCs, routers and laptops need `./update.sh`
  (and `./setup.sh page` for the router, which asks for its password) once first.
- **Signing by hand instead**: leave the key off GitHub, build with `python3 tools/build_release.py DIR`, sign with
  `python3 tools/sign.py DIR/manifest --key release.sec`, and upload everything in `DIR` (the manifest and its signature
  last) with `gh release create --draft`, then publish it. Then a stolen GitHub account cannot sign anything.

## Signed releases

A release is a `manifest` (the version, its date and the sha256 of each file) and `manifest.sig`, a signature of the
manifest's bytes made with `tools/sign.py`. The PC, the router and the extra computers install only a release whose
signature is by one of the two keys in `files/release-keys.pub`, only if its version is newer than theirs, and only files
whose sha256 is in the signed manifest. They download from this repository's GitHub releases, over HTTPS, and nothing
else. Check the keys you were given against these:

| | Key number | Fingerprint: sha256 of the 32 byte public key |
|---|---|---|
| Primary (signs releases; its secret is in the `release` environment on GitHub) | `9e6ada43284cd485` | `fbf5dc105ff85feb5f1087b05c93acf05d0db2ce1bab85194281947bff232113` |
| Backup (its secret is offline and never on GitHub) | `265d9f4b425a594b` | `0c98220efa0c899983d7fc70fa03bbc1911519360b3d3fcd712b693fbafd69b5` |
| The file `files/release-keys.pub` holding both | | `53da112b7a2a44717984a40937ec512884876bc8c51c21c411bfe99cbb0d5531` (sha256 of the file) |

The public keys, as they are in that file (the second line of each is the key itself):

```
RWSeatpDKEzUhe/Vz8mefCbAU+6fDwK0T5L5Gz+Wqok5T5sn0LkLvZIv   9e6ada43284cd485
RWQmXZ9LQlpZS5y6ZOWERsi1rDVSyyLln5M60Fh47CWY3BRnia2Kf3hZ   265d9f4b425a594b
```

To compute a fingerprint yourself: `python3 -c "import base64,hashlib,sys; print(hashlib.sha256(base64.b64decode(sys.argv[1])[10:]).hexdigest())" RWSeat...`.

Check a downloaded release with `python3 files/release.py check FOLDER files/release-keys.pub`, or with OpenBSD's
`signify-openbsd -V -p KEY -m manifest` (KEY is one of the two public key files; the format is the same one OpenWrt's `usign` uses).

### If a key is lost or leaked

Whoever holds a trusted key can have any code installed on every PC, router and extra computer, so act at once:

1. **The primary leaked or lost.** Make a new key (`python3 tools/release_key.py new DIR`). In `files/release-keys.pub`
   keep the backup's public key and replace the primary's with the new one (never more than three keys).
2. Sign that release **by hand with the backup key** (`tools/sign.py --key BACKUP.sec`), as described above, and publish it.
   Installs accept it because the backup is trusted, and replace their key list from it. From then on only the keys in
   that list are trusted: the old primary no longer is.
3. Put the new primary's secret in `RELEASE_KEY`, make a new offline backup, and add it in the next release.
4. Installs that were offline during this keep trusting the old list until they get that release; a leaked key can still
   sign a release for them in the meantime, which is why step 2 should be quick.
5. **The backup lost** (the primary is fine): make a new backup key and ship a release that lists it.
6. **Both lost:** no release can be accepted any more. Run `./update.sh` from a checkout that has the new keys on the PC
   and each extra computer, and `./setup.sh page` for the router.

## Security

- Nothing is exposed to the internet and no ports are forwarded. Everything is reachable only inside your tailnet, and
  only by your own Tailscale login.
- In a browser, requests that change anything must come from the page itself.
- Updates: what can be installed on the PC, the router and your laptops is decided by a signature that only the
  project's two keys can make, not by GitHub, the network, the router's web server or the PC's panel. The panel can
  only ask the PC to look for an update or install a newer, genuine one; it cannot say what to fetch. An older release
  is never installed, and a new version that does not start is replaced by the one before it.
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
- Whoever gets a trusted release key (or the maintainer's GitHub account and a way past its reviewer) can have code
  installed on every PC, router and laptop that updates itself. The backup key is kept off GitHub for this: see
  **If a key is lost or leaked**. A computer that cannot reach GitHub, or has no `python3-cryptography` or OpenSSL 3
  (extra computers), simply never updates.
- The updates were tested with stand-ins for systemd, polkit, `dpkg`, `apt`, the router's `usign` and `uclient-fetch`,
  and a fake GitHub. Their first real run is the first release. The router's `usign` is a stand-in written in Python
  (a build of OpenWrt's own `usign` is not part of CI); what is checked against a real implementation is the key and
  signature format, with `signify-openbsd` in CI (`tests/test_router_update.py` runs it on the key file and the signature
  the router script writes and reads).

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
# tests/test_router_update.py runs the router's updater under busybox (/usr/bin/busybox) with stand-ins for usign and uclient-fetch
# tests/test_workflows.py reads the two workflows and checks where the signing key can be read, who can write, and that actions are pinned
# tests/test_report.py runs an extra computer's report.py against a fake GitHub (and cuts an update off at each of its steps)
# tests/test_release.py, tests/test_deb.py and tests/test_updater.py need python3-cryptography and dpkg-deb; they also use signify-openbsd,
# shellcheck, node and systemd-analyze when there are, and say which they skipped (CI has them all)
```

The tests use temporary folders and stand-ins: they start no Claude Code session and change nothing of yours.

---

[MIT license](LICENSE). Not affiliated with Anthropic, Tailscale, GL.iNet or RustDesk.
