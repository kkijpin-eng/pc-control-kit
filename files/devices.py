"""Token counts sent in by your other computers.

On the main PC:   sudo python3 /opt/pc-control/devices.py pair | list | remove NAME

A pairing code works once, for ten minutes. Each computer then has its own long token, of which
only a hash is kept here. Only numbers, model names, project folder names and shortened session ids are accepted."""
import contextlib
import fcntl
import glob
import hashlib
import hmac
import json
import os
import re
import secrets
import stat
import sys
import tempfile
import threading
import time
from datetime import date, timedelta

DIR = "/var/lib/pc-panel"
CODE_MINUTES, TRIES, MOST = 10, 5, 10
MAX_BODY = 262144
MAX_FILE = 4 * 1024 * 1024  # most that one computer may keep here
MOST_NAMES = 300  # projects one computer may keep here
lock = threading.RLock()  # the panel handles requests side by side
LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,23}")
DAY = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)
MODEL = re.compile(r"claude-[a-z0-9.\[\]-]{1,48}")
SHORT = re.compile(r"[0-9a-f]{8}")


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def read(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write(path, data, mode):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    # a fresh file of our own: never follows a link someone left behind, never shared by two writers
    handle, temp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".new-")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
            os.fchmod(f.fileno(), mode)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.remove(temp)


@contextlib.contextmanager
def changing():
    """Held while files here are read and written back: by one request of the panel at a time, and
    never while the command for this is running."""
    os.makedirs(DIR, exist_ok=True)
    with lock, open(os.path.join(DIR, ".lock"), "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def known():
    return read(os.path.join(DIR, "tokens.json"), {})


def new_code():
    code = "".join(secrets.choice(LETTERS) for _ in range(8))
    write(os.path.join(DIR, "pairing.json"),
          {"code": digest(code), "until": time.time() + CODE_MINUTES * 60, "tries": TRIES}, 0o600)
    return code[:4] + "-" + code[4:]


def pair(code, name):
    with changing():
        return _pair(code, name)


def _pair(code, name):
    """Swap a valid code for a new token. Returns None if anything is off."""
    path = os.path.join(DIR, "pairing.json")
    waiting = read(path, None)
    if not waiting or time.time() > waiting.get("until", 0) or waiting.get("tries", 0) < 1:
        return None
    if not isinstance(code, str) or not hmac.compare_digest(
            digest(re.sub(r"[^A-Z0-9]", "", code.upper())), waiting["code"]):
        waiting["tries"] -= 1
        write(path, waiting, 0o600)
        return None
    if not isinstance(name, str) or not NAME.fullmatch(name):
        return None
    tokens = known()
    # pairing again under the same name replaces the old token
    tokens = {h: n for h, n in tokens.items() if n != name}
    if len(tokens) >= MOST:
        return None
    token = secrets.token_urlsafe(32)
    tokens[digest(token)] = name
    write(os.path.join(DIR, "tokens.json"), tokens, 0o600)
    os.remove(path)
    return token


def number(value, most=10**13):
    if type(value) is not int or not 0 <= value <= most:
        raise ValueError("number")
    return value


def real_day(text):
    """A real calendar date, not before Claude Code existed and not in the future."""
    if not DAY.fullmatch(text):
        return False
    try:
        return date(2024, 1, 1) <= date.fromisoformat(text) <= date.today() + timedelta(2)
    except ValueError:
        return False


def clean_days(days):
    """The days that are right, however many are wrong: one bad day must not hold up the rest."""
    if not isinstance(days, dict) or len(days) > 400:
        raise ValueError("days")
    out = {}
    for when, day in days.items():
        try:
            out.update(clean({when: day}))
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    if days and not out:
        raise ValueError("no good day")
    return out


def clean(days):
    """Only exactly the expected shape gets through."""
    if not isinstance(days, dict) or len(days) > 400:
        raise ValueError("days")
    out = {}
    for when, day in days.items():
        if not real_day(when) or not isinstance(day, dict) or set(day) - {"p"} != {"t", "r", "m", "h", "s"}:
            raise ValueError("day")
        if not (isinstance(day["m"], dict) and len(day["m"]) <= 20 and isinstance(day["h"], dict)
                and isinstance(day["s"], list) and len(day["s"]) <= 300):
            raise ValueError("day")
        if not all(MODEL.fullmatch(m) for m in day["m"]) or not set(day["h"]) <= {str(h) for h in range(24)}:
            raise ValueError("keys")
        if not all(isinstance(s, str) and SHORT.fullmatch(s) for s in day["s"]):
            raise ValueError("session")
        used = day.get("p", {})
        if not (isinstance(used, dict) and len(used) <= 50
                and all(0 < len(name) <= 48 and name.isprintable() for name in used)):
            raise ValueError("projects")
        out[when] = {"t": number(day["t"]), "r": number(day["r"], 10**7),
                     "m": {m: number(n) for m, n in day["m"].items()},
                     "h": {h: number(n) for h, n in day["h"].items()}, "s": day["s"]}
        if used:
            out[when]["p"] = {name: number(n) for name, n in used.items()}
    return out


def receive(token, days):
    with changing():
        return _receive(token, days)


def _receive(token, days):
    """Store one computer's totals under its own name. A day never goes down."""
    name = known().get(digest(token)) if token else None
    if name is None:
        return False
    fresh = clean_days(days)
    path = os.path.join(DIR, "devices", digest(name)[:16] + ".json")
    saved = read(path, None)
    if saved is None and os.path.exists(path):
        raise ValueError("saved file unreadable")  # never replace history with less
    saved = saved["days"] if saved else {}
    names = {name for day in saved.values() for name in day.get("p", {})}
    for when, day in fresh.items():
        for project in set(day.get("p", {})) - names:
            if len(names) < MOST_NAMES:
                names.add(project)
            else:
                del day["p"][project]  # its tokens are still in the day's total, as Other
        if when not in saved or day["t"] >= saved[when]["t"]:
            saved[when] = day
    # counts only, readable so the stats can be added up. The panel runs with a strict umask,
    # so the folder's mode is set outright, which also repairs one made without it.
    os.makedirs(os.path.dirname(path), exist_ok=True)
    os.chmod(os.path.dirname(path), 0o755)
    keep = sorted(saved.items())[-3660:]
    while len(keep) > 40 and len(json.dumps(keep, ensure_ascii=False).encode()) > MAX_FILE:
        keep = keep[len(keep) // 10 + 1:]
    write(path, {"name": name, "seen": int(time.time()), "days": dict(keep)}, 0o644)
    return True


def read_report(path):
    """(name, days) that one computer sent. These files belong to the panel's user, so they are
    read as carefully as what arrives over the network."""
    handle = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(handle, "rb") as f:
        if not stat.S_ISREG(os.fstat(handle).st_mode):
            raise ValueError("not a file")
        raw = f.read(MAX_FILE * 2 + 1)
    if len(raw) > MAX_FILE * 2:
        raise ValueError("too big")
    data, days = json.loads(raw), {}
    for when, day in data["days"].items():
        try:
            days.update(clean({when: day}))
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    return str(data.get("name"))[:24], days


reports_read = {}  # path -> (what the file looked like, what it said)


def reports():
    """[(name, days)] from every paired computer that has sent something."""
    paths = sorted(glob.glob(os.path.join(DIR, "devices", "*.json")))[:MOST]
    found = []
    for path in paths:
        try:
            info = os.lstat(path)
            stamp = (info.st_ino, info.st_mtime_ns, info.st_size, date.today())
            if reports_read.get(path, (None,))[0] != stamp:
                reports_read[path] = (stamp, read_report(path))
            found.append(reports_read[path][1])
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            continue
    for gone in set(reports_read) - set(paths):
        reports_read.pop(gone, None)
    return found


def drop_root():
    """The folder belongs to the panel's user, so work in it as that user: a link planted there
    can then reach nothing the panel could not already."""
    if os.geteuid() == 0:
        import pwd
        user = pwd.getpwnam("pcctl")
        os.setgroups([])
        os.setgid(user.pw_gid)
        os.setuid(user.pw_uid)


def main(args):
    drop_root()
    if args[:1] == ["pair"]:
        with changing():
            code = new_code()
        print("On the other computer, run its setup and enter this code:\n\n    {}\n\n"
              "It works once, for {} minutes.".format(code, CODE_MINUTES))
    elif args[:1] == ["list"]:
        print("\n".join(sorted(known().values())) or "No computers are paired.")
    elif args[:1] == ["remove"] and len(args) == 2:
        with changing():
            write(os.path.join(DIR, "tokens.json"), {h: n for h, n in known().items() if n != args[1]}, 0o600)
            with contextlib.suppress(OSError):
                os.remove(os.path.join(DIR, "devices", digest(args[1])[:16] + ".json"))
        print("Removed", args[1])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
