#!/usr/bin/python3
"""PC control panel. Runs as the unprivileged user 'pcctl'.

Listens only on a Unix socket that nothing but pcctl (and root, i.e. tailscaled)
can open, so the Tailscale-User-Login header set by `tailscale serve` cannot be
forged by other local processes.
"""
import html
import json
import os
import re
import socket
import socketserver
import subprocess
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)  # run with -I, which leaves it out
import models
try:
    import devices
except ImportError:
    devices = None
try:
    import updatestate
except ImportError:
    updatestate = None

CONFIG = json.load(open("/etc/pc-control/config.json"))
INSTALL = "/etc/pc-control/install.json"  # root's, from setup.sh: this PC's name and the desktop user
PANEL_SOCK = "/run/pc-panel/panel.sock"
LAUNCH_SOCK = "/run/pc-control/launch.sock"
LOGIN_SOCK = "/run/pc-login/login.sock"

FILES = {"/login": ("login.html", "text/html"), "/login.js": ("login.js", "text/javascript"),
         "/login.css": ("login.css", "text/css")}
LOGIN_REPLIES = {
    b"ok": (200, "Logging in"),
    b"bad": (401, "Wrong password"),
    b"locked": (429, "Too many wrong passwords. Try again in 15 minutes."),
    b"session": (409, "Already logged in"),
}
POWER = {
    "/api/sleep": ["/usr/bin/systemctl", "suspend"],
    "/api/shutdown": ["/usr/bin/systemctl", "poweroff"],
    "/api/restart": ["/usr/bin/systemctl", "reboot"],
}
# Updates: a request only ever starts one of four systemd units (the permission rule allows exactly these, to start).
# The units decide what is fetched and installed: nothing in a request says.
UPDATE_UNITS = {"/api/update-check": "pc-control-update-check.service", "/api/update-install": "pc-control-update.service"}
MODE_UNITS = {"auto": "pc-control-update-mode-auto.service", "tap": "pc-control-update-mode-tap.service"}
MODE_PATH = re.compile("/api/update-mode/(auto|tap)")
DEVICE_REMOVE = re.compile("/api/device-remove/([A-Za-z0-9%._+-]{1,120})")  # the name is percent-coded, and checked again once decoded
UNIT_DIR = "/usr/lib/systemd/system"
UPDATE_RUNNING = ("active", "activating", "reloading")  # what `systemctl is-active` says of a unit at work


def login_page(path=None):
    """login.html with this PC's name and the user in it. They come from a file setup wrote, and are checked here as
    pc-login.py checks them, so what reaches the page is plain text, and escaped as well."""
    with open(path or INSTALL, "rb") as f:
        found = json.loads(f.read(4097).decode("ascii"))
    if not isinstance(found, dict) or set(found) != {"desk_user", "pc_name"}:
        raise ValueError("install.json is not in the expected form")
    user, name = found["desk_user"], found["pc_name"]
    if not (isinstance(user, str) and re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", user, re.ASCII)
            and isinstance(name, str) and re.fullmatch(r"[a-z0-9-]{1,63}", name, re.ASCII)):
        raise ValueError("install.json is not in the expected form")
    with open(os.path.join(HERE, "login.html"), encoding="utf-8") as f:
        return f.read().replace("@DESK_USER@", html.escape(user)).replace("@PC_NAME@", html.escape(name))


# ---- what may be asked of the launcher ------------------------------------
# Every path here becomes one verb, built only from the groups its pattern allows.

PLAIN = {"/api/" + verb: verb for verb in (
    "claude-code", "claude-desktop", "claude-desktop-close", "screen-off", "screen-on", "lock", "unlock",
    "project-tree", "stats", "models")}
OPTIONS = models.options_pattern("/")
PID, PROJECT = "([0-9]{1,7})", "([0-9a-f]{12})"
VERBS = [(re.compile(pattern), verb) for pattern, verb in (
    ("/api/claude-code-close/" + PID, "claude-code-close"),
    ("/api/claude-code" + OPTIONS, "claude-code"),
    ("/api/claude-code-continue" + OPTIONS, "claude-code-continue"),
    ("/api/project-open/" + PROJECT + OPTIONS, "project-open"),
    ("/api/project-continue/" + PROJECT + OPTIONS, "project-continue"),
    ("/api/project-info/" + PROJECT, "project-info"),
    ("/api/reviews-left/([0-9])", "reviews-left"),
    ("/api/session-stats/" + PID, "session-stats"))]
# These come with a body as well.
CHANGE = re.compile("/api/(claude-code-set|claude-code-update)/" + PID + OPTIONS)  # a new name, if there is one
SHORT_NAME = re.compile("/api/(project-short)/" + PROJECT)
TYPED_NAME = re.compile("/api/(project-delete|project-delete-anyway|project-delete-force|project-review)/" + PROJECT)
JSON_BODY = {"/api/project-add": ("project-add", 1500), "/api/stats-group": ("stats-group", 600)}


class BadRequest(Exception):
    pass


def words(*parts):
    return " ".join(part for part in parts if part)


def bodyless_verb(path):
    """The launcher's verb for a path that says everything by itself, or None."""
    if path in PLAIN:
        return PLAIN[path]
    for pattern, verb in VERBS:
        match = pattern.fullmatch(path)
        if match:
            return words(verb, *match.groups())
    return None


# ---- the two services on this PC ------------------------------------------

STATUS_WAIT = 4  # seconds: the page has given up by then and asks again
ACTION_WAIT = 90  # a reopen waits for a close; an update types its commands in turn


def launcher(verb, wait=ACTION_WAIT):
    """The desktop session's answer to one verb."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(wait)
        s.connect(LAUNCH_SOCK)
        s.sendall(verb)
        s.shutdown(socket.SHUT_WR)
        data = b""
        while len(data) < 1048576:
            chunk = s.recv(65536)
            if not chunk:
                break
            data += chunk
        return data


def log_in(password):
    """Hand the password to pc-login.py and return its one-word answer."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(40)
        s.connect(LOGIN_SOCK)
        s.sendall(password)
        return s.recv(16)


def blockers():
    """Who is currently blocking sleep/shutdown, for the error message."""
    try:
        out = subprocess.run(["/usr/bin/systemd-inhibit", "--list", "--no-pager"],
                             capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""
    held = [" ".join(line.split()) for line in out.splitlines() if line.rstrip().endswith("block")]
    return ". Blocked by: " + "; ".join(held) if held else ""


def desktop_session():
    """True if somebody is logged in to a desktop here."""
    def loginctl(*args):
        return subprocess.run(["/usr/bin/loginctl", *args], capture_output=True, text=True, timeout=5).stdout

    for session in loginctl("list-sessions", "--no-legend").split("\n"):
        if not session.strip():
            continue
        shown = loginctl("show-session", session.split()[0], "-p", "Type", "-p", "Class")
        has = dict(line.split("=", 1) for line in shown.splitlines() if "=" in line)
        if has.get("Class") == "user" and has.get("Type") in ("x11", "wayland"):
            return True
    return False


def updates_supported():
    """True if this PC has the updater: an older package has not, and the page then shows nothing about updates."""
    return updatestate is not None and all(
        os.path.exists(os.path.join(HERE if name.endswith(".py") else UNIT_DIR, name))
        for name in ("updater.py", *UPDATE_UNITS.values(), *MODE_UNITS.values()))


def update_running():
    """True if an update unit is at work, or if that cannot be told (then nothing is called interrupted)."""
    try:
        done = subprocess.run(["/usr/bin/systemctl", "is-active", *UPDATE_UNITS.values()],
                              capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return True
    return any(word in UPDATE_RUNNING for word in done.stdout.split())


def update_view():
    """What the page shows of the updates: the updater's own state (every field checked again here), the mode,
    and `supported`."""
    if not updates_supported():
        return {"supported": False}
    state = updatestate.read_state()
    running = state["status"] not in updatestate.BUSY or update_running()  # systemd is only asked when it matters
    shown = updatestate.view(state, updatestate.read_mode(), running, updatestate.boot_id())
    return dict(shown, supported=True)


LOGIN_KEPT = 3  # seconds an answer is good for: every open page asks, every second
login_lock = threading.Lock()
login_seen = {"at": -LOGIN_KEPT, "needed": False}


def login_needed():
    """True only if nobody has a desktop session, so the page should offer to log in."""
    with login_lock:
        if time.monotonic() - login_seen["at"] >= LOGIN_KEPT:
            try:
                login_seen["needed"] = not desktop_session() and os.path.exists(LOGIN_SOCK)
            except (OSError, subprocess.SubprocessError):
                login_seen["needed"] = False
            login_seen["at"] = time.monotonic()
        return login_seen["needed"]


# ---- requests -------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = "pc-panel"
    sys_version = ""
    timeout = 15

    def address_string(self):
        return "unix"

    # -- answering

    def reply(self, code, body, ctype="application/json"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body)
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.cors()
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        try:
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the phone left before the answer arrived

    def cors(self):
        """Let only the listed origins read responses from this API."""
        origin = self.headers.get("Origin")
        if origin in CONFIG["allowed_origins"] and self.path.startswith("/api/"):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")

    # -- reading

    def length(self):
        """How long the body says it is. Only plain digits: int() would take other kinds too."""
        size = self.headers.get("Content-Length", "0")
        if not re.fullmatch("[0-9]{1,9}", size):
            raise BadRequest
        return int(size)

    def body(self, most):
        """The request's body, which must be there and no longer than `most` bytes."""
        size = self.length()
        if not 0 < size <= most:
            raise BadRequest
        try:
            data = self.rfile.read(size)
        except OSError:  # it never finished arriving
            raise BadRequest
        if len(data) < size:
            raise BadRequest
        return data

    def json_body(self, most):
        try:
            return json.loads(self.body(most).decode("utf-8"))
        except (ValueError, RecursionError):
            raise BadRequest

    def name_body(self):
        """The "name" in a small JSON body that holds nothing else. It may be empty."""
        body = self.json_body(400)
        if not isinstance(body, dict) or set(body) != {"name"}:
            raise BadRequest
        name = body["name"]
        if not isinstance(name, str) or len(name) > 60 or (name and not name.isprintable()):
            raise BadRequest
        return name

    def typed_name(self):
        """A project's name as typed to confirm something, sent as plain text."""
        name = self.body(200).decode("utf-8", "replace")
        if not name.isprintable() or "/" in name:
            raise BadRequest
        return name

    # -- who is asking

    def authorized(self):
        logins = self.headers.get_all("Tailscale-User-Login") or []
        if len(logins) == 1 and logins[0] in CONFIG["allowed_logins"]:
            return logins[0]
        self.log_message("DENIED %s login=%r", self.path, logins)
        self.reply(403, {"message": "Forbidden"})
        return None

    def from_page(self):
        """True if a page of ours sent this. The password form is only ever on this PC's own page;
        everything else is only ever sent by the page on the router."""
        if self.path == "/api/login":
            origins = [CONFIG["login_origin"]] if CONFIG.get("login_origin") else []
        else:
            origins = CONFIG["allowed_origins"]
        if self.headers.get("Origin") in origins and self.headers.get("X-PC-Control") == "1":
            return True
        self.log_message("DENIED %s bad origin %r", self.path, self.headers.get("Origin"))
        self.reply(403, {"message": "Forbidden"})
        return False

    # -- the three methods

    def do_OPTIONS(self):
        if not self.authorized():
            return
        if self.headers.get("Origin") not in CONFIG["allowed_origins"]:
            return self.reply(403, {"message": "Forbidden"})
        self.send_response(204)
        self.cors()
        self.send_header("Access-Control-Allow-Methods", "POST")
        self.send_header("Access-Control-Allow-Headers", "X-PC-Control")
        self.send_header("Access-Control-Max-Age", "600")  # skip the extra round trip per tap
        self.end_headers()

    def do_GET(self):
        if not self.authorized():
            return
        if self.path == "/" and CONFIG.get("wake_url"):
            # The one control page lives on the router, so it works while the PC is off.
            self.send_response(302)
            self.send_header("Location", CONFIG["wake_url"])
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif self.path in FILES:
            name, ctype = FILES[self.path]
            try:
                if name == "login.html":
                    return self.reply(200, login_page(), ctype)
                with open(os.path.join(HERE, name)) as f:
                    self.reply(200, f.read(), ctype)
            except (OSError, ValueError, KeyError, TypeError):  # install.json missing or wrong: setup is not finished
                self.reply(503, {"message": "This PC is not set up"})
        elif self.path == "/api/status":
            self.reply(200, self.status())
        elif self.path == "/api/update":
            self.reply(200, update_view())
        elif self.path == "/api/devices":
            if devices is None:
                return self.reply(404, {"message": "Not found"})
            self.reply(200, devices.listing())
        elif (self.path in POWER or bodyless_verb(self.path) or CHANGE.fullmatch(self.path)
              or self.path in UPDATE_UNITS or MODE_PATH.fullmatch(self.path) or DEVICE_REMOVE.fullmatch(self.path)):
            self.reply(405, {"message": "Use POST"})
        else:
            self.reply(404, {"message": "Not found"})

    def do_POST(self):
        login = self.authorized()
        if not login:
            return
        try:
            if self.path in ("/api/device/pair", "/api/device/usage"):
                return self.device()
            if not self.from_page():
                return
            self.log_message("ACTION %s by %s", self.path, login)
            if self.path == "/api/login":
                return self.login(login)
            if self.path in POWER:
                return self.power()
            if self.path in UPDATE_UNITS or MODE_PATH.fullmatch(self.path):
                return self.update_request()
            if DEVICE_REMOVE.fullmatch(self.path):
                return self.device_remove()
            verb = self.verb()
            if verb is None:
                return self.reply(404, {"message": "Not found"})
            self.launch(verb)
        except BadRequest:
            self.reply(400, {"message": "Bad request"})

    # -- what they do

    def status(self):
        try:
            now = json.loads(launcher(b"status", STATUS_WAIT))
            if "locked" not in now:  # it could not tell, so neither can the page
                raise ValueError
            return dict(now, session=True, updates=updates_supported())
        except (OSError, ValueError, TypeError):
            return {"session": False, "login": login_needed(), "updates": updates_supported()}

    def verb(self):
        """What to ask the launcher for this path and body, or None if there is no such path."""
        verb = bodyless_verb(self.path)
        if verb:
            return verb
        if self.path in JSON_BODY:
            name, most = JSON_BODY[self.path]
            return name + " " + json.dumps(self.json_body(most))
        change, short = CHANGE.fullmatch(self.path), SHORT_NAME.fullmatch(self.path)
        typed = TYPED_NAME.fullmatch(self.path)
        if change:
            verb = words(*change.groups())
            if not self.length():
                return verb
            name = self.name_body()
            if not name:
                raise BadRequest
            return verb + " name=" + name
        if short:
            return "{} {} {}".format(*short.groups(), self.name_body())
        if typed:
            return "{} {} {}".format(*typed.groups(), self.typed_name())
        return None

    def launch(self, verb):
        try:
            state = json.loads(launcher(verb.encode()))
            ok = state.pop("ok")
        except (OSError, ValueError, KeyError):
            return self.reply(409, {"message": "No desktop session"})
        answer = {"message": state.pop("message", None) or ("Done" if ok else "That did not work")}
        if "info" in state:
            answer["info"] = state.pop("info")
        if state:
            answer["state"] = dict(state, session=True)
        self.reply(200 if ok else 500, answer)

    def login(self, login):
        password = self.body(512)
        try:
            answer = log_in(password)
        except OSError:
            answer = b""
        login_seen["at"] = -LOGIN_KEPT  # about to change
        code, message = LOGIN_REPLIES.get(answer, (500, "Could not log in. Use RustDesk."))
        self.log_message("LOGIN by %s: %s", login, message)
        self.reply(code, {"message": message})

    def power(self):
        try:  # don't carry a dark screen across sleep: the PC should wake up visible
            launcher(b"screen-on", 15)
        except OSError:
            pass
        try:
            done = subprocess.run(POWER[self.path], capture_output=True, text=True, timeout=20)
        except subprocess.TimeoutExpired:
            return self.reply(500, {"message": "Timed out"})
        if done.returncode:
            self.log_message("FAILED %s", done.stderr.strip())
            return self.reply(500, {"message": "The PC refused the request" + blockers()})
        self.reply(200, {"message": "OK"})

    def update_request(self):
        """Ask for a look, an install or a mode. It carries nothing: the unit is the whole request."""
        if not updates_supported():
            return self.reply(404, {"message": "Not found"})
        if self.length():
            raise BadRequest
        shown = update_view()
        busy = shown["status"] in updatestate.BUSY
        mode = MODE_PATH.fullmatch(self.path)
        if mode:
            unit = MODE_UNITS[mode.group(1)]
        elif self.path == "/api/update-install":
            if busy:
                return self.reply(409, {"message": "An update is already under way", "update": shown})
            if not (shown["available"] or shown["resume"]):  # (the unit looks again first, so one not ready yet still works)
                return self.reply(409, {"message": "No update is waiting", "update": shown})
            unit = UPDATE_UNITS[self.path]
        else:
            if busy:
                return self.reply(200, {"message": "An update is already under way", "update": shown})
            unit = UPDATE_UNITS[self.path]
        try:
            started = subprocess.run(["/usr/bin/systemctl", "start", "--no-block", unit],
                                     capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.SubprocessError):
            started = None
        if started is None or started.returncode:
            self.log_message("FAILED to start %s", unit)
            return self.reply(500, {"message": "Could not start that"})
        if mode:  # a moment, so the answer already shows the new mode
            for _ in range(6):
                if updatestate.read_mode() == mode.group(1):
                    break
                time.sleep(0.5)
        self.reply(200, {"message": "Done", "update": update_view()})

    def device_remove(self):
        """Forget one of your other computers (its name is in the address). It carries no body."""
        if devices is None:
            return self.reply(404, {"message": "Not found"})
        if self.length():
            raise BadRequest
        try:
            name = urllib.parse.unquote(DEVICE_REMOVE.fullmatch(self.path).group(1), errors="strict")
        except UnicodeDecodeError:
            raise BadRequest
        if not devices.NAME.fullmatch(name):
            raise BadRequest
        try:
            gone = devices.remove(name)
        except (OSError, ValueError):
            return self.reply(500, {"message": "Could not remove that"})
        if not gone:
            return self.reply(404, {"message": "No such computer"})
        self.reply(200, {"message": "Removed", "devices": devices.listing()})

    def device(self):
        """Your other computers. No browser Origin here: they prove themselves with a code or a token,
        and the page's CORS rules never allow Authorization, so a website cannot call this."""
        if devices is None or self.headers.get("Origin") is not None:
            return self.reply(403, {"message": "Forbidden"})
        if not 0 < self.length() <= devices.MAX_BODY:
            return self.reply(413, {"message": "Too large"})
        sent = self.json_body(devices.MAX_BODY)
        try:
            if self.path == "/api/device/pair":
                token = devices.pair(sent["code"], sent["name"])
                self.log_message("PAIR %s", "ok" if token else "refused")
                return self.reply(200, {"token": token}) if token else self.reply(403, {"message": "Forbidden"})
            given = self.headers.get("Authorization", "")
            if not given.startswith("Bearer ") or not devices.receive(given[7:], sent["days"], sent.get("version")):
                return self.reply(403, {"message": "Forbidden"})
            return self.reply(200, {"ok": True})
        except (ValueError, KeyError, TypeError, AttributeError, OSError, RecursionError):
            raise BadRequest


# ---- the server -----------------------------------------------------------

DEADLINE = 100  # seconds a request may take to arrive and be handled


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    request_queue_size = 64  # the default of 5 turns a small burst away
    slots = threading.BoundedSemaphore(32)  # requests handled at once

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            return self.shutdown_request(request)
        try:
            super().process_request(request, client_address)
        except BaseException:  # no thread to be had: the slot must still come back
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        # a request dripped in a byte at a time is cut off, however long each read waits
        deadline = threading.Timer(DEADLINE, cut_off, [request])
        try:
            deadline.start()
            super().process_request_thread(request, client_address)
        finally:
            deadline.cancel()
            self.slots.release()


def cut_off(request):
    try:
        request.shutdown(socket.SHUT_RD)
    except OSError:
        pass  # already gone


if __name__ == "__main__":
    if os.path.exists(PANEL_SOCK):
        os.unlink(PANEL_SOCK)
    os.umask(0o177)  # socket is created 0600
    Server(PANEL_SOCK, Handler).serve_forever()
