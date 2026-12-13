#!/usr/bin/env python3
"""Run:  python3 -B tests/test_updater.py
files/updater.py and files/updatestate.py: look for an update, install it, put the old one back, update by night.
GitHub is a dictionary of files, dpkg and systemctl are stand-ins that keep a pretend package state, and the panel is a
small server on a socket in a temporary folder. Every key is a throwaway made here. Nothing outside a temporary
folder is written, nothing is run as root, and nothing on this computer is installed.
Needs dpkg-deb (the packages used here are really built) and python3-cryptography."""
import fcntl
import hashlib
import json
import os
import shutil
import socket
import socketserver
import stat
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(ROOT, "files"))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import build_deb  # noqa: E402
import release  # noqa: E402
import release_key  # noqa: E402
import sign  # noqa: E402
import updater  # noqa: E402
import updatestate as st  # noqa: E402

fails = 0
work = tempfile.mkdtemp(prefix="pu-")
PYTHON = sys.executable
os.environ["SOURCE_DATE_EPOCH"] = "1700000000"


def check(name, ok):
    global fails
    fails += not ok
    print("ok  " if ok else "FAIL", name)


updater.HEALTH_TRIES, updater.HEALTH_PAUSE, updater.HEALTH_STEADY = 3, 0, 0

# ---------------------------------------------------------------- the pieces: keys, packages, releases
secret, public, keynum, private = None, None, None, None


def new_key():
    k = os.urandom(8)
    s = release_key.secret_file(os.urandom(32), k)
    p, _ = release_key.load_secret(s)
    return s, release_key.public_file(p, k), k, p


KEY = new_key()
OTHER = new_key()  # a key nobody trusts
TRUSTED = KEY[1].encode()

# real packages, of three versions, built from a copy of the tree
trees = {}
debs = {}
for v in ("v1.1", "v1.2", "v1.3", "v1.4", "v1.5"):
    tree = os.path.join(work, "tree-" + v)
    os.makedirs(tree)
    shutil.copytree(os.path.join(ROOT, "files"), os.path.join(tree, "files"), ignore=shutil.ignore_patterns("__pycache__"))
    open(os.path.join(tree, "VERSION"), "w").write(v + "\n")
    debs[v] = open(build_deb.build(os.path.join(work, "deb-" + v), tree), "rb").read()


def notes_for(version, **changes):
    n = {"v": version, "when": "Today", "update": ["Run `./update.sh`."], "groups": [["New", ["Something new"]]]}
    n.update(changes)
    return json.dumps(n, sort_keys=True, separators=(",", ":")).encode()


def make_release(version, deb=None, notes=None, key=None, date="2026-12-12", skip_sign=False, extra_lines=""):
    """{name: bytes} of a signed release: the files, `manifest` and `manifest.sig`."""
    files = {name: ("sample " + name).encode() for name in release.ASSETS}
    files["pc-control.deb"] = deb if deb is not None else debs.get(version, debs["v1.3"])
    files["notes.json"] = notes if notes is not None else notes_for(version)
    manifest = ("pc-control %s\nreleased %s\n" % (version, date)
                + "".join("%s  %s\n" % (hashlib.sha256(files[n]).hexdigest(), n) for n in sorted(release.ASSETS)) + extra_lines).encode()
    key = key or KEY
    k = release_key.load_secret(key[0])
    files["manifest"] = manifest
    files["manifest.sig"] = sign.signature_file(k[0], k[1], manifest).encode()
    return files


def not_router(urls):
    """The URLs that are not of the router's files, which every look keeps (once per release)."""
    return [u for u in urls if u.rsplit("/", 1)[1] not in updater.ROUTER_FILES]


class Github:
    """What `get(url, cap)` answers: files under the project's real URLs, and a record of every request."""

    def __init__(self):
        self.config = release.Config("kkijpin-eng/pc-control-kit", ("github.com", ".githubusercontent.com"))
        self.files, self.asked, self.latest, self.broken = {}, [], None, {}

    def publish(self, version, files):
        self.latest = version
        self.files[version] = files

    def get(self, url, cap):
        self.asked.append(url)
        for name, error in self.broken.items():
            if url.endswith("/" + name):
                raise error
        for name in ("manifest", "manifest.sig"):
            if url == release.manifest_url(self.config, name):
                return self.fetched(self.files[self.latest][name], cap)
        for version, files in self.files.items():
            for name in release.ASSETS:
                if url == release.asset_url(self.config, version, name):
                    return self.fetched(files[name], cap)
        raise release.ReleaseError("The download failed (404)", soft=True)

    @staticmethod
    def fetched(data, cap):
        if len(data) > cap:
            raise release.ReleaseError("The download is larger than it should be")
        return data


class System:
    """dpkg, dpkg-query, apt-get, systemctl and the rest, as a record and a pretend package state."""

    def __init__(self, installed="v1.2"):
        self.log, self.package = [], ["ii", installed[1:]]
        self.present = {"python3", "python3-dbus", "python3-pam", "python3-cryptography", "ethtool", "curl"}
        self.audit_out, self.canary_rc, self.script = "", 0, []  # script: what each dpkg or apt run does, in turn
        self.configure_ok = True
        self.units, self.flap, self.curl_rc = {u: ["active", 0] for u in updater.SERVICES}, set(), 0
        self.router_says = None  # (rc, text) for the router's /update-status
        self.pushed, self.push_rc = {}, 0  # what reached the router's /release/NAME, and how it answers that

    def calls(self, word):
        return [c for c in self.log if word in c]

    def not_curl(self):
        """Every command that was run, except the questions put to the router."""
        return [c for c in self.log if not c[0].endswith("/curl")]

    def touched(self, name):
        """True if any command was given a path that ends in `name`."""
        return any(a.endswith(name) for c in self.log for a in c)

    def installs(self, tool="dpkg"):
        return [c for c in self.log if c[0].endswith("/" + tool) and ("-i" in c or "install" in c)]

    def posts(self):
        """The requests to update (not the files brought along)."""
        return [c for c in self.log if "-X" in c and not any("/release/" in a for a in c)]

    def run(self, argv, timeout=60, extra=None, data=None):
        self.log.append(list(argv))
        if argv[0].endswith("systemd-inhibit"):
            argv = argv[[i for i, a in enumerate(argv) if i and not a.startswith("--")][0]:]
        tool, rest = os.path.basename(argv[0]), argv[1:]
        if tool == "dpkg-query":
            name = rest[-1]
            if name == "pc-control":
                return updater.Done(0, "%s |%s\n" % tuple(self.package)) if self.package else updater.Done(1, "no")
            return updater.Done(0, "ii " if name in self.present else "un ")
        if tool == "dpkg-deb":
            real = subprocess.run(argv, capture_output=True, text=True)
            return updater.Done(real.returncode, real.stdout + real.stderr)
        if tool == "dpkg" and rest == ["--audit"]:
            return updater.Done(0, self.audit_out)
        if tool == "dpkg" and rest[:2] == ["--configure", "pc-control"]:
            if not self.configure_ok:
                return updater.Done(1, "dpkg: error processing package pc-control (--configure)")
            self.package[0], self.audit_out = "ii", ""
            return updater.Done(0, "")
        if tool in ("dpkg", "apt-get") and ("-i" in rest or "install" in rest):
            return self.install(rest[-1])
        if tool == "systemctl" and rest[0] == "show":
            unit = rest[-1]
            if unit in self.flap:
                self.units[unit][1] += 1
            return updater.Done(0, "ActiveState=%s\nNRestarts=%d\n" % tuple(self.units[unit]))
        if tool == "systemctl":
            return updater.Done(0, "")
        if tool == "python3":
            return updater.Done(self.canary_rc, "selftest: ok" if not self.canary_rc else "selftest: broken")
        if tool == "curl":
            if "/release/" in rest[-1]:
                if self.push_rc == 0:
                    self.pushed[rest[-1].rsplit("/", 1)[1]] = data
                return updater.Done(self.push_rc, "")
            if rest[-1].endswith("/update-status"):  # asked of the router with no -X; answered from router_says
                return updater.Done(*self.router_says) if self.router_says else updater.Done(self.curl_rc, "")
            return updater.Done(self.curl_rc, "")
        raise AssertionError("an unexpected command: %r" % argv)

    def install(self, deb):
        what = self.script.pop(0) if self.script else "ok"
        fields = subprocess.run(["dpkg-deb", "-f", deb, "Version"], capture_output=True, text=True).stdout.strip()
        if what == "ok":
            self.package = ["ii", fields]
            return updater.Done(0, "")
        if what == "busy":
            return updater.Done(2, "dpkg: error: dpkg frontend lock was locked by another process with pid 4242")  # dpkg 1.22's own words
        if what == "busy-db":
            return updater.Done(2, "dpkg: error: dpkg database lock was locked by another process with pid 4242")
        if what == "apt-busy":
            return updater.Done(100, "E: Could not get lock /var/lib/dpkg/lock-frontend. It is held by process 123")
        if what == "half":
            self.package = ["iF", fields]
            return updater.Done(1, "dpkg: error processing package pc-control (--install): postinst failed")
        if what == "ok-but-error":  # installed, but dpkg reports a fault elsewhere
            self.package = ["ii", fields]
            return updater.Done(1, "dpkg: error processing package other (--configure)")
        return updater.Done(1, "dpkg: error: something else")


class Panel(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    """A stand-in for the panel that answers as the real one does: 403 without the Tailscale header."""
    daemon_threads = True

    def __init__(self, path, login="me@x.test", mode="ok"):
        self.login, self.mode, self.seen = login, mode, []
        outer = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                head = b""
                while b"\r\n\r\n" not in head:
                    block = self.request.recv(4096)
                    if not block:
                        return
                    head += block
                outer.seen.append(head)
                has = ("Tailscale-User-Login: %s\r\n" % outer.login).encode() in head
                code, body = ("200 OK", b'{"session": false}') if has else ("403 Forbidden", b'{"message": "Forbidden"}')
                if outer.mode == "500":
                    code = "500 Internal Server Error"
                elif outer.mode == "text":
                    body = b"not json"
                elif outer.mode == "list":
                    body = b"[1, 2]"
                elif outer.mode == "huge":
                    body = b'{"x": "' + b"a" * (updater.STATUS_MOST + 10) + b'"}'
                self.request.sendall(("HTTP/1.0 %s\r\nContent-Length: %d\r\n\r\n" % (code, len(body))).encode() + body)

        super().__init__(path, Handler)
        threading.Thread(target=lambda: self.serve_forever(poll_interval=0.02), daemon=True).start()


counter = [0]


class Rig:
    """One PC: a package folder, a state folder, a config, a fake GitHub and a fake system."""

    def __init__(self, installed="v1.2", panel="ok", clock=1_700_000_000, set_up=True, installed_deb="auto"):
        counter[0] += 1
        self.dir = os.path.join(work, "rig%d" % counter[0])
        self.code, self.state = os.path.join(self.dir, "o"), os.path.join(self.dir, "s")
        self.keep = os.path.join(self.dir, "k")
        for d in (self.code, self.state, self.keep, os.path.join(self.dir, "etc"), os.path.join(self.dir, "p")):
            os.makedirs(d)
        shutil.copy(os.path.join(ROOT, "files", "release.json"), self.code)
        open(os.path.join(self.code, "release-keys.pub"), "wb").write(TRUSTED)
        open(os.path.join(self.code, "VERSION"), "w").write(installed + "\n")
        os.chmod(self.state, 0o755)
        os.chmod(self.keep, 0o755)
        self.config = os.path.join(self.dir, "etc", "config.json")
        if set_up:
            json.dump({"allowed_logins": ["me@x.test"], "wake_url": "https://router.t.ts.net:8765/"}, open(self.config, "w"))
        self.github, self.system, self.clock = Github(), System(installed), [clock]
        sock = os.path.join(self.dir, "p", "panel.sock")
        self.panel = Panel(sock, mode=panel) if panel else None
        self.slept = []
        self.env = updater.Env(code=self.code, state=self.state, keep=self.keep, config=self.config, panel_sock=sock, get=self.github.get,
                               run=self.system.run, now=lambda: self.clock[0], sleep=self.slept.append, inhibit=None,
                               localtime=time.gmtime, boot_id=lambda: "boot-1", log=lambda *w: None,
                               install_json=os.path.join(self.dir, "etc", "install.json"), homes=os.path.join(self.dir, "home"),
                               proc=os.path.join(self.dir, "proc"))
        if installed_deb == "auto" and installed in debs:
            installed_deb = debs[installed]
        if installed_deb not in (None, "auto"):
            open(os.path.join(self.keep, "installed.deb"), "wb").write(installed_deb)

    def state_now(self):
        return st.read_state(self.state)

    def check(self, advance=100):
        self.clock[0] += advance
        return updater.check(self.env)

    def install(self):
        self.clock[0] += 1
        return updater.install(self.env)

    def publish(self, version, **kw):
        self.github.publish(version, make_release(version, **kw))

    def close(self):
        if self.panel:
            self.panel.shutdown()
            self.panel.server_close()


def rig_with(version="v1.3", **kw):
    r = Rig(**kw)
    r.publish(version)
    return r


# ---------------------------------------------------------------- check: newer, equal, older
r = rig_with("v1.3")
check("a check that finds a newer release is fine", r.check() == 0)
s = r.state_now()
check("it says so: latest, available, ready, and when it was first seen",
      (s["latest"], s["current"], s["available"], s["ready"], s["status"]) == ("v1.3", "v1.2", True, True, "idle")
      and s["waiting_since"] == r.clock[0] and s["last_good_check"] == r.clock[0] and s["error"] is None and s["try_later"] is None)
check("it brings the notes of that version, as the page draws them", s["notes"] and s["notes"]["v"] == "v1.3" and s["notes"]["groups"] == [["New", ["Something new"]]])
dl = os.path.join(r.state, "dl")
check("the verified files are kept in a folder only root can open",
      sorted(os.listdir(dl)) == ["manifest", "manifest.sig", "pc-control.deb"] and stat.S_IMODE(os.stat(dl).st_mode) == 0o700
      and open(os.path.join(dl, "pc-control.deb"), "rb").read() == debs["v1.3"])
check("nothing was installed by looking (only the router was asked about)", not r.system.not_curl())
latest_url, tag_url = release.manifest_url(r.github.config, "manifest"), "https://github.com/kkijpin-eng/pc-control-kit/releases/download/v1.3/"
check("only the manifest and its signature come from 'latest'; every file comes from the tag the signed manifest names",
      r.github.asked[:2] == [latest_url, release.manifest_url(r.github.config, "manifest.sig")]
      and all(u.startswith(tag_url) for u in r.github.asked[2:]) and len(not_router(r.github.asked)) == 4)
check("the router's own files of the release are kept too, checked, in a folder only root can open",
      updater.router_files(r.env) is not None and stat.S_IMODE(os.stat(os.path.join(r.state, "router")).st_mode) == 0o700
      and sorted(os.listdir(os.path.join(r.state, "router"))) == sorted(updater.PUSH_ORDER))
check("the state file is plain, owned by root's mode 0644 and has no leftovers beside it",
      stat.S_IMODE(os.stat(os.path.join(r.state, "state.json")).st_mode) == 0o644
      and not [n for n in os.listdir(r.state) if n.startswith(".new-")])
asked = len(r.github.asked)
r.check(advance=10)
check("a second look within 30 seconds does not ask GitHub again", len(r.github.asked) == asked)
r.check(advance=40)
print(len(r.github.asked) - asked, r.github.asked[asked:])
check("a later one does, and keeps the download it has (the package and the router's files are not fetched again)",
      len(r.github.asked) == asked + 3 and not any(u.endswith("pc-control.deb") for u in r.github.asked[asked:]))
check("the first-seen time is kept while it is the same release", r.state_now()["waiting_since"] == s["waiting_since"])
r.close()

r = rig_with("v1.2")
r.check()
s = r.state_now()
check("an equal release is not an update", (s["available"], s["ready"], s["latest"]) == (False, False, "v1.2") and not os.path.exists(os.path.join(r.state, "dl", "pc-control.deb")))
check("and nothing but the manifest and its signature is downloaded (and the router's files, for a router that is behind)",
      len(not_router(r.github.asked)) == 2)
r.close()
r = rig_with("v1.1")
r.check()
s = r.state_now()
check("an older release (a downgrade) is not an update", (s["available"], s["ready"]) == (False, False) and len(not_router(r.github.asked)) == 2 and not os.path.exists(os.path.join(r.state, "dl", "pc-control.deb")))
r.close()
r = rig_with("v1.2.1")
r.check()
check("v1.2.1 is newer than v1.2", r.state_now()["available"])
r.close()
r = rig_with("v1.10")
open(os.path.join(r.code, "VERSION"), "w").write("v1.9\n")
r.check()
check("v1.10 is newer than v1.9 (numbers, not text)", r.state_now()["available"])
r.close()

# a release that has gone, then a newer one: the download follows
r = rig_with("v1.3")
r.check()
r.publish("v1.4")
r.check()
s = r.state_now()
check("a newer release than the one waiting replaces it, and the waiting time starts again",
      s["latest"] == "v1.4" and s["ready"] and open(os.path.join(r.state, "dl", "pc-control.deb"), "rb").read() == debs["v1.4"]
      and s["waiting_since"] == r.clock[0])
r.close()

# ---------------------------------------------------------------- check: refusals and trouble
r = rig_with("v1.3")
r.github.files["v1.3"] = make_release("v1.3", key=OTHER)
r.check()
s = r.state_now()
check("a release signed by a key that is not trusted is not an update, and is 'try later', not 'failed'",
      (s["available"], s["ready"], s["status"]) == (False, False, "idle") and s["try_later"] and not s["error"] and s["last_good_check"] == 0
      and not os.path.exists(os.path.join(r.state, "dl", "pc-control.deb")))
r.close()

r = rig_with("v1.3")
sig = bytearray(r.github.files["v1.3"]["manifest.sig"])
at = sig.rindex(b"\n") - 5
sig[at] = ord("B") if sig[at] == ord("A") else ord("A")  # still base64, so it reads as a signature that is wrong
r.github.files["v1.3"]["manifest.sig"] = bytes(sig)
r.check()
s = r.state_now()
check("a signature with a changed byte is refused", (s["available"], s["ready"]) == (False, False) and s["try_later"] and not r.system.not_curl())
r.close()

r = rig_with("v1.3")
m = bytearray(r.github.files["v1.3"]["manifest"])
m[20] ^= 1
r.github.files["v1.3"]["manifest"] = bytes(m)
r.check()
check("a manifest with a changed byte is refused", not r.state_now()["available"] and not r.state_now()["ready"])
r.close()

r = rig_with("v1.3")
r.github.files["v1.3"]["pc-control.deb"] = debs["v1.3"] + b"x"  # the manifest, signed, names another file
r.check()
s = r.state_now()
check("a file that does not match the signed manifest is refused, and kept out of the download folder",
      s["available"] and not s["ready"] and s["try_later"] and not os.path.exists(os.path.join(r.state, "dl", "pc-control.deb")))
check("  (a hash mismatch is 'try later', as a release being published looks the same)", s["error"] is None and s["status"] == "idle")
r.close()

r = rig_with("v1.3")
r.github.broken["pc-control.deb"] = release.ReleaseError("The download failed (404)", soft=True)
r.check()
s = r.state_now()
check("a file that is not there (yet) is 'try later'", s["available"] and not s["ready"] and s["try_later"] and s["error"] is None)
r.close()

r = rig_with("v1.3")
r.github.broken["manifest"] = release.ReleaseError("The download was cut short", soft=True)
r.check()
s = r.state_now()
check("a network error is 'try later', and the last good check is not moved", s["try_later"] and s["last_good_check"] == 0 and s["status"] == "idle")
r.check()
r.github.broken.clear()
r.check()
check("and the next look works", r.state_now()["ready"] and r.state_now()["try_later"] is None)
r.close()

r = rig_with("v1.3")
r.github.broken["manifest"] = release.ReleaseError("The download is larger than it should be")
r.check()
s = r.state_now()
check("a download over its size cap is refused for good (failed, with a plain message)", s["status"] == "failed" and s["error"] and "refused" in s["error"])
r.close()

r = rig_with("v1.3")
r.github.files["v1.3"] = make_release("v1.3", extra_lines="%s  evil.sh\n" % ("a" * 64))
r.check()
check("a manifest that names a file this version does not know is refused", r.state_now()["status"] == "failed" and not r.state_now()["ready"])
r.close()
r = rig_with("v1.3")
r.github.files["v1.3"] = make_release("v1.3", extra_lines="%s  ../../etc/passwd\n" % ("a" * 64))
r.check()
check("and so is a name with slashes", r.state_now()["status"] == "failed" and not r.state_now()["ready"])
r.close()

r = rig_with("v1.3")
def boom(url, cap): raise RuntimeError("something in the program")
r.env.get = boom
rc = r.check()
check("a fault in the program is 'try later', never a crash that fails the install that depends on this", rc == 0 and r.state_now()["try_later"] and r.state_now()["status"] == "idle")
r.close()

r = rig_with("v1.3")
os.remove(os.path.join(r.code, "VERSION"))
r.check()
check("a PC whose version cannot be read does not guess", r.state_now()["status"] == "failed" and not r.github.asked)
r.close()

r = rig_with("v1.3")
r.github.files["v1.3"]["notes.json"] = b"[not json"
r.github.files["v1.3"] = make_release("v1.3", notes=b"[not json")
r.check()
check("notes that are not usable leave the update itself alone", r.state_now()["ready"] and r.state_now()["notes"] is None)
r.close()
r = rig_with("v1.3")
r.github.files["v1.3"] = make_release("v1.3", notes=notes_for("v9.9"))
r.check()
check("and notes of another version are not shown", r.state_now()["ready"] and r.state_now()["notes"] is None)
r.close()

# the download folder
r = rig_with("v1.3")
os.symlink(os.path.join(r.dir, "p"), os.path.join(r.state, "dl"))
r.check()
check("a link where the download folder should be is replaced by a real folder, and nothing is written through it",
      not os.path.islink(os.path.join(r.state, "dl")) and r.state_now()["ready"] and "pc-control.deb" not in os.listdir(os.path.join(r.dir, "p")))
r.close()
r = rig_with("v1.3")
os.makedirs(os.path.join(r.state, "dl"), mode=0o755)
os.chmod(os.path.join(r.state, "dl"), 0o755)
open(os.path.join(r.state, "dl", "leftover"), "w").write("x")
r.check()
check("a folder with the wrong mode is put right, and stray files in it are removed",
      stat.S_IMODE(os.stat(os.path.join(r.state, "dl")).st_mode) == 0o700 and sorted(os.listdir(os.path.join(r.state, "dl"))) == ["manifest", "manifest.sig", "pc-control.deb"])
r.close()

# the lock
r = rig_with("v1.3")
held = os.open(os.path.join(r.state, "lock"), os.O_RDWR | os.O_CREAT, 0o600)
fcntl.flock(held, fcntl.LOCK_EX)
before = st.read_state(r.state)
rc = r.check()
check("a check while another run holds the lock leaves the state alone and asks nothing", rc == 0 and st.read_state(r.state) == before and not r.github.asked)
rc = r.install()
check("so does an install", rc == 0 and st.read_state(r.state) == before and not r.system.log)
os.close(held)
r.check()
check("and the lock lets go when that run ends", r.state_now()["ready"])
r.close()

# ---------------------------------------------------------------- install: the good run
def ready_rig(version="v1.3", **kw):
    r = rig_with(version, **kw)
    r.check()
    assert r.state_now()["ready"], r.state_now()
    r.system.log.clear()
    return r


r = ready_rig("v1.3")
rc = r.install()
s = r.state_now()
kinds = [os.path.basename(c[0]) for c in r.system.log]
check("an install of a release that was checked works", rc == 0 and s["status"] == "done" and s["current"] == "v1.3" and s["step"] == "Updated to v1.3")
check("it ran dpkg (every package it needs is there, so no apt), once, with the new files taking over",
      len(r.system.installs("dpkg")) == 1 and r.system.installs("dpkg")[0][1:3] == ["--force-confnew", "-i"] and not r.system.installs("apt-get"))
check("the package that ran is the one the signed manifest named", r.system.installs("dpkg")[0][-1] == os.path.join(r.state, "dl", "pc-control.deb"))
check("the old package was kept as previous.deb before anything changed, with its hash in the state",
      open(os.path.join(r.keep, "previous.deb"), "rb").read() == debs["v1.2"] and s["previous_sha256"] == hashlib.sha256(debs["v1.2"]).hexdigest()
      and s["previous_version"] == "v1.2" and kinds.index("dpkg-deb") < kinds.index("dpkg"))
check("installed.deb is now the package that is installed", open(os.path.join(r.keep, "installed.deb"), "rb").read() == debs["v1.3"])
check("the download is cleared once used", not os.listdir(os.path.join(r.state, "dl")) and not s["ready"] and not s["available"])
check("it looked at the new updater (the canary) and at the services and the panel, and told the router",
      any(c[1:] == ["-I", "-B", os.path.join(r.code, "updater.py"), "selftest"] for c in r.system.calls("selftest"))
      and r.system.calls("show") and r.system.posts())
curl = r.system.posts()[0]
check("the router is asked as the PC asks it for power changes: POST, the header, no data, the PC's own router address",
      curl[-1] == "https://router.t.ts.net:8765/update" and "X-PC-Control: 1" in curl and "-d" not in curl and "--data" not in curl)
check("the panel was asked for /api/status with the login header root has to send (the real panel gives 403 without it)",
      r.panel.seen and all(b"GET /api/status" in h and b"Tailscale-User-Login: me@x.test" in h for h in r.panel.seen))
check("and the state shows no failure", s["failed_version"] is None and s["error"] is None)
r.close()

# the install needs a look first only through systemd (Requires=), so the program itself works from what check kept
r = ready_rig("v1.3")
r.system.present.discard("python3-cryptography")
r.install()
apt = r.system.installs("apt-get")
check("when a package the new version needs is missing, apt is used, and it may not remove anything or add what is only suggested",
      len(apt) == 1 and all(w in apt[0] for w in ("--no-remove", "--no-install-recommends", "DPkg::Lock::Timeout=600", "Dpkg::Options::=--force-confnew"))
      and not r.system.installs("dpkg") and r.state_now()["status"] == "done")
check("  and the file is given to apt by its whole name", apt[0][-1].startswith("/") and apt[0][-1].endswith("pc-control.deb"))
r.close()

r = ready_rig("v1.3")
r.env.inhibit = os.path.join(r.dir, "systemd-inhibit")
open(r.env.inhibit, "w").close()
r.install()
first = [c for c in r.system.log if "--force-confnew" in c][0]
check("dpkg runs inside a shutdown and sleep inhibitor", first[0] == r.env.inhibit and "--what=shutdown:sleep" in first and "--mode=block" in first)
r.close()

r = ready_rig("v1.3", set_up=False)
r.install()
check("a PC that is not set up has no services to look at: only the canary decides", r.state_now()["status"] == "done" and not r.system.calls("show") and r.system.calls("selftest"))
r.close()

# a half-installed run from before is finished first, but only for this package
r = ready_rig("v1.3")
r.system.package[0], r.system.audit_out = "iF", "The following packages are only half configured:\n pc-control  PC Control\n"
r.install()
check("a pc-control left half configured by a cut-off run is configured before the new one is installed",
      any(c[1:3] == ["--configure", "pc-control"] for c in r.system.log) and r.state_now()["status"] == "done")
r.close()
r = ready_rig("v1.3")
r.system.audit_out = "The following packages are only half configured:\n firefox  A browser\n pc-control  PC Control\n"
r.install()
s = r.state_now()
check("another package that is half installed is not touched, and the update waits", s["status"] == "idle" and s["try_later"] and "Update Manager" in s["try_later"]
      and not r.system.installs("dpkg") and s["failed_version"] is None)
r.close()
r = ready_rig("v1.3")
r.env.free = lambda path: 1000
r.install()
check("not enough free space waits, and installs nothing", r.state_now()["try_later"] and "disk space" in r.state_now()["try_later"] and not r.system.installs("dpkg"))
r.close()

# ---------------------------------------------------------------- install: what it refuses
r = ready_rig("v1.3")
r.system.package[1] = "1.3"
r.install()
check("a release that is the same as what is installed is not installed again", not r.system.installs("dpkg") and r.state_now()["status"] == "idle")
r.close()

r = ready_rig("v1.3")
r.system.package[1] = "1.4"  # the PC is already past the downloaded release
r.install()
check("a downloaded release that is not newer than the installed one is not installed (no downgrade by a leftover file)",
      not r.system.installs("dpkg") and r.state_now()["status"] == "idle")
r.close()

r = ready_rig("v1.3")
m = bytearray(open(os.path.join(r.state, "dl", "manifest"), "rb").read())
m[30] ^= 1
open(os.path.join(r.state, "dl", "manifest"), "wb").write(bytes(m))
r.install()
check("a manifest changed after it was checked is refused by the install itself", r.state_now()["status"] == "failed" and not r.system.installs("dpkg"))
r.close()
r = ready_rig("v1.3")
open(os.path.join(r.state, "dl", "pc-control.deb"), "ab").write(b"x")
r.install()
check("a package changed after it was checked is refused", r.state_now()["status"] == "failed" and not r.system.installs("dpkg") and r.state_now()["failed_version"] is None)
check("  and no program (not even dpkg-deb, which reads it as root) was given that file", not r.system.touched("dl/pc-control.deb"))
r.close()
r = ready_rig("v1.3")
os.remove(os.path.join(r.state, "dl", "manifest.sig"))
r.install()
check("a missing signature means nothing is waiting", r.state_now()["status"] == "idle" and not r.system.installs("dpkg"))
r.close()
r = rig_with("v1.3")
r.install()
check("with nothing downloaded there is nothing to install", r.state_now()["status"] == "idle" and not r.system.installs("dpkg") and not r.github.asked)
r.close()
r = ready_rig("v1.3")
os.chmod(os.path.join(r.state, "dl"), 0o755)
r.install()
check("a download folder that others can open is not trusted", r.state_now()["status"] == "failed" and not r.system.installs("dpkg"))
r.close()
r = ready_rig("v1.3")
shutil.move(os.path.join(r.state, "dl"), os.path.join(r.dir, "moved"))
os.symlink(os.path.join(r.dir, "moved"), os.path.join(r.state, "dl"))
r.install()
check("nor one that is a link", r.state_now()["status"] == "failed" and not r.system.installs("dpkg"))
r.close()
r = ready_rig("v1.3")
os.chmod(os.path.join(r.state, "dl"), 0o700)
os.remove(os.path.join(r.state, "dl", "pc-control.deb"))
os.symlink(os.path.join(r.dir, "installed-elsewhere"), os.path.join(r.state, "dl", "pc-control.deb"))
r.install()
check("nor a package that is a link", r.state_now()["status"] == "failed" and not r.system.installs("dpkg"))
r.close()

r = rig_with("v1.3")
r.github.files["v1.3"] = make_release("v1.3", deb=debs["v1.4"])  # signed, but the package inside is another version
r.check()
r.system.log.clear()
r.install()
check("a signed manifest whose package is another version is refused", r.state_now()["status"] == "failed" and not r.system.installs("dpkg"))
r.close()
r = rig_with("v1.3")
with tempfile.TemporaryDirectory() as t:
    sub = os.path.join(t, "pkg")
    os.makedirs(sub + "/DEBIAN")
    open(sub + "/DEBIAN/control", "w").write("Package: other\nVersion: 1.3\nArchitecture: all\nMaintainer: x <x@x>\nDescription: x\n")
    subprocess.run(["dpkg-deb", "--root-owner-group", "--build", sub, t + "/o.deb"], capture_output=True, check=True)
    other_deb = open(t + "/o.deb", "rb").read()
r.github.files["v1.3"] = make_release("v1.3", deb=other_deb)
r.check()
r.system.log.clear()
r.install()
check("and one that is another package", r.state_now()["status"] == "failed" and not r.system.installs("dpkg"))
r.close()

r = ready_rig("v1.3", installed_deb=None)
r.install()
s = r.state_now()
check("without a copy of the installed package to go back to, nothing is started", s["status"] == "failed" and "go back" in s["error"] and not r.system.installs("dpkg") and s["failed_version"] is None)
r.close()
r = ready_rig("v1.3", installed_deb=debs["v1.1"])
r.install()
check("a copy that is not the installed version is no use either", r.state_now()["status"] == "failed" and not r.system.installs("dpkg"))
r.close()
r = ready_rig("v1.3", installed_deb=b"junk")
r.install()
check("nor one that is not a package", r.state_now()["status"] == "failed" and not r.system.installs("dpkg"))
r.close()

r = ready_rig("v1.3")
put_refused = None
try:
    updater.put_package(r.env, os.path.join(r.state, "dl", "pc-control.deb"), updater.deb_fields(r.env, os.path.join(r.state, "dl", "pc-control.deb")), "0" * 64)
except updater.Stop as e:
    put_refused = e
check("the package is hashed again right before dpkg is given it", put_refused is not None and not r.system.installs("dpkg"))
r.close()

# ---------------------------------------------------------------- install: the package manager is busy
for word, label in (("busy", "dpkg's lock"), ("apt-busy", "apt's lock")):
    r = ready_rig("v1.3")
    if word == "apt-busy":
        r.system.present.discard("curl")
    r.system.script = [word, word, word]
    r.install()
    s = r.state_now()
    check("%s held by someone else: three tries, then 'try later', and the PC is left as it was" % label,
          len(r.system.installs("dpkg") + r.system.installs("apt-get")) == 3 and len(r.slept) >= 2 and s["status"] == "idle" and s["try_later"]
          and s["failed_version"] is None and s["error"] is None and not r.system.calls("previous.deb") and r.system.package == ["ii", "1.2"])
    r.script = None
    r.system.script = []
    r.install()
    check("  and the next run finishes it", r.state_now()["status"] == "done")
    r.close()
r = ready_rig("v1.3")
r.system.script = ["busy", "ok"]
r.install()
check("a lock that is let go on the second try is just used", r.state_now()["status"] == "done" and len(r.system.installs("dpkg")) == 2)
r.close()

# dpkg 1.22 words, with nothing of apt's in them: the lock is told apart from a failure by dpkg's own text
for word, label in (("busy", "dpkg's frontend lock"), ("busy-db", "dpkg's database lock")):
    r = ready_rig("v1.3")
    r.system.script = [word, word, word]
    r.install()
    s = r.state_now()
    check("%s, in dpkg's own words: 'try later', never a failure of that version" % label,
          s["status"] == "idle" and s["try_later"] and s["failed_version"] is None and s["error"] is None and len(r.system.installs("dpkg")) == 3)
    r.close()
check("what dpkg really says is not matched by an apt phrase in the stand-in",
      "Unable to acquire" not in updater.Done(2, "dpkg: error: dpkg frontend lock was locked by another process with pid 4242").out
      and any(w in "dpkg: error: dpkg frontend lock was locked by another process with pid 4242" for w in updater.BUSY_WORDS)
      and not any(w in "dpkg: error: something else" for w in updater.BUSY_WORDS))

# the rollback waits for the package manager too
r = ready_rig("v1.3")
r.system.script = ["half", "busy", "busy", "ok"]
r.install()
s = r.state_now()
check("a package manager that is in use while the old package is put back is waited for, and the old one goes back",
      len(r.system.installs("dpkg")) == 4 and r.system.package == ["ii", "1.2"] and "so v1.2 was put back" in s["error"] and s["failed_version"] == "v1.3")
r.close()
r = ready_rig("v1.3")
r.system.script = ["half"] + ["busy"] * 5
r.install()
check("one that stays in use the whole time ends with the plain 'could not be put back' (and ./update.sh), after five tries",
      len([c for c in r.system.installs("dpkg") if c[-1].endswith("previous.deb")]) == 5 and "could not be put back" in r.state_now()["error"]
      and "./update.sh" in r.state_now()["error"])
r.close()

# ---------------------------------------------------------------- what the check unit can write is not trusted for going back
# The check unit is the one that talks to the network. Everything in its folder is as good as written by an attacker.
EVIL = debs["v1.1"]  # a real package, but not one the signed manifest names: what an attacker would plant
evil_sha = hashlib.sha256(EVIL).hexdigest()


def planted_state(r, **more):
    open(os.path.join(r.state, "previous.deb"), "wb").write(EVIL)
    open(os.path.join(r.state, "installed.deb"), "wb").write(EVIL)
    st.write_state(dict(r.state_now(), resume="v1.3", previous_version="v1.1", previous_sha256=evil_sha, **more), r.state)


def ran_from_state_folder(r):
    return [c for c in r.system.log if any(a.startswith(r.state) and not a.endswith("pc-control.deb") for a in c[1:])]


r = ready_rig("v1.3")
r.system.package = ["iF", "1.2"]
r.system.configure_ok = False
planted_state(r)
r.install()
check("a planted resume note and previous.deb in the check unit's folder: a half-configured PC is not rolled back to them",
      not r.system.installs("dpkg") and not ran_from_state_folder(r) and r.state_now()["status"] == "failed")
r.close()

r = ready_rig("v1.3")
planted_state(r)
r.system.canary_rc = 1
r.install()
s = r.state_now()
check("a planted previous.deb (with its hash and version in state.json) is not what a failed update goes back to",
      not ran_from_state_folder(r) and not [c for c in r.system.installs("dpkg") if c[-1] == os.path.join(r.state, "previous.deb")]
      and [c for c in r.system.installs("dpkg") if c[-1] == os.path.join(r.keep, "previous.deb")] and r.system.package == ["ii", "1.2"]
      and s["previous_sha256"] == hashlib.sha256(debs["v1.2"]).hexdigest())
r.close()

r = ready_rig("v1.3")
planted_state(r)
r.install()
check("a planted 'installed.deb' there is not used as the package to go back to either",
      open(os.path.join(r.keep, "previous.deb"), "rb").read() == debs["v1.2"] and not ran_from_state_folder(r) and r.state_now()["status"] == "done")
r.close()

r = ready_rig("v1.3")
os.chmod(r.keep, 0o777)
r.install()
check("a folder for the old package that others can write to: nothing is installed",
      not r.system.installs("dpkg") and r.state_now()["status"] == "failed" and "could not go back" in r.state_now()["error"])
r.close()
r = ready_rig("v1.3")
elsewhere = os.path.join(r.dir, "elsewhere")
os.makedirs(elsewhere)
shutil.rmtree(r.keep)
os.symlink(elsewhere, r.keep)
r.install()
check("a link where the folder for the old package should be: nothing is installed", not r.system.installs("dpkg") and r.state_now()["status"] == "failed")
r.close()

units = {n: open(os.path.join(ROOT, "files", n)).read() for n in ("pc-control-update-check.service", "pc-control-update.service")}
check("the check unit cannot see the folder the install keeps its anchor in; the install unit owns it",
      "InaccessiblePaths=-/var/lib/pc-control-keep" in units["pc-control-update-check.service"]
      and "StateDirectory=pc-control-update pc-control-keep" in units["pc-control-update.service"]
      and "pc-control-keep" not in units["pc-control-update-check.service"].split("StateDirectory=")[1].split("\n")[0])

# ---------------------------------------------------------------- the router is told, and asked again if that did not get through
r = ready_rig("v1.3")
r.system.curl_rc = 22  # curl -f: the router answered 403 or 500
r.system.log.clear()
told = updater.tell_router(r.env)
posts = r.system.posts()
check("a router that answers with an error is asked three times, with -f so that the answer counts, then it is a no",
      told is False and len(posts) == 3 and all("-sf" in c for c in posts) and len(r.slept) >= 2)
r.system.curl_rc = 0
r.system.log.clear()
check("one that says yes is asked once and it is a yes", updater.tell_router(r.env) is True and len(r.system.posts()) == 1)
r.system.curl_rc = 22
r.install()
check("an update that settled is done even when the router could not be told (the router is not what the PC's update waits for)",
      r.state_now()["status"] == "done")
r.close()

# ---------------------------------------------------------------- the router's files, brought along for a router that cannot reach GitHub
r = ready_rig("v1.3")
published = r.github.files["v1.3"]
check("the router is told, with the release's files brought along: each to its own address, the signed list last",
      updater.tell_router(r.env) is True and list(r.system.pushed) == list(updater.PUSH_ORDER)
      and all(r.system.pushed[n] == published[n] for n in updater.PUSH_ORDER) and len(r.system.posts()) == 1)
sends = [c for c in r.system.log if any("/release/" in a for a in c)]
check("... as the PC asks for the rest: POST, the header, no Origin, the data on curl's input, -f so a refusal counts",
      all("-sf" in c and "X-PC-Control: 1" in c and not any(a.startswith("Origin") for a in c) and "@-" in c
          and c[-1] == "https://router.t.ts.net:8765/release/" + c[-1].rsplit("/", 1)[1] for c in sends))
r.system.log.clear()
r.system.pushed, r.system.push_rc = {}, 22
check("a router from before v1.2.2 has nowhere to put them: it is still asked, as before, and nothing more is tried",
      updater.tell_router(r.env) is True and len(r.system.posts()) == 1 and len([c for c in r.system.log if any("/release/" in a for a in c)]) == 1)
r.system.push_rc = 0
r.system.log.clear()
open(os.path.join(r.state, "router", "pc-wake.lua"), "wb").write(b"changed")
check("a copy on the PC that no longer matches its list is not sent at all (the router is still asked)",
      updater.router_files(r.env) is None and updater.tell_router(r.env) is True and not r.system.pushed and len(r.system.posts()) == 1)
r.close()
r = rig_with("v1.3")
r.github.broken["pc-wake-update"] = release.ReleaseError("The download failed (404)", soft=True)
r.check()
s = r.state_now()
check("a router file GitHub would not give does not stop the PC's own look (the PC's update does not wait for the router's copy)",
      s["ready"] and s["error"] is None and updater.router_files(r.env) is None)
del r.github.broken["pc-wake-update"]
r.check(advance=60)
check("... and the next look keeps it", updater.router_files(r.env) is not None)
r.close()

STATUS = json.dumps({"version": "v1.2", "update": {"state": "available", "version": "v1.2", "available": "v1.3", "checked": 1, "failed": "", "message": "x"}})
LEVEL = STATUS.replace('"v1.2"', '"v1.3"')  # a router with this PC's version
for label, says, current, asks in (
        ("the router is waiting for a version this PC has: ask again", (0, STATUS), "v1.3", True),
        ("... or has passed", (0, STATUS), "v1.4", True),
        ("the router is waiting for one this PC has not got yet: leave it (the PC's own update tells it)", (0, STATUS), "v1.2", False),
        ("the router cannot be reached", (22, ""), "v1.3", False),
        ("the router says nothing is waiting, and has this PC's version", (0, LEVEL.replace('"available"', '"ok"', 1)), "v1.3", False),
        ("the router is older than this PC and says nothing is waiting (it could not reach GitHub): ask it to catch up",
         (0, STATUS.replace('"available"', '"later"', 1)), "v1.3", True),
        ("... unless it already refused this PC's version", (0, STATUS.replace('"available"', '"failed"', 1).replace('"failed": ""', '"failed": "v1.3"')), "v1.3", False),
        ("the router is newer than this PC: leave it", (0, LEVEL.replace('"v1.3"', '"v1.4"', 1).replace('"available"', '"ok"', 1)), "v1.3", False),
        ("the router's answer is not JSON", (0, "<html>"), "v1.3", False),
        ("the router's answer has no update in it", (0, "{}"), "v1.3", False),
        ("the router's answer is a list", (0, "[1]"), "v1.3", False),
        ("the router names a version that is not a version", (0, LEVEL.replace('"available": "v1.3"', '"available": "rm -rf"')), "v1.3", False),
        ("the router's own version is not a version", (0, STATUS.replace('"v1.2"', '"rm -rf"', 1).replace('"available"', '"ok"', 1)), "v1.3", False),
        ("the PC does not know its own version", (0, STATUS), None, False)):
    r = Rig("v1.3")
    r.system.router_says = says
    updater.ask_again(r.env, current)
    check("asking again: " + label, bool(r.system.posts()) == asks)
    r.close()
r = Rig("v1.3")
r.system.router_says = (0, STATUS)
r.publish("v1.3")
r.check()
check("the hourly look asks again by itself", len(r.system.posts()) == 1 and r.state_now()["status"] != "failed")
r.close()
r = Rig("v1.3", set_up=False)
r.system.router_says = (0, STATUS)
updater.ask_again(r.env, "v1.3")
check("a PC that is not set up has no router to ask", not r.system.log)
r.close()

# ---------------------------------------------------------------- install: failures, and going back once
r = ready_rig("v1.3")
r.system.script = ["fail"]
r.install()
s = r.state_now()
check("an install that fails and changes nothing is a failure of that version, without a rollback",
      s["status"] == "failed" and s["failed_version"] == "v1.3" and len(r.system.installs("dpkg")) == 1 and "Nothing was lost" in s["error"])
r.close()

r = ready_rig("v1.3")
r.system.script = ["half", "ok"]
r.install()
s = r.state_now()
prev = [c for c in r.system.installs("dpkg") if c[-1].endswith("previous.deb")]
check("a package left half configured is rolled back from previous.deb, once",
      len(r.system.installs("dpkg")) == 2 and len(prev) == 1 and r.system.package == ["ii", "1.2"])
check("  and the page is told in plain words which version was put back, and that version is remembered as failed",
      s["status"] == "failed" and s["error"] == "v1.3 could not start, so v1.2 was put back. Nothing was lost." and s["failed_version"] == "v1.3" and s["failed_at"])
check("  installed.deb is still the one that is installed", open(os.path.join(r.keep, "installed.deb"), "rb").read() == debs["v1.2"])
r.close()


def failing(label, setup, why=None):
    r = ready_rig("v1.3")
    setup(r)
    r.install()
    s = r.state_now()
    prev = [c for c in r.system.installs("dpkg") if c[-1].endswith("previous.deb")]
    check("%s: v1.2 is put back, once, and v1.3 is remembered as failed" % label,
          s["status"] == "failed" and s["failed_version"] == "v1.3" and len(prev) == 1 and r.system.package == ["ii", "1.2"]
          and "put back" in s["error"])
    r.close()


failing("the panel answers 500", lambda r: setattr(r.panel, "mode", "500"))
failing("the panel does not answer JSON", lambda r: setattr(r.panel, "mode", "text"))
failing("the panel answers with a list", lambda r: setattr(r.panel, "mode", "list"))
failing("the panel answers with more than it should", lambda r: setattr(r.panel, "mode", "huge"))
failing("the panel wants another login", lambda r: setattr(r.panel, "login", "someone@else"))
failing("the panel is not there at all", lambda r: r.panel.shutdown() or r.panel.server_close() or os.remove(r.env.panel_sock))
failing("pc-login is not running", lambda r: r.system.units.update({"pc-login": ["failed", 0]}))
failing("pc-state is not running", lambda r: r.system.units.update({"pc-state": ["inactive", 0]}))
failing("pc-panel restarts itself while it is being looked at", lambda r: r.system.flap.add("pc-panel"))
failing("the new updater fails its own check", lambda r: setattr(r.system, "canary_rc", 1))
failing("the panel's settings cannot be read", lambda r: open(r.config, "w").write("{}"))

r = ready_rig("v1.3")
r.system.script = ["ok-but-error"]
r.install()
check("dpkg that reports a fault elsewhere but installed this package is judged by the PC working", r.state_now()["status"] == "done")
r.close()

r = ready_rig("v1.3")
r.system.canary_rc = 1
os.remove(os.path.join(r.keep, "previous.deb")) if os.path.exists(os.path.join(r.keep, "previous.deb")) else None
real_keep = updater.keep_previous
def keep_then_damage(env, have):
    sha = real_keep(env, have)
    open(os.path.join(env.keep, "previous.deb"), "ab").write(b"damage")
    return sha
updater.keep_previous = keep_then_damage
r.install()
updater.keep_previous = real_keep
s = r.state_now()
prev = [c for c in r.system.installs("dpkg") if c[-1].endswith("previous.deb")]
check("if the copy to go back to was damaged, dpkg is not given it, and the message says so",
      s["status"] == "failed" and not prev and "could not be put back" in s["error"] and "./update.sh" in s["error"] and s["failed_version"] == "v1.3")
r.close()
r = ready_rig("v1.3")
r.system.canary_rc = 1
def keep_then_remove(env, have):
    sha = real_keep(env, have)
    os.remove(os.path.join(env.keep, "previous.deb"))
    return sha
updater.keep_previous = keep_then_remove
r.install()
updater.keep_previous = real_keep
check("and if it is gone, the same", r.state_now()["error"] and "could not be put back" in r.state_now()["error"] and not [c for c in r.system.installs("dpkg") if c[-1].endswith("previous.deb")])
r.close()

r = ready_rig("v1.3")
r.system.canary_rc = 1
r.system.script = ["ok", "fail"]  # the old one cannot be put back either
r.install()
check("a rollback that fails is said plainly, and is not tried again", len([c for c in r.system.installs("dpkg") if c[-1].endswith("previous.deb")]) == 1
      and "could not be put back" in r.state_now()["error"])
r.close()

# an exception in the middle is reported, not lost
r = ready_rig("v1.3")
real_put = updater.put_package
def explode(*a, **k): raise RuntimeError("bug")
updater.put_package = explode
rc = r.install()
updater.put_package = real_put
check("a fault in the program during an install ends in a failed state with a plain message and a non-zero exit", rc == 1 and r.state_now()["status"] == "failed" and "stopped unexpectedly" in r.state_now()["error"])
r.close()

# ---------------------------------------------------------------- a failed version is not tried again by auto
def with_sessions(r, user="deskuser", entries=None, **kw):
    """A desktop user's registry of Claude Code sessions, with processes that are 'alive' in a fake /proc."""
    json.dump({"desk_user": user, "pc_name": "pc"}, open(r.env.install_json, "w"))
    os.chmod(os.path.dirname(r.env.install_json), 0o755)
    reg = os.path.join(r.env.homes, user, ".claude", "sessions")
    shutil.rmtree(os.path.join(r.env.homes, user), ignore_errors=True)
    shutil.rmtree(r.env.proc, ignore_errors=True)
    os.makedirs(reg, exist_ok=True)
    for n, entry in enumerate(entries or []):
        pid = 1000 + n
        entry = dict({"pid": pid, "procStart": str(5000 + n), "kind": "interactive"}, **entry)
        json.dump(entry, open(os.path.join(reg, "%d.json" % pid), "w"))
        if entry.get("alive", True):
            os.makedirs(os.path.join(r.env.proc, str(pid)), exist_ok=True)
            open(os.path.join(r.env.proc, str(pid), "stat"), "w").write("%d (claude) S " % pid + " ".join(["0"] * 18) + " %d 0\n" % (5000 + n))
    return reg


def an_auto_rig(hour=3, **kw):
    r = ready_rig("v1.3", **kw)
    r.clock[0] = int(time.mktime((2026, 12, 13, hour, 30, 0, 0, 0, 0))) - time.timezone + 0
    r.clock[0] = 1_800_000_000 - (1_800_000_000 % 86400) + hour * 3600 + 1800  # UTC, as localtime is gmtime here
    with_sessions(r, entries=[])
    st.write_state(dict(r.state_now(), waiting_since=r.clock[0] - 3600), r.state)  # it was first seen an hour ago
    return r


def starts(r):
    return [c for c in r.system.log if c[1:3] == ["start", "--no-block"]]


r = an_auto_rig(3)
r.system.canary_rc = 1
r.install()
r.system.log.clear()
rc = updater.auto(r.env)
s = r.state_now()
check("after a failed version, the automatic run does not try it again", rc == 0 and not starts(r) and s["failed_version"] == "v1.3")
r.check(advance=3600)
r.system.log.clear()
updater.auto(r.env)
check("not an hour later either (the same release is still the one that failed)", not starts(r) and r.state_now()["failed_version"] == "v1.3")
r.system.canary_rc = 0
r.system.log.clear()
r.install()
check("but a tap (an install that is asked for) tries it again, once", r.state_now()["status"] == "done" and len(r.system.installs("dpkg")) == 1)
r.close()

r = an_auto_rig(3)
r.system.canary_rc = 1
r.install()
r.publish("v1.4")
r.check(advance=3600)
r.system.log.clear()
updater.auto(r.env)
s = r.state_now()
check("a newer release than the failed one gets its turn", s["failed_version"] is None and s["latest"] == "v1.4" and len(starts(r)) == 1)
r.close()

# ---------------------------------------------------------------- an install that is cut off
def cut_off(r, where):
    """Run an install that is cut off (a power cut) at `where`: before dpkg, in it, after it, or at the very end."""
    real = {n: getattr(updater, n) for n in ("put_package", "canary", "tell_router")}

    def power_cut(*a, **k): raise SystemExit("the power went")

    def in_dpkg(env, deb, fields, sha):  # dpkg began, and left the package half configured
        r.system.package, r.system.audit_out = ["iF", "1.3"], "The following packages are only half configured:\n pc-control  PC Control\n"
        raise SystemExit("the power went")

    def after_dpkg(env, deb, fields, sha):  # the package was put in, then nothing else happened
        r.system.package = ["ii", "1.3"]
        raise SystemExit("the power went")

    try:
        if where == "before dpkg": updater.put_package = power_cut
        if where == "in dpkg": updater.put_package = in_dpkg
        if where == "after dpkg": updater.put_package = after_dpkg
        if where == "starting": updater.canary = power_cut
        if where == "end": updater.tell_router = power_cut
        try:
            r.install()
        except SystemExit:
            pass
    finally:
        for n, f in real.items():
            setattr(updater, n, f)
    if r.system.package[1] == "1.3":  # the files the package brought are there, as dpkg leaves them
        open(os.path.join(r.code, "VERSION"), "w").write("v1.3\n")


def one_cycle(r, hour=3):
    """The hourly timer once, at night: look, then the automatic run, then (if it started it) the install."""
    r.check(advance=3600)
    r.clock[0] = 1_800_000_000 - (1_800_000_000 % 86400) + hour * 3600 + 1800
    with_sessions(r, entries=[])
    r.system.log.clear()
    updater.auto(r.env)
    started = bool(starts(r))
    if started:
        r.install()
    return started


for where in ("starting", "after dpkg"):
    r = ready_rig("v1.3")
    cut_off(r, where)
    s = r.state_now()
    check("[%s] the install was cut off with the new package in place: the state says so" % where, s["status"] in ("starting", "installing") and r.system.package == ["ii", "1.3"]
          and open(os.path.join(r.keep, "installed.deb"), "rb").read() == debs["v1.2"])
    r.check(advance=3600)
    s = r.state_now()
    check("[%s] the next look keeps the download (it does not delete the one package that could be checked), and notes what was cut off" % where,
          s["resume"] == "v1.3" and os.path.exists(os.path.join(r.state, "dl", "pc-control.deb")) and s["status"] == "idle" and not s["available"])
    check("[%s] ... and the automatic run starts the install for it, though no update is 'waiting'" % where, (st.write_state(dict(s, waiting_since=r.clock[0]), r.state), one_cycle(r))[1])
    s = r.state_now()
    check("[%s] ... which checks the new version works, and then makes it what is installed (so the next update can go back to it)" % where,
          s["status"] == "done" and s["resume"] is None and s["failed_version"] is None and open(os.path.join(r.keep, "installed.deb"), "rb").read() == debs["v1.3"]
          and r.system.calls("selftest") and r.system.calls("show") and not r.system.installs("dpkg") and s["current"] == "v1.3")
    r.close()

r = ready_rig("v1.3")
cut_off(r, "starting")
r.system.canary_rc = 1
r.check(advance=3600)
one_cycle(r)
s = r.state_now()
prev = [c for c in r.system.installs("dpkg") if c[-1].endswith("previous.deb")]
check("a cut-off install whose new version then turns out not to work is put back from previous.deb, and remembered as failed",
      s["status"] == "failed" and s["failed_version"] == "v1.3" and len(prev) == 1 and r.system.package == ["ii", "1.2"] and s["resume"] is None
      and open(os.path.join(r.keep, "installed.deb"), "rb").read() == debs["v1.2"] and "put back" in s["error"])
r.close()

r = ready_rig("v1.3")
cut_off(r, "in dpkg")
r.system.configure_ok = False
r.check(advance=3600)
one_cycle(r)
s = r.state_now()
prev = [c for c in r.system.installs("dpkg") if c[-1].endswith("previous.deb")]
check("a package left half configured that cannot be configured is rolled back, not left for ./update.sh",
      s["status"] == "failed" and len(prev) == 1 and r.system.package == ["ii", "1.2"] and s["failed_version"] == "v1.3" and "put back" in s["error"] and "update.sh" not in s["error"])
r.close()
r = ready_rig("v1.3")
cut_off(r, "in dpkg")
r.check(advance=3600)
one_cycle(r)
s = r.state_now()
check("one that can be configured is then looked at like any new version, and kept", s["status"] == "done" and r.system.package == ["ii", "1.3"]
      and open(os.path.join(r.keep, "installed.deb"), "rb").read() == debs["v1.3"] and any(c[1:3] == ["--configure", "pc-control"] for c in r.system.log))
r.close()

r = ready_rig("v1.3")
cut_off(r, "before dpkg")
check("[before dpkg] nothing had changed", r.system.package == ["ii", "1.2"])
r.check(advance=3600)
check("[before dpkg] the download is kept for the install that follows", r.state_now()["resume"] == "v1.3" and os.path.exists(os.path.join(r.state, "dl", "pc-control.deb")))
one_cycle(r)
s = r.state_now()
check("[before dpkg] the install then goes on from the start, and the update is made", s["status"] == "done" and r.system.package == ["ii", "1.3"] and s["resume"] is None
      and len(r.system.installs("dpkg")) == 1 and open(os.path.join(r.keep, "installed.deb"), "rb").read() == debs["v1.3"])
r.close()

r = ready_rig("v1.3")
cut_off(r, "end")
check("[end] cut off after installed.deb was replaced: the PC is in order", open(os.path.join(r.keep, "installed.deb"), "rb").read() == debs["v1.3"] and r.system.package == ["ii", "1.3"])
looked = len(r.system.calls("selftest"))
r.check(advance=3600)
check("[end] the state says it was cut off", r.state_now()["resume"] == "v1.3")
one_cycle(r)
s = r.state_now()
check("[end] and the install just clears that, without looking at the PC again or touching dpkg", s["resume"] is None and s["status"] == "idle"
      and not r.system.calls("selftest") and not r.system.installs("dpkg"))
r.close()

r = ready_rig("v1.3")
cut_off(r, "starting")
r.check(advance=3600)
shutil.rmtree(os.path.join(r.state, "dl"))
one_cycle(r)
s = r.state_now()
check("a cut-off install whose files are gone cannot be looked at: it says to run ./update.sh once, and tries nothing", s["status"] == "failed" and "update.sh" in s["error"]
      and s["resume"] is None and not r.system.installs("dpkg"))
r.close()

r = ready_rig("v1.3")
cut_off(r, "starting")
r.publish("v1.4")
r.check(advance=3600)
s = r.state_now()
check("a still newer release does not replace the files of the cut-off install", s["latest"] == "v1.4" and s["resume"] == "v1.3" and open(os.path.join(r.state, "dl", "pc-control.deb"), "rb").read() == debs["v1.3"])
one_cycle(r)
check("  (that is finished first)", r.state_now()["status"] == "done" and open(os.path.join(r.keep, "installed.deb"), "rb").read() == debs["v1.3"])
r.check(advance=3600)
s = r.state_now()
check("  and then the newer one is looked at, with a package to go back to", s["available"] and s["ready"] and s["resume"] is None)
r.system.log.clear()
r.install()
check("  and installed", r.state_now()["status"] == "done" and r.system.package == ["ii", "1.4"] and len(r.system.installs("dpkg")) == 1
      and open(os.path.join(r.keep, "previous.deb"), "rb").read() == debs["v1.3"])
r.close()

r = ready_rig("v1.3")
cut_off(r, "starting")
r.check(advance=3600)
open(os.path.join(r.state, "mode"), "w").write("tap\n")
check("in tap mode a cut-off install is not finished by the automatic run (the page offers Update now)", not one_cycle(r) and r.state_now()["resume"] == "v1.3")
r.install()
check("  but it is when asked for", r.state_now()["status"] == "done")
r.close()

# ---------------------------------------------------------------- interrupted runs
r = rig_with("v1.3")
st.write_state(dict(st.blank(), status="installing", step="Installing v1.3", boot_id="boot-1", current="v1.2", latest="v1.3"), r.state)
r.check()
check("a run that finds the last one 'installing' without it running looks at the situation anew", r.state_now()["status"] == "idle" and r.state_now()["ready"])
st.write_state(dict(st.blank(), status="installing", step="Installing v1.3", boot_id="boot-1", current="v1.2", latest="v1.3"), r.state)
held = os.open(os.path.join(r.state, "lock"), os.O_RDWR | os.O_CREAT, 0o600)
fcntl.flock(held, fcntl.LOCK_EX)
r.check()
check("a run that holds the lock is not treated as interrupted by one that cannot take it", r.state_now()["status"] == "installing")
os.close(held)
r.install()
check("an install run that finds an interrupted state (one that had not got to the package) does its own work, from the start", r.state_now()["status"] == "done" and r.state_now()["resume"] is None)
r.close()
r = rig_with("v1.3")
st.write_state(dict(st.blank(), status="installing", boot_id="boot-1"), r.state)
led = updater.Ledger(r.env)
led.reconcile()
check("the interrupted run is recorded as failed, in plain words", led.s["status"] == "failed" and "interrupted" in led.s["error"])
r.close()

busy = dict(st.blank(), status="installing", step="Installing v1.3", boot_id="boot-1", latest="v1.3")
check("the page is told an update is under way while the update unit runs", st.view(busy, "auto", True, "boot-1")["status"] == "installing"
      and st.view(busy, "auto", True, "boot-1")["interrupted"] is False)
v = st.view(busy, "auto", False, "boot-1")
check("and 'failed, interrupted' if it is not running", v["status"] == "failed" and v["interrupted"] and "interrupted" in v["error"])
v = st.view(busy, "auto", True, "boot-2")
check("and so when the PC has restarted since (another boot)", v["status"] == "failed" and v["interrupted"])
check("an idle or finished state is shown as it is, running or not", all(st.view(dict(st.blank(), status=s), "tap", False, "b")["status"] == s for s in ("idle", "done", "failed")))
check("the view carries no private bookkeeping", not {"boot_id", "invocation", "previous_sha256"} & set(st.view(busy, "auto", True, "b")))

# ---------------------------------------------------------------- the automatic run
def verdict(r):
    r.system.log.clear()
    updater.auto(r.env)
    return len(starts(r))


r = an_auto_rig(3)
check("at 03:30, with no session, the automatic run starts the install", verdict(r) == 1 and starts(r)[0][-1] == "pc-control-update.service")
check("it starts it with systemctl, by the full name of the unit the rule allows", starts(r)[0][0] == "/usr/bin/systemctl")
r.close()
for hour, minute, want in ((0, 59, 0), (1, 0, 1), (5, 59, 1), (6, 0, 0), (12, 0, 0), (23, 59, 0)):
    r = an_auto_rig(hour)
    r.clock[0] += minute * 60 - 1800
    check("at %02d:%02d the automatic run %s" % (hour, minute, "installs" if want else "waits"), verdict(r) == want)
    r.close()

r = an_auto_rig(12)
s = r.state_now()
st.write_state(dict(s, waiting_since=r.clock[0] - 7 * 86400 + 60), r.state)
check("a day-time update that has waited just under a week still waits", verdict(r) == 0)
st.write_state(dict(s, waiting_since=r.clock[0] - 7 * 86400), r.state)
check("one that has waited a week installs at any time the PC is idle", verdict(r) == 1)
r.close()

r = an_auto_rig(3)
open(os.path.join(r.state, "mode"), "w").write("tap\n")
check("in tap mode nothing is started", verdict(r) == 0)
open(os.path.join(r.state, "mode"), "w").write("auto\n")
check("in auto mode it is", verdict(r) == 1)
os.remove(os.path.join(r.state, "mode"))
check("with no mode file the default is auto", verdict(r) == 1)
for bad in ("garbage\n", "AUTO\n", "auto tap\n", "auto\n\n", "", "\xff"):
    open(os.path.join(r.state, "mode"), "w").write(bad)
    check("a mode file that says %r is not 'auto' (it counts as tap)" % bad, verdict(r) == 0 and st.read_mode(r.state) == "tap")
os.remove(os.path.join(r.state, "mode"))
os.symlink(os.path.join(r.dir, "etc", "config.json"), os.path.join(r.state, "mode"))
check("a mode file that is a link is not followed, and counts as tap", verdict(r) == 0 and st.read_mode(r.state) == "tap")
os.remove(os.path.join(r.state, "mode"))
os.mkfifo(os.path.join(r.state, "mode"))
check("a mode file that is a pipe is not waited on, and counts as tap", verdict(r) == 0 and st.read_mode(r.state) == "tap")
os.remove(os.path.join(r.state, "mode"))
open(os.path.join(r.state, "mode"), "w").write("auto\n" + "x" * 100)
check("a mode file that is too long counts as tap", st.read_mode(r.state) == "tap")
os.remove(os.path.join(r.state, "mode"))
check("only an update that is waiting and ready is installed",
      (st.write_state(dict(r.state_now(), ready=False), r.state), verdict(r))[1] == 0
      and (st.write_state(dict(r.state_now(), ready=True, available=False), r.state), verdict(r))[1] == 0
      and (st.write_state(dict(r.state_now(), available=True, status="installing"), r.state), verdict(r))[1] == 0)
r.close()

r = an_auto_rig(3)
with_sessions(r, entries=[{"status": "idle"}])
check("with Claude sessions that are all idle, it installs", verdict(r) == 1)
with_sessions(r, entries=[{"status": "idle"}, {"status": "working"}])
check("with one working, it waits", verdict(r) == 0)
with_sessions(r, entries=[{"status": "idle"}, {"status": "busy"}])
check("(any status that is not idle or waiting counts as working)", verdict(r) == 0)
for f in os.listdir(os.path.join(r.env.homes, "deskuser", ".claude", "sessions")):
    os.remove(os.path.join(r.env.homes, "deskuser", ".claude", "sessions", f))
with_sessions(r, entries=[{"status": "waiting"}])
check("with one waiting for an answer, it waits at night", verdict(r) == 0)
with_sessions(r, entries=[{"status": "idle", "waitingFor": "permission"}])
check("(also when the record says what it is waiting for)", verdict(r) == 0)
st.write_state(dict(r.state_now(), waiting_since=r.clock[0] - 8 * 86400), r.state)
check("but an update that has waited a week goes ahead past a session that is only waiting", verdict(r) == 1)
with_sessions(r, entries=[{"status": "working"}])
check("and still not past one that is working", verdict(r) == 0)
st.write_state(dict(r.state_now(), waiting_since=r.clock[0] - 60), r.state)
with_sessions(r, entries=[{"status": "working", "alive": False}])
check("a session record of a process that is gone (or reused: another start time) does not count", verdict(r) == 1)
for f in os.listdir(os.path.join(r.env.homes, "deskuser", ".claude", "sessions")):
    os.remove(os.path.join(r.env.homes, "deskuser", ".claude", "sessions", f))
check("no sessions at all is idle", verdict(r) == 1)
reg = os.path.join(r.env.homes, "deskuser", ".claude", "sessions")
shutil.rmtree(os.path.join(r.env.homes, "deskuser", ".claude"))
check("no registry folder at all is idle", verdict(r) == 1)
os.makedirs(os.path.join(r.env.homes, "deskuser", ".claude"))
os.makedirs(os.path.join(r.dir, "elsewhere"))
os.symlink(os.path.join(r.dir, "elsewhere"), os.path.join(r.env.homes, "deskuser", ".claude", "sessions"))
check("a link in place of the sessions folder is not followed, and what cannot be read counts as 'do not install'",
      updater.claude_state(r.env) == "unknown" and verdict(r) == 0)
reg = with_sessions(r, entries=[])
os.symlink(os.path.join(r.dir, "etc", "config.json"), os.path.join(reg, "9999.json"))
check("a record that is a link is skipped, not followed", updater.claude_state(r.env) == "idle")
os.mkfifo(os.path.join(reg, "9998.json"))
check("a record that is a pipe is skipped, not waited on", updater.claude_state(r.env) == "idle")
open(os.path.join(reg, "9997.json"), "w").write("x" * 70000)
check("a record that is too long is skipped", updater.claude_state(r.env) == "idle")
open(os.path.join(reg, "9996.json"), "w").write("not json")
open(os.path.join(reg, "9995.json"), "w").write('{"pid": "x", "status": "working"}')
open(os.path.join(reg, "9994.json"), "w").write('[1]')
check("records that are not a session's are skipped", updater.claude_state(r.env) == "idle")
open(os.path.join(reg, "notes.txt"), "w").write("{}")
for n in range(300):
    open(os.path.join(reg, "a%04d.json" % n), "w").write("{}")
check("a folder with a great many files is read only so far", updater.claude_state(r.env) == "idle")
r.close()

r = an_auto_rig(3)
os.remove(r.env.install_json)
check("without install.json the desktop user is not known, and nothing is installed", verdict(r) == 0 and updater.claude_state(r.env) == "unknown")
for bad in ('{"desk_user": "../etc", "pc_name": "x"}', '{"desk_user": "Me", "pc_name": "x"}', "not json", '[]', '{"pc_name": "x"}'):
    open(r.env.install_json, "w").write(bad)
    check("an install.json that says %s is not used" % bad[:30], updater.claude_state(r.env) == "unknown" and verdict(r) == 0)
r.close()

# the install run and the automatic run do not start each other's work
r = an_auto_rig(3)
r.system.log.clear()
updater.auto(r.env)
check("the automatic run itself never runs dpkg, apt or the install", not r.system.installs("dpkg") and not r.system.installs("apt-get"))
r.close()

# ---------------------------------------------------------------- the mode
r = Rig()
check("the mode unit's program writes the word, and nothing else", updater.set_mode(r.env, "tap") == 0 and open(os.path.join(r.state, "mode")).read() == "tap\n"
      and updater.set_mode(r.env, "auto") == 0 and st.read_mode(r.state) == "auto")
check("and stat is 0644 root's file with no temp files left", stat.S_IMODE(os.stat(os.path.join(r.state, "mode")).st_mode) == 0o644 and sorted(os.listdir(r.state)) == ["mode"])
before = st.read_mode(r.state)
check("any other word is refused and changes nothing", all(updater.set_mode(r.env, w) == 2 for w in ("", "Auto", "auto ", "off", "tap\n", "../x", "auto;tap")) and st.read_mode(r.state) == before)
r.close()

# ---------------------------------------------------------------- the state's format and what the page is shown
check("a state file that is junk reads as blank", all(st.clean(j) == st.blank() for j in (None, [], "x", 5, {}, {"status": 5})))
big = dict(st.blank(), status="evil", latest="v1.3; rm", current="1.3", step="x" * 500, error="a\nb", try_later="y" * 500,
           available="yes", ready=1, checked_at=-5, last_good_check=10 ** 12, waiting_since=True, notes={"v": "v1"}, previous_sha256="abc",
           boot_id="a b", failed_version="v1.2.3.4")
got = st.clean(big)
check("every field is checked: a wrong status, version, text, flag, time, hash or boot id becomes its blank",
      got == st.blank())
check("a field that is not one of the known ones is dropped", "evil" not in st.clean(dict(st.blank(), evil="x")))
ok_state = dict(st.blank(), status="failed", latest="v1.3", current="v1.2", step="s", error="e", checked_at=5, available=True)
check("a good state is kept as it is", {k: st.clean(ok_state)[k] for k in ok_state} == ok_state)
good_notes = {"v": "v1.3", "when": "Now", "update": ["a"], "groups": [["T", ["i"]]]}
check("notes in the page's shape are kept", st.clean_notes(good_notes) == good_notes)
for name, bad in (("not a dict", []), ("a key too many", dict(good_notes, x=1)), ("a key missing", {k: v for k, v in good_notes.items() if k != "when"}),
                  ("a bad version", dict(good_notes, v="1.3")), ("a long line", dict(good_notes, update=["x" * 301])), ("too many lines", dict(good_notes, update=["a"] * 11)),
                  ("a group of three", dict(good_notes, groups=[["T", ["i"], 1]])), ("a group title that is a number", dict(good_notes, groups=[[1, ["i"]]])),
                  ("a control character", dict(good_notes, update=["a\nb"])), ("items that are not text", dict(good_notes, groups=[["T", [1]]])),
                  ("too many groups", dict(good_notes, groups=[["T", ["i"]]] * 13)), ("too much text", dict(good_notes, groups=[["T", ["x" * 299] * 40]] * 12))):
    check("notes with %s are refused" % name, st.clean_notes(bad) is None)
check("notes pass through the state file only if they pass", st.clean(dict(st.blank(), notes=dict(good_notes, v="x")))["notes"] is None)
unreadable = os.path.join(work, "junk-state")
os.makedirs(unreadable)
for text in ("{", "[1]", "\xff", "x" * 40000):
    open(os.path.join(unreadable, "state.json"), "w").write(text)
    assert st.read_state(unreadable) == st.blank()
check("a state file that is broken, or too big, reads as blank", True)
os.remove(os.path.join(unreadable, "state.json"))
os.mkfifo(os.path.join(unreadable, "state.json"))
check("one that is a pipe is not waited on", st.read_state(unreadable) == st.blank())
check("boot ids that are not hex are refused", st.boot_id(os.path.join(unreadable, "nothing")) == "")

# ---------------------------------------------------------------- the program itself
done = subprocess.run([PYTHON, "-I", "-B", os.path.join(ROOT, "files", "updater.py"), "selftest"], capture_output=True, text=True, timeout=60)
check("the selftest passes on this very copy, run as the unit runs it", done.returncode == 0 and "selftest: ok" in done.stdout)
check("it finds the version comparison wrong if it is", (lambda real: (setattr(release, "compare", lambda a, b: 0), updater.selftest(updater.Env()), setattr(release, "compare", real))[1])(release.compare) is not None)
good_sig = release.SELFTEST_SIG
release.SELFTEST_SIG = good_sig[:-1] + bytes([good_sig[-1] ^ 1])
check("and a verifier that does not accept the sample signature", updater.selftest(updater.Env()) is not None)
release.SELFTEST_SIG = good_sig
saved_checker = release.checker
release.checker = lambda name=None: (lambda pub, message, sig: True)
check("and a verifier that accepts everything (it must refuse a changed message)", updater.selftest(updater.Env()) is not None)
release.checker = saved_checker
check("with the real one back, the selftest passes", updater.selftest(updater.Env()) is None)
broken = os.path.join(work, "broken-files")
shutil.copytree(os.path.join(ROOT, "files"), broken, ignore=shutil.ignore_patterns("__pycache__"))
saved_here = updater.HERE
updater.HERE = broken
check("with the program's files intact it passes from there too", updater.selftest(updater.Env()) is None)
open(os.path.join(broken, "panel.py"), "a").write("\ndef (:\n")
check("a new package with a program that does not even compile fails its canary", "SyntaxError" in (updater.selftest(updater.Env()) or ""))
shutil.copy(os.path.join(ROOT, "files", "panel.py"), broken)
os.remove(os.path.join(broken, "release-keys.pub"))
check("so does one with no trusted keys", updater.selftest(updater.Env()) is not None)
shutil.copy(os.path.join(ROOT, "files", "release-keys.pub"), broken)
open(os.path.join(broken, "release.json"), "w").write("{}")
check("and one whose release.json is wrong", updater.selftest(updater.Env()) is not None)
updater.HERE = saved_here
for argv, want in ((["nonsense"], 2), ([], 2), (["mode"], 2), (["mode", "x"], 2), (["check", "extra"], 2), (["mode", "auto", "x"], 2)):
    check("updater.py %s is refused" % " ".join(argv), subprocess.run([PYTHON, "-I", "-B", os.path.join(ROOT, "files", "updater.py")] + argv, capture_output=True,
                                                                         timeout=30).returncode == want)

# the real run() wrapper: a missing command or a slow one does not raise, and the environment is clean
check("a command that is missing gives rc 127", updater.run(["/nonexistent/tool"]).rc == 127)
check("a command that runs too long gives rc 124", updater.run(["/usr/bin/sleep", "5"], timeout=0.3).rc == 124)
env_out = updater.run(["/usr/bin/env"], extra={"X": "1"}).out
os.environ["LEAK"] = "1"
check("it runs with a clean environment: only the path, language, apt's two settings and what is added", "LEAK" not in updater.run(["/usr/bin/env"]).out
      and "PATH=/usr/sbin:/usr/bin:/sbin:/bin" in env_out and "X=1" in env_out and "DEBIAN_FRONTEND=noninteractive" in env_out)

# the units and the program agree on the names
ui = {"check": "pc-control-update-check.service", "install": "pc-control-update.service"}
check("the units the program starts are the ones in the package", updater.UNITS == ui and all(os.path.exists(os.path.join(ROOT, "files", n)) for n in ui.values()))

# ---------------------------------------------------------------- a release built from this very project (tools/build_release.py), end to end
# The project's tree, with the throwaway key in place of the real ones, is built and signed; a PC one version back finds it, takes it and
# installs the real package. This is what keeps the asset names, the manifest, the notes and the package in step with the updater.
real_tree = os.path.join(work, "real-tree")
shutil.copytree(ROOT, real_tree, ignore=shutil.ignore_patterns(".git", "__pycache__"))
open(os.path.join(real_tree, "files", "release-keys.pub"), "wb").write(TRUSTED)
real_out = os.path.join(work, "real-release")
done = subprocess.run([PYTHON, "-B", os.path.join(real_tree, "tools", "build_release.py"), real_out, "--allow-undated"], capture_output=True, text=True, timeout=300,
                      env={"PATH": os.environ["PATH"], "SOURCE_DATE_EPOCH": "1700000000"})
check("the project builds a release", done.returncode == 0)
if done.returncode:
    print(done.stderr)
else:
    real_version = open(os.path.join(real_tree, "VERSION")).read().strip()
    real_files = {n: open(os.path.join(real_out, n), "rb").read() for n in os.listdir(real_out)}
    k = release_key.load_secret(KEY[0])
    real_files["manifest.sig"] = sign.signature_file(k[0], k[1], real_files["manifest"]).encode()
    r = Rig(installed="v1.1")
    r.github.publish(real_version, real_files)
    check("a PC one version back finds the release built from this project", r.check() == 0)
    s = r.state_now()
    check("it is available and ready, with this version's real notes (the CHANGELOG entry, as the page draws it)",
          (s["latest"], s["available"], s["ready"], s["status"]) == (real_version, True, True, "idle")
          and s["notes"] and s["notes"]["v"] == real_version and s["notes"]["update"] and s["notes"]["groups"])
    check("and the package in its folder is the one that was built", open(os.path.join(r.state, "dl", "pc-control.deb"), "rb").read() == real_files["pc-control.deb"])
    check("the real package installs (the real dpkg-deb read its name and version), and the update is done", r.install() == 0 and r.state_now()["status"] == "done"
          and r.system.package == ["ii", real_version[1:]])
    r.close()

shutil.rmtree(work, ignore_errors=True)
print("failures:", fails)
sys.exit(bool(fails))
