#!/usr/bin/env python3
"""Run:  python3 -B tests/test_router_update.py
router/pc-wake-update, the router's updater, run under busybox sh in a pretend router (a temporary folder standing in for /,
with stand-ins for usign, uclient-fetch, lua, df, date, sleep and the init script). Nothing real is touched or fetched.
Every key is a throwaway made here. The folder of programs holds only what OpenWrt's busybox has by default (no timeout, stat,
flock, base64, cmp, find), so the script cannot lean on a program the router lacks. Needs /usr/bin/busybox (CI installs it).
usign is a stand-in written here that behaves like the real one's main.c (a key file picked by the signature's key number,
exit status 0 or 1, no comparison of the key number with the key): the real usign is not run here."""
import base64
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(ROOT, "files"))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import release  # noqa: E402
import release_key  # noqa: E402
import sign  # noqa: E402

SCRIPT = os.path.join(ROOT, "router", "pc-wake-update")
BUSYBOX = "/usr/bin/busybox"
if not os.path.exists(BUSYBOX):
    if os.environ.get("CI"):
        sys.exit("busybox is missing")
    print("skipped: busybox is not installed")
    sys.exit(0)

fails = 0
work = tempfile.mkdtemp(prefix="pc-router-update-")
NOW = 1_800_000_000  # 2027: after the clock is "set"
DAY = 86400


def check(name, ok):
    global fails
    fails += not ok
    print("ok  " if ok else "FAIL", name)


def read(path, mode="r"):
    with open(path, mode) as f:
        return f.read()


def write(path, text, mode=0o644):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb" if isinstance(text, bytes) else "w") as f:
        f.write(text)
    os.chmod(path, mode)


# what OpenWrt's busybox has, and the script uses: nothing else is on the PATH. (This computer's busybox runs every applet it
# has even when PATH does not list it, so the check that the script leans on nothing else is the word list further down.)
APPLETS = "sh awk cat cp mv rm rmdir mkdir ls wc tr cut head tail grep sed sha256sum sync kill mktemp chmod id".split()

USIGN = '''#!/usr/bin/python3 -I
# Like usign's main.c for: -V -q -m MESSAGE -x SIGFILE (-p KEYFILE | -P KEYDIR). Exit status 0, or 1.
import base64, os, sys
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
with open(os.environ["FAKE"] + "/usign.log", "a") as log:
    log.write(" ".join(sys.argv[1:]) + "\\n")
args = sys.argv[1:]
opts, i = {}, 0
while i < len(args):
    if args[i] == "-q" or args[i] == "-V":
        opts[args[i]] = True
        i += 1
    else:
        opts[args[i]] = args[i + 1]
        i += 2
def second_line(path):
    with open(path) as f:
        lines = f.read().split("\\n")
    return base64.b64decode(lines[1])
try:
    sig = second_line(opts["-x"])
    if len(sig) != 74 or sig[:2] != b"Ed":
        sys.exit(1)
    keyfile = opts.get("-p") or "%s/%016x" % (opts["-P"], int.from_bytes(sig[2:10], "big"))
    key = second_line(keyfile)
    if len(key) != 42 or key[:2] != b"Ed":
        sys.exit(1)
    with open(opts["-m"], "rb") as f:
        message = f.read()
    Ed25519PublicKey.from_public_bytes(key[10:]).verify(sig[10:], message)
except SystemExit:
    raise
except Exception:
    sys.exit(1)
'''

FETCH = '''#!/bin/sh
# uclient-fetch -q -T N -O OUT URL, answered from $FAKE/web
while [ $# -gt 0 ]; do
	case $1 in
	-q) ;;
	-T) shift ;;
	-O) shift; OUT=$1 ;;
	*) URL=$1 ;;
	esac
	shift
done
echo "$URL" >> "$FAKE/urls"
[ ! -f "$FAKE/hang" ] || { echo $$ > "$FAKE/hang.pid"; exec /bin/sleep 600; }
if [ -f "$FAKE/fail" ]; then exit "$(cat "$FAKE/fail")"; fi
# GitHub alone cannot be reached (as for a router whose DNS names an address it cannot reach): the router itself still can be
[ ! -f "$FAKE/github_down" ] || case $URL in https://github.com/*) exit 4 ;; esac
case $URL in
http://127.0.0.1:8765/health)
	n=0; [ ! -f "$FAKE/health_calls" ] || n=$(cat "$FAKE/health_calls")
	echo $((n + 1)) > "$FAKE/health_calls"
	[ ! -f "$FAKE/health_after" ] || [ "$n" -ge "$(cat "$FAKE/health_after")" ] || exit 4
	lua=$PC_WAKE_ROOT/etc/pc-wake/pc-wake.lua
	if grep -q CRASH "$lua"; then exit 4; fi
	[ ! -f "$FAKE/stale" ] || { echo "ok $(cat "$FAKE/stale")" > "$OUT"; exit 0; }
	v=$(sed -n 's/^local VERSION = "\\(.*\\)".*$/\\1/p' "$lua")
	echo "ok $v" > "$OUT"
	exit 0 ;;
https://github.com/kkijpin-eng/pc-control-kit/releases/latest/download/*) src=$FAKE/web/latest/${URL##*/} ;;
https://github.com/kkijpin-eng/pc-control-kit/releases/download/*) rest=${URL#https://github.com/kkijpin-eng/pc-control-kit/releases/download/}; src=$FAKE/web/tags/$rest ;;
*) exit 1 ;;
esac
[ -f "$src" ] || exit 8
cat "$src" > "$OUT"
wc -c < "$OUT" >> "$FAKE/sizes"
'''

SHORT = {
    "lua": '#!/bin/sh\n[ -f "$F" ] && ! grep -q "@@SYNTAX@@" "$F"\n',
    "df": '''#!/bin/sh
case "$*" in */pc-wake/work) kb=$(cat "$FAKE/free_tmp" 2>/dev/null || echo 20000) ;; *) kb=$(cat "$FAKE/free_etc" 2>/dev/null || echo 5000) ;; esac
echo "Filesystem 1024-blocks Used Available Capacity Mounted on"
echo "overlay 10000 1000 $kb 10% /"
''',
    "date": '#!/bin/sh\ncat "$FAKE/now"\n',
    "sleep": '#!/bin/sh\nexec /bin/sleep 0.01\n',
    "logger": '#!/bin/sh\nshift 2\necho "$*" >> "$FAKE/log"\n',
}

INIT_SCRIPT = '#!/bin/sh\necho "$1 %s" >> "$FAKE/init.log"\n'


# What the server passes on to the page (the set of characters in pc-wake.lua's /update-status): a status line outside it would
# be shown as "no news", just when the person needs the words in it. Every line read in these tests is held to it.
LUA_SET = re.search(r'line:match\("\^\{\[(.*?)\]\*\}\$"\)', read(os.path.join(ROOT, "router", "pc-wake.lua"))).group(1)
PASSED_ON = re.compile("^\\{[A-Za-z0-9 \",:./\\-']*\\}$")
NOT_PASSED_ON = []


def keypair(keynum_byte):
    keynum = bytes([keynum_byte]) * 8
    secret = release_key.secret_file(os.urandom(32), keynum)
    private, _ = release_key.load_secret(secret)
    return {"private": private, "keynum": keynum, "public": release_key.public_file(private, keynum)}


KEY_A, KEY_B, KEY_C = keypair(0x11), keypair(0x22), keypair(0x33)
EVIL = keypair(0x44)


def keys_text(*keys):
    return "".join(k["public"] for k in keys)


def sig_for(key, manifest):
    return sign.signature_file(key["private"], key["keynum"], manifest)


class Release:
    """What GitHub holds: latest/manifest(.sig) and tags/<version>/<each file>."""

    def __init__(self, web, version, signer=KEY_A, lua=None, init=None, updater=None, keys=None, date="2026-12-12"):
        self.web, self.version = web, version
        self.files = {
            "pc-wake.lua": lua if lua is not None else 'local VERSION = "%s"\n-- the page program\n' % version,
            "pc-wake.init": init if init is not None else INIT_SCRIPT % version,
            "pc-wake-update": updater if updater is not None else read(SCRIPT),
            "release-keys.pub": keys if keys is not None else keys_text(KEY_A, KEY_B),
            "notes.json": "{}\n", "pc-control.deb": "deb", "release.json": "{}\n", "release.py": "# r\n",
            "report.py": "# r\n", "stats.py": "# s\n",
        }
        self.date, self.signer = date, signer
        self.publish()

    def manifest(self):
        import hashlib
        lines = ["pc-control " + self.version, "released " + self.date]
        for name in sorted(self.files):
            data = self.files[name]
            data = data.encode() if isinstance(data, str) else data
            lines.append("%s  %s" % (hashlib.sha256(data).hexdigest(), name))
        return ("\n".join(lines) + "\n").encode()

    def publish(self):
        manifest = self.manifest()
        shutil.rmtree(os.path.join(self.web, "latest"), ignore_errors=True)
        write(os.path.join(self.web, "latest", "manifest"), manifest)
        write(os.path.join(self.web, "latest", "manifest.sig"), sig_for(self.signer, manifest))
        for name, data in self.files.items():
            write(os.path.join(self.web, "tags", self.version, name), data)


class Router:
    """A router in a folder: /etc/pc-wake, /var/run/pc-wake (and req), /etc/init.d/pc-wake, /tmp, and the programs."""

    def __init__(self, name, installed="v1.2", trusted=None, applets=APPLETS, lua_stub=True):
        self.base = tempfile.mkdtemp(prefix=name + "-", dir=work)
        self.root = os.path.join(self.base, "root")
        self.bin, self.fake = os.path.join(self.base, "bin"), os.path.join(self.base, "fake")
        self.web = os.path.join(self.fake, "web")
        self.etc = os.path.join(self.root, "etc", "pc-wake")
        self.run = os.path.join(self.root, "var", "run", "pc-wake")
        self.req = os.path.join(self.run, "req")
        self.init = os.path.join(self.root, "etc", "init.d", "pc-wake")
        self.tmp = os.path.join(self.root, "tmp")
        self.work = os.path.join(self.run, "work")
        for d in (self.bin, self.fake, self.web, self.etc, self.run, self.req, self.tmp, os.path.dirname(self.init)):
            os.makedirs(d, exist_ok=True)
        os.chmod(self.run, 0o755)
        for a in applets:
            os.symlink(BUSYBOX, os.path.join(self.bin, a))
        write(os.path.join(self.bin, "usign"), USIGN, 0o755)
        write(os.path.join(self.bin, "uclient-fetch"), FETCH, 0o755)
        for n, body in SHORT.items():
            if n != "lua" or lua_stub:
                write(os.path.join(self.bin, n), body, 0o755)
        write(os.path.join(self.fake, "now"), str(NOW) + "\n")
        write(os.path.join(self.etc, "version"), installed + "\n")
        write(os.path.join(self.etc, "pc-wake.lua"), 'local VERSION = "%s"\n-- the old program\n' % installed)
        write(os.path.join(self.etc, "pc-wake-update"), "#!/bin/sh\n# the old updater\n", 0o755)
        write(self.init, INIT_SCRIPT % installed, 0o755)
        write(os.path.join(self.etc, "site.lua"), "return {}\n", 0o600)
        # the keys come in the way setup.sh puts them
        listing = os.path.join(self.base, "keys.pub")
        write(listing, trusted if trusted is not None else keys_text(KEY_A, KEY_B))
        done = self.script("install-keys", listing)
        assert done.returncode == 0, done.stderr
        self.release = None

    def script(self, *args, timeout=60, env=None):
        full = {"PC_WAKE_ROOT": self.root, "PC_WAKE_PATH": self.bin, "PC_WAKE_STUBS": self.bin, "FAKE": self.fake}
        full.update(env or {})
        return subprocess.run([BUSYBOX, "sh", SCRIPT, *args], env=full, capture_output=True, text=True, timeout=timeout,
                              stdin=subprocess.DEVNULL)

    def new_release(self, version, **kw):
        self.release = Release(self.web, version, **kw)
        return self.release

    def ask(self):
        """What the server does for POST /update."""
        write(os.path.join(self.req, "check"), "1")

    def cron(self, **kw):
        return self.script(**kw)

    def at(self, seconds):
        write(os.path.join(self.fake, "now"), str(seconds) + "\n")

    def status(self):
        path = os.path.join(self.run, "update-status")
        if not os.path.exists(path):
            return None
        line = read(path).rstrip("\n")
        if not PASSED_ON.match(line):
            NOT_PASSED_ON.append(line)
        return json.loads(line)

    def urls(self):
        path = os.path.join(self.fake, "urls")
        return read(path).split() if os.path.exists(path) else []

    def forget_urls(self):
        for n in ("urls", "usign.log"):
            if os.path.exists(os.path.join(self.fake, n)):
                os.remove(os.path.join(self.fake, n))

    def lua(self):
        return read(os.path.join(self.etc, "pc-wake.lua"))

    def version(self):
        return read(os.path.join(self.etc, "version")).strip()

    def init_log(self):
        path = os.path.join(self.fake, "init.log")
        return read(path).splitlines() if os.path.exists(path) else []

    def leftovers(self):
        found = []
        for d, _, names in os.walk(self.root):
            found += [os.path.join(d, n) for n in names if n.endswith(".new") or ".tmp" in n and d == self.etc]
        return found + os.listdir(self.tmp) + (os.listdir(self.work) if os.path.isdir(self.work) else [])

    def unchanged(self, lua_before):
        return self.lua() == lua_before


def snapshot(r):
    paths = [os.path.join(r.etc, n) for n in ("pc-wake.lua", "pc-wake-update", "version")] + [r.init]
    return {p: read(p, "rb") for p in paths}


# ================================================================ a good update
r = Router("good")
rel = r.new_release("v1.3")
done = r.cron()
check("a router with nothing asked and no daily look due makes one look at once (nothing is stamped yet), and only notes it",
      done.returncode == 0 and r.status()["state"] == "available" and r.status()["available"] == "v1.3" and r.version() == "v1.2"
      and "the old program" in r.lua())
check("that look fetched only the manifest and its signature, from latest, over https",
      r.urls() == ["https://github.com/kkijpin-eng/pc-control-kit/releases/latest/download/manifest",
                   "https://github.com/kkijpin-eng/pc-control-kit/releases/latest/download/manifest.sig"])
check("and the signature was checked against the key folder, not a single key file",
      all("-P " + r.etc + "/keys" in line and " -p " not in line for line in read(os.path.join(r.fake, "usign.log")).splitlines()))
check("the folder holds a work folder for no longer than the run, and nothing is left", r.leftovers() == [])

# The usign here is a stand-in, so the formats are held to a real implementation too: signify-openbsd reads the same files
# (CI has it; elsewhere this is skipped, and in CI a missing one is a failure).
signify = shutil.which("signify-openbsd")
if not signify and os.environ.get("CI"):
    check("signify-openbsd is installed", False)
elif not signify:
    print("skip signify-openbsd is not installed (the router's key files are not checked against a real implementation)")
else:
    def real(*args):
        return subprocess.run([signify, *args], capture_output=True, text=True, stdin=subprocess.DEVNULL).returncode
    latest = os.path.join(r.web, "latest")
    key_files = sorted(os.listdir(os.path.join(r.etc, "keys")))
    check("the router wrote one key file per trusted key, named by its key number", key_files == sorted([KEY_A["keynum"].hex(), KEY_B["keynum"].hex()]))
    check("signify-openbsd verifies the release's signature with the key file the router wrote for it",
          real("-V", "-q", "-p", os.path.join(r.etc, "keys", KEY_A["keynum"].hex()), "-x", os.path.join(latest, "manifest.sig"),
               "-m", os.path.join(latest, "manifest")) == 0)
    check("... and refuses it with the key file the router wrote for the other key",
          real("-V", "-q", "-p", os.path.join(r.etc, "keys", KEY_B["keynum"].hex()), "-x", os.path.join(latest, "manifest.sig"),
               "-m", os.path.join(latest, "manifest")) != 0)
    sk, pk, sg, msg = (os.path.join(r.base, n) for n in ("real.sec", "real.pub", "real.sig", "real.msg"))
    write(msg, "pc-control v9\nreleased 2026-12-12\n")
    check("signify-openbsd makes a key and a signature", real("-G", "-n", "-p", pk, "-s", sk, "-c", "throwaway") == 0 and real("-S", "-s", sk, "-x", sg, "-m", msg) == 0)
    check("the router's rules read a key file and a signature made by signify-openbsd itself",
          r.script("check-keys", pk).returncode == 0 and r.script("sig-keynum", sg).returncode == 0
          and r.script("sig-keynum", sg).stdout.strip() == r.script("check-keys", pk).stdout.strip())
status = r.status()
check("the status says what the router has, what waits, when it looked, and in plain words",
      status["version"] == "v1.2" and status["checked"] == NOW and status["failed"] == "" and "waiting" in status["message"])
r.forget_urls()
done = r.cron()
check("a second run straight after does nothing at all", done.returncode == 0 and r.urls() == [] and not os.path.exists(os.path.join(r.run, "lock")))

r.ask()
before = snapshot(r)
done = r.cron()
check("asked by the PC, it installs: program, start script, updater, and the version last",
      done.returncode == 0 and r.version() == "v1.3" and 'VERSION = "v1.3"' in r.lua() and "# the old updater" not in read(os.path.join(r.etc, "pc-wake-update"))
      and read(r.init) == INIT_SCRIPT % "v1.3")
check("the files that were there are kept once, as .bak",
      read(os.path.join(r.etc, "pc-wake.lua.bak"), "rb") == before[os.path.join(r.etc, "pc-wake.lua")]
      and read(os.path.join(r.etc, "pc-wake.init.bak"), "rb") == before[r.init]
      and read(os.path.join(r.etc, "pc-wake-update.bak"), "rb") == before[os.path.join(r.etc, "pc-wake-update")])
check("the program is 0644, the scripts 0755", stat.S_IMODE(os.stat(os.path.join(r.etc, "pc-wake.lua")).st_mode) == 0o644
      and stat.S_IMODE(os.stat(os.path.join(r.etc, "pc-wake-update")).st_mode) == 0o755 and stat.S_IMODE(os.stat(r.init).st_mode) == 0o755)
check("the new start script restarted the server, and the router asked whether it is the new version", r.init_log() == ["restart v1.3"] and
      "http://127.0.0.1:8765/health" in r.urls())
urls = r.urls()
check("the other files came from the tag the signed manifest names, never from latest",
      all(u.startswith("https://github.com/kkijpin-eng/pc-control-kit/releases/download/v1.3/") for u in urls if "/download/" in u and "latest" not in u)
      and {u.rsplit("/", 1)[1] for u in urls if "/v1.3/" in u} == {"pc-wake.lua", "pc-wake.init", "pc-wake-update"})
check("it says so", r.status()["state"] == "installed" and r.status()["version"] == "v1.3" and r.status()["available"] == "")
check("the request is gone and no leftovers remain", not os.path.exists(os.path.join(r.req, "check")) and not os.path.exists(os.path.join(r.run, "want"))
      and r.leftovers() == [])
r.forget_urls()
r.ask()
done = r.cron()
check("asked again with nothing newer, it looks and finds it is up to date", r.status()["state"] == "ok" and r.version() == "v1.3"
      and not any("/download/v1.3/" in u for u in r.urls()))

# ================================================================ versions: older, equal
for installed, offered, name in (("v1.3", "v1.3", "the same version"), ("v1.4", "v1.3", "an older version (a downgrade)"),
                                 ("v1.2.1", "v1.2", "a shorter version that is smaller"), ("v1.10", "v1.9", "1.9 against 1.10")):
    r = Router("old-" + installed + offered, installed=installed)
    r.new_release(offered)
    r.ask()
    snap = snapshot(r)
    done = r.cron()
    check("%s is not installed" % name, done.returncode == 0 and snapshot(r) == snap and r.status()["state"] == "ok"
          and not any("/download/" in u and "latest" not in u for u in r.urls()))
for installed, offered in (("v1.2", "v1.2.1"), ("v1.9", "v1.10"), ("v1.2", "v2")):
    r = Router("new-" + installed + offered, installed=installed)
    r.new_release(offered)
    r.ask()
    r.cron()
    check("%s over %s is installed" % (offered, installed), r.version() == offered)

# ================================================================ the daily look: only notes
r = Router("daily")
r.new_release("v1.3")
r.cron()
check("the first look notes the newer release", r.status()["available"] == "v1.3")
r.forget_urls()
r.at(NOW + DAY - 1)
r.cron()
check("a day has not passed: no look", r.urls() == [])
r.at(NOW + DAY)
r.cron()
check("a day has passed: it looks again, and still installs nothing", len(r.urls()) == 2 and r.version() == "v1.2" and r.status()["state"] == "available")
r.forget_urls()
r.at(NOW + DAY + 100)
r.cron()
check("the stamp moved with the look", r.urls() == [])
r.at(NOW - 5000)
r.cron()
check("a stamp in the future (the clock went back): no look", r.urls() == [])

r = Router("clock")
r.new_release("v1.3")
r.at(1000)
r.ask()
done = r.cron()
check("a clock that has not been set (year 1970): nothing is fetched, the request waits", done.returncode == 0 and r.urls() == []
      and os.path.exists(os.path.join(r.run, "want")) and r.version() == "v1.2")
r.at(1704067199)
r.cron()
check("a clock one second before 2024 is still not set", r.urls() == [])
r.at(NOW)
r.cron()
check("when the clock is set, the wish is carried out", r.version() == "v1.3" and not os.path.exists(os.path.join(r.run, "want")))

r = Router("not-a-number-clock")
r.new_release("v1.3")
write(os.path.join(r.fake, "now"), "garbage\n")
r.ask()
r.cron()
check("a clock that says nonsense counts as not set", r.urls() == [] and r.version() == "v1.2")

# a wish more than a day old is dropped
r = Router("old-wish")
r.new_release("v1.3")
write(os.path.join(r.run, "want"), str(NOW - DAY - 5) + "\n")
write(os.path.join(r.run, "stamp"), str(NOW) + "\n")
r.cron()
check("a request that is over a day old is dropped, not carried out", r.version() == "v1.2" and not os.path.exists(os.path.join(r.run, "want")))

# ================================================================ refusals: the signature and the files
r = Router("sig")
rel = r.new_release("v1.3")
good = read(os.path.join(r.web, "latest", "manifest.sig"))
snap = snapshot(r)


def try_install(r, label, expect_state, expect_text=None, expect_soft=True):
    r.forget_urls()
    r.ask()
    done = r.cron()
    st = r.status()
    check("%s: nothing is replaced" % label, snapshot(r) == snap and done.returncode in (0, 1))
    check("%s: the state is '%s'%s" % (label, expect_state, "" if not expect_text else " and says so"),
          st["state"] == expect_state and (expect_text is None or expect_text in st["message"].lower()))
    check("%s: no file other than the manifest and signature was fetched" % label, not any("/download/v1.3/" in u for u in r.urls()))
    return done


def reset_wish(r):
    for n in ("want", "retry", "stamp"):
        if os.path.exists(os.path.join(r.run, n)):
            os.remove(os.path.join(r.run, n))


# a flipped byte in the signature
raw = bytearray(good.encode())
index = raw.index(b"\n") + 40
raw[index] = ord("A") if raw[index] != ord("A") else ord("B")
write(os.path.join(r.web, "latest", "manifest.sig"), bytes(raw))
try_install(r, "a signature with a flipped byte", "later", "signature")
check("it keeps the wish and tries again in ten minutes", os.path.exists(os.path.join(r.run, "want")) and read(os.path.join(r.run, "retry")).strip() == str(NOW + 600))
r.forget_urls()
r.cron()
check("and not before then", r.urls() == [])
reset_wish(r)

# a flipped byte in the manifest (the signature is of the original)
manifest = bytearray(read(os.path.join(r.web, "latest", "manifest"), "rb"))
manifest[20] ^= 1
write(os.path.join(r.web, "latest", "manifest"), bytes(manifest))
write(os.path.join(r.web, "latest", "manifest.sig"), good)
try_install(r, "a manifest with a flipped byte", "later", "signature")
reset_wish(r)
rel.publish()

# signed by a key that is not trusted
write(os.path.join(r.web, "latest", "manifest.sig"), sig_for(EVIL, rel.manifest()))
try_install(r, "a signature by a key the router does not trust", "later", "does not trust")
reset_wish(r)

# a signature that says it is from the other trusted key, but is not
lines = sig_for(KEY_A, rel.manifest()).split("\n")
body = bytearray(base64.b64decode(lines[1]))
body[2:10] = KEY_B["keynum"]
lines[1] = base64.b64encode(bytes(body)).decode()
write(os.path.join(r.web, "latest", "manifest.sig"), "\n".join(lines).encode())
try_install(r, "a signature made by one key but claiming the number of the other", "later", "signature")
reset_wish(r)

# not a signature at all
for label, content in (("an empty signature file", b""), ("a signature that is only a comment", b"untrusted comment: x\n"),
                       ("a signature of the hashed kind (ED)", sig_for(KEY_A, rel.manifest()).replace("\nRW", "\nRU").encode()),
                       ("a signature file with a carriage return", sig_for(KEY_A, rel.manifest()).replace("\n", "\r\n").encode())):
    write(os.path.join(r.web, "latest", "manifest.sig"), content)
    try_install(r, label, "later")
    reset_wish(r)
rel.publish()

# a signed manifest in a form that is not accepted: hard, not "try later"
for label, mutate in (("a manifest that lists a file twice", lambda t: t + t.splitlines(True)[-1]),
                      ("a manifest with a file it does not know", lambda t: t + "0" * 64 + "  evil.sh\n"),
                      ("a manifest with a name that climbs out", lambda t: t.replace("  stats.py", "  ../stats.py")),
                      ("a manifest with no release date", lambda t: t.replace("released 2026-12-12\n", "")),
                      ("a manifest with CR characters", lambda t: t.replace("\n", "\r\n"))):
    text = mutate(rel.manifest().decode())
    data = text.encode()
    write(os.path.join(r.web, "latest", "manifest"), data)
    write(os.path.join(r.web, "latest", "manifest.sig"), sig_for(KEY_A, data))
    try_install(r, label + " (signed, but refused)", "failed")
    check(label + ": the wish is dropped, not retried", not os.path.exists(os.path.join(r.run, "want")))
    reset_wish(r)
rel.publish()

# a file whose hash differs from the manifest
for name in ("pc-wake.lua", "pc-wake.init", "pc-wake-update"):
    path = os.path.join(r.web, "tags", "v1.3", name)
    original = read(path, "rb")
    write(path, original + b"# changed\n")
    r.forget_urls()
    r.ask()
    done = r.cron()
    check("%s that does not match the signed manifest is not used (try later)" % name, snapshot(r) == snap and r.status()["state"] == "later")
    write(path, original)
    reset_wish(r)

# the same install works once the files are right: nothing was left half done
r.forget_urls()
r.ask()
r.cron()
check("and then it goes through", r.version() == "v1.3")

# ================================================================ size caps
r = Router("big")
rel = r.new_release("v1.3")
snap = snapshot(r)
write(os.path.join(r.web, "tags", "v1.3", "pc-wake.lua"), b"x" * (1024 * 1024 + 5000))
r.ask()
done = r.cron()
check("a file over its cap is refused (stopped while downloading), and the state is failed, not 'later'",
      snapshot(r) == snap and r.status()["state"] == "failed" and "bigger" in r.status()["message"]
      and os.listdir(r.work) == [] and os.listdir(r.tmp) == [])
write(os.path.join(r.web, "tags", "v1.3", "pc-wake.lua"), b"x" * (8 * 1024 * 1024))
r.ask()
r.forget_urls()
os.path.exists(os.path.join(r.fake, "sizes")) and os.remove(os.path.join(r.fake, "sizes"))
r.cron()
check("a file far over its cap is cut off too", snapshot(r) == snap and r.status()["state"] == "failed")
check("by the size limit on the download itself (8 MB were offered, at most 1 MB and a block were written)",
      max(int(n) for n in read(os.path.join(r.fake, "sizes")).split()) <= 1024 * 1024 + 1024)
rel.publish()
write(os.path.join(r.web, "latest", "manifest"), b"x" * 20000)
r.ask()
r.cron()
check("a manifest over 16 KB is refused", snapshot(r) == snap and r.status()["state"] == "failed")
rel.publish()
write(os.path.join(r.web, "latest", "manifest.sig"), b"x" * 5000)
r.ask()
r.cron()
check("a signature over 1 KB is refused", snapshot(r) == snap and r.status()["state"] == "failed")
rel.publish()
r.ask()
r.cron()
check("and with good files it goes through", r.version() == "v1.3")

# ================================================================ no room, no memory
r = Router("space")
r.new_release("v1.3")
snap = snapshot(r)
write(os.path.join(r.fake, "free_etc"), "10\n")
r.ask()
r.cron()
check("no room on the router: nothing is replaced and it says so", snapshot(r) == snap and r.status()["state"] == "failed" and "no room" in r.status()["message"].lower())
write(os.path.join(r.fake, "free_etc"), "5000\n")
write(os.path.join(r.fake, "free_tmp"), "100\n")
r.ask()
r.cron()
check("no memory to download into: try later", snapshot(r) == snap and r.status()["state"] == "later")
write(os.path.join(r.fake, "free_tmp"), "x\n")
r.ask()
r.at(NOW + 5000)
r.cron()
check("a df that says nonsense is not trusted", snapshot(r) == snap and r.status()["state"] == "later")

# ================================================================ the network
for code in (1, 4, 5, 8):
    r = Router("net%d" % code)
    r.new_release("v1.3")
    write(os.path.join(r.fake, "fail"), str(code))
    r.ask()
    done = r.cron()
    check("uclient-fetch failing with %d is 'try later', not a failure" % code, r.status()["state"] == "later" and r.version() == "v1.2"
          and os.path.exists(os.path.join(r.run, "want")) and r.status()["failed"] == "")
r = Router("404")
r.ask()
r.cron()
check("no release at all (404): try later", r.status()["state"] == "later")
r = Router("slow")
r.new_release("v1.3")
write(os.path.join(r.fake, "hang"), "")
r.ask()
started = time.time()
try:
    done = r.cron(timeout=40)
except subprocess.TimeoutExpired:  # the limit does not work: the stand-in must still not be left behind
    done = None
hung = int(read(os.path.join(r.fake, "hang.pid")).strip()) if os.path.exists(os.path.join(r.fake, "hang.pid")) else 0
try:
    os.kill(hung, 0)
    still_there = True
except (ProcessLookupError, OverflowError, ValueError):
    still_there = False
if still_there:
    os.kill(hung, 9)  # the test must not leave it either
# the stand-in would sleep for ten minutes: only the script's own limit (90 one-second looks, here a hundredth of a second each) ends it
check("a download that never ends is stopped by the script's own wall-clock limit", done is not None and done.returncode == 0 and r.status()["state"] == "later" and time.time() - started < 20)
check("(and the stopped download is not left running: the very process the stand-in started is gone)", hung > 1 and not still_there)

# ================================================================ health failure and rollback
r = Router("health")
r.new_release("v1.3", lua='local VERSION = "v1.3"\n-- CRASH\n')
snap = snapshot(r)
r.ask()
done = r.cron()
check("a new server that does not answer: the old files are put back, all three", done.returncode == 1 and r.version() == "v1.2"
      and snapshot(r) == snap)
check("the server was stopped, the files put back, and the old start script started it again", r.init_log() == ["restart v1.3", "stop v1.3", "start v1.2"])
check("the failed version is recorded and shown", read(os.path.join(r.etc, "failed_version")).strip() == "v1.3"
      and r.status()["state"] == "failed" and r.status()["failed"] == "v1.3" and "put back" in r.status()["message"])
check("the wish is dropped", not os.path.exists(os.path.join(r.run, "want")))
r.forget_urls()
r.ask()
done = r.cron()
check("the same version is not tried again", snapshot(r) == snap and not any("/download/v1.3/" in u for u in r.urls())
      and r.status()["state"] == "failed" and "skipped" in r.status()["message"])
r.new_release("v1.4")
r.ask()
done = r.cron()
check("a newer release is tried, and when it works the record is cleared", r.version() == "v1.4" and not os.path.exists(os.path.join(r.etc, "failed_version"))
      and r.status()["failed"] == "")

r = Router("health-stale")
r.new_release("v1.3")
write(os.path.join(r.fake, "stale"), "v1.2")
snap = snapshot(r)
r.ask()
r.cron()
check("a server that answers but is still the old version counts as not started", snapshot(r) == snap and r.status()["failed"] == "v1.3")

r = Router("health-slow")
r.new_release("v1.3")
write(os.path.join(r.fake, "health_after"), "5")
r.ask()
r.cron()
check("a server that takes a few seconds to start is waited for", r.version() == "v1.3")
r = Router("health-never")
r.new_release("v1.3")
write(os.path.join(r.fake, "health_after"), "100")
r.ask()
r.cron()
check("but not for ever (15 tries)", r.version() == "v1.2" and int(read(os.path.join(r.fake, "health_calls"))) == 15)

# a new release whose files do not work as programs is refused before anything is replaced
for label, kw in (("a program that does not load", {"lua": 'local VERSION = "v1.3"\n@@SYNTAX@@\n'}),
                  ("a start script that does not read", {"init": "if then fi (\n"}),
                  ("an updater that does not read", {"updater": "if then fi (\n"}),
                  ("an updater that fails its own check", {"updater": '#!/bin/sh\n[ "$1" = selftest ] && exit 1\n'})):
    r = Router("prog-" + str(len(label)))
    r.new_release("v1.3", **kw)
    snap = snapshot(r)
    r.ask()
    done = r.cron()
    check("%s: refused before anything is replaced, and remembered as failed" % label,
          snapshot(r) == snap and r.status()["state"] == "failed" and r.status()["failed"] == "v1.3" and r.init_log() == [])

# ================================================================ keys
r = Router("keys")
check("setup puts a folder of keys, one file per key, named by its key number", sorted(os.listdir(os.path.join(r.etc, "keys")))
      == sorted(k["keynum"].hex() for k in (KEY_A, KEY_B)))
check("each is a key file of its own", all(read(os.path.join(r.etc, "keys", k["keynum"].hex())) == k["public"] for k in (KEY_A, KEY_B)))
expected = release.split_keys(keys_text(KEY_A, KEY_B).encode())
check("the same split as release.split_keys", {n: read(os.path.join(r.etc, "keys", n)) for n in os.listdir(os.path.join(r.etc, "keys"))} == expected)
# rotation: a release signed by B that drops A and adds C
rel = r.new_release("v1.3", signer=KEY_B, keys=keys_text(KEY_B, KEY_C))
r.ask()
r.cron()
check("a signed release that changes the key list: the new list is installed", r.version() == "v1.3"
      and read(os.path.join(r.etc, "release-keys.pub")) == keys_text(KEY_B, KEY_C)
      and sorted(os.listdir(os.path.join(r.etc, "keys"))) == sorted(k["keynum"].hex() for k in (KEY_B, KEY_C)))
r.new_release("v1.4", signer=KEY_A, keys=keys_text(KEY_B, KEY_C))
snap = snapshot(r)
r.ask()
r.cron()
check("a key that was dropped signs nothing afterwards", snapshot(r) == snap and r.version() == "v1.3")
reset_wish(r)
r.new_release("v1.4", signer=KEY_C, keys=keys_text(KEY_B, KEY_C))
r.ask()
r.cron()
check("the key that was added signs a release", r.version() == "v1.4")

# a list of keys that is wrong is refused, whoever signed it
for label, text in (("no keys", ""), ("four keys", keys_text(KEY_A, KEY_B, KEY_C, EVIL)), ("a key listed twice", keys_text(KEY_A, KEY_A)),
                    ("a key line cut short", keys_text(KEY_A)[:-10] + "\n")):
    r = Router("badkeys-" + label.split()[0])
    r.new_release("v1.3", keys=text)
    snap = snapshot(r)
    keys_before = {n: read(os.path.join(r.etc, "keys", n)) for n in os.listdir(os.path.join(r.etc, "keys"))}
    r.ask()
    r.cron()
    check("a release with %s as its key list is refused, and the keys stay" % label, snapshot(r) == snap and r.status()["state"] == "failed"
          and {n: read(os.path.join(r.etc, "keys", n)) for n in os.listdir(os.path.join(r.etc, "keys"))} == keys_before
          and read(os.path.join(r.etc, "release-keys.pub")) == keys_text(KEY_A, KEY_B))

# a run cut off in the middle of a rotation: the dropped key is not left trusted
r = Router("cutoff")
write(os.path.join(r.etc, "release-keys.pub"), keys_text(KEY_B, KEY_C))  # the list was replaced; the key folder was not
check("(before) the dropped key's file is still there", os.path.exists(os.path.join(r.etc, "keys", KEY_A["keynum"].hex())))
r.new_release("v1.3", signer=KEY_B, keys=keys_text(KEY_B, KEY_C))
r.cron()
check("the next run, whatever it finds, settles the folder to the list: the dropped key goes, the added key comes",
      sorted(os.listdir(os.path.join(r.etc, "keys"))) == sorted(k["keynum"].hex() for k in (KEY_B, KEY_C)))
r = Router("cutoff2")
write(os.path.join(r.etc, "keys", "." + "x"), "junk")
write(os.path.join(r.etc, "keys", "5555555555555555"), keys_text(EVIL))
r.new_release("v1.3")
r.cron()
check("stray and extra files in the key folder are removed", sorted(os.listdir(os.path.join(r.etc, "keys"))) == sorted(k["keynum"].hex() for k in (KEY_A, KEY_B)))

r = Router("nokeys")
shutil.rmtree(os.path.join(r.etc, "keys"))
os.remove(os.path.join(r.etc, "release-keys.pub"))
r.new_release("v1.3")
r.ask()
done = r.cron()
check("a router with no key list updates nothing and says what to do", r.version() == "v1.2" and r.urls() == [] and "setup.sh page" in r.status()["message"])
r = Router("damagedkeys")
write(os.path.join(r.etc, "release-keys.pub"), "nonsense\n")
r.new_release("v1.3")
r.ask()
r.cron()
check("a damaged key list is not trusted", r.version() == "v1.2" and r.urls() == [])

# install-keys (what setup.sh runs) refuses what it should
r = Router("installkeys")
for label, text in (("nonsense", "nonsense\n"), ("no newline", keys_text(KEY_A).rstrip("\n"))):
    write(os.path.join(r.base, "k.pub"), text)
    done = r.script("install-keys", os.path.join(r.base, "k.pub"))
    check("install-keys refuses " + label, done.returncode != 0 and sorted(os.listdir(os.path.join(r.etc, "keys"))) == sorted(k["keynum"].hex() for k in (KEY_A, KEY_B)))
write(os.path.join(r.base, "k.pub"), keys_text(KEY_A, KEY_B))
mtime = os.stat(os.path.join(r.etc, "keys", KEY_A["keynum"].hex())).st_mtime_ns
done = r.script("install-keys", os.path.join(r.base, "k.pub"))
check("install-keys again with the same list changes nothing (and writes nothing to flash)",
      done.returncode == 0 and os.stat(os.path.join(r.etc, "keys", KEY_A["keynum"].hex())).st_mtime_ns == mtime)

# ================================================================ the request file: links, pipes and the rest
def planted(name, make, expect_trigger):
    r = Router("req-" + name)
    r.new_release("v1.3")
    write(os.path.join(r.run, "stamp"), str(NOW) + "\n")  # no daily look: only a request can cause one
    victim = os.path.join(r.etc, "victim")
    write(victim, "precious\n")
    make(r, victim)
    start = time.time()
    done = r.script(timeout=30)
    took = time.time() - start
    check("request: %s: the script finishes (it never opens the file)" % name, took < 20 and done.returncode in (0, 1))
    check("request: %s: what it pointed at is untouched" % name, read(victim) == "precious\n")
    check("request: %s: %s" % (name, "it counts as a request" if expect_trigger else "it is not a request"),
          (r.version() == "v1.3") == expect_trigger)
    return r


r = planted("plain file", lambda r, v: write(os.path.join(r.req, "check"), "x"), True)
check("request: the plain file is removed, never read", not os.path.exists(os.path.join(r.req, "check")))
r = planted("huge file", lambda r, v: write(os.path.join(r.req, "check"), b"x" * 5_000_000), True)
check("request: a huge file is only a request", not os.path.exists(os.path.join(r.req, "check")))
r = planted("empty file", lambda r, v: write(os.path.join(r.req, "check"), ""), True)
r = planted("symlink to a file", lambda r, v: os.symlink(v, os.path.join(r.req, "check")), False)
check("request: the link itself is removed", not os.path.lexists(os.path.join(r.req, "check")))
r = planted("symlink to a folder", lambda r, v: os.symlink(r.etc, os.path.join(r.req, "check")), False)
check("request: a link to /etc/pc-wake leaves the folder alone", os.path.isdir(r.etc) and os.path.exists(os.path.join(r.etc, "version")))
r = planted("dangling symlink", lambda r, v: os.symlink("/nonexistent/x", os.path.join(r.req, "check")), False)
check("request: a dangling link is removed too", not os.path.lexists(os.path.join(r.req, "check")))
r = planted("pipe", lambda r, v: os.mkfifo(os.path.join(r.req, "check")), False)
check("request: the pipe is removed", not os.path.lexists(os.path.join(r.req, "check")))


def folder_with_files(r, v):
    os.makedirs(os.path.join(r.req, "check"))
    write(os.path.join(r.req, "check", "inner"), "x")


r = planted("folder", folder_with_files, False)
check("request: a folder is not removed (rm -r is never used) and is not a request", os.path.isdir(os.path.join(r.req, "check"))
      and os.path.exists(os.path.join(r.req, "check", "inner")))


def req_is_a_link(r, v):
    elsewhere = os.path.join(r.base, "elsewhere")
    os.makedirs(elsewhere)
    write(os.path.join(elsewhere, "check"), "x")
    shutil.rmtree(r.req)
    os.symlink(elsewhere, r.req)


r = planted("req folder replaced by a link", req_is_a_link, False)
check("request: nothing is removed through the link", os.path.exists(os.path.join(r.base, "elsewhere", "check")))
r = planted("no req folder", lambda r, v: shutil.rmtree(r.req), False)

# the root-owned folder must be a real folder nobody else can write to
for label, change in (("is a link", lambda r: (shutil.rmtree(r.run), os.symlink(r.etc, r.run))),
                      ("can be written by the group", lambda r: os.chmod(r.run, 0o775)),
                      ("can be written by everyone", lambda r: os.chmod(r.run, 0o777))):
    r = Router("run-" + label.split()[0] + label.split()[-1])
    r.new_release("v1.3")
    snap = snapshot(r)
    if label != "is a link":
        r.ask()
    change(r)
    done = r.cron()
    check("the folder for root's notes %s: nothing is done" % label, done.returncode != 0 and snapshot(r) == snap and r.urls() == []
          and not os.path.exists(os.path.join(r.etc, "update-status")))
r = Router("run-missing")
r.new_release("v1.3")
shutil.rmtree(r.run)
r.cron()
check("a missing folder for root's notes is made (755) and the run goes on", os.path.isdir(r.run) and stat.S_IMODE(os.stat(r.run).st_mode) == 0o755
      and r.status()["state"] == "available")

# ================================================================ the lock
r = Router("lock")
r.new_release("v1.3")
holder = subprocess.Popen(["/usr/bin/python3", "-c", "import time; time.sleep(60)", "pc-wake-update"])
try:
    os.makedirs(os.path.join(r.run, "lock"))
    write(os.path.join(r.run, "lock", "pid"), "%d\n" % holder.pid)
    r.ask()
    done = r.cron()
    check("another run is going on: this one does nothing", done.returncode == 0 and r.urls() == [] and r.version() == "v1.2"
          and os.path.exists(os.path.join(r.req, "check")) is False and os.path.exists(os.path.join(r.run, "want")))
finally:
    holder.terminate()
    holder.wait()
r.cron()
check("when the other run is gone, its leftover lock is cleared and the wish is carried out", r.version() == "v1.3" and not os.path.exists(os.path.join(r.run, "lock")))
r = Router("lock2")
r.new_release("v1.3")
os.makedirs(os.path.join(r.run, "lock"))
write(os.path.join(r.run, "lock", "pid"), "999999\n")
r.ask()
r.cron()
check("a lock whose process does not exist is stale", r.version() == "v1.3")
r = Router("lock3")
r.new_release("v1.3")
os.makedirs(os.path.join(r.run, "lock"))
write(os.path.join(r.run, "lock", "pid"), "%d\n" % os.getpid())  # a live process, but not the updater
r.ask()
r.cron()
check("a pid that now belongs to some other program does not hold the lock for ever", r.version() == "v1.3")

# ================================================================ leftovers of a run that was cut off
r = Router("leftovers")
r.new_release("v1.3")
os.makedirs(r.work)
os.chmod(r.work, 0o755)
os.makedirs(os.path.join(r.work, "run.OLD123"))
write(os.path.join(r.work, "run.OLD123", "manifest"), "x")
os.symlink(r.etc, os.path.join(r.work, "run.LINK"))
# what someone else left in /tmp is not root's to touch
os.makedirs(os.path.join(r.tmp, "pc-wake-update.THEIRS"))
write(os.path.join(r.tmp, "pc-wake-update.THEIRS", "keep"), "x")
write(os.path.join(r.etc, "pc-wake.lua.new"), "half")
write(r.init + ".new", "half")
write(os.path.join(r.etc, "pc-wake-update.new"), "half")
r.ask()
r.cron()
check("a run that was cut off leaves nothing behind after the next one, and a link to the folder is not followed",
      r.version() == "v1.3" and os.path.isdir(r.etc) and os.path.exists(os.path.join(r.etc, "version"))
      and os.listdir(r.work) == [] and os.listdir(r.tmp) == ["pc-wake-update.THEIRS"] and r.leftovers() == ["pc-wake-update.THEIRS"]
      and read(os.path.join(r.tmp, "pc-wake-update.THEIRS", "keep")) == "x")

r = Router("workopen")
r.new_release("v1.3")
os.makedirs(r.work)
os.chmod(r.work, 0o777)
snap = snapshot(r)
r.ask()
r.cron()
check("a work folder that others can write to is not used", r.version() == "v1.2" and r.status()["state"] == "failed" and os.listdir(r.work) == [])
r = Router("worklink")
r.new_release("v1.3")
os.symlink(r.etc, r.work)
r.ask()
r.cron()
check("a work folder that is a link is not used or followed", r.version() == "v1.2" and r.status()["state"] == "failed" and os.path.exists(os.path.join(r.etc, "version")))

# ================================================================ what the script may use, and its rules
text = read(SCRIPT)
check("the characters the server passes on are the ones these tests hold the status to", LUA_SET == "%w \\\",:%./%-'")
check("every status line these tests read could be passed on by the server", NOT_PASSED_ON == [])
if NOT_PASSED_ON:
    print(NOT_PASSED_ON[:3])
# and every sentence in the script, as written (with the version put in)
words = re.findall(r'(?:hard|soft|bad_release) "([^"]*)"|MSG="([^"]*)"', text)
sentences = [a or b for a, b in words]
check("the script has its sentences to look at (%d)" % len(sentences), len(sentences) > 20)
odd = [t for t in sentences if t != "$1" and not re.fullmatch(r"[A-Za-z0-9 .,:/'\-]*", re.sub(r"\$[A-Za-z]+", "v1.2", t).replace('\\"', ""))]
check("each is only letters, digits, spaces and . , : / ' -, so it reaches the page", odd == [])
if odd:
    print(odd)
code = "\n".join(l for l in text.splitlines() if not l.strip().startswith("#"))
for word in ("timeout", "stat ", "flock", "base64 ", "sha256sum -c", "--no-check-certificate", "cmp ", "find ", " dd ", "sort ", "readlink", "eval "):
    check("the script does not use '%s'" % word.strip(), word not in code)
check("the script makes nothing in /tmp (its folders are under /var/run/pc-wake/work)",
      "/tmp" not in code and "TMPD" not in code and "$$" not in code.replace('echo $$ > "$RUN/lock/pid"', ""))
check("every address in it is https (the one http address is the server on this router itself)",
      [l for l in code.splitlines() if "http://" in l and "127.0.0.1:8765" not in l] == [])
check("the script's last lines are `main \"$@\"` and `exit`, so a replaced file is never read on", text.rstrip().endswith('main "$@"\nexit'))
check("it sets its own PATH", 'PATH=${PC_WAKE_PATH:-/usr/sbin:/usr/bin:/sbin:/bin}' in text)
config = release.load_config(os.path.join(ROOT, "files", "release.json"))
check("the repository is the one in files/release.json", "REPO=" + config.repo + " " in text or "REPO=" + config.repo + "\n" in text)
caps = {n: int(v) for n, v in re.findall(r"(\S+)\) echo (\d+) ;;", text.split("cap_of() {")[1].split("\n}")[0])}
check("the sizes it allows are those of files/release.py", all(caps[n] == release.ASSETS[n] for n in ("pc-wake.lua", "pc-wake.init", "pc-wake-update", "release-keys.pub"))
      and caps["manifest"] == release.MANIFEST_MAX and caps["manifest.sig"] == release.SIG_MAX)
known = text.split('KNOWN="')[1].split('"')[0].split()
check("the names it knows are the names release.py knows", sorted(known) == sorted(release.ASSETS))

# ================================================================ the same rules as release.py: one table for both
cases = json.load(open(os.path.join(ROOT, "tests", "release_cases.json")))
r = Router("table")
probe = os.path.join(r.base, "probe")
bad = []


def sh(*args):
    return r.script(*args)


for v in cases["versions"]["valid"]:
    if sh("version-ok", v).returncode != 0:
        bad.append(("valid version refused", v))
for v in cases["versions"]["invalid"]:
    if sh("version-ok", v).returncode == 0:
        bad.append(("invalid version accepted", v))
for a, b, want in cases["versions"]["compare"]:
    got = sh("compare", a, b).stdout.strip()
    if got != str(want) or release.compare(a, b) != want:
        bad.append(("compare", a, b, got))
check("versions: the sh rules and release.py agree on every row (%d valid, %d invalid, %d comparisons)" % (
    len(cases["versions"]["valid"]), len(cases["versions"]["invalid"]), len(cases["versions"]["compare"])), not bad)
if bad:
    print(bad[:5])
bad = []
for m in cases["manifests"]:
    data = m["text"].encode("utf-8")
    write(probe, data)
    done = sh("check-manifest", probe)
    try:
        parsed = release.parse_manifest(data)
        python_ok = True
    except release.ReleaseError:
        python_ok = False
    if (done.returncode == 0) != m["ok"] or python_ok != m["ok"]:
        bad.append((m["name"], done.returncode, python_ok))
    elif python_ok:
        lines = done.stdout.splitlines()
        if lines[0] != "%s %s" % (parsed.version, parsed.date) or {l.split()[0]: l.split()[1] for l in lines[1:]} != parsed.hashes:
            bad.append((m["name"], "what was read differs"))
check("manifests: the sh rules and release.py agree on every row (%d)" % len(cases["manifests"]), not bad)
if bad:
    print(bad[:5])
bad = []
for k in cases["keysets"]:
    data = k["text"].encode("utf-8")
    write(probe, data)
    done = sh("check-keys", probe)
    try:
        keys = release.parse_keys(data)
        python_ok = True
    except release.ReleaseError:
        python_ok = False
    if (done.returncode == 0) != k["ok"] or python_ok != k["ok"]:
        bad.append((k["name"], done.returncode, python_ok))
    elif python_ok and done.stdout.split() != [key.keynum.hex() for key in keys]:
        bad.append((k["name"], "key numbers differ"))
check("key lists: the sh rules and release.py agree on every row (%d)" % len(cases["keysets"]), not bad)
if bad:
    print(bad[:5])

# signatures: the same, on a few made for the purpose
sig = sig_for(KEY_A, b"x").encode()
body = base64.b64decode(sig.split(b"\n")[1])
variants = {"good": sig, "empty": b"", "one line": sig.split(b"\n")[0] + b"\n", "no comment": sig.split(b"\n", 1)[1],
            "three lines": sig + b"x\n", "carriage return": sig.replace(b"\n", b"\r\n"), "no newline": sig.rstrip(b"\n"),
            "hashed kind": sig.replace(b"\nRW", b"\nRU"), "short": sig[:-10] + b"\n",
            "stray bits": sig.replace(sig.split(b"\n")[1][-2:-1], b"B" if sig.split(b"\n")[1][-2:-1] != b"B" else b"C"),
            "another comment": b"comment: x\n" + sig.split(b"\n")[1] + b"\n",
            "long comment": b"untrusted comment: " + b"x" * 200 + b"\n" + sig.split(b"\n")[1] + b"\n",
            "pad missing": sig.replace(b"=\n", b"A\n"), "padding inside": sig.replace(sig.split(b"\n")[1][5:6], b"=")}
bad = []
for label, data in variants.items():
    write(probe, data)
    done = sh("sig-keynum", probe)
    try:
        keynum = release.parse_signature(data)[0].hex()
    except release.ReleaseError:
        keynum = None
    if (keynum is None) != (done.returncode != 0) or (keynum and done.stdout.strip() != keynum):
        bad.append((label, keynum, done.returncode, done.stdout))
check("signatures: the sh rules and release.py agree (%d forms)" % len(variants), not bad)
if bad:
    print(bad)

# the updater's own check
done = r.script("selftest")
check("selftest passes", done.returncode == 0 and "selftest ok" in done.stdout)
check("and does not use the router's own folders", not os.path.exists(os.path.join(r.run, "update-status")) and os.listdir(r.tmp) == [])
check("an unknown command is refused", r.script("frobnicate").returncode == 2)

# a hostile program that plants links in /tmp (every guessable name, for every pid) gets nothing written through them
victim = os.path.join(r.base, "victim.txt")
write(victim, "do not touch\n")
for pid in range(1, 400):
    os.makedirs(os.path.join(r.tmp, "pc-wake-update.test.%d" % pid), exist_ok=True)
    for n in ("names", "manifest", "short", "extra", "keys", "badkeys", "sig", "badsig"):
        os.symlink(victim, os.path.join(r.tmp, "pc-wake-update.test.%d" % pid, n))
planted = os.path.join(r.base, "planted-dir")
os.makedirs(planted, mode=0o755)
os.symlink(planted, os.path.join(r.tmp, "pc-wake-update.test.link"))
done = r.script("selftest")
check("selftest does not write through links planted in /tmp", "selftest ok" in done.stdout and read(victim) == "do not touch\n"
      and oct(os.stat(planted).st_mode & 0o777) == "0o755" and os.listdir(planted) == [])
check("(and leaves nothing of its own behind)", os.listdir(r.work) == [])
folder = os.path.join(r.base, "given")
os.makedirs(folder)
done = r.script("selftest", folder)
check("selftest works inside the folder it is given, and tidies up", "selftest ok" in done.stdout and os.listdir(folder) == [])
os.symlink(planted, os.path.join(r.base, "given-link"))
done = r.script("selftest", os.path.join(r.base, "given-link"))
check("selftest refuses a link as its folder", done.returncode != 0 and os.listdir(planted) == [])
check("selftest refuses a folder that is not there", r.script("selftest", os.path.join(r.base, "nowhere")).returncode != 0)
shutil.rmtree(r.work)
os.symlink(planted, r.work)
done = r.script("selftest")
check("selftest refuses to use a work folder that is a link", done.returncode != 0 and os.listdir(planted) == [])
os.unlink(r.work)
for d in os.listdir(r.tmp):
    shutil.rmtree(os.path.join(r.tmp, d)) if not os.path.islink(os.path.join(r.tmp, d)) else os.unlink(os.path.join(r.tmp, d))

# ================================================================ the real thing, built from this checkout
build = os.path.join(work, "built")
done = subprocess.run([sys.executable, "-B", os.path.join(ROOT, "tools", "build_release.py"), build, "--allow-undated"], capture_output=True, text=True, timeout=120)
check("the real release builds", done.returncode == 0)
if done.returncode == 0:
    r = Router("real", installed="v1.0")
    manifest = read(os.path.join(build, "manifest"), "rb")
    web_tag = os.path.join(r.web, "tags", release.parse_manifest(manifest).version)
    os.makedirs(os.path.dirname(web_tag), exist_ok=True)
    shutil.copytree(build, web_tag)
    os.makedirs(os.path.join(r.web, "latest"))
    write(os.path.join(r.web, "latest", "manifest"), manifest)
    write(os.path.join(r.web, "latest", "manifest.sig"), sig_for(KEY_A, manifest))
    write(os.path.join(r.base, "keys-real.pub"), keys_text(KEY_A, KEY_B))
    check("the sh rules accept the manifest that build_release.py makes", r.script("check-manifest", os.path.join(build, "manifest")).returncode == 0)
    r.ask()
    done = r.cron()
    new = release.parse_manifest(manifest).version
    check("the real program, init script and updater are put on a pretend router (the real updater passes its own selftest)",
          done.returncode == 0 and r.version() == new and read(os.path.join(r.etc, "pc-wake.lua")) == read(os.path.join(build, "pc-wake.lua"))
          and read(os.path.join(r.etc, "pc-wake-update")) == read(SCRIPT) and read(r.init, "rb") == read(os.path.join(build, "pc-wake.init"), "rb"))
    check("the real program says which version it is, the way the health check reads it", ('local VERSION = "%s"' % new) in r.lua())
    # the real lua, if this computer has it: the program must load
    real_lua = shutil.which("lua5.1")
    if real_lua:
        check("the real program loads under lua 5.1", subprocess.run([real_lua, "-e", 'assert(loadfile(os.getenv("F")))'], capture_output=True,
                                                                      env={"F": os.path.join(build, "pc-wake.lua")}).returncode == 0)
        r2 = Router("real-lua", lua_stub=False)
        write(os.path.join(r2.bin, "lua"), '#!/bin/sh\nexec %s "$@"\n' % real_lua, 0o755)
        r2.new_release("v1.3", lua='local VERSION = "v1.3"\nlocal = =\n')
        snap = snapshot(r2)
        r2.ask()
        r2.cron()
        check("with the real lua: a program with a syntax error is refused", snapshot(r2) == snap and r2.status()["state"] == "failed")
        r2.new_release("v1.4")
        r2.ask()
        r2.cron()
        check("with the real lua: a good program goes on", r2.version() == "v1.4")
    else:
        print("skip lua5.1 is not installed (the real loadfile check is skipped; a stand-in is used)")

# ================================================================ what setup.sh does on the router (router/setup-on-router.sh)
SETUP = os.path.join(ROOT, "router", "setup-on-router.sh")
check("setup-on-router.sh is shell the router's busybox can read", subprocess.run([BUSYBOX, "sh", "-n", SETUP]).returncode == 0)
KEYS_FILE = os.path.join(ROOT, "files", "release-keys.pub")


def setup_router(name="setup", **kw):
    """A router as it is before setup.sh has put the updater on: the server's folder, an old crontab, and cron's start script."""
    r = Router(name, **kw)
    shutil.rmtree(os.path.join(r.etc, "keys"))
    for n in ("release-keys.pub", "version", "pc-wake-update"):
        os.remove(os.path.join(r.etc, n))
    r.crontab = os.path.join(r.root, "etc", "crontabs", "root")
    r.cron_init = os.path.join(r.root, "etc", "init.d", "cron")
    write(r.cron_init, '#!/bin/sh\necho "cron $1 crontab:$(cat "%s" 2>/dev/null | wc -l)" >> "%s/cron.log"\n' % (r.crontab, r.fake), 0o755)
    return r


def put_setup_files(r, updater=None, keys=None):
    write(os.path.join(r.etc, "pc-wake-update.setup"), updater if updater is not None else read(SCRIPT), 0o644)
    write(os.path.join(r.etc, "release-keys.pub.setup"), keys if keys is not None else keys_text(KEY_A, KEY_B))


def run_setup(r, version="v1.2", stage=True, **kw):
    if stage:
        put_setup_files(r, **kw)
    env = {"PC_WAKE_ROOT": r.root, "PC_WAKE_PATH": r.bin, "FAKE": r.fake}
    return subprocess.run([BUSYBOX, "sh", SETUP, version], env=env, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)


LINE = "* * * * * /etc/pc-wake/pc-wake-update\n"
r = setup_router("setup-fresh")
done = run_setup(r)
check("setup on a fresh router: the updater, the keys, the version and cron's line are put on", done.returncode == 0
      and read(os.path.join(r.etc, "pc-wake-update")) == read(SCRIPT) and stat.S_IMODE(os.stat(os.path.join(r.etc, "pc-wake-update")).st_mode) == 0o755
      and sorted(os.listdir(os.path.join(r.etc, "keys"))) == [KEY_A["keynum"].hex(), KEY_B["keynum"].hex()]
      and read(os.path.join(r.etc, "release-keys.pub")) == keys_text(KEY_A, KEY_B) and r.version() == "v1.2" and read(r.crontab) == LINE)
check("the crontab is root's alone (600), and what was staged is gone", stat.S_IMODE(os.stat(r.crontab).st_mode) == 0o600
      and sorted(os.listdir(r.etc)) == ["keys", "pc-wake-update", "pc-wake.lua", "release-keys.pub", "site.lua", "version"] and r.leftovers() == [])
check("cron is enabled and started, last, after the line is in the crontab", read(os.path.join(r.fake, "cron.log")).splitlines() == ["cron enable crontab:1", "cron start crontab:1"])
r.new_release("v1.3")
r.ask()
done = r.cron()
check("and the updater that was put on works: asked, it installs a signed release", done.returncode == 0 and r.version() == "v1.3")

before = read(r.crontab)
inode = os.stat(r.crontab).st_ino
done = run_setup(r, version="v1.3")
check("setup again changes nothing in the crontab (one line, same file, nothing written)", done.returncode == 0 and read(r.crontab) == before == LINE
      and os.stat(r.crontab).st_ino == inode)
check("(and nothing is left over)", sorted(os.listdir(r.etc)) == ["keys", "pc-wake-update", "pc-wake-update.bak", "pc-wake.init.bak", "pc-wake.lua", "pc-wake.lua.bak",
                                                                     "release-keys.pub", "site.lua", "version"])

for label, old, want in (("with no newline at the end", "0 3 * * * /bin/true", "0 3 * * * /bin/true\n" + LINE),
                         ("with other lines, and a newline at the end", "0 3 * * * /bin/true\n# a comment\n", "0 3 * * * /bin/true\n# a comment\n" + LINE),
                         ("with an older line of ours (every ten minutes)", "*/10 * * * * /etc/pc-wake/pc-wake-update\n0 3 * * * /bin/true\n", "0 3 * * * /bin/true\n" + LINE),
                         ("with our line twice", LINE + "0 4 * * * /bin/true\n" + LINE, "0 4 * * * /bin/true\n" + LINE),
                         ("with our line already there and no newline", LINE.rstrip("\n"), LINE),
                         ("empty", "", LINE)):
    r = setup_router("setup-cron")
    write(r.crontab, old, 0o644)
    done = run_setup(r)
    again = run_setup(r)
    check("the crontab %s: our line once, the rest kept, newline at the end, 600; and again changes nothing" % label,
          done.returncode == 0 and read(r.crontab) == want and again.returncode == 0 and read(r.crontab) == want
          and stat.S_IMODE(os.stat(r.crontab).st_mode) == 0o600)

r = setup_router("setup-reset")
write(os.path.join(r.etc, "failed_version"), "v1.9\n")
write(os.path.join(r.run, "available"), "v1.9\n")
write(os.path.join(r.run, "stamp"), "5\n")
write(os.path.join(r.run, "update-status"), "{}\n")
write(os.path.join(r.run, "want"), "%d\n" % NOW)
done = run_setup(r)
check("a person setting up again is a retry: the failed version and the old notes are forgotten, a request that is waiting is not",
      done.returncode == 0 and not any(os.path.exists(os.path.join(d, n)) for d, n in ((r.etc, "failed_version"), (r.run, "available"), (r.run, "stamp"), (r.run, "update-status")))
      and os.path.exists(os.path.join(r.run, "want")))

for label, kw, version in (("an updater that does not read", {"updater": "if then\n"}, "v1.2"),
                           ("an updater that fails its own check", {"updater": '#!/bin/sh\nexit 1\n'}, "v1.2"),
                           ("keys that are not a key list", {"keys": "hello\n"}, "v1.2"),
                           ("three keys and one more", {"keys": keys_text(KEY_A, KEY_B, KEY_C, EVIL)}, "v1.2"),
                           ("a version that is not one", {}, "1.2"),
                           ("a version with something after it", {}, "v1.2; touch /tmp/pwned"),
                           ("a version with a newline", {}, "v1.2\nv9"),
                           ("a version with no number", {}, "v")):
    r = setup_router("setup-bad")
    write(r.crontab, "0 3 * * * /bin/true\n")
    before = {n: read(os.path.join(r.etc, n), "rb") for n in os.listdir(r.etc) if os.path.isfile(os.path.join(r.etc, n))}
    done = run_setup(r, version=version, **kw)
    check("setup with %s: refused with a message, nothing replaced, no cron line, no version" % label,
          done.returncode != 0 and done.stderr.strip() != "" and read(r.crontab) == "0 3 * * * /bin/true\n" and not os.path.exists(os.path.join(r.etc, "version"))
          and not os.path.exists(os.path.join(r.etc, "pc-wake-update")) and not os.path.exists(os.path.join(r.etc, "keys")) and not os.path.exists(os.path.join(r.fake, "cron.log"))
          and all(read(os.path.join(r.etc, n), "rb") == data for n, data in before.items() if not n.endswith(".setup")))
r = setup_router("setup-nofiles")
done = run_setup(r, stage=False)
check("setup with nothing staged is refused", done.returncode != 0 and not os.path.exists(r.crontab))
r = setup_router("setup-nocron")
os.remove(r.cron_init)
done = run_setup(r)
check("a router with no cron is told so, after the rest is done", done.returncode != 0 and "no cron" in done.stderr and r.version() == "v1.2")
r = setup_router("setup-cronfails")
write(r.cron_init, "#!/bin/sh\nexit 1\n", 0o755)
check("cron that will not start is reported", run_setup(r).returncode != 0)

# ================================================================ GitHub cannot be reached: the copy the PC brought along
PUSHED = ("manifest", "manifest.sig", "pc-wake.lua", "pc-wake.init", "pc-wake-update", "release-keys.pub")


def push(r, rel, names=PUSHED, **changed):
    """What the server keeps when the PC posts the release's files to /release/NAME."""
    files = {"manifest": read(os.path.join(rel.web, "latest", "manifest"), "rb"),
             "manifest.sig": read(os.path.join(rel.web, "latest", "manifest.sig"), "rb")}
    files.update(rel.files)
    files.update(changed)
    for n in names:
        write(os.path.join(r.req, n), files[n])


def pushed_left(r):
    return [n for n in os.listdir(r.req) if n != "check"]


r = Router("pc-copy")
rel = r.new_release("v1.3")
write(os.path.join(r.fake, "github_down"), "")
done = r.cron()
check("GitHub cannot be reached and nobody asked: the daily look says so", r.status()["state"] == "later" and r.version() == "v1.2")
push(r, rel)
r.at(NOW + 2 * DAY)
r.cron()
check("files the PC left there are not used in a run it did not ask for (the daily look)",
      r.version() == "v1.2" and "Could not reach GitHub" in r.status()["message"] and sorted(pushed_left(r)) == sorted(PUSHED))
r.ask()
r.forget_urls()
done = r.cron()
s = r.status()
check("when the PC asks, a router that cannot reach GitHub installs from the copy the PC brought along",
      done.returncode == 0 and r.version() == "v1.3" and 'VERSION = "v1.3"' in r.lua() and s["state"] == "installed"
      and "copy the PC brought along" in s["message"])
check("it still tried GitHub first", r.urls()[0].startswith("https://github.com/"))
check("and still checked the signature against its own keys", "-P " + r.etc + "/keys" in read(os.path.join(r.fake, "usign.log")))
check("nothing the PC brought is left, and no work folder", pushed_left(r) == [] and r.leftovers() == [])
check("the status line can be shown on the page", PASSED_ON.match(read(os.path.join(r.run, "update-status")).rstrip("\n")) is not None)

r = Router("pc-copy-gh-ok")
rel = r.new_release("v1.3")
push(r, rel, **{"pc-wake.lua": 'local VERSION = "v1.3"\n-- something else\n'})
r.ask()
r.cron()
check("GitHub works: what the PC brought is not looked at (a wrong copy there changes nothing), and is removed",
      r.version() == "v1.3" and "something else" not in r.lua() and pushed_left(r) == [])

r = Router("pc-copy-half")
rel = r.new_release("v1.3")
os.remove(os.path.join(r.web, "tags", "v1.3", "pc-wake.init"))
push(r, rel, names=("pc-wake.init",))
r.ask()
r.cron()
check("a file GitHub would not give is taken from the PC's copy, against GitHub's signed list", r.version() == "v1.3")


def refused(label, *setup, gone=True, **push_kw):
    r = Router("pc-copy-bad")
    rel = r.new_release("v1.3")
    write(os.path.join(r.fake, "github_down"), "")
    for step in setup:
        step(r, rel)
    before = snapshot(r)
    if push_kw is not None:
        push(r, rel, **push_kw)
    r.ask()
    done = r.cron()
    check("the PC's copy is refused: " + label, snapshot(r) == before and r.status()["state"] != "installed"
          and (not gone or pushed_left(r) == []) and r.leftovers() == [])
    return r, done


refused("signed with a key the router does not trust",
        lambda r, rel: setattr(rel, "signer", EVIL) or rel.publish())
refused("a file that does not match the signed list", **{"pc-wake.lua": 'local VERSION = "v1.3"\nos.execute("evil")\n'})
refused("an older release than the router has", lambda r, rel: write(os.path.join(r.etc, "version"), "v1.4\n"))
refused("the release the router already has", lambda r, rel: write(os.path.join(r.etc, "version"), "v1.3\n"))
refused("one the router refused before", lambda r, rel: write(os.path.join(r.etc, "failed_version"), "v1.3\n"))
refused("a signature without its list", names=("manifest.sig", "pc-wake.lua", "pc-wake.init", "pc-wake-update", "release-keys.pub"))
r, _ = refused("a list bigger than it may be", **{"manifest": b"x" * 20000})
check("... refused for its size, before it is read", "manifest is not a plain file of at most 16384 bytes" in read(os.path.join(r.fake, "log")))
target = os.path.join(work, "outside-manifest")


def plant_link(r, rel):
    write(target, read(os.path.join(rel.web, "latest", "manifest"), "rb"))
    os.symlink(target, os.path.join(r.req, "manifest"))


r, _ = refused("a link where the list should be", plant_link,
               names=("manifest.sig", "pc-wake.lua", "pc-wake.init", "pc-wake-update", "release-keys.pub"))
check("... and what the link pointed at is untouched", os.path.exists(target))


def plant_fifo(r, rel):
    os.mkfifo(os.path.join(r.req, "manifest"))


refused("a pipe where the list should be (never waited on)", plant_fifo,
        names=("manifest.sig", "pc-wake.lua", "pc-wake.init", "pc-wake-update", "release-keys.pub"))


def plant_dir(r, rel):
    os.makedirs(os.path.join(r.req, "manifest", "x"))


refused("a folder where the list should be", plant_dir, gone=False,
        names=("manifest.sig", "pc-wake.lua", "pc-wake.init", "pc-wake-update", "release-keys.pub"))
names_server = dict(re.findall(r'\["([\w.-]+)"\] = (\d+)', re.search(r"local PUSHED = \{(.*?)\}", read(os.path.join(ROOT, "router", "pc-wake.lua")), re.S).group(1)))
names_updater = re.search(r'^PUSHED="([^"]*)"', read(SCRIPT), re.M).group(1).split()
caps = {n: subprocess.run([BUSYBOX, "sh", "-c", ". /dev/stdin; cap_of " + n], input=re.search(r"^cap_of\(\) \{.*?^\}", read(SCRIPT), re.S | re.M).group(0),
                          capture_output=True, text=True).stdout.strip() for n in names_updater}
check("the server takes the same files the updater looks for, with the same caps",
      sorted(names_server) == sorted(names_updater) == sorted(PUSHED) and all(names_server[n] == caps[n] for n in PUSHED))

# ================================================================ the init script makes the two folders
init_text = read(os.path.join(ROOT, "router", "pc-wake.init"))
temp = os.path.join(work, "init")
os.makedirs(os.path.join(temp, "bin"))
log = os.path.join(temp, "log")
for name in ("chown", "chmod", "mkdir", "rm"):
    write(os.path.join(temp, "bin", name), '#!/bin/sh\necho "%s $*" >> "%s"\nexec /bin/%s "$@"\n' % (name, log, name), 0o755)
patched = init_text.replace("/var/run/pc-wake", os.path.join(temp, "run"))
check("the init script names the folder in one place", init_text.count("/var/run/pc-wake") >= 1)
harness = ('USE_PROCD=1\nprocd_open_instance() { :; }\nprocd_set_param() { :; }\nprocd_close_instance() { :; }\n' + patched.split("\n", 1)[1]
           + "\nstart_service\n")
done = subprocess.run(["/bin/sh", "-c", harness], env={"PATH": os.path.join(temp, "bin") + ":/usr/bin:/bin"}, capture_output=True, text=True)
calls = read(log).splitlines() if os.path.exists(log) else []
check("the init script runs", done.returncode == 0)
check("the folder is root's (755) and the req folder inside it is nobody's", os.path.isdir(os.path.join(temp, "run", "req"))
      and any(c.startswith("chown root:root ") and c.endswith(os.path.join(temp, "run")) for c in calls)
      and any(c.startswith("chown nobody:nogroup ") and c.endswith(os.path.join(temp, "run", "req")) for c in calls))
check("the folders are made before the server is started (the order in the script)", init_text.index("req") < init_text.index("procd_open_instance"))

shutil.rmtree(work, ignore_errors=True)
print("failures:", fails)
sys.exit(bool(fails))
