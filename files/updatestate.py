"""What the PC updater writes down and what the panel may show of it. Both programs import this one file.

The updater runs as root and writes state.json and the mode file. The panel runs as pcctl, reads them, and checks every
field again before the page sees it: the files are root's, but what ends up on the page is still checked.
"""
import json
import os
import re
import stat
import tempfile

STATE_DIR = "/var/lib/pc-control-update"
# What the install goes back to (installed.deb, previous.deb) and the note that an install was begun. Only the install
# writes here. STATE_DIR is written by the check unit, which talks to the network, so the install never trusts it.
KEEP_DIR = "/var/lib/pc-control-keep"
ANCHOR_FILE = "anchor.json"
ANCHOR = ("previous_version", "previous_sha256", "resume")
STATE_FILE = "state.json"
MODE_FILE = "mode"
BOOT_ID = "/proc/sys/kernel/random/boot_id"

STATUSES = ("idle", "checking", "downloading", "verifying", "installing", "router", "starting", "failed", "done")
BUSY = ("checking", "downloading", "verifying", "installing", "router", "starting")
MODES = ("auto", "tap")
VERSION = re.compile(r"v[0-9]{1,6}(\.[0-9]{1,6}){0,2}", re.ASCII)
STATE_MOST = 32 * 1024
NOTES_MOST = 12 * 1024  # of text kept: the signed notes are allowed 64 KB, the page only needs a few lines

# field -> what it holds. Anything else in the file is dropped.
FIELDS = ("current", "latest", "available", "ready", "status", "step", "error", "try_later", "notes", "checked_at",
          "last_good_check", "waiting_since", "finished_at", "previous_version", "failed_version", "failed_at",
          "previous_sha256", "resume", "boot_id", "invocation")


def blank():
    """A state that says nothing is known."""
    return {"current": None, "latest": None, "available": False, "ready": False, "status": "idle", "step": "",
            "error": None, "try_later": None, "notes": None, "checked_at": 0, "last_good_check": 0, "waiting_since": 0,
            "finished_at": 0, "previous_version": None, "failed_version": None, "failed_at": 0,
            "previous_sha256": None, "resume": None, "boot_id": "", "invocation": ""}


def text(value, most):
    """`value` if it is a short line of printable text, else None."""
    if isinstance(value, str) and len(value) <= most and value.isprintable():
        return value
    return None


def version(value):
    return value if isinstance(value, str) and VERSION.fullmatch(value) else None


def moment(value):
    """A time as whole seconds since 1970, or 0."""
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 4_000_000_000:
        return value
    return 0


def clean_notes(found):
    """This version's notes in the shape the page draws, or None if they are not in that shape.
    {"v", "when", "update": [lines], "groups": [[title, [items]]]}, with every part short."""
    if not isinstance(found, dict) or set(found) != {"v", "when", "update", "groups"}:
        return None
    lines, groups = found["update"], found["groups"]
    if (version(found["v"]) is None or text(found["when"], 80) is None or not isinstance(lines, list)
            or len(lines) > 10 or not isinstance(groups, list) or len(groups) > 12):
        return None
    if any(text(line, 300) is None for line in lines):
        return None
    out = []
    for group in groups:
        if (not isinstance(group, (list, tuple)) or len(group) != 2 or text(group[0], 80) is None
                or not isinstance(group[1], list) or len(group[1]) > 40
                or any(text(item, 300) is None for item in group[1])):
            return None
        out.append([group[0], list(group[1])])
    cleaned = {"v": found["v"], "when": found["when"], "update": list(lines), "groups": out}
    return cleaned if len(json.dumps(cleaned)) <= NOTES_MOST else None


def clean(found):
    """A state with exactly the known fields, each of its own kind. What does not fit becomes its blank."""
    out = blank()
    if not isinstance(found, dict):
        return out
    if found.get("status") in STATUSES:
        out["status"] = found["status"]
    for key in ("current", "latest", "previous_version", "failed_version", "resume"):  # resume: an install of this was cut off
        out[key] = version(found.get(key))
    for key in ("available", "ready"):
        out[key] = found.get(key) is True
    out["step"] = text(found.get("step"), 120) or ""
    for key, most in (("error", 300), ("try_later", 200)):
        out[key] = text(found.get(key), most) or None
    for key in ("checked_at", "last_good_check", "waiting_since", "finished_at", "failed_at"):
        out[key] = moment(found.get(key))
    sha = found.get("previous_sha256")
    out["previous_sha256"] = sha if isinstance(sha, str) and re.fullmatch("[0-9a-f]{64}", sha, re.ASCII) else None
    out["notes"] = clean_notes(found.get("notes"))
    for key in ("boot_id", "invocation"):
        value = found.get(key)
        out[key] = value if isinstance(value, str) and re.fullmatch("[0-9a-zA-Z-]{0,64}", value, re.ASCII) else ""
    return out


def read_small(path, most):
    """The bytes of a plain file of at most `most` bytes, or None. Never follows a link, never waits on a pipe."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        data = os.read(fd, most + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    return data if len(data) <= most else None


def read_state(folder=None):
    found = read_small(os.path.join(folder or STATE_DIR, STATE_FILE), STATE_MOST)
    try:
        return clean(json.loads(found.decode("utf-8"))) if found else blank()
    except (ValueError, RecursionError):
        return blank()


def read_mode(folder=None):
    """"auto" or "tap". No file means the default, auto. A file that says anything else is not ours: tap, which installs nothing alone."""
    path = os.path.join(folder or STATE_DIR, MODE_FILE)
    try:
        os.lstat(path)
    except FileNotFoundError:
        return "auto"
    except OSError:
        return "tap"
    data = read_small(path, 16)  # None: a link, a pipe, or too long
    if data is None:
        return "tap"
    word = data[:-1] if data.endswith(b"\n") else data
    return word.decode("ascii", "replace") if word in (b"auto", b"tap") else "tap"


def write_atomic(path, data, mode=0o644):
    """All at once: a power cut leaves the old file or the new one, never half."""
    folder = os.path.dirname(os.path.abspath(path))
    handle, temp = tempfile.mkstemp(dir=folder, prefix=".new-")
    try:
        with os.fdopen(handle, "wb") as f:
            f.write(data)
            f.flush()
            os.fchmod(f.fileno(), mode)
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        if os.path.lexists(temp):
            os.remove(temp)


def keep_folder_ok(folder):
    """True if `folder` is a real folder of this program's user that nobody else can write to."""
    try:
        info = os.lstat(folder)
    except OSError:
        return False
    return stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid() and not info.st_mode & 0o022


def read_anchor(folder=None):
    """{previous_version, previous_sha256, resume} from the install's own folder; all None if it is not there, not safe
    or not in the expected form."""
    folder = folder or KEEP_DIR
    found = None
    if keep_folder_ok(folder):
        data = read_small(os.path.join(folder, ANCHOR_FILE), STATE_MOST)
        try:
            found = json.loads(data.decode("utf-8")) if data else None
        except (ValueError, RecursionError):
            found = None
    cleaned = clean(found if isinstance(found, dict) else {})
    return {key: cleaned[key] for key in ANCHOR}


def write_anchor(state, folder=None):
    folder = folder or KEEP_DIR
    data = (json.dumps({key: clean(state)[key] for key in ANCHOR}, sort_keys=True, indent=1) + "\n").encode("utf-8")
    write_atomic(os.path.join(folder, ANCHOR_FILE), data)


def write_state(state, folder=None):
    folder = folder or STATE_DIR
    data = (json.dumps(clean(state), sort_keys=True, indent=1) + "\n").encode("utf-8")
    write_atomic(os.path.join(folder, STATE_FILE), data)


def boot_id(path=BOOT_ID):
    data = read_small(path, 64)
    found = data.decode("ascii", "replace").strip() if data else ""
    return found if re.fullmatch("[0-9a-f-]{1,64}", found) else ""


def view(state, mode, running, boot):
    """What the page is given: the state, with a run that is no longer running called what it is. `running` says
    whether the updater is at work now; `boot` is this boot's id."""
    shown = dict(clean(state))
    shown["mode"] = mode if mode in MODES else "tap"
    shown["interrupted"] = False
    if shown["status"] in BUSY and (not running or (shown["boot_id"] and boot and shown["boot_id"] != boot)):
        shown.update(status="failed", step="", interrupted=True,
                     error="The update was interrupted. It will be looked at again.")
    for private in ("boot_id", "invocation", "previous_sha256"):
        del shown[private]
    return shown
