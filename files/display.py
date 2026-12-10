"""The lock, and the monitor."""
import os
import subprocess
import sys
import threading
import time

import dbus

from procs import remote_session, run, session_age

RUNTIME = os.environ.get("XDG_RUNTIME_DIR", "/tmp")
BLACK = os.path.join(RUNTIME, "pc-control-black-request")  # blackout.py blanks while it exists
WEB_LOGIN = "/run/pc-login/web"  # written by pc-login.py

bus_lock = threading.Lock()
bus = None


def screensaver(method, signature="", *args):
    """The same D-Bus call cinnamon-screensaver-command makes, without starting a program."""
    global bus
    with bus_lock:
        try:
            if bus is None:
                bus = dbus.SessionBus()
            return bus.call_blocking("org.cinnamon.ScreenSaver", "/org/cinnamon/ScreenSaver",
                                     "org.cinnamon.ScreenSaver", method, signature, args, timeout=2)
        except dbus.DBusException:
            bus = None
            raise


last_locked = False


def locked():
    """Whether the screen is locked, or was when last heard if nothing answers now."""
    global last_locked
    try:
        last_locked = bool(screensaver("GetActive"))
    except dbus.DBusException:
        try:
            last_locked = "is active" in run("cinnamon-screensaver-command", "-q")
        except (OSError, subprocess.SubprocessError):
            pass
    return last_locked


def settle(want):
    """Wait, in small steps, until the lock state is `want`."""
    for _ in range(8):
        if locked() == want:
            return True
        time.sleep(0.05)
    return False


def lock():
    """True only once the screen reports locked."""
    for _ in range(6):
        try:
            screensaver("Lock", "s", "")
        except dbus.DBusException:
            run("cinnamon-screensaver-command", "--lock")
        if settle(True):
            return True
    return False


def unlock():
    """One-tap unlock from the phone (the owner's explicit choice)."""
    try:
        screensaver("SetActive", "b", False)
    except dbus.DBusException:
        run("cinnamon-screensaver-command", "--deactivate")
    return any(settle(False) for _ in range(6))


def lock_after_web_login():
    """Logged in from the phone: nobody is at the desk, so lock straight away."""
    try:
        recent = time.time() - os.stat(WEB_LOGIN).st_mtime < 120
    except OSError:
        return
    if not recent or session_age() >= 60:  # not for a restart after an update
        return
    for _ in range(20):
        try:
            if lock():
                return
        except Exception as e:
            print("launcher: lock after web login:", e, file=sys.stderr)
        time.sleep(1)
    screen.start()  # could not lock: at least keep the picture off


class ScreenOff:
    """Monitor off and picture black, PC kept awake. Never touches the lock."""

    def __init__(self):
        self.stop = None
        self.thread = None
        self.inhibitor = None

    def start(self):
        open(BLACK, "w").close()
        if self.stop:
            return True
        # 'cat' exits when our end of the pipe closes, so a crash releases the inhibitor.
        self.inhibitor = subprocess.Popen(
            ["/usr/bin/systemd-inhibit", "--what=sleep:idle", "--mode=block", "--who=pc-control",
             "--why=Screen off: work still running", "/bin/cat"],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.keep_dark, args=(self.stop,), daemon=True)
        self.thread.start()
        return True

    def keep_dark(self, stop):
        while True:
            try:
                # Any input wakes the monitor, so turn it off again. During a RustDesk
                # session the black picture is enough and this would only flicker.
                if not remote_session() and "Monitor is Off" not in run("xset", "q"):
                    run("xset", "dpms", "force", "off")
            except (OSError, subprocess.SubprocessError) as e:
                print("screen-off:", e, file=sys.stderr)
            if stop.wait(0.5):
                return

    def end(self):
        if os.path.exists(BLACK):
            os.unlink(BLACK)
        if not self.stop:
            return True
        self.stop.set()
        self.stop = None
        self.thread.join(timeout=6)  # it must not force the monitor off again after we wake it
        run("xset", "dpms", "force", "on")
        self.inhibitor.stdin.close()
        self.inhibitor.wait(timeout=5)
        return True


screen = ScreenOff()
