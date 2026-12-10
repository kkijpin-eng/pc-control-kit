#!/usr/bin/python3
"""PC control panel. Runs as the unprivileged user 'pcctl'.

Listens only on a Unix socket that nothing but pcctl (and root, i.e. tailscaled)
can open, so the Tailscale-User-Login header set by `tailscale serve` cannot be
forged by other local processes.
"""
import json
import os
import sys
import re
import socket
import socketserver
import subprocess
import threading
from http.server import BaseHTTPRequestHandler

CONFIG = json.load(open("/etc/pc-control/config.json"))
PANEL_SOCK = "/run/pc-panel/panel.sock"
LAUNCH_SOCK = "/run/pc-control/launch.sock"
LOGIN_SOCK = "/run/pc-login/login.sock"
LOGIN_REPLIES = {
    b"ok": (200, "Logging in"),
    b"bad": (401, "Wrong password"),
    b"locked": (429, "Too many wrong passwords. Try again in 15 minutes."),
    b"session": (409, "Already logged in"),
}
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # run with -I, which leaves it out
try:
    import devices
except ImportError:
    devices = None

HERE = os.path.dirname(os.path.abspath(__file__))
FILES = {"/login": ("login.html", "text/html"), "/login.js": ("login.js", "text/javascript"),
         "/login.css": ("login.css", "text/css")}

POWER = {
    "/api/sleep": ["/usr/bin/systemctl", "suspend"],
    "/api/shutdown": ["/usr/bin/systemctl", "poweroff"],
}
LAUNCH = {"/api/" + v: v.encode() for v in (
    "claude-code", "claude-desktop", "claude-desktop-close", "screen-off", "screen-on", "lock", "unlock")}
CLOSE = re.compile(r"/api/claude-code-close/([0-9]{1,7})")


# The last part, effort, is optional; without it Claude Code uses your own settings.
OPTIONS = r"/(sonnet|opus|haiku|fable|opusplan|opus-5|opus-4-8|opus-4-7|opus-4-6|sonnet-5|sonnet-4-6|haiku-4-5|fable-5-1|fable-5)/(off|opus|fable|sonnet)/(on|off)(?:/(default|low|medium|high|xhigh|max)(?:/(ultracode))?)?"
NEW = re.compile("/api/claude-code" + OPTIONS)
CHANGE = re.compile(r"/api/claude-code-set/([0-9]{1,7})" + OPTIONS)
UPDATE = re.compile(r"/api/claude-code-update/([0-9]{1,7})" + OPTIONS)
HERE_ = re.compile(r"/api/project-open/([0-9a-f]{12})" + OPTIONS)


# These carry the typed project name in the body.
NAMED = re.compile(r"/api/project-(delete|delete-anyway|review)/([0-9a-f]{12})")
SHORT = re.compile(r"/api/project-short/([0-9a-f]{12})")
PROJECT = re.compile(r"/api/(project-info)/([0-9a-f]{12})|/api/(reviews-left)/([0-9])|/api/(project-tree)|/api/(stats)|/api/(session-stats)/([0-9]{1,7})")


def action(path):
    """The fixed launcher verb for a path, or None."""
    for pattern, name in ((CLOSE, "claude-code-close"), (NEW, "claude-code"), (CHANGE, "claude-code-set"), (UPDATE, "claude-code-update"), (HERE_, "project-open")):
        match = pattern.fullmatch(path)
        if match:
            return " ".join((name, *(g for g in match.groups() if g))).encode()
    match = PROJECT.fullmatch(path)
    if match:
        return " ".join(g for g in match.groups() if g).encode()
    return LAUNCH.get(path)

def launcher(verb):
    """Connect to the desktop-session launcher. Empty verb = liveness probe."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(90)  # a reopen waits for a close; an update types its commands in turn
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


def blockers():
    """Who is currently blocking sleep/shutdown, for the error message."""
    try:
        out = subprocess.run(["/usr/bin/systemd-inhibit", "--list", "--no-pager"],
                             capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""
    held = [" ".join(l.split()) for l in out.splitlines() if l.rstrip().endswith("block")]
    return ". Blocked by: " + "; ".join(held) if held else ""


def login_needed():
    """True only if nobody has a desktop session, so the page should offer to log in."""
    def loginctl(*args):
        return subprocess.run(["/usr/bin/loginctl", *args], capture_output=True, text=True, timeout=5).stdout
    try:
        for line in loginctl("list-sessions", "--no-legend").splitlines():
            p = dict(l.split("=", 1) for l in loginctl("show-session", line.split()[0], "-p", "Type", "-p", "Class").splitlines() if "=" in l)
            if p.get("Class") == "user" and p.get("Type") in ("x11", "wayland"):
                return False
    except (OSError, subprocess.SubprocessError):
        return False
    return os.path.exists(LOGIN_SOCK)


def log_in(password):
    """Hand the password to pc-login.py and return its one-word answer."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(40)
        s.connect(LOGIN_SOCK)
        s.sendall(password)
        return s.recv(16)


class Handler(BaseHTTPRequestHandler):
    def named_body(self):
        """The "name" in a small JSON body, or None if it is not exactly that."""
        size = self.headers.get("Content-Length", "")
        if not (size.isdigit() and 0 < int(size) <= 400):
            return None
        try:
            body = json.loads(self.rfile.read(int(size)).decode("utf-8"))
        except ValueError:
            return None
        if not isinstance(body, dict) or set(body) != {"name"}:
            return None
        name = body["name"]
        return name if isinstance(name, str) and len(name) <= 60 and (not name or name.isprintable()) else None

    server_version = "pc-panel"
    sys_version = ""
    timeout = 15

    def address_string(self):
        return "unix"

    def reply(self, code, body, ctype="application/json"):
        if isinstance(body, dict):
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

    def authorized(self):
        logins = self.headers.get_all("Tailscale-User-Login") or []
        if len(logins) == 1 and logins[0] in CONFIG["allowed_logins"]:
            return logins[0]
        self.log_message("DENIED %s login=%r", self.path, logins)
        self.reply(403, {"message": "Forbidden"})
        return None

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
            with open(os.path.join(HERE, name)) as f:
                self.reply(200, f.read(), ctype)
        elif self.path == "/api/status":
            try:
                state = json.loads(launcher(b"status"))
                state["session"] = True
            except (OSError, ValueError):
                state = {"session": False, "login": login_needed()}
            self.reply(200, state)
        elif self.path in POWER or action(self.path):
            self.reply(405, {"message": "Use POST"})
        else:
            self.reply(404, {"message": "Not found"})

    def do_device(self):
        """Your other computers. No browser Origin here: they prove themselves with a code or a token,
        and the page's CORS rules never allow Authorization, so a website cannot call this."""
        size = self.headers.get("Content-Length", "")
        if devices is None or self.headers.get("Origin") is not None:
            return self.reply(403, {"message": "Forbidden"})
        if not (size.isdigit() and 0 < int(size) <= devices.MAX_BODY):
            return self.reply(413, {"message": "Too large"})
        try:
            body = json.loads(self.rfile.read(int(size)).decode("utf-8"))
            if self.path == "/api/device/pair":
                token = devices.pair(body["code"], body["name"])
                self.log_message("PAIR %s", "ok" if token else "refused")
                return self.reply(200, {"token": token}) if token else self.reply(403, {"message": "Forbidden"})
            given = self.headers.get("Authorization", "")
            if not given.startswith("Bearer ") or not devices.receive(given[7:], body["days"]):
                return self.reply(403, {"message": "Forbidden"})
            return self.reply(200, {"ok": True})
        except (ValueError, KeyError, TypeError, AttributeError, OSError, RecursionError):
            return self.reply(400, {"message": "Bad request"})

    def do_POST(self):
        login = self.authorized()
        if not login:
            return
        if self.path in ("/api/device/pair", "/api/device/usage"):
            return self.do_device()
        # The password form is only ever on this PC's own page; everything else
        # is only ever sent by the page on the router.
        if self.path == "/api/login":
            origins = [o for o in (CONFIG.get("login_origin"),) if o]
        else:
            origins = CONFIG["allowed_origins"]
        if (self.headers.get("Origin") not in origins
                or self.headers.get("X-PC-Control") != "1"):
            self.log_message("DENIED %s bad origin %r", self.path, self.headers.get("Origin"))
            return self.reply(403, {"message": "Forbidden"})
        self.log_message("ACTION %s by %s", self.path, login)
        if self.path == "/api/login":
            size = self.headers.get("Content-Length", "")
            if not (size.isdigit() and 0 < int(size) <= 512):
                return self.reply(400, {"message": "Bad request"})
            try:
                answer = log_in(self.rfile.read(int(size)))
            except OSError:
                answer = b""
            code, message = LOGIN_REPLIES.get(answer, (500, "Could not log in. Use RustDesk."))
            self.log_message("LOGIN by %s: %s", login, message)
            return self.reply(code, {"message": message})
        if self.path in POWER:
            # Don't carry a dark screen across sleep: the PC should wake up visible.
            for verb in (b"screen-on",):
                try:
                    launcher(verb)
                except OSError:
                    pass
            try:
                r = subprocess.run(POWER[self.path], capture_output=True, text=True, timeout=20)
            except subprocess.TimeoutExpired:
                return self.reply(500, {"message": "Timed out"})
            if r.returncode:
                self.log_message("FAILED %s", r.stderr.strip())
                return self.reply(500, {"message": "The PC refused the request" + blockers()})
            self.reply(200, {"message": "OK"})
        elif action(self.path) or NAMED.fullmatch(self.path) or SHORT.fullmatch(self.path) or self.path in ("/api/project-add", "/api/stats-group"):
            verb = action(self.path)
            short = SHORT.fullmatch(self.path)
            if short:
                name = self.named_body()
                if name is None:
                    return self.reply(400, {"message": "Bad request"})
                verb = "project-short {} {}".format(short[1], name).encode()
            if (CHANGE.fullmatch(self.path) or UPDATE.fullmatch(self.path)) and self.headers.get("Content-Length", "0") != "0":  # a new name
                name = self.named_body()
                if not name:
                    return self.reply(400, {"message": "Bad request"})
                verb += " name={}".format(name).encode()
            if self.path == "/api/project-add":
                size = self.headers.get("Content-Length", "")
                if not (size.isdigit() and 0 < int(size) <= 1500):
                    return self.reply(400, {"message": "Bad request"})
                try:
                    request = json.loads(self.rfile.read(int(size)).decode("utf-8"))
                    verb = b"project-add " + json.dumps(request).encode()
                except ValueError:
                    return self.reply(400, {"message": "Bad request"})
            if self.path == "/api/stats-group":
                size = self.headers.get("Content-Length", "")
                if not (size.isdigit() and 0 < int(size) <= 600):
                    return self.reply(400, {"message": "Bad request"})
                try:
                    request = json.loads(self.rfile.read(int(size)).decode("utf-8"))
                    verb = b"stats-group " + json.dumps(request).encode()
                except (ValueError, RecursionError):
                    return self.reply(400, {"message": "Bad request"})
            named = NAMED.fullmatch(self.path)
            if named:
                size = self.headers.get("Content-Length", "")
                if not (size.isdigit() and 0 < int(size) <= 200):
                    return self.reply(400, {"message": "Bad request"})
                name = self.rfile.read(int(size)).decode("utf-8", "replace")
                if not name.isprintable() or "/" in name:
                    return self.reply(400, {"message": "Bad request"})
                verb = "project-{} {} {}".format(*named.groups(), name).encode()
            try:
                state = json.loads(launcher(verb))
                ok = state.pop("ok")
            except (OSError, ValueError, KeyError):
                return self.reply(409, {"message": "No desktop session"})
            body = {"message": state.pop("message", None) or ("Done" if ok else "That did not work")}
            if "info" in state:
                body["info"] = state.pop("info")
            if state:
                body["state"] = dict(state, session=True)
            self.reply(200 if ok else 500, body)
        else:
            self.reply(404, {"message": "Not found"})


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
