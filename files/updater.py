#!/usr/bin/python3
"""Keeps this PC's pc-control up to date from the project's GitHub releases. Runs as root, from systemd units only.

    updater.py check      look for a newer release and fetch it (network; runs fully sandboxed, never touches dpkg)
    updater.py install    install the release `check` fetched, check that the PC still works, else put the old one back
    updater.py auto       what the hourly timer runs after `check`: start `install` if the mode and the time allow it
    updater.py mode MODE  write "auto" or "tap" as the mode (what the page's switch asks for)
    updater.py selftest   check that this copy of the program can still verify a release (run on a new package)

Nothing is installed that is not signed by a key in release-keys.pub, newer than what is installed, and the file the
signed manifest names. The page can ask for a check or an install and says nothing about what to fetch: the place is
fixed in release.json and the version in the signed manifest. See files/release.py for the rules of a release.

Everything this program touches is in an Env, so the tests give it a temporary folder, a fake GitHub and fake commands."""
import base64
import errno
import fcntl
import hashlib
import importlib.util
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import time
import traceback
from collections import namedtuple

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)  # run with -I, which leaves it out
import release  # noqa: E402  (all imports are made here: after the package is replaced this old process must not load new files)
import updatestate as st  # noqa: E402

UNITS = {"check": "pc-control-update-check.service", "install": "pc-control-update.service"}
SERVICES = ("pc-state", "pc-login", "pc-panel")  # what must be running after an update
RATE = 30  # seconds between two looks at GitHub
WINDOW = (1, 6)  # automatic installs happen from 01:00 to 06:00 ...
LONG_WAIT = 7 * 86400  # ... unless the update has waited this long
HEALTH_TRIES, HEALTH_PAUSE, HEALTH_STEADY = 30, 2, 10  # about a minute to start, then ten seconds without a restart
STATUS_MOST = 1024 * 1024  # as much as the panel itself takes from the launcher
SAFE_PATH = "/usr/sbin:/usr/bin:/sbin:/bin"
PACKAGE = "pc-control"
# What dpkg and apt say when someone else (Update Manager, the daily upgrade) has the package manager. dpkg 1.22 says
# "dpkg: error: dpkg frontend lock was locked by another process with pid N"; older ones "is locked by another process".
BUSY_WORDS = ("Could not get lock", "was locked by another process", "is locked by another process",
              "Unable to acquire the dpkg frontend lock", "Unable to lock the administration directory",
              "Could not open lock file", "dpkg frontend lock", "dpkg database lock")
Done = namedtuple("Done", "rc out")
Fields = namedtuple("Fields", "package version architecture depends")


class Stop(Exception):
    """A run that ends here, with the state it should leave behind (see Ledger.finish)."""

    def __init__(self, message, kind="failed", failed_version=None):
        super().__init__(message)
        self.kind, self.failed_version = kind, failed_version


def run(argv, timeout=60, extra=None, data=None):
    """A command with a clean environment, given `data` on its input if there is any. Never raises: a command that is
    missing or too slow is rc 127 or 124."""
    env = {"PATH": SAFE_PATH, "LANG": "C", "LC_ALL": "C", "DEBIAN_FRONTEND": "noninteractive",
           "APT_LISTCHANGES_FRONTEND": "none"}
    env.update(extra or {})
    try:
        given = {"input": data} if data is not None else {"stdin": subprocess.DEVNULL}
        done = subprocess.run(argv, capture_output=True, timeout=timeout, env=env, **given)
    except FileNotFoundError:
        return Done(127, "not found: " + argv[0])
    except subprocess.TimeoutExpired:
        return Done(124, "timed out")
    except OSError as e:
        return Done(126, type(e).__name__)
    out = (done.stdout + done.stderr).decode("utf-8", "replace")
    return Done(done.returncode, out[-6000:])


class Env:
    """Where things are and how things are done. The defaults are the real ones."""

    def __init__(self, **changes):
        self.code = HERE  # where the package's files are: /opt/pc-control
        self.state = st.STATE_DIR  # the check unit writes here: nothing in it is trusted for what to go back to
        self.keep = st.KEEP_DIR  # only the install writes here: installed.deb, previous.deb and what was begun
        self.config = "/etc/pc-control/config.json"
        self.install_json = "/etc/pc-control/install.json"
        self.panel_sock = "/run/pc-panel/panel.sock"
        self.homes = "/home"
        self.proc = "/proc"
        self.get = None  # get(url, cap) -> bytes; None means the real network, as release.json allows
        self.run = run
        self.now = time.time
        self.sleep = time.sleep
        self.localtime = time.localtime
        self.boot_id = st.boot_id
        self.invocation = os.environ.get("INVOCATION_ID", "")
        self.free = lambda path: shutil.disk_usage(path).free
        self.inhibit = "/usr/bin/systemd-inhibit"
        self.python = "/usr/bin/python3"
        self.log = lambda *words: print(*words, flush=True)
        for name, value in changes.items():
            if not hasattr(self, name):
                raise TypeError("no such setting: " + name)
            setattr(self, name, value)

    def at(self, name):
        return os.path.join(self.state, name)

    def kept(self, name):
        return os.path.join(self.keep, name)


def short(message, most=200):
    """A message cut to length, and with nothing in it that is not plain text."""
    return "".join(c if c.isprintable() else "?" for c in str(message))[:most]


# ---------------------------------------------------------------- the state file, and one run at a time

class Ledger:
    """state.json, as this run changes it. Every change is written at once (all or nothing)."""

    def __init__(self, env, keeper=False):
        """`keeper` is the install: it alone reads and writes what is gone back to (previous_version, previous_sha256 and
        resume come from env.keep, whatever state.json says). The check only passes state.json's copies on."""
        self.env, self.keeper, self.s = env, keeper, st.read_state(env.state)
        if keeper:
            self.s.update(st.read_anchor(env.keep))

    def save(self, **changes):
        self.s.update(changes)
        self.s.update(boot_id=self.env.boot_id(), invocation=self.env.invocation)
        if self.keeper and any(key in st.ANCHOR for key in changes):
            keep_dir(self.env)
            st.write_anchor(self.s, self.env.keep)  # first: state.json only shows what is here
        st.write_state(self.s, self.env.state)

    def begin(self, status, step, **more):
        self.save(status=status, step=step, error=None, try_later=None, **more)

    def reconcile(self):
        """A state that says an update is under way, found by a run that holds the lock: that run is not going on any
        more. (If it was an install that had got as far as the package, `resume` was written when it began, in the
        install's own folder, so the next install finishes the job instead of starting over.)"""
        if self.s["status"] in st.BUSY:
            self.save(status="failed", step="", error="The last update was interrupted. It will be looked at again.")

    def finish(self, stop):
        """Leave the state a Stop describes."""
        now = int(self.env.now())
        if stop.kind == "later":  # nothing is wrong: the PC was busy, or GitHub was not there
            more = {"resume": None} if self.keeper else {}  # an install that was stopped before it did anything
            self.save(status="idle", step="", try_later=short(stop), finished_at=now, **more)
        elif stop.kind == "idle":
            self.save(status="idle", step=short(stop, 120), error=None, try_later=None)
        else:
            more = {"failed_version": stop.failed_version, "failed_at": now, "resume": None} if stop.failed_version else {}
            self.save(status="failed", step="", error=short(stop, 300), try_later=None, finished_at=now, **more)


def take_lock(env):
    """The lock that makes updating one run at a time, or None if another run has it."""
    os.makedirs(env.state, mode=0o755, exist_ok=True)
    fd = os.open(env.at("lock"), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


def keep_dir(env):
    """The install's own folder, made if it is not there, and checked to be a real folder only root can write to."""
    os.makedirs(env.keep, mode=0o755, exist_ok=True)
    if not st.keep_folder_ok(env.keep):
        raise Stop("The folder this PC keeps its last package in is not as it should be, so nothing was installed.")
    return env.keep


def installed_file_version(env):
    """The version in the package's VERSION file: v1.2, or None."""
    data = st.read_small(os.path.join(env.code, "VERSION"), 32)
    found = data.decode("ascii", "replace").strip() if data else ""
    return found if st.version(found) else None


def read_keys(env):
    data = st.read_small(os.path.join(env.code, "release-keys.pub"), release.KEYS_MAX)
    if data is None:
        raise release.ReleaseError("This PC's list of trusted keys is missing")
    return release.parse_keys(data)


def sha256_of(path, most):
    """The sha256 of a plain file of at most `most` bytes, or None."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        digest, total = hashlib.sha256(), 0
        while True:
            block = os.read(fd, 65536)
            if not block:
                return digest.hexdigest()
            total += len(block)
            if total > most:
                return None
            digest.update(block)
    except OSError:
        return None
    finally:
        os.close(fd)


# ---------------------------------------------------------------- check

def downloads(env):
    """The folder the release is kept in, made sure to be a real folder of this program's own that nobody else can open."""
    return own_folder(env.at("dl"))


def own_folder(path):
    """`path`, made sure to be a real folder of this program's own that nobody else can open."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        info = None
    if info is not None and not stat.S_ISDIR(info.st_mode):
        os.unlink(path)
        info = None
    if info is None:
        os.mkdir(path, 0o700)
    elif info.st_uid != os.geteuid():
        raise release.ReleaseError("The folder the update is kept in is not this program's own")
    else:
        os.chmod(path, 0o700)
    return path


def clear_downloads(env, keep=()):
    folder = env.at("dl")
    for name in os.listdir(folder) if os.path.isdir(folder) and not os.path.islink(folder) else []:
        if name not in keep:
            try:
                os.unlink(os.path.join(folder, name))
            except OSError:
                pass


# The router's own files of a release, kept for a router that cannot reach GitHub itself: the PC brings them along when it
# asks the router to update (tell_router). The router checks them exactly as it checks a download from GitHub (the
# signature against its own keys, every file's hash, only a newer version), so here they are only carried, never trusted.
ROUTER_FILES = ("pc-wake.lua", "pc-wake.init", "pc-wake-update", "release-keys.pub")
PUSH_ORDER = ROUTER_FILES + ("manifest.sig", "manifest")


def router_files(env):
    """{name: bytes} of the kept copy, if it is whole: the manifest, its signature and every router file, each matching the
    manifest kept with it. None if not."""
    folder = env.at("router")
    raw = st.read_small(os.path.join(folder, "manifest"), release.MANIFEST_MAX)
    sig = st.read_small(os.path.join(folder, "manifest.sig"), release.SIG_MAX)
    if raw is None or sig is None:
        return None
    try:
        manifest = release.parse_manifest(raw)
    except release.ReleaseError:
        return None
    found = {"manifest": raw, "manifest.sig": sig}
    for name in ROUTER_FILES:
        data = st.read_small(os.path.join(folder, name), release.ASSETS[name])
        if data is None or hashlib.sha256(data).hexdigest() != manifest.hashes.get(name):
            return None
        found[name] = data
    return found


def keep_router_files(env, config, manifest, raw, sig, get):
    """Keep the router's files of this release (the latest): fetched only when the kept copy is not already this one."""
    have = router_files(env)
    if have is not None and have["manifest"] == raw:
        return
    folder = own_folder(env.at("router"))
    for name in ROUTER_FILES:
        st.write_atomic(os.path.join(folder, name), release.fetch_asset(config, manifest, name, get), 0o600)
    st.write_atomic(os.path.join(folder, "manifest.sig"), sig, 0o600)
    st.write_atomic(os.path.join(folder, "manifest"), raw, 0o600)  # last: a folder with this one has all of it


def check(env):
    """Look for a newer release and keep it ready. Always ends well: what went wrong is in the state."""
    lock = take_lock(env)
    if lock is None:
        env.log("update: another run is going on")
        return 0
    try:
        done = checked(env)
        try:
            ask_again(env, installed_file_version(env))
        except Exception:  # the router is not what this run is for
            traceback.print_exc()
        return done
    finally:
        os.close(lock)  # the lock goes with it


def checked(env):
    ledger = Ledger(env)
    ledger.reconcile()
    now = int(env.now())
    if 0 <= now - ledger.s["checked_at"] < RATE:
        env.log("update: looked a moment ago")
        return 0
    current = installed_file_version(env)
    ledger.begin("checking", "Looking for an update", checked_at=now, current=current)
    try:
        look(env, ledger, current)
    except release.ReleaseError as e:
        if e.soft:
            ledger.finish(Stop("Could not get the update just now (%s). It will be tried again later." % short(e, 80), "later"))
        else:
            ledger.finish(Stop("An update was refused: %s." % short(e, 200)))
    except (OSError, ValueError) as e:
        env.log("update: check failed:", type(e).__name__, e)
        ledger.finish(Stop("Something went wrong while looking for an update. It will be tried again later.", "later"))
    except Exception:
        traceback.print_exc()
        ledger.finish(Stop("Something went wrong while looking for an update. It will be tried again later.", "later"))
    return 0


def look(env, ledger, current):
    if current is None:
        raise release.ReleaseError("This PC's version could not be read")
    config = release.load_config(os.path.join(env.code, "release.json"))
    keys = read_keys(env)
    get = env.get or release.net_for(config, deadline=240).get
    manifest, raw, sig, _ = release.fetch_release(config, keys, get)
    try:
        keep_router_files(env, config, manifest, raw, sig, get)
    except (release.ReleaseError, OSError, ValueError) as e:  # the PC's own update does not wait for the router's copy
        env.log("update: the router's copy of the release was not kept:", short(e, 120))
    now, latest = int(env.now()), manifest.version
    newer = release.is_newer(latest, current)
    failed = ledger.s["failed_version"]
    if failed and release.is_newer(latest, failed):
        failed = None  # a newer release than the one that failed: it gets its turn
    changes = {"latest": latest, "available": newer, "last_good_check": now, "failed_version": failed,
               "waiting_since": 0}
    if ledger.s["resume"]:  # an install that was cut off is to be finished from the files kept for it: touch nothing
        ledger.save(status="idle", step="", ready=False, **changes)
        return
    if not newer:
        clear_downloads(env)
        ledger.save(status="idle", step="", ready=False, notes=None, **changes)
        return
    changes["waiting_since"] = ledger.s["waiting_since"] if latest == ledger.s["latest"] and ledger.s["waiting_since"] else now
    changes["ready"] = False
    ledger.save(status="downloading", step="Downloading " + latest, **changes)
    notes = None
    try:
        found = json.loads(release.fetch_asset(config, manifest, "notes.json", get).decode("utf-8"))
        notes = st.clean_notes(found) if isinstance(found, dict) and found.get("v") == latest else None
    except (ValueError, RecursionError):
        pass  # notes that are not in the expected shape are left out; the update itself is not affected
    folder = downloads(env)
    deb = os.path.join(folder, "pc-control.deb")
    have = (st.read_small(os.path.join(folder, "manifest"), release.MANIFEST_MAX) == raw
            and sha256_of(deb, release.ASSETS["pc-control.deb"]) == manifest.hashes["pc-control.deb"])
    if not have:
        data = release.fetch_asset(config, manifest, "pc-control.deb", get)
        st.write_atomic(deb, data, 0o600)
        st.write_atomic(os.path.join(folder, "manifest.sig"), sig, 0o600)
        st.write_atomic(os.path.join(folder, "manifest"), raw, 0o600)  # last: a folder with this has all of it
    clear_downloads(env, keep=("manifest", "manifest.sig", "pc-control.deb"))
    ledger.save(status="idle", step="", ready=True, notes=notes)


# ---------------------------------------------------------------- install

def dpkg_state(env):
    """(dpkg's short status such as "ii", the installed version as v1.2) of the package; ("", None) if it is not there."""
    done = env.run(["/usr/bin/dpkg-query", "-W", "-f=${db:Status-Abbrev}|${Version}\n", PACKAGE])
    if done.rc != 0 or "|" not in done.out:
        return "", None
    status, version = done.out.strip().split("|", 1)
    version = "v" + version
    return status.strip(), version if st.version(version) else None


def deb_fields(env, path):
    done = env.run(["/usr/bin/dpkg-deb", "-f", path, "Package", "Version", "Architecture", "Depends"])
    if done.rc != 0:
        return None
    found = {}
    for line in done.out.splitlines():
        if ": " in line and not line.startswith(" "):
            key, value = line.split(": ", 1)
            found[key] = value
    return Fields(found.get("Package"), found.get("Version"), found.get("Architecture"), found.get("Depends", ""))


def verified_download(env):
    """(Manifest, path of the package) of the release `check` kept, verified again from scratch: the signature, the
    version named in it, and the file's sha256. This is what the install trusts: nothing `check` says."""
    folder = env.at("dl")
    try:
        info = os.lstat(folder)
    except OSError:
        raise Stop("No update is waiting.", "idle")
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise Stop("The folder the update is kept in is not as it should be, so nothing was installed.")
    raw = st.read_small(os.path.join(folder, "manifest"), release.MANIFEST_MAX)
    sig = st.read_small(os.path.join(folder, "manifest.sig"), release.SIG_MAX)
    if raw is None or sig is None:
        raise Stop("No update is waiting.", "idle")
    try:
        release.verify(raw, sig, read_keys(env))
        manifest = release.parse_manifest(raw)
    except release.ReleaseError as e:
        raise Stop("The update was refused: %s." % short(e, 200))
    deb = os.path.join(folder, "pc-control.deb")
    if sha256_of(deb, release.ASSETS["pc-control.deb"]) != manifest.hashes["pc-control.deb"]:
        raise Stop("The update was refused: the downloaded file does not match the release.")
    return manifest, deb


def inhibited(env, argv):
    """argv, run so that a shutdown or sleep waits until it is done."""
    if env.inhibit and os.path.exists(env.inhibit):
        return [env.inhibit, "--what=shutdown:sleep", "--who=pc-control-update", "--why=Updating pc-control",
                "--mode=block"] + argv
    return argv


def depends_missing(env, fields):
    """The packages in Depends that are not installed (the first of each choice, if none is)."""
    missing = []
    for part in fields.depends.split(","):
        names = [re.sub(r"\s*\(.*\)|:\w+", "", choice).strip() for choice in part.split("|")]
        names = [n for n in names if re.fullmatch(r"[a-z0-9][a-z0-9+.-]+", n)]
        if not names:
            continue
        done = [env.run(["/usr/bin/dpkg-query", "-W", "-f=${db:Status-Abbrev}", n]).out.strip() for n in names]
        if not any(d == "ii" for d in done):
            missing.append(names[0])
    return missing


def audit(env):
    """Names of the packages dpkg says are half installed."""
    done = env.run(["/usr/bin/dpkg", "--audit"])
    return sorted(set(re.findall(r"^ ([a-z0-9][a-z0-9+.-]+)\s", done.out, re.M)))


def keep_previous(env, have):
    """Make previous.deb a copy of the package that is installed now, and return its sha256. The copy installed.deb
    (written by setup.sh and by the last update) must be that very version, or there is nothing to go back to."""
    source = env.kept("installed.deb")
    fields = (deb_fields(env, source) if st.keep_folder_ok(env.keep) and os.path.isfile(source) and not os.path.islink(source)
              else None)
    if (not fields or fields.package != PACKAGE or fields.version != have[1:]
            or sha256_of(source, release.ASSETS["pc-control.deb"]) is None):
        raise Stop("This PC could not go back if the update went wrong, so it was not started. "
                   "Run ./update.sh once on this PC to fix that.")
    keep_dir(env)
    target = env.kept("previous.deb")
    shutil.copyfile(source, target + ".new")
    os.chmod(target + ".new", 0o644)
    os.replace(target + ".new", target)
    return sha256_of(target, release.ASSETS["pc-control.deb"])


def put_package(env, deb, fields, expected_sha):
    """Run dpkg (or apt, if a package it needs is missing) on `deb`. "ok", "busy" (it was not started: the package
    manager is in use) or "failed"."""
    if sha256_of(deb, release.ASSETS["pc-control.deb"]) != expected_sha:  # the file as it is just before it is used
        raise Stop("The update was refused: the downloaded file changed.")
    missing = depends_missing(env, fields)
    if missing:
        env.log("update: also needs", " ".join(missing))
        argv = ["/usr/bin/apt-get", "install", "-y", "--no-remove", "--no-install-recommends",
                "-o", "DPkg::Lock::Timeout=600", "-o", "Dpkg::Options::=--force-confnew", "-o", "APT::Sandbox::User=root", deb]
    else:
        argv = ["/usr/bin/dpkg", "--force-confnew", "-i", deb]
    done, busy = run_locked(env, argv)
    return "ok" if done.rc == 0 else "busy" if busy else "failed"


def run_locked(env, argv, tries=3):
    """Run dpkg or apt, again after a wait while someone else has the package manager. (Done, True) if it was still in
    use after the last try: then it was not started."""
    for attempt in range(tries):
        done = env.run(inhibited(env, argv), timeout=3600)
        env.log("update: %s -> %d" % (os.path.basename(argv[0]), done.rc))
        if done.rc == 0:
            return done, False
        env.log(done.out[-1500:])
        if not any(word in done.out for word in BUSY_WORDS):
            return done, False
        if attempt < tries - 1:
            env.sleep(30 * (attempt + 1) ** 2)
    return done, True


def read_login(env):
    """The Tailscale login the panel accepts, from its config; None if it cannot be read."""
    try:
        data = st.read_small(env.config, 65536)
        found = json.loads(data.decode("utf-8")) if data else {}
        login = found["allowed_logins"][0]
    except (ValueError, KeyError, IndexError, TypeError, AttributeError, RecursionError):
        return None
    return login if isinstance(login, str) and re.fullmatch(r"[A-Za-z0-9@._+-]{1,100}", login) else None


def panel_answers(env, login):
    """True if the panel gives 200 and a JSON object for /api/status. Root has no Tailscale header: it sends the one
    the panel is set up for, over the panel's own socket, which nothing else can reach."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(5)
            s.connect(env.panel_sock)
            s.sendall(("GET /api/status HTTP/1.0\r\nHost: pc\r\nTailscale-User-Login: %s\r\n\r\n" % login).encode())
            data, started = b"", time.monotonic()
            while len(data) <= STATUS_MOST and time.monotonic() - started < 15:
                block = s.recv(65536)
                if not block:
                    break
                data += block
        head, _, body = data.partition(b"\r\n\r\n")
        if len(data) > STATUS_MOST or not head.startswith((b"HTTP/1.0 200", b"HTTP/1.1 200")):
            return False
        return isinstance(json.loads(body.decode("utf-8")), dict)
    except (OSError, ValueError, RecursionError):
        return False


def unit_facts(env, unit):
    """(active?, restart count) of a unit."""
    done = env.run(["/usr/bin/systemctl", "show", "-p", "ActiveState", "-p", "NRestarts", unit])
    found = dict(line.split("=", 1) for line in done.out.splitlines() if "=" in line)
    return found.get("ActiveState") == "active", found.get("NRestarts", "0")


def healthy(env, set_up, login):
    """(True, "") if the PC works as it should, else (False, why). A PC that is not set up has nothing running to look at."""
    if not set_up:
        return True, ""
    if login is None:
        return False, "the panel's settings could not be read"
    first = {}
    for attempt in range(HEALTH_TRIES):
        first = {unit: unit_facts(env, unit) for unit in SERVICES}
        if all(active for active, _ in first.values()) and panel_answers(env, login):
            break
        env.sleep(HEALTH_PAUSE)
    else:
        return False, "the services or the panel did not come up"
    env.sleep(HEALTH_STEADY)  # a service that starts and falls over again shows itself in these seconds
    again = {unit: unit_facts(env, unit) for unit in SERVICES}
    if again != first or not panel_answers(env, login):
        return False, "a service restarted or the panel stopped answering"
    return True, ""


def canary(env):
    """The new package's own updater, run as a program of its own: it must still be able to verify a release."""
    done = env.run([env.python, "-I", "-B", os.path.join(env.code, "updater.py"), "selftest"], timeout=90)
    return done.rc == 0, done.out.strip()[-200:]


def go_back(env, ledger):
    """Put the package that was installed before back, once. Returns True if that worked."""
    previous = env.kept("previous.deb")
    version = ledger.s["previous_version"]  # from the install's own folder
    fields = (deb_fields(env, previous) if st.keep_folder_ok(env.keep) and os.path.isfile(previous) and not os.path.islink(previous)
              else None)
    if (not version or not fields or fields.package != PACKAGE or fields.version != version[1:]
            or sha256_of(previous, release.ASSETS["pc-control.deb"]) != ledger.s["previous_sha256"]):
        env.log("update: the old package is not usable")
        return False
    # a package manager that is in use is waited for longer than for an update: this one has to be done
    done, _ = run_locked(env, ["/usr/bin/dpkg", "--force-confnew", "-i", previous], tries=5)
    env.log("update: going back -> %d" % done.rc)
    return dpkg_state(env) == ("ii", version)


def router_url(env):
    """The router's address from the panel's config (root's file), or None if it is not there or not in the expected shape."""
    try:
        data = st.read_small(env.config, 65536)
        url = json.loads(data.decode("utf-8")).get("wake_url") if data else None
    except (ValueError, AttributeError, RecursionError):
        url = None
    if isinstance(url, str) and re.fullmatch(r"https?://[A-Za-z0-9.:-]{1,100}(/[A-Za-z0-9._~-]*){0,3}", url):
        return url.rstrip("/")
    return None


def push_to_router(env, url):
    """Bring the router the release's files (see ROUTER_FILES), each to its own address. True if all of them arrived. A router
    from before v1.2.2 has nowhere to put them (404), and then it only has GitHub, as before."""
    files = router_files(env)
    if files is None:
        return False
    for name in PUSH_ORDER:
        done = env.run(["/usr/bin/curl", "-sf", "-m", "30", "-o", "/dev/null", "-X", "POST", "-H", "X-PC-Control: 1",
                        "-H", "Expect:", "-H", "Content-Type: application/octet-stream", "--data-binary", "@-",
                        url + "/release/" + name], timeout=40, data=files[name])
        if done.rc != 0:
            env.log("update: the router did not take", name, "->", done.rc)
            return False
    return True


def tell_router(env):
    """Ask the router to look for its own update, and bring it the release's files for in case it cannot reach GitHub. True
    if it said yes (an answer that is not 2xx is a no: curl -f). It is tried a few times; if the router is not there, the
    next hourly look asks again (see ask_again)."""
    url = router_url(env)
    if url is None:
        return False
    pushed = False
    for attempt in range(3):
        pushed = pushed or push_to_router(env, url)
        done = env.run(["/usr/bin/curl", "-sf", "-m", "5", "-o", "/dev/null", "-X", "POST", "-H", "X-PC-Control: 1",
                        url + "/update"], timeout=10)
        env.log("update: told the router ->", done.rc)
        if done.rc == 0:
            return True
        if attempt < 2:
            env.sleep(5 * (attempt + 1))
    return False


def ask_again(env, current):
    """The router only installs when this PC asks, so if the router is behind this PC, the PC's earlier asking did not get
    through: ask again (with the files, for a router that cannot reach GitHub). Behind means it says a release this PC has
    is waiting, or its page is older than this PC, unless it already refused this PC's version. Never raises, and does
    nothing for a PC that is behind."""
    url = router_url(env)
    if url is None or current is None:
        return
    done = env.run(["/usr/bin/curl", "-sf", "-m", "5", url + "/update-status"], timeout=10)
    try:
        found = json.loads(done.out) if done.rc == 0 and len(done.out) < 2000 else None
        theirs = found.get("version")
        update = found.get("update") or {}
        waiting = update.get("available") if update.get("state") == "available" else None
        refused = update.get("failed")
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return
    if st.version(waiting) and not release.is_newer(waiting, current):
        env.log("update: the router is waiting for %s, which this PC has: asking it again" % waiting)
        tell_router(env)
    elif st.version(theirs) and release.is_newer(current, theirs) and refused != current:
        env.log("update: the router has %s and this PC %s: asking it to catch up" % (theirs, current))
        tell_router(env)


def install(env):
    lock = take_lock(env)
    if lock is None:
        env.log("update: another run is going on")
        return 0
    try:
        return installed(env)
    finally:
        os.close(lock)


def installed(env):
    ledger = Ledger(env, keeper=True)
    ledger.reconcile()
    ledger.begin("verifying", "Checking the update")
    try:
        install_release(env, ledger)
        return 0
    except Stop as stop:
        env.log("update: stopped:", stop)
        ledger.finish(stop)
        return 0 if stop.kind in ("idle", "later") else 1
    except Exception:
        traceback.print_exc()
        ledger.finish(Stop("The update stopped unexpectedly. If the PC does not work, run ./update.sh on it."))
        return 1


def not_working(env, set_up, login, version):
    """None if the installed `version` works as it should, else what is wrong with it."""
    ok, why = canary(env)
    if not ok:
        return "the new updater did not pass its own check (%s)" % why
    ok, why = healthy(env, set_up, login)
    return None if ok else why


def settle(env, ledger, deb, version):
    """The package `deb` is installed and works: it is what to go back to from the next one, and the router is told."""
    ledger.begin("router", "Telling the router")
    keep_dir(env)
    shutil.copyfile(deb, env.kept("installed.deb.new"))
    os.chmod(env.kept("installed.deb.new"), 0o644)
    os.replace(env.kept("installed.deb.new"), env.kept("installed.deb"))
    clear_downloads(env)
    tell_router(env)
    ledger.save(status="done", step="Updated to " + version, current=version, available=False, ready=False, latest=version,
                failed_version=None, resume=None, finished_at=int(env.now()))


def put_back(env, ledger, version, problem):
    """`version` does not work: go back to the one before, once, and say so."""
    env.log("update: %s: %s" % (version, problem))
    old = ledger.s["previous_version"] or "the old version"
    if go_back(env, ledger):
        raise Stop("%s could not start, so %s was put back. Nothing was lost." % (version, old), failed_version=version)
    raise Stop("%s could not start, and %s could not be put back. Run ./update.sh on this PC." % (version, old),
               failed_version=version)


def finish_cut_off(env, ledger, resume, status, have, set_up, login):
    """An install that was cut off (a power cut, a killed unit) after it had begun. Returns True if this settled it, or
    False if nothing had changed yet and the install should go on from the start."""
    inst = env.kept("installed.deb")
    fields = (deb_fields(env, inst) if st.keep_folder_ok(env.keep) and os.path.isfile(inst) and not os.path.islink(inst)
              else None)
    if status == "ii" and have == ledger.s["previous_version"]:  # it was cut off before the package was touched
        ledger.save(resume=None)
        return False
    if status == "ii" and have == resume and fields and fields.package == PACKAGE and fields.version == resume[1:]:
        ledger.save(status="idle", step="", resume=None)  # cut off only at the very end: everything was done
        return True
    if status == "ii" and have == resume:  # the new package is in, and nobody has looked at whether it works
        try:
            manifest, deb = verified_download(env)
        except Stop:
            manifest = None
        if manifest is None or manifest.version != resume:
            ledger.save(resume=None)
            raise Stop("An update was cut off and could not be finished. Run ./update.sh on this PC.")
        ledger.begin("starting", "Checking that %s works" % resume)
        problem = not_working(env, set_up, login, resume)
        if problem:
            put_back(env, ledger, resume, problem)
        settle(env, ledger, deb, resume)
        return True
    # half configured and not put right by configuring it, or in some state this program did not leave it in
    if ledger.s["previous_version"] and (status != "ii" or have == resume):
        ledger.begin("starting", "Putting %s back" % ledger.s["previous_version"])
        put_back(env, ledger, resume, "it was cut off and is not in order")
    ledger.save(resume=None)
    raise Stop("This PC's package is not in order, so nothing was installed. Run ./update.sh on it.")


def install_release(env, ledger):
    set_up = os.path.exists(env.config)
    login = read_login(env) if set_up else None
    status, have = dpkg_state(env)
    if status != "ii" and PACKAGE in audit(env):  # a run that was cut off: finish what it began, on this package only
        env.run(inhibited(env, ["/usr/bin/dpkg", "--configure", PACKAGE]), timeout=1800)
        status, have = dpkg_state(env)
    if ledger.s["resume"] and finish_cut_off(env, ledger, ledger.s["resume"], status, have, set_up, login):
        return
    manifest, deb = verified_download(env)
    latest = manifest.version
    if status != "ii" or have is None:
        raise Stop("This PC's package is not in order, so nothing was installed. Run ./update.sh on it.")
    if not release.is_newer(latest, have):
        ledger.save(status="idle", step="", available=False, ready=False, latest=latest, current=have)
        clear_downloads(env)
        return
    fields = deb_fields(env, deb)
    if (not fields or fields.package != PACKAGE or fields.version != latest[1:] or fields.architecture != "all"):
        raise Stop("The update was refused: the package is not the one the release names.")
    others = [name for name in audit(env) if name != PACKAGE]
    if others:
        raise Stop("Another package on this PC is half installed, so nothing was installed. Finish that in Update Manager first.",
                   "later")
    size = os.path.getsize(deb)
    if env.free(env.state) < 3 * size or env.free(os.path.dirname(env.code.rstrip("/")) or "/") < 3 * size:
        raise Stop("There is not enough free disk space for the update.", "later")
    sha = keep_previous(env, have)
    # resume is written with it: a run that is cut off from here on is found, and finished, by the next install
    ledger.begin("installing", "Installing " + latest, previous_version=have, previous_sha256=sha, resume=latest)
    try:
        outcome = put_package(env, deb, fields, manifest.hashes["pc-control.deb"])
    except Stop:  # refused before dpkg was run: nothing was begun after all
        ledger.save(resume=None)
        raise
    after = dpkg_state(env)
    if outcome == "busy":
        if after != ("ii", have):  # it was started after all
            outcome = "failed"
        else:
            raise Stop("This PC's package manager was busy. The update will be tried again later.", "later")
    if outcome == "failed" and after == ("ii", have):  # nothing changed: nothing to put back
        raise Stop("%s could not be installed, so %s is still in use. Nothing was lost." % (latest, have), failed_version=latest)
    if outcome == "ok" or after == ("ii", latest):
        ledger.begin("starting", "Checking that %s works" % latest)
        problem = not_working(env, set_up, login, latest)
    else:
        problem = "it did not install"
    if problem:
        put_back(env, ledger, latest, problem)
    settle(env, ledger, deb, latest)


# ---------------------------------------------------------------- auto

def desk_user(env):
    """The desktop user, from install.json (which is root's: the same rules as pc-login.py applies)."""
    try:
        info = os.lstat(os.path.dirname(env.install_json))
        data = st.read_small(env.install_json, 4096)
        found = json.loads(data.decode("ascii")) if data else None
    except (OSError, ValueError):
        return None
    if info.st_uid != os.geteuid() or info.st_mode & 0o022 or not isinstance(found, dict):
        return None
    user = found.get("desk_user")
    return user if isinstance(user, str) and re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", user, re.ASCII) else None


def process_start(env, pid):
    data = st.read_small("%s/%d/stat" % (env.proc, pid), 4096)
    try:
        return data.rsplit(b")", 1)[1].split()[19].decode()
    except (AttributeError, IndexError):
        return None


def claude_state(env):
    """"working", "waiting", "idle" or "unknown": what the Claude Code sessions on this PC are doing. Claude Code
    keeps a small file per running session in the desktop user's ~/.claude/sessions; this reads them, a few at a
    time and never past a link, and ignores the file of a process that has gone."""
    user = desk_user(env)
    if user is None:
        return "unknown"
    path = os.path.join(env.homes, user, ".claude", "sessions")
    try:
        if not stat.S_ISDIR(os.lstat(path).st_mode):  # a link or a file where the folder should be
            return "unknown"
        folder = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except (FileNotFoundError, NotADirectoryError):
        return "idle"  # no sessions have ever run, or none is a folder yet
    except OSError:
        return "unknown"
    seen = "idle"
    try:
        for name in sorted(os.listdir(folder))[:200]:
            if not name.endswith(".json"):
                continue
            try:
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
            except FileNotFoundError:
                continue
            except OSError as e:
                if e.errno == errno.ELOOP:  # a link: not a record Claude Code wrote
                    continue
                raise
            try:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    continue
                data = os.read(fd, 65537)
            finally:
                os.close(fd)
            try:
                entry = json.loads(data.decode("utf-8")) if len(data) <= 65536 else None
                pid = entry["pid"]
                alive = isinstance(pid, int) and not isinstance(pid, bool) and 1 < pid < 2 ** 22 \
                    and process_start(env, pid) == str(entry.get("procStart"))
            except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
                continue  # a file that is not a session's record
            if not alive:
                continue
            status = entry.get("status")
            if entry.get("waitingFor") or status == "waiting":
                seen = "working" if seen == "working" else "waiting"
            elif isinstance(status, str) and status != "idle":
                seen = "working"
    except OSError:
        return "unknown"
    finally:
        os.close(folder)
    return seen


def auto(env):
    """Start the install if this PC is set to update itself and now is a good time. Ends quietly otherwise."""
    state = st.read_state(env.state)
    if st.read_mode(env.state) != "auto":
        env.log("auto: the mode is tap")
        return 0
    resume = state["resume"]  # an install that was cut off: its new version is in place and has to be looked at
    if state["status"] in st.BUSY or not (resume or (state["available"] and state["ready"] and state["latest"])):
        env.log("auto: nothing to install")
        return 0
    failed = state["failed_version"]
    if failed and not resume and not release.is_newer(state["latest"], failed):
        env.log("auto: %s failed before; it is only tried again when someone asks, or a newer one comes" % failed)
        return 0
    now = env.now()
    long_wait = bool(state["waiting_since"]) and now - state["waiting_since"] >= LONG_WAIT
    hour = env.localtime(now).tm_hour
    if not (WINDOW[0] <= hour < WINDOW[1] or long_wait):
        env.log("auto: not the time yet")
        return 0
    busy = claude_state(env)
    if busy in ("working", "unknown") or (busy == "waiting" and not long_wait):
        env.log("auto: a Claude session is busy (%s)" % busy)
        return 0
    done = env.run(["/usr/bin/systemctl", "start", "--no-block", UNITS["install"]], timeout=30)
    env.log("auto: started the install ->", done.rc)
    return 0 if done.rc == 0 else 1


def set_mode(env, word):
    if word not in st.MODES:
        print("mode: auto or tap", file=sys.stderr)
        return 2
    os.makedirs(env.state, mode=0o755, exist_ok=True)
    st.write_atomic(env.at(st.MODE_FILE), (word + "\n").encode())
    return 0


# ---------------------------------------------------------------- selftest

COMPARES = (("v1.2", "v1.2.1", -1), ("v1.2.1", "v1.3", -1), ("v1.9", "v1.10", -1), ("v2", "v1.99.99", 1), ("v1.2", "v1.2", 0),
            ("v1.2.0", "v1.2", 1))
SAMPLE_KEYNUM = bytes.fromhex("0102030405060708")


def selftest(env):
    """Everything that could stop this program from verifying a release, tried on what is bundled. Returns a problem or None."""
    try:
        for a, b, want in COMPARES:
            if release.compare(a, b) != want:
                return "the version comparison gives a wrong answer for %s and %s" % (a, b)
        key_file = ("untrusted comment: sample key\n%s\n" % base64.b64encode(b"Ed" + SAMPLE_KEYNUM + release.SELFTEST_KEY).decode()).encode()
        sig_file = ("untrusted comment: sample signature\n%s\n"
                    % base64.b64encode(b"Ed" + SAMPLE_KEYNUM + release.SELFTEST_SIG).decode()).encode()
        keys = release.parse_keys(key_file)
        release.verify(release.SELFTEST_MESSAGE, sig_file, keys)
        try:
            release.verify(release.SELFTEST_MESSAGE + b"x", sig_file, keys)
            return "a changed message was accepted"
        except release.BadSignature:
            pass
        names = sorted(release.ASSETS)
        sample = ("pc-control v1.2\nreleased 2026-01-02\n" + "".join("%s  %s\n" % ("ab" * 32, n) for n in names)).encode()
        if release.parse_manifest(sample).version != "v1.2":
            return "the sample manifest was not read"
        real = release.parse_keys(st.read_small(os.path.join(HERE, "release-keys.pub"), release.KEYS_MAX) or b"")
        if not real:
            return "no trusted keys"
        release.load_config(os.path.join(HERE, "release.json"))
        for name in sorted(os.listdir(HERE)):  # a file that cannot even be read by Python would be found only when used
            if name.endswith(".py"):
                with open(os.path.join(HERE, name), "rb") as f:
                    compile(f.read(), name, "exec", dont_inherit=True)
        if importlib.util.find_spec("dbus") is None:
            return "python3-dbus is missing"
    except (release.ReleaseError, OSError, SyntaxError, ValueError) as e:
        return "%s: %s" % (type(e).__name__, short(e, 120))
    return None


def main(argv):
    env = Env()
    if argv == ["check"]:
        return check(env)
    if argv == ["install"]:
        return install(env)
    if argv == ["auto"]:
        return auto(env)
    if len(argv) == 2 and argv[0] == "mode":
        return set_mode(env, argv[1])
    if argv == ["selftest"]:
        problem = selftest(env)
        print("selftest: " + (problem or "ok"))
        return 1 if problem else 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
