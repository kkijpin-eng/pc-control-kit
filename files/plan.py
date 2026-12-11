"""How much of your Claude plan is used, your RustDesk ID and how to SSH in: figures other programs
keep, refreshed in the background while the page is open."""
import fcntl
import json
import os
import pwd
import re
import socket
import struct
import subprocess
import sys
import threading
import time

HOME = os.path.expanduser("~")
CODE_DIR = os.path.join(HOME, "Claude")
LIMITS = {"session": "Session", "weekly_all": "Week"}

usage_seen = [None, None]  # [(mtime, size) of .claude.json, what the page is told]
usage_asked = -60.0
usage_running = False


def money(amount):
    """{amount_minor, exponent, currency} -> "1.50 USD", or None for any other shape."""
    try:
        return "{:.2f} {}".format(int(amount["amount_minor"]) / 10 ** int(amount["exponent"]),
                                  str(amount.get("currency", ""))[:3])
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return None


def credits_in(data):
    """Usage credits: on or off, spent and left. None if Claude Code does not say."""
    extra, spend = data.get("extra_usage") or {}, data.get("spend") or {}
    if "is_enabled" not in extra:
        return None
    empty = extra.get("disabled_reason") == "out_of_credits"
    left = money(spend.get("balance"))
    if left is None and empty:
        left = "0.00 USD"
    return {"on": extra["is_enabled"] is True, "used": money(spend.get("used")), "left": left, "empty": empty}


def usage():
    """Plan limits and usage credits, from the figures Claude Code caches for itself.
    Only these fields leave the PC; no account details, and no login token is touched."""
    path = os.path.join(HOME, ".claude.json")
    try:
        info = os.stat(path)
        stamp = (info.st_mtime_ns, info.st_size)
        if stamp != usage_seen[0]:
            with open(path) as f:
                cached = json.load(f)["cachedUsageUtilization"]
            data = cached["utilization"]
            limits = [{"name": LIMITS[x["kind"]], "percent": max(0, min(100, round(x["percent"]))),
                       "resets": str(x["resets_at"])[:40], "high": x.get("severity") != "normal"}
                      for x in data.get("limits") or [] if x.get("kind") in LIMITS]
            usage_seen[:] = [stamp, {"limits": limits, "credits": credits_in(data),
                                     "at": int(cached["fetchedAtMs"])}]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass  # missing, or caught mid-write: keep what we had
    return usage_seen[1]


def can_pay():
    """True if usage credits are on and not used up."""
    credits = (usage() or {}).get("credits") or {}
    return bool(credits.get("on") and not credits.get("empty"))


def run_usage():
    """Claude Code's own /usage command updates its cache. It costs nothing."""
    global usage_running
    try:
        # an empty private folder: -p skips the trust question, so nothing in it may be anyone's
        empty = os.path.join(HOME, ".local", "state", "pc-control", "usage")
        os.makedirs(empty, mode=0o700, exist_ok=True)
        subprocess.run([os.path.join(HOME, ".local", "bin", "claude"), "-p", "/usage", "--no-session-persistence"],
                       cwd=empty, capture_output=True, timeout=90, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as e:
        print("launcher: usage refresh:", type(e).__name__, file=sys.stderr)
    finally:
        usage_running = False


def freshen(seen):
    """While the page is open, keep the figures about a minute fresh, without waiting.
    Claude Code does not fetch new ones much more often than that."""
    global usage_asked, usage_running
    if usage_running or (seen and time.time() * 1000 - seen["at"] < 60000):
        return
    if time.monotonic() - usage_asked < 60 or not os.path.isdir(CODE_DIR):
        return
    usage_asked = time.monotonic()
    usage_running = True
    threading.Thread(target=run_usage, daemon=True).start()


rustdesk = {"id": None, "asked": None}


def read_rustdesk_id():
    try:
        out = subprocess.run(["/usr/bin/rustdesk", "--get-id"], capture_output=True, text=True,
                             timeout=15, stdin=subprocess.DEVNULL).stdout.split()
    except (OSError, subprocess.SubprocessError) as e:
        return print("launcher: rustdesk id:", type(e).__name__, file=sys.stderr)
    if out and re.fullmatch(r"\d{6,12}", out[-1]):
        rustdesk["id"] = out[-1]


def check_rustdesk_id():
    """Ask RustDesk for its ID every few seconds while the page is open, without making it wait."""
    if rustdesk["asked"] is None or time.monotonic() - rustdesk["asked"] >= 10:
        rustdesk["asked"] = time.monotonic()
        threading.Thread(target=read_rustdesk_id, daemon=True).start()


SSHD = "/usr/sbin/sshd"


def tailscale_address():
    """This PC's address on your tailnet, or None. Asked of the kernel, without starting a program."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            reply = fcntl.ioctl(s.fileno(), 0x8915, struct.pack("256s", b"tailscale0"))  # SIOCGIFADDR
    except OSError:
        return None
    return socket.inet_ntoa(reply[20:24])


def ssh_login():
    """"name@address" to SSH in with over your tailnet, or "" if there is no SSH server here."""
    address = os.path.exists(SSHD) and tailscale_address()
    return "{}@{}".format(pwd.getpwuid(os.getuid()).pw_name, address) if address else ""
