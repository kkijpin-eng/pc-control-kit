#!/usr/bin/python3
"""Black out the physical monitor while a RustDesk session is connected, while
the panel's "Screen off" is on, and for up to GRACE seconds after a login made through
RustDesk or the phone (so the desktop is not on show before RustDesk reconnects).

Uses the gamma table (xrandr --brightness), which the monitor sees but X11
screen capture does not. The lock state is never touched: when the blackout ends
the screen is shown however it is at that moment.
"""
import os
import signal
import subprocess
import sys
import time

RUNTIME = os.environ.get("XDG_RUNTIME_DIR", "/tmp")
MARKER = os.path.join(RUNTIME, "pc-control-blanked")  # exists while we have the screen blanked
REQUEST = os.path.join(RUNTIME, "pc-control-black-request")  # set by the launcher


GRACE = 30
REMOTE = "/run/pc-login/remote"  # touched by pc-login.py: RustDesk was at the login screen
WEB_LOGIN = "/run/pc-login/web"  # written by pc-login.py: logged in from the phone
grace = False  # set at startup if we have only just logged in


def session_active():
    """RustDesk runs a connection-manager process ('--cm') for incoming sessions."""
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                args = f.read().split(b"\0")
        except OSError:
            continue
        if args and b"rustdesk" in os.path.basename(args[0]).lower() and (
                b"--cm" in args or b"--cm-no-ui" in args):
            return True
    return False


def session_age():
    """Seconds since session.sh (our parent) started, which is when this desktop logged in."""
    with open(f"/proc/{os.getppid()}/stat", "rb") as f:
        ticks = int(f.read().rsplit(b")", 1)[1].split()[19])
    with open("/proc/uptime") as f:
        return float(f.read().split()[0]) - ticks / os.sysconf("SC_CLK_TCK")


def logged_in_remotely():
    """False for a login at the desk, which should show normally."""
    started = time.time() - session_age()
    for path, window in ((REMOTE, 15), (WEB_LOGIN, 120)):
        try:
            if os.stat(path).st_mtime >= started - window:
                return True
        except OSError:
            pass
    return False


def wanted():
    global grace
    active = session_active()
    if grace and (active or session_age() >= GRACE):
        grace = False
    return os.path.exists(REQUEST) or active or grace


def outputs():
    q = subprocess.run(["xrandr", "--current"], capture_output=True, text=True, timeout=10).stdout
    return [line.split()[0] for line in q.splitlines() if " connected" in line]


def brightness(value):
    for out in outputs():
        subprocess.run(["xrandr", "--output", out, "--brightness", value], timeout=10)


def blank():
    open(MARKER, "w").close()
    brightness("0")  # re-applied every poll: Cinnamon may reset gamma


def restore():
    brightness("1")
    os.unlink(MARKER)


def stop(*_):
    # Restarted (update) while still meant to be black: leave it black; the new
    # process carries on.
    if os.path.exists(MARKER) and not wanted():
        restore()
    sys.exit(0)


signal.signal(signal.SIGTERM, stop)
signal.signal(signal.SIGINT, stop)
grace = session_age() < GRACE and logged_in_remotely()
if not os.path.exists(MARKER) and not grace:
    brightness("1")

while True:
    try:
        if wanted():
            blank()
        elif os.path.exists(MARKER):
            restore()
    except (OSError, subprocess.SubprocessError) as e:
        print("blackout:", e, file=sys.stderr)
    # Check twice a second, but react at once when the panel's request appears or goes.
    requested = os.path.exists(REQUEST)
    for _ in range(10):
        time.sleep(0.05)
        if os.path.exists(REQUEST) != requested:
            break
