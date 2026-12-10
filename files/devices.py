"""Token counts sent in by your other computers.

On the main PC:   sudo python3 /opt/pc-control/devices.py pair | list | remove NAME

A pairing code works once, for ten minutes. Each computer then has its own long token, of which
only a hash is kept here. Only numbers, model names, project folder names and shortened session ids are accepted."""
import glob
import hashlib
import hmac
import json
import os
import re
import secrets
import sys
import time

DIR = "/var/lib/pc-panel"
CODE_MINUTES, TRIES, MOST = 10, 5, 10
MAX_BODY = 262144
LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,23}")
DAY = re.compile(r"20\d\d-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])")
MODEL = re.compile(r"claude-[a-z0-9.\[\]-]{1,48}")
SHORT = re.compile(r"[0-9a-f]{8}")


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def read(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write(path, data, mode):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    temp = path + ".new"
    with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode), "w") as f:
        json.dump(data, f)
    os.chmod(temp, mode)
    os.replace(temp, path)


def known():
    return read(os.path.join(DIR, "tokens.json"), {})


def new_code():
    code = "".join(secrets.choice(LETTERS) for _ in range(8))
    write(os.path.join(DIR, "pairing.json"),
          {"code": digest(code), "until": time.time() + CODE_MINUTES * 60, "tries": TRIES}, 0o600)
    return code[:4] + "-" + code[4:]


def pair(code, name):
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


def clean(days):
    """Only exactly the expected shape gets through."""
    if not isinstance(days, dict) or len(days) > 400:
        raise ValueError("days")
    out = {}
    for date, day in days.items():
        if not DAY.fullmatch(date) or not isinstance(day, dict) or set(day) - {"p"} != {"t", "r", "m", "h", "s"}:
            raise ValueError("day")
        if not (isinstance(day["m"], dict) and len(day["m"]) <= 20 and isinstance(day["h"], dict)
                and isinstance(day["s"], list) and len(day["s"]) <= 500):
            raise ValueError("day")
        if not all(MODEL.fullmatch(m) for m in day["m"]) or not set(day["h"]) <= {str(h) for h in range(24)}:
            raise ValueError("keys")
        if not all(isinstance(s, str) and SHORT.fullmatch(s) for s in day["s"]):
            raise ValueError("session")
        used = day.get("p", {})
        if not (isinstance(used, dict) and len(used) <= 200
                and all(0 < len(name) <= 48 and name.isprintable() for name in used)):
            raise ValueError("projects")
        out[date] = {"t": number(day["t"]), "r": number(day["r"], 10**7),
                     "m": {m: number(n) for m, n in day["m"].items()},
                     "h": {h: number(n) for h, n in day["h"].items()}, "s": day["s"]}
        if used:
            out[date]["p"] = {name: number(n) for name, n in used.items()}
    return out


def receive(token, days):
    """Store one computer's totals under its own name. A day never goes down."""
    name = known().get(digest(token)) if token else None
    if name is None:
        return False
    fresh = clean(days)
    path = os.path.join(DIR, "devices", digest(name)[:16] + ".json")
    saved = read(path, {}).get("days", {})
    for date, day in fresh.items():
        if date not in saved or day["t"] >= saved[date]["t"]:
            saved[date] = day
    # counts only, readable so the stats can be added up. The panel runs with a strict umask,
    # so the folder's mode is set outright, which also repairs one made without it.
    os.makedirs(os.path.dirname(path), exist_ok=True)
    os.chmod(os.path.dirname(path), 0o755)
    write(path, {"name": name, "seen": int(time.time()), "days": dict(sorted(saved.items())[-3660:])}, 0o644)
    return True


def reports():
    """[(name, days)] from every paired computer that has sent something."""
    found = []
    for path in sorted(glob.glob(os.path.join(DIR, "devices", "*.json"))):
        data = read(path, None)
        if data and isinstance(data.get("days"), dict):
            found.append((str(data.get("name")), data["days"]))
    return found


def main(args):
    if args[:1] == ["pair"]:
        code = new_code()
        print("On the other computer, run its setup and enter this code:\n\n    {}\n\n"
              "It works once, for {} minutes.".format(code, CODE_MINUTES))
    elif args[:1] == ["list"]:
        print("\n".join(sorted(known().values())) or "No computers are paired.")
    elif args[:1] == ["remove"] and len(args) == 2:
        write(os.path.join(DIR, "tokens.json"), {h: n for h, n in known().items() if n != args[1]}, 0o600)
        try:
            os.remove(os.path.join(DIR, "devices", digest(args[1])[:16] + ".json"))
        except OSError:
            pass
        print("Removed", args[1])
    else:
        sys.exit(__doc__)
    if os.geteuid() == 0:  # the panel runs as pcctl and must be able to use what root just wrote
        import shutil
        for name in ("pairing.json", "tokens.json"):
            if os.path.exists(os.path.join(DIR, name)):
                shutil.chown(os.path.join(DIR, name), "pcctl", "pcctl")


if __name__ == "__main__":
    main(sys.argv[1:])
