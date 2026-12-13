#!/usr/bin/env python3
"""Runs on a laptop or other extra computer: sends its daily Claude Code token counts to the main PC, and keeps itself up to date.

    report.py pair        asks for the code shown on the main PC
    report.py             counts and sends, then (at most once a day) looks for a newer release on GitHub; a timer runs this
    report.py update      looks for a newer release now, whatever the last look found
    report.py install DIR VERSION    puts the files in DIR in place as this computer's version (setup does this)

Sends dates, counts, model names, project folder names, shortened session ids and the version of this program.
No prompts, code or file names.

Where it lives (~/.local/share/pc-control): one folder per version (v1.2, v1.3), and `current`, a link to the one in use.
A new version is put together in a side folder, checked, and only then does `current` move, all at once; the version before
it is kept, older ones are removed. An update only ever comes from a release whose signature checks out (see release.py),
and only if it is newer than the one in use."""
import contextlib
import fcntl
import json
import os
import re
import secrets
import shutil
import socket
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.request

sys.dont_write_bytecode = True  # a version's folder holds exactly the files that were checked
HERE = os.path.dirname(os.path.realpath(__file__))  # the version's own folder (through the `current` link)
sys.path.insert(0, HERE)
import stats

stats.by_project = True

CONFIG = os.path.join(os.path.expanduser("~"), ".config", "pc-control", "aux.json")
AUX_DIR = os.path.join(os.path.expanduser("~"), ".local", "share", "pc-control")
FILES = ("report.py", "stats.py", "release.py", "release.json", "release-keys.pub")  # what a version holds, besides VERSION
VERSION = re.compile(r"v[0-9]{1,6}(\.[0-9]{1,6}){0,2}", re.ASCII)
FOLDER = re.compile(r"(v[0-9]{1,6}(?:\.[0-9]{1,6}){0,2})(?:-([0-9]{1,3}))?", re.ASCII)  # v1.2, or v1.2-2 for another build of it
WAIT_OK, WAIT_LATER = 24 * 3600, 3600  # between two looks: after one that finished, after one that could not
MOST_FILE = 1024 * 1024


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # the token must never follow a redirect
        return None


def send(url, body, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(url, json.dumps(body).encode(), headers, method="POST")
    with urllib.request.build_opener(NoRedirect).open(request, timeout=20) as answer:
        return json.load(answer)


def address(text):
    """https://machine.tailnet.ts.net, and nothing else: the connection stays inside Tailscale."""
    host = text.strip().lower().split("//")[-1].strip("/.")
    parts = host.split(".")
    if not host.isascii() or len(parts) < 3 or not host.endswith(".ts.net") or not all(p.replace("-", "").isalnum() for p in parts):
        raise ValueError("The address must be your main PC's Tailscale name, ending in .ts.net")
    return "https://" + host


def pair(main_pc):
    url = address(main_pc)
    name = socket.gethostname()[:24]
    code = input("Code shown on the main PC: ").strip()
    token = send(url + "/api/device/pair", {"code": code, "name": name})["token"]
    os.makedirs(os.path.dirname(CONFIG), mode=0o700, exist_ok=True)
    with os.fdopen(os.open(CONFIG, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump({"url": url, "token": token}, f)
    os.chmod(CONFIG, 0o600)
    print("Paired as", name)


def fit(days):
    """Stay inside what the main PC accepts, even after a very heavy day."""
    out = {}
    for when, day in days.items():
        day = dict(day, s=day["s"][:300])
        day.pop("hs", None)  # only used on the PC that has the sessions
        if "p" in day:
            day["p"] = dict(sorted(day["p"].items(), key=lambda p: -p[1])[:50])
        out[when] = day
    return out


def report():
    with open(CONFIG) as f:
        config = json.load(f)
    days = dict(sorted(stats.update().items())[-40:])  # the main PC keeps older days itself
    body = {"days": fit(days)}
    version = running_version()
    if version:
        body["version"] = version
    send(config["url"] + "/api/device/usage", body, config["token"])
    print("Sent {} days".format(len(days)))


# ---------------------------------------------------------------- versions on this computer

def read_small(path, most=MOST_FILE):
    """The bytes of a plain file (never a link, a pipe or a folder), at most `most` of them; else OSError."""
    handle = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(handle, "rb") as f:
        if not stat.S_ISREG(os.fstat(handle).st_mode):
            raise OSError("not a file: " + path)
        data = f.read(most + 1)
    if len(data) > most:
        raise OSError("too big: " + path)
    return data


def version_in(folder):
    """The version a folder says it holds ("v1.2"), or None."""
    try:
        text = read_small(os.path.join(folder, "VERSION"), 64).decode("ascii").strip()
    except (OSError, ValueError):
        return None
    return text if VERSION.fullmatch(text) else None


def running_version():
    return version_in(HERE)


def folder_key(name):
    """What orders the version folders: the release first, then which build of it."""
    found = FOLDER.fullmatch(name)
    return (tuple(int(p) for p in found.group(1)[1:].split(".")), int(found.group(2) or 0)) if found else None


def current_folder():
    """The folder that `current` points to, or None (before the first version, or on the old flat layout)."""
    link = os.path.join(AUX_DIR, "current")
    try:
        target = os.readlink(link)
    except OSError:
        return None
    return target if FOLDER.fullmatch(target) and os.path.isdir(os.path.join(AUX_DIR, target)) else None


def write_new(path, data, mode=0o644):
    """Write a file of its own that does not exist yet, and make sure it reached the disk."""
    handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    with os.fdopen(handle, "wb") as f:
        f.write(data)
        f.flush()
        os.fchmod(f.fileno(), mode)
        os.fsync(f.fileno())


def sync_folder(folder):
    fd = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def point(link, target):
    """Make `link` point to `target` all at once (a new link, then a rename over the old one)."""
    temp = os.path.join(os.path.dirname(link), ".link-" + secrets.token_hex(6))
    os.symlink(target, temp)
    try:
        os.replace(temp, link)
    except OSError:
        os.remove(temp)
        raise
    sync_folder(os.path.dirname(link))


@contextlib.contextmanager
def locked():
    """One change to this folder at a time (the timer, or setup run by hand)."""
    os.makedirs(AUX_DIR, mode=0o700, exist_ok=True)
    with open(os.path.join(AUX_DIR, ".lock"), "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


class Refused(Exception):
    """A version that is not put in place. `soft`: it may work later (the disk was full, say)."""

    def __init__(self, message, soft=False):
        super().__init__(message)
        self.soft = soft


def check_folder(folder):
    """Does a new version's folder hold a working program? Runs its own selftest in a separate process."""
    try:
        done = subprocess.run([sys.executable, "-I", "-B", os.path.join(folder, "report.py"), "selftest"],
                              capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
                              env={"PATH": "/usr/bin:/bin", "HOME": os.path.expanduser("~")})
    except (OSError, subprocess.SubprocessError):
        raise Refused("The new version could not be tried out")
    if done.returncode:
        raise Refused("The new version did not pass its own check: " + (done.stderr.strip().splitlines() or ["no reason given"])[-1][:200])


def tidy():
    """Remove what a run that was cut off left (call it with the lock held)."""
    for stale in os.listdir(AUX_DIR):
        if stale.startswith((".new-", ".link-", ".state-")):
            path = os.path.join(AUX_DIR, stale)
            shutil.rmtree(path) if os.path.isdir(path) and not os.path.islink(path) else os.remove(path)


def put_version(version, files, only_newer=False):
    """Make `files` ({name: bytes}, the five of FILES) this computer's version `version` and switch to it. Returns the
    folder's name. Nothing changes until the new folder is whole and has passed its own check; then `current` moves
    in one step. `only_newer`: do nothing (and return None) unless it is newer than what is in use."""
    if not VERSION.fullmatch(version) or set(files) != set(FILES):
        raise Refused("That is not a whole version")
    with locked():
        old = current_folder()
        if only_newer and old and folder_key(old)[0] >= folder_key(version)[0]:
            return None  # something else got there first
        tidy()
        side = os.path.join(AUX_DIR, ".new-" + secrets.token_hex(6))
        os.mkdir(side, 0o700)
        try:
            for name, data in files.items():
                write_new(os.path.join(side, name), data)
            write_new(os.path.join(side, "VERSION"), (version + "\n").encode())
            sync_folder(side)
            check_folder(side)
            name, n = version, 1
            while os.path.lexists(os.path.join(AUX_DIR, name)):
                if same_files(os.path.join(AUX_DIR, name), files, version):
                    shutil.rmtree(side)  # this very version is already here
                    break
                n += 1
                name = "%s-%d" % (version, n)
            else:
                os.rename(side, os.path.join(AUX_DIR, name))
                sync_folder(AUX_DIR)
        finally:
            if os.path.isdir(side):
                shutil.rmtree(side, ignore_errors=True)
        link = os.path.join(AUX_DIR, "current")
        if os.path.lexists(link) and not os.path.islink(link):
            raise Refused("current is not a link here, so nothing was changed")
        point(link, name)
        flat_to_current()
        keep = {name, old} if old and old != name else {name}
        if len(keep) < 2:  # the same version put in again: keep the newest of the others
            others = sorted((n for n in os.listdir(AUX_DIR) if folder_key(n) and n != name), key=folder_key)
            keep |= set(others[-1:])
        for entry in os.listdir(AUX_DIR):
            path = os.path.join(AUX_DIR, entry)
            if folder_key(entry) and entry not in keep and stat.S_ISDIR(os.lstat(path).st_mode):
                shutil.rmtree(path, ignore_errors=True)
        return name


def same_files(folder, files, version):
    try:
        return version_in(folder) == version and all(read_small(os.path.join(folder, n)) == d for n, d in files.items())
    except OSError:
        return False


def flat_to_current():
    """The old layout kept report.py and stats.py right in this folder, and the timer ran the first. Leave a link where
    report.py was, so a timer that has not been changed yet still reaches the current version; stats.py is no longer used there."""
    flat = os.path.join(AUX_DIR, "report.py")
    if os.path.lexists(flat):
        point(flat, os.path.join("current", "report.py"))
    old = os.path.join(AUX_DIR, "stats.py")
    if os.path.islink(old) or os.path.isfile(old):
        os.remove(old)


def install_here(folder, version):
    """`report.py install DIR VERSION`: put the files that are in DIR in place as this version. Used by setup, from a
    checkout of the project: nothing is fetched, and it may put an older or the same version back."""
    files = {}
    for name in FILES:
        files[name] = read_small(os.path.join(folder, name))
    return put_version(version, files)


def selftest():
    """Is this folder a whole version that works? (put_version runs this on a new folder before switching to it.)"""
    import release
    release.load_config(os.path.join(HERE, "release.json"))
    release.parse_keys(read_small(os.path.join(HERE, "release-keys.pub"), release.KEYS_MAX))
    if not running_version():
        raise ValueError("no version")
    for name in FILES:
        if name.endswith(".py"):
            compile(read_small(os.path.join(HERE, name)), name, "exec")
    print("ok", running_version())


# ---------------------------------------------------------------- looking for an update

def read_state():
    try:
        found = json.loads(read_small(os.path.join(AUX_DIR, "update.json"), 4096).decode("ascii"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def write_state(now, result, message):
    """What the last look found, so the next one waits: a day after a look that finished, an hour after one that could not."""
    os.makedirs(AUX_DIR, mode=0o700, exist_ok=True)
    temp = os.path.join(AUX_DIR, ".state-" + secrets.token_hex(6))
    write_new(temp, json.dumps({"checked": int(now), "result": result, "message": message[:300]}).encode(), 0o600)
    os.replace(temp, os.path.join(AUX_DIR, "update.json"))


def due(state, now):
    checked = state.get("checked")
    if type(checked) is not int or checked > now + 60:  # never looked, or the clock was set back
        return True
    return now - checked >= (WAIT_LATER if state.get("result") == "later" else WAIT_OK)


def update(get=None, now=None, force=False):
    """Look for a newer release and, if its signature checks out, switch to it. Returns a sentence about what happened,
    or None if it is too soon to look again (`force`: look anyway). `get(url, cap)` and `now` are for tests."""
    clock = time.time() if now is None else now
    if not force and not due(read_state(), clock):
        return None
    with contextlib.suppress(OSError):
        with locked():
            tidy()
    folder = os.path.join(AUX_DIR, "current") if current_folder() else HERE  # on the old layout, the files beside this one
    try:
        import release
    except ImportError:
        return "No update was looked for: release.py is missing here. ./update.sh puts it back."
    try:
        config = release.load_config(os.path.join(folder, "release.json"))
        keys_now = read_small(os.path.join(folder, "release-keys.pub"), release.KEYS_MAX)
        keys = release.parse_keys(keys_now)
        release.checker()  # nothing is accepted that cannot be checked
        installed = version_in(folder) or "v0"
        fetch = get or release.net_for(config).get
        manifest, _, _, _ = release.fetch_release(config, keys, fetch)
        if not release.is_newer(manifest.version, installed):
            result, message = "ok", "Up to date (%s)." % installed
        else:
            files = {name: release.fetch_asset(config, manifest, name, fetch) for name in FILES}
            changed = release.key_change(keys_now, files["release-keys.pub"]) is not None  # also checks they are well formed
            result = "ok"
            if put_version(manifest.version, files, only_newer=True) is None:
                message = "Up to date (%s)." % installed
            else:
                message = "Updated from %s to %s%s." % (installed, manifest.version, ", with a new set of release keys" if changed else "")
    except release.ReleaseError as e:
        result = "later" if e.soft else "refused"
        message = ("Could not look for an update just now (%s). It will be tried again in an hour." % e if e.soft
                   else "An update was refused: %s" % e)
    except Refused as e:
        result = "later" if e.soft else "refused"
        message = "An update was not installed: %s" % e
    except (OSError, ValueError, KeyError) as e:
        result, message = "later", "An update could not be put in place (%s). It will be tried again in an hour." % e
    with contextlib.suppress(OSError):
        write_state(clock, result, message)
    return message


def run():
    """Send the counts, then look for an update: a computer that cannot reach the main PC can still update, and one that
    cannot update still reports. A problem with the update never fails the report."""
    problem = None
    try:
        report()
    except urllib.error.HTTPError as e:
        problem = "The main PC refused ({}). A code works once and for ten minutes.".format(e.code)
    except (OSError, ValueError, KeyError) as e:
        problem = "Not sent: {}".format(e)
    try:
        said = update()
        if said:
            print(said)
    except Exception as e:  # whatever goes wrong in there must not stop the report
        print("Looking for an update failed: {}".format(e), file=sys.stderr)
    if problem:
        sys.exit(problem)


if __name__ == "__main__":
    try:
        if sys.argv[1:2] == ["pair"] and len(sys.argv) == 3:
            pair(sys.argv[2])
        elif sys.argv[1:2] == ["install"] and len(sys.argv) == 4 and VERSION.fullmatch(sys.argv[3]):
            print("Installed", install_here(sys.argv[2], sys.argv[3]))
        elif sys.argv[1:] == ["update"]:
            print(update(force=True))
        elif sys.argv[1:] == ["selftest"]:
            selftest()
        elif len(sys.argv) == 1:
            run()
        else:
            sys.exit(__doc__)
    except urllib.error.HTTPError as e:
        sys.exit("The main PC refused ({}). A code works once and for ten minutes.".format(e.code))
    except Refused as e:
        sys.exit("Not installed: {}".format(e))
    except (OSError, ValueError, KeyError) as e:
        sys.exit("Not sent: {}".format(e))
