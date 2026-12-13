#!/usr/bin/env python3
"""Run:  python3 -B tests/test_report.py
files/report.py on an extra computer: versions in folders, the `current` link, looking for an update, key rotation,
the move from the old flat layout, and what happens when a run is cut off. GitHub is a dictionary of files (a fake with
the project's real URLs), every key is a throwaway made here, HOME is a temporary folder, and nothing outside it is written.
Needs python3-cryptography (or OpenSSL 3) for release.py to check signatures."""
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
work = tempfile.mkdtemp(prefix="pc-report-")
os.environ["HOME"] = work  # report.py works out its folders from this when it is imported
sys.path.insert(0, os.path.join(ROOT, "files"))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import release  # noqa: E402
import release_key  # noqa: E402
import report  # noqa: E402
import sign  # noqa: E402

fails = 0
PYTHON = sys.executable


def check(name, ok):
    global fails
    fails += not ok
    print("ok  " if ok else "FAIL", name)


def new_key():
    keynum = os.urandom(8)
    secret = release_key.secret_file(os.urandom(32), keynum)
    private, _ = release_key.load_secret(secret)
    return secret, release_key.public_file(private, keynum), keynum, private


KEY, KEY2, STRANGER = new_key(), new_key(), new_key()
KEYS_A = KEY[1].encode()                     # what the first versions trust
KEYS_AB = KEY[1].encode() + KEY2[1].encode()  # the key set of a later release
KEYS_B = KEY2[1].encode()


def source(version_note, keys=KEYS_A, report_py=None):
    """The five files of a version, as bytes. They are the real programs, with a line added so that versions differ."""
    files = {}
    for name in report.FILES:
        with open(os.path.join(ROOT, "files", name), "rb") as f:
            files[name] = f.read()
    files["release-keys.pub"] = keys
    files["report.py"] = report_py if report_py is not None else files["report.py"] + ("\n# %s\n" % version_note).encode()
    return files


def make_release(version, files=None, key=KEY, date="2026-12-12", tweak=None):
    """{name: bytes} of a signed release: every file the manifest must name, the manifest and manifest.sig."""
    made = {name: ("sample " + name).encode() for name in release.ASSETS}
    made.update(files if files is not None else source(version))
    if tweak:
        made.update(tweak)
    manifest = ("pc-control %s\nreleased %s\n" % (version, date)
                + "".join("%s  %s\n" % (hashlib.sha256(made[n]).hexdigest(), n) for n in sorted(release.ASSETS))).encode()
    made["manifest"] = manifest
    made["manifest.sig"] = sign.signature_file(key[3], key[2], manifest).encode()
    return made


class Github:
    """What `get(url, cap)` answers, and a record of every request."""

    def __init__(self):
        self.config = release.Config("kkijpin-eng/pc-control-kit", ("github.com", ".githubusercontent.com"))
        self.releases, self.latest, self.asked, self.error, self.mangle = {}, None, [], None, None

    def publish(self, version, **kw):
        self.releases[version] = make_release(version, **kw)
        self.latest = version

    def get(self, url, cap):
        self.asked.append(url)
        if self.error:
            raise self.error
        for name in ("manifest", "manifest.sig"):
            if url == release.manifest_url(self.config, name):
                data = self.releases[self.latest][name]
                return self.mangle(name, data) if self.mangle else data
        for version, made in self.releases.items():
            for name in release.ASSETS:
                if url == release.asset_url(self.config, version, name) and name in made:
                    data = made[name]
                    if len(data) > cap:
                        raise release.ReleaseError("The download is larger than it should be")
                    return self.mangle(name, data) if self.mangle else data
        raise release.ReleaseError("GitHub answered 404", soft=True)


def fresh_home(label, version="v1.2", keys=KEYS_A):
    """A new HOME with `version` installed the way setup installs it. Returns the folder; report.AUX_DIR points into it."""
    home = os.path.join(work, label)
    os.makedirs(home)
    report.AUX_DIR = os.path.join(home, ".local", "share", "pc-control")
    src = os.path.join(home, "kit-files")
    os.makedirs(src)
    for name, data in source("installed " + version, keys).items():
        with open(os.path.join(src, name), "wb") as f:
            f.write(data)
    os.makedirs(report.AUX_DIR, mode=0o700)
    report.install_here(src, version)
    return home


def run(*args, home=None):
    env = {"PATH": "/usr/bin:/bin", "HOME": home or work}
    return subprocess.run([PYTHON, "-I", "-B"] + list(args), capture_output=True, text=True, env=env, timeout=120, stdin=subprocess.DEVNULL)


def folders():
    return sorted(n for n in os.listdir(report.AUX_DIR) if report.FOLDER.fullmatch(n))


def now_of(n):
    return 1_800_000_000 + n


def current():
    return os.readlink(os.path.join(report.AUX_DIR, "current"))


def files_of(name):
    folder = os.path.join(report.AUX_DIR, name)
    return {n: open(os.path.join(folder, n), "rb").read() for n in sorted(os.listdir(folder))}


def kinds(call, *args, **kw):
    try:
        call(*args, **kw)
    except report.Refused as e:
        return "refused soft" if e.soft else "refused"
    except (OSError, ValueError) as e:
        return type(e).__name__
    return None


# ---------------------------------------------------------------- installing a version from a checkout
home = fresh_home("one")
A = report.AUX_DIR
check("a version gets a folder of its own, and `current` points to it", folders() == ["v1.2"] and current() == "v1.2"
      and os.path.isdir(os.path.join(A, "current")))
check("the folder holds the five files and VERSION, and nothing else (no byte-code)",
      sorted(os.listdir(os.path.join(A, "v1.2"))) == sorted(report.FILES + ("VERSION",)))
check("VERSION says which", open(os.path.join(A, "v1.2", "VERSION")).read() == "v1.2\n")
check("files are readable only for writing by their owner, folders closed to others",
      all(stat.S_IMODE(os.stat(os.path.join(A, "v1.2", n)).st_mode) == 0o644 for n in os.listdir(os.path.join(A, "v1.2")))
      and stat.S_IMODE(os.stat(os.path.join(A, "v1.2")).st_mode) == 0o700)
check("the link is relative, so the folder can move", os.readlink(os.path.join(A, "current")) == "v1.2")
done = run(os.path.join(A, "current", "report.py"), "selftest", home=home)
check("what the timer runs (python3 -I current/report.py) works through the link", done.returncode == 0 and done.stdout.strip() == "ok v1.2")
check("and stays clean: it wrote no byte-code there", not os.path.exists(os.path.join(A, "v1.2", "__pycache__")))
check("the program knows which version it is", report.version_in(os.path.join(A, "current")) == "v1.2")

# the same version again: nothing new; other contents of the same version: another folder
src_now = {n: open(os.path.join(home, "kit-files", n), "rb").read() for n in report.FILES}
check("the same version, the same files: no new folder", report.put_version("v1.2", src_now) == "v1.2" and folders() == ["v1.2"])
changed = dict(src_now, **{"report.py": src_now["report.py"] + b"\n# edited\n"})
check("the same version with other files gets a folder of its own", report.put_version("v1.2", changed) == "v1.2-2" and current() == "v1.2-2"
      and folders() == ["v1.2", "v1.2-2"])
check("and the one before it is kept", report.put_version("v1.2", src_now) == "v1.2" and current() == "v1.2" and folders() == ["v1.2", "v1.2-2"])
check("putting the same one in twice does not remove the fallback", report.put_version("v1.2", src_now) == "v1.2" and folders() == ["v1.2", "v1.2-2"])

# what is refused on install
home = fresh_home("refusals")
A = report.AUX_DIR
good_src = os.path.join(home, "kit-files")
before = (folders(), current())
check("a missing file is refused", kinds(report.install_here, os.path.join(home, "nothing"), "v1.2") == "FileNotFoundError" and (folders(), current()) == before)
os.remove(os.path.join(good_src, "stats.py"))
os.symlink("/etc/hostname", os.path.join(good_src, "stats.py"))
check("a link in place of a file is refused", kinds(report.install_here, good_src, "v1.2") == "OSError" and (folders(), current()) == before)
os.remove(os.path.join(good_src, "stats.py"))
open(os.path.join(good_src, "stats.py"), "wb").write(source("x")["stats.py"])
check("a version that is not a version is refused", all(kinds(report.put_version, v, src_now) == "refused" for v in
      ("1.2", "v1.2.3.4", "v1/../x", "", "v1.2\n", "V1.2")) and (folders(), current()) == before)
check("a version without all five files, or with another file, is refused", kinds(report.put_version, "v1.3", {"report.py": b""}) == "refused"
      and kinds(report.put_version, "v1.3", dict(src_now, **{"evil.py": b""})) == "refused" and (folders(), current()) == before)
broken = dict(src_now, **{"report.py": b"def (:\n"})
check("a version whose report.py does not even load is refused before anything moves", kinds(report.put_version, "v1.3", broken) == "refused"
      and (folders(), current()) == before and not [n for n in os.listdir(A) if n.startswith(".new-")])
check("so are one with bad release.json, bad keys, or no stats module", all(kinds(report.put_version, "v1.3", dict(src_now, **{n: d})) == "refused"
      for n, d in (("release.json", b"{}"), ("release-keys.pub", b"junk\n"), ("release-keys.pub", b""), ("stats.py", b"raise SystemExit(3)\n"),
                   ("release.py", b"x = (\n"))) and (folders(), current()) == before)
check("the command line refuses a version that is not one, and extra words", all(run(os.path.join(ROOT, "files", "report.py"), "install", good_src, v, home=home).returncode != 0
      for v in ("1.2", "v1.2;x", "")) and run(os.path.join(ROOT, "files", "report.py"), "install", good_src, home=home).returncode != 0 and (folders(), current()) == before)
done = run(os.path.join(ROOT, "files", "report.py"), "install", good_src, "v1.4", home=home)
check("the command line installs (what setup.sh runs)", done.returncode == 0 and "v1.4" in done.stdout and current() == "v1.4" and folders() == ["v1.2", "v1.4"])
shutil.rmtree(os.path.join(A, "current")) if os.path.isdir(os.path.join(A, "current")) and not os.path.islink(os.path.join(A, "current")) else os.remove(os.path.join(A, "current"))
os.mkdir(os.path.join(A, "current"))
check("`current` that is a real folder is left alone", kinds(report.put_version, "v1.5", src_now) == "refused" and os.path.isdir(os.path.join(A, "current"))
      and not os.path.islink(os.path.join(A, "current")))

# ---------------------------------------------------------------- looking for an update
home = fresh_home("update")
A = report.AUX_DIR
hub = Github()
hub.publish("v1.2", files=source("installed v1.2"))
said = report.update(hub.get, now_of(0))
check("a computer that is up to date says so, and fetches only the manifest and its signature",
      said == "Up to date (v1.2)." and [u.rsplit("/", 1)[1] for u in hub.asked] == ["manifest", "manifest.sig"] and "latest/download" in hub.asked[0])
state = json.load(open(os.path.join(A, "update.json")))
check("what it found is recorded (private to the user)", state["result"] == "ok" and state["checked"] == now_of(0)
      and stat.S_IMODE(os.stat(os.path.join(A, "update.json")).st_mode) == 0o600)
hub.asked.clear()
check("it does not look again within a day", report.update(hub.get, now_of(23 * 3600)) is None and hub.asked == [])
check("it looks again after a day", report.update(hub.get, now_of(24 * 3600)) == "Up to date (v1.2)." and len(hub.asked) == 2)
check("a clock set back does not stop it for ever", report.update(hub.get, now_of(0)) == "Up to date (v1.2).")
hub.asked.clear()
check("`report.py update` looks now, whatever the last look found", report.update(hub.get, now_of(60), force=True) == "Up to date (v1.2)." and len(hub.asked) == 2)
hub.asked.clear()

t = now_of(100 * 24 * 3600)
hub.publish("v1.3")
said = report.update(hub.get, t)
asked = [u.rsplit("/", 1)[1] for u in hub.asked]
check("a newer release is installed", said == "Updated from v1.2 to v1.3." and current() == "v1.3" and folders() == ["v1.2", "v1.3"])
check("only the manifest and signature come from `latest`; the files come from the release's own tag, every one hash-checked",
      asked[:2] == ["manifest", "manifest.sig"] and sorted(asked[2:]) == sorted(report.FILES)
      and all("/releases/download/v1.3/" in u for u in hub.asked[2:]) and all("latest" not in u for u in hub.asked[2:]))
check("the new folder holds exactly the released files and the version",
      all(files_of("v1.3")[n] == hub.releases["v1.3"][n] for n in report.FILES) and files_of("v1.3")["VERSION"] == b"v1.3\n")
check("the old version is kept to go back to, untouched", files_of("v1.2")["report.py"] == source("installed v1.2")["report.py"])
done = run(os.path.join(A, "current", "report.py"), "selftest", home=home)
check("the new version runs", done.returncode == 0 and done.stdout.strip() == "ok v1.3")
check("the result is recorded; a new look waits a day", json.load(open(os.path.join(A, "update.json")))["message"] == said
      and report.update(hub.get, t + 3600) is None)

hub.publish("v1.4")
check("the next release keeps the one in use and the one before it, and removes the older", report.update(hub.get, t + 2 * 24 * 3600) == "Updated from v1.3 to v1.4."
      and folders() == ["v1.3", "v1.4"] and current() == "v1.4")
check("nothing is left half done", [n for n in os.listdir(A) if n.startswith((".new-", ".link-", ".state-"))] == [])

# ---------------------------------------------------------------- what is refused
def attempt(label, publish, expect, soft, minutes=0, untouched=True):
    """A fresh computer at v1.2 and a release that is wrong in one way: nothing changes, and it is recorded as `later` or `refused`."""
    fresh_home(label)
    h = Github()
    h.publish("v1.2", files=source("installed v1.2"))
    publish(h)
    got = report.update(h.get, now_of(0))
    state = json.load(open(os.path.join(report.AUX_DIR, "update.json")))
    ok = (expect in (got or "") and state["result"] == ("later" if soft else "refused") and current() == "v1.2" and folders() == ["v1.2"]
          and not [n for n in os.listdir(report.AUX_DIR) if n.startswith(".new-")]
          and files_of("v1.2")["report.py"] == source("installed v1.2")["report.py"])
    check(label, ok)
    if not ok:
        print("   said:", got)
    return h


def sub_publish(version, **kw):
    return lambda h: h.publish(version, **kw)


attempt("a release signed by a key nobody here trusts is not installed", sub_publish("v1.3", key=STRANGER), "signed with a key", True)
attempt("a release signed by another trusted key is not installed if this computer does not trust it", sub_publish("v1.3", key=KEY2), "signed with a key", True)


def flipped(which, after):
    """The byte `after` places into the file (after the first line, for the signature) is changed to another valid one."""
    def hook(h):
        h.publish("v1.3")

        def mangle(name, data):
            if name != which:
                return data
            at = (data.index(b"\n") + 1 if which == "manifest.sig" else 0) + after
            return data[:at] + (b"B" if data[at:at + 1] == b"A" else b"A") + data[at + 1:]
        h.mangle = mangle
    return hook


attempt("a flipped byte in the manifest is not installed", flipped("manifest", 20), "does not match", True)
attempt("a flipped byte in the signature is not installed", flipped("manifest.sig", 60), "does not match", True)
attempt("a flipped byte in the signature's key number is not trusted", flipped("manifest.sig", 6), "signed with a key", True)
attempt("a flipped byte in a file leaves the version alone", lambda h: (h.publish("v1.3"), setattr(h, "mangle", lambda n, d: d + b" " if n == "stats.py" else d)), "did not match", True)
fresh_home("older")
h = Github(); h.publish("v1.1")
said = report.update(h.get, now_of(0))
check("an older release is not installed (no downgrade)", said == "Up to date (v1.2)." and current() == "v1.2" and folders() == ["v1.2"] and len(h.asked) == 2)
fresh_home("equal")
h = Github(); h.publish("v1.2", files=source("someone else's v1.2"))
said = report.update(h.get, now_of(0))
check("a release of the same version is not installed either", said == "Up to date (v1.2)." and current() == "v1.2" and folders() == ["v1.2"] and len(h.asked) == 2)
fresh_home("v1.2.1")
h = Github(); h.publish("v1.2.1")
check("v1.2.1 is newer than v1.2", report.update(h.get, now_of(0)) == "Updated from v1.2 to v1.2.1." and current() == "v1.2.1")
fresh_home("v1.10")
report.put_version("v1.9", {n: open(os.path.join(ROOT, "files", n), "rb").read() if n != "release-keys.pub" else KEYS_A for n in report.FILES})
h = Github(); h.publish("v1.10")
check("v1.10 is newer than v1.9 (numbers, not text)", report.update(h.get, now_of(0)) == "Updated from v1.9 to v1.10." and current() == "v1.10")

attempt("a file the manifest does not know makes the whole release refused", lambda h: (h.publish("v1.3"), h.releases["v1.3"].update({"manifest": h.releases["v1.3"]["manifest"] + b"0" * 64 + b"  evil\n"}),
        h.releases["v1.3"].update({"manifest.sig": sign.signature_file(KEY[3], KEY[2], h.releases["v1.3"]["manifest"]).encode()})), "An update was refused", False)
attempt("a name with a slash in the manifest is refused", lambda h: (h.publish("v1.3"), h.releases["v1.3"].update({"manifest": h.releases["v1.3"]["manifest"].replace(b"  stats.py", b"  ../stats.py")}),
        h.releases["v1.3"].update({"manifest.sig": sign.signature_file(KEY[3], KEY[2], h.releases["v1.3"]["manifest"]).encode()})), "An update was refused", False)
big = source("big")
big["stats.py"] = b"#" * (release.ASSETS["stats.py"] + 1)
attempt("a file larger than its cap is refused", sub_publish("v1.3", files=big), "larger than it should be", False)
attempt("a file that is not what the signed manifest says is not installed", lambda h: (h.publish("v1.3"), h.releases["v1.3"].update({"report.py": h.releases["v1.3"]["report.py"] + b"#"})), "did not match", True)
attempt("a release whose report.py does not load is not switched to", sub_publish("v1.3", files=source("x", report_py=b"def (:\n")), "did not pass its own check", False)
attempt("a release with an unusable list of keys is refused", sub_publish("v1.3", files=source("x", keys=b"not keys\n")), "An update was refused", False)
attempt("a release with four keys is refused", sub_publish("v1.3", files=source("x", keys=KEYS_AB + new_key()[1].encode() + new_key()[1].encode())), "An update was refused", False)
attempt("a release with a bad release.json is not switched to", lambda h: h.publish("v1.3", tweak={"release.json": b'{"repo": "x"}'}), "did not pass its own check", False)
attempt("a file that is not published yet (404) is `try later`", lambda h: (h.publish("v1.3"), h.releases["v1.3"].pop("stats.py")), "GitHub answered 404", True)

fresh_home("net")
h = Github(); h.publish("v1.3"); h.error = release.ReleaseError("Could not reach GitHub", soft=True)
said = report.update(h.get, now_of(0))
check("no network is `try later`, and nothing changes", "tried again in an hour" in said and current() == "v1.2"
      and json.load(open(os.path.join(report.AUX_DIR, "update.json")))["result"] == "later")
check("a try that could not finish is repeated after an hour, not a day", report.update(h.get, now_of(1800)) is None and report.update(h.get, now_of(3600)) is not None)
h.error = None
check("and it recovers", report.update(h.get, now_of(7300)) == "Updated from v1.2 to v1.3." and current() == "v1.3")
fresh_home("oserr")
h = Github(); h.publish("v1.3")
real_put = report.put_version
def disk_full(*a, **k): raise OSError(28, "No space left on device")
report.put_version = disk_full
said = report.update(h.get, now_of(0))
report.put_version = real_put
check("a full disk is `try later`, not a failure", "tried again in an hour" in said and current() == "v1.2" and
      json.load(open(os.path.join(report.AUX_DIR, "update.json")))["result"] == "later")

# damaged records of earlier looks
fresh_home("state")
for text in (b"{", b"[]", b'{"checked": "now"}', b'{"checked": true}', b'{"checked": 1e99}', b"\xff\xfe", b"x" * 10000):
    open(os.path.join(report.AUX_DIR, "update.json"), "wb").write(text)
    h = Github(); h.publish("v1.2", files=source("installed v1.2"))
    if report.update(h.get, now_of(0)) != "Up to date (v1.2).":
        check("a damaged record (%r) is ignored" % text[:10], False)
        break
else:
    check("a damaged or odd record of the last look is ignored, and it looks", True)
os.remove(os.path.join(report.AUX_DIR, "update.json"))
os.mkfifo(os.path.join(report.AUX_DIR, "update.json"))
check("a pipe in place of that record is not read (it would wait for ever)", report.read_state() == {})
os.remove(os.path.join(report.AUX_DIR, "update.json"))

# a computer that cannot check a signature never accepts anything
fresh_home("nocheck")
h = Github(); h.publish("v1.3")
real_checker = release.checker
def nobody(*a, **k): raise release.ReleaseError("This computer cannot check a release's signature: install python3-cryptography")
release.checker = nobody
said = report.update(h.get, now_of(0))
release.checker = real_checker
check("with no way to check a signature nothing is fetched or installed", "An update was refused" in said and h.asked == [] and current() == "v1.2")

# ---------------------------------------------------------------- keys change
# v1.3 adds a second key to the set (signed by the first); v1.4 is signed by the second key alone
fresh_home("rotate")
h = Github()
h.publish("v1.3", files=source("v1.3", KEYS_AB))
said = report.update(h.get, now_of(0))
check("a release that carries a changed key set installs it with the version", "with a new set of release keys" in said
      and files_of("v1.3")["release-keys.pub"] == KEYS_AB and files_of("v1.2")["release-keys.pub"] == KEYS_A)
h.publish("v1.4", files=source("v1.4", KEYS_B), key=KEY2)
said = report.update(h.get, now_of(2 * 24 * 3600))
check("then a release signed with the new key is accepted", said.startswith("Updated from v1.3 to v1.4") and current() == "v1.4"
      and files_of("v1.4")["release-keys.pub"] == KEYS_B)
h.publish("v1.5", files=source("v1.5", KEYS_B), key=KEY)
said = report.update(h.get, now_of(4 * 24 * 3600))
check("and one signed with the key that was dropped is not", "signed with a key" in said and current() == "v1.4")
fresh_home("rotate-bad")
h = Github()
h.publish("v1.3", files=source("v1.3", KEYS_B), key=STRANGER)
check("a key set cannot come in with a release signed by nobody trusted", "signed with a key" in report.update(h.get, now_of(0)) and files_of("v1.2")["release-keys.pub"] == KEYS_A
      and current() == "v1.2")
fresh_home("rotate-same")
h = Github(); h.publish("v1.3", files=source("v1.3", KEYS_A))
check("an unchanged key set is not reported as a change", report.update(h.get, now_of(0)) == "Updated from v1.2 to v1.3.")

# ---------------------------------------------------------------- the move from the old flat layout
home = os.path.join(work, "flat")
os.makedirs(home)
report.AUX_DIR = os.path.join(home, ".local", "share", "pc-control")
A = report.AUX_DIR
os.makedirs(A, mode=0o700)  # (the program run below finds this folder from HOME)
old_files = source("old flat")
open(os.path.join(A, "report.py"), "wb").write(old_files["report.py"])
open(os.path.join(A, "stats.py"), "wb").write(old_files["stats.py"])
check("the old layout has no `current`", report.current_folder() is None)
src = os.path.join(home, "kit"); os.makedirs(src)
for n, d in source("kit").items():
    open(os.path.join(src, n), "wb").write(d)
done = run(os.path.join(src, "report.py"), "install", src, "v1.2", home=home)
check("setup moves a flat install to the new layout", done.returncode == 0 and current() == "v1.2" and folders() == ["v1.2"])
check("a link is left where report.py was, so a timer that is not changed yet still works", os.path.islink(os.path.join(A, "report.py"))
      and os.readlink(os.path.join(A, "report.py")) == os.path.join("current", "report.py"))
check("the old stats.py is gone", not os.path.lexists(os.path.join(A, "stats.py")))
done = run(os.path.join(A, "report.py"), "selftest", home=home)
check("the old way of running it (report.py in this folder) reaches the new version", done.returncode == 0 and done.stdout.strip() == "ok v1.2")

# the same move, done by the program's own update when the new report.py is already flat
home = os.path.join(work, "flat2")
os.makedirs(home)
report.AUX_DIR = os.path.join(home, ".local", "share", "pc-control")
A = report.AUX_DIR
os.makedirs(A, mode=0o700)
flat = source("flat 1.1", KEYS_A)
for n, d in flat.items():
    open(os.path.join(A, n), "wb").write(d)
real_here = report.HERE
report.HERE = A
h = Github(); h.publish("v1.3")
said = report.update(h.get, now_of(0))
report.HERE = real_here
check("an update run from the flat layout moves it to the new one (and checks against the keys beside it)", said == "Updated from v0 to v1.3." and current() == "v1.3"
      and folders() == ["v1.3"] and os.path.islink(os.path.join(A, "report.py")) and not os.path.lexists(os.path.join(A, "stats.py")))
check("the flat release.py, release.json and keys are left (they are not ours to guess about) but unused", os.path.exists(os.path.join(A, "release.py")))
shutil.rmtree(home)

# ---------------------------------------------------------------- a run that is cut off, at any step
class Cut(BaseException):
    pass


def cut_at(n):
    """Run an update that stops dead at the n-th of the steps that change files; returns whether it got that far."""
    count = [0]
    names = ["write_new", "sync_folder", "point", "check_folder", "flat_to_current"]
    real = {k: getattr(report, k) for k in names}
    real_rename, real_replace, real_rmtree = os.rename, os.replace, shutil.rmtree

    def wrap(fn):
        def inner(*a, **k):
            count[0] += 1
            if count[0] == n:
                raise Cut()
            return fn(*a, **k)
        return inner
    for k in names:
        setattr(report, k, wrap(real[k]))
    os.rename, os.replace, shutil.rmtree = wrap(real_rename), wrap(real_replace), wrap(real_rmtree)
    try:
        report.update(h.get, now_of(0))
        return False
    except Cut:
        return True
    finally:
        for k in names:
            setattr(report, k, real[k])
        os.rename, os.replace, shutil.rmtree = real_rename, real_replace, real_rmtree


cuts, bad = 0, []
for n in range(1, 80):
    fresh_home("cut%d" % n)
    h = Github(); h.publish("v1.3")
    got = cut_at(n)
    A = report.AUX_DIR
    if not got:
        break
    cuts += 1
    # whatever happened, `current` is one whole, working version
    version = report.version_in(os.path.join(A, "current"))
    whole = (version in ("v1.2", "v1.3") and files_of(current())["report.py"] == (source("installed v1.2") if version == "v1.2" else h.releases["v1.3"])["report.py"]
             and run(os.path.join(A, "current", "report.py"), "selftest", home=os.path.dirname(A)).returncode == 0)
    again = report.update(h.get, now_of(100000))
    after = (current() == "v1.3" and again and not [x for x in os.listdir(A) if x.startswith((".new-", ".link-", ".state-"))])
    if not (whole and after):
        bad.append((n, whole, after, again))
check("an update cut off at any of its %d steps leaves one whole working version, and the next run finishes the job and cleans up" % cuts, cuts > 10 and not bad)
if bad:
    print("   cut at", bad[:3])

# ---------------------------------------------------------------- two at once
fresh_home("race")
h = Github(); h.publish("v1.3")
results = []
workers = [threading.Thread(target=lambda: results.append(report.update(h.get, now_of(0)))) for _ in range(4)]
[w.start() for w in workers]; [w.join() for w in workers]
check("two runs at the same time end with one whole new version", current() == "v1.3" and folders() == ["v1.2", "v1.3"]
      and sum(1 for r in results if r and r.startswith("Updated")) >= 1 and all(r for r in results))
fresh_home("race2")
src_files = {n: open(os.path.join(ROOT, "files", n), "rb").read() if n != "release-keys.pub" else KEYS_A for n in report.FILES}
out = []
workers = [threading.Thread(target=lambda: out.append(report.put_version("v1.3", src_files, only_newer=True))) for _ in range(4)]
[w.start() for w in workers]; [w.join() for w in workers]
check("put_version with only_newer installs once; the others find it done", sorted(x or "" for x in out) == ["", "", "", "v1.3"] and folders() == ["v1.2", "v1.3"])

# ---------------------------------------------------------------- a release built from this very project, end to end
# The project's own tree, with throwaway keys in place of the real ones, is built into a release (tools/build_release.py), signed,
# and an extra computer on the version before updates itself to it. This is what keeps the asset names, the manifest and report.py in step.
tree = os.path.join(work, "tree")
shutil.copytree(ROOT, tree, ignore=shutil.ignore_patterns(".git", "__pycache__"))
open(os.path.join(tree, "files", "release-keys.pub"), "wb").write(KEYS_A)
built = os.path.join(work, "built-release")
done = subprocess.run([PYTHON, "-B", os.path.join(tree, "tools", "build_release.py"), built, "--allow-undated"], capture_output=True, text=True, timeout=300,
                      env={"PATH": os.environ["PATH"], "SOURCE_DATE_EPOCH": "1700000000"})
check("the project builds a release", done.returncode == 0)
if done.returncode:
    print(done.stderr)
else:
    project_version = open(os.path.join(tree, "VERSION")).read().strip()
    manifest = open(os.path.join(built, "manifest"), "rb").read()
    signature = sign.signature_file(KEY[3], KEY[2], manifest).encode()
    fake = Github()
    fake.releases[project_version] = {n: open(os.path.join(built, n), "rb").read() for n in os.listdir(built)}
    fake.releases[project_version]["manifest.sig"] = signature
    fake.latest = project_version
    built_home = fresh_home("built", version="v1.0")
    said = report.update(fake.get, now_of(0))
    check("an extra computer updates itself to the release built from this project", said == "Updated from v1.0 to %s." % project_version
          and current() == project_version and folders() == ["v1.0", project_version])
    check("it holds the released files, byte for byte", all(files_of(project_version)[n] == fake.releases[project_version][n] for n in report.FILES))
    done = run(os.path.join(report.AUX_DIR, "current", "report.py"), "selftest", home=built_home)
    check("and runs", done.returncode == 0 and done.stdout.strip() == "ok " + project_version)
    check("only the five files an extra computer uses were downloaded (not the package or the router's files)",
          sorted(u.rsplit("/", 1)[1] for u in fake.asked[2:]) == sorted(report.FILES))
shutil.rmtree(tree, ignore_errors=True)

# ---------------------------------------------------------------- the report carries the version, and the two jobs do not hinder each other
fresh_home("carry")
sent = []
real_send = report.send
report.send = lambda url, body, token=None: sent.append(body)
cfg = os.path.join(work, "aux.json")
json.dump({"url": "https://pc.x.ts.net", "token": "t"}, open(cfg, "w"))
real_config, real_here = report.CONFIG, report.HERE
report.CONFIG, report.HERE = cfg, os.path.join(report.AUX_DIR, "v1.2")
import stats  # noqa: E402
real_update = stats.update
stats.update = lambda: {}
report.report()
check("each report carries the version that sent it", sent and sent[0].get("version") == "v1.2" and "days" in sent[0])
report.HERE = os.path.join(work, "no-such-folder")
sent.clear(); report.report()
check("with no VERSION (an old flat install) it says nothing, and the main PC accepts that", "version" not in sent[0])
report.HERE = os.path.join(report.AUX_DIR, "v1.2")
with open(os.path.join(report.AUX_DIR, "v1.2", "VERSION"), "w") as f:
    f.write("v1.2; rm -rf\n")
sent.clear(); report.report()
check("a VERSION that is not a version is not sent", "version" not in sent[0])
with open(os.path.join(report.AUX_DIR, "v1.2", "VERSION"), "w") as f:
    f.write("v1.2\n")

# run(): the report and the update each go on whatever happens to the other
calls = []
real_report, real_upd = report.report, report.update
def failing_report(): calls.append("report"); raise OSError("no route to host")
def fine_update(): calls.append("update"); return "Updated from v1.2 to v1.3."
report.report, report.update = failing_report, fine_update
try:
    report.run()
    exited = None
except SystemExit as e:
    exited = str(e)
check("a main PC that cannot be reached does not stop the update, and the failure is still reported", calls == ["report", "update"] and exited == "Not sent: no route to host")
def failing_update(): calls.append("update"); raise RuntimeError("a bug")
calls.clear()
report.report, report.update = lambda: calls.append("report"), failing_update
try:
    report.run()
    exited = None
except SystemExit as e:
    exited = str(e)
check("a bug in the update does not fail the report", calls == ["report", "update"] and exited is None)
calls.clear()
report.report, report.update = lambda: calls.append("report"), lambda: None
report.run()
check("when it is too soon to look, report just reports", calls == ["report"])
report.report, report.update = real_report, real_upd
report.send, report.CONFIG, report.HERE = real_send, real_config, real_here
stats.update = real_update

# ---------------------------------------------------------------- selftest on its own
folder = os.path.join(work, "selftest")
os.makedirs(folder)
for n, d in source("t").items():
    open(os.path.join(folder, n), "wb").write(d)
check("selftest refuses a folder with no VERSION", run(os.path.join(folder, "report.py"), "selftest").returncode != 0)
open(os.path.join(folder, "VERSION"), "w").write("v1.2\n")
check("selftest passes a whole one", run(os.path.join(folder, "report.py"), "selftest").returncode == 0)
os.remove(os.path.join(folder, "release.json"))
check("and refuses one without release.json", run(os.path.join(folder, "report.py"), "selftest").returncode != 0)

# ---------------------------------------------------------------- the usage text, and that report.py keeps its old uses
done = run(os.path.join(ROOT, "files", "report.py"), "update", "now")
check("the update command takes no words", done.returncode != 0 and "report.py install" in done.stderr)
done = run(os.path.join(ROOT, "files", "report.py"), "frobnicate")
check("an unknown command prints the usage", done.returncode != 0 and "report.py install" in done.stderr)

print("failures:", fails)
sys.exit(bool(fails))
