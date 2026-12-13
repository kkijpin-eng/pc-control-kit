#!/usr/bin/env python3
"""Run:  python3 -B tests/test_deb.py
The PC package (tools/build_deb.py): what is in it, that it builds the same every time, and that it installs, upgrades,
reinstalls and removes, in a folder that stands in for /, without root. Nothing outside temporary folders is touched:
systemctl, useradd and the other tools are stand-ins that only write down that they were called.
Needs dpkg-deb and dpkg; shellcheck, node and systemd-analyze for their checks (CI sets CI and requires them)."""
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import build_deb  # noqa: E402

fails = 0
work = tempfile.mkdtemp(prefix="pc-deb-")
PYTHON = sys.executable


def check(name, ok):
    global fails
    fails += not ok
    print("ok  " if ok else "FAIL", name)


def need(tool):
    found = shutil.which(tool)
    if not found:
        if os.environ.get("CI"):
            check(tool + " is installed", False)
        else:
            print("skip", tool, "is not installed")
    return found


def run(*cmd, env=None, cwd=None):
    return subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=cwd, timeout=300)


def copy_tree(name):
    dest = os.path.join(work, name)
    shutil.copytree(ROOT, dest, ignore=shutil.ignore_patterns(".git", "__pycache__"))
    return dest


for tool in ("dpkg-deb", "dpkg"):
    if not shutil.which(tool):
        print("skipped: %s is not installed" % tool)
        sys.exit(1 if os.environ.get("CI") else 0)

ENV = {"PATH": os.environ["PATH"], "SOURCE_DATE_EPOCH": "1700000000", "TZ": "UTC", "LC_ALL": "C"}

# ---------------------------------------------------------------- building, twice
first = copy_tree("first")
second = copy_tree("second")
# a checkout with loose modes and mtimes of every kind, and files touched in another order
for base, dirs, names in os.walk(second):
    for i, n in enumerate(sorted(names, reverse=True)):
        os.chmod(os.path.join(base, n), 0o664 if i % 2 else 0o775)
        os.utime(os.path.join(base, n), (1000000 + i * 7919, 2000000 + i * 104729))
old = os.umask(0o002)
a = run(PYTHON, "-B", os.path.join(first, "tools", "build_deb.py"), os.path.join(work, "outA"), env=ENV)
os.umask(0o077)
b = run(PYTHON, "-B", os.path.join(second, "tools", "build_deb.py"), os.path.join(work, "outB"), env=ENV, cwd="/")
os.umask(old)
DEB_A, DEB_B = os.path.join(work, "outA", "pc-control.deb"), os.path.join(work, "outB", "pc-control.deb")
check("the package builds", a.returncode == 0 and b.returncode == 0 and os.path.exists(DEB_A))
if a.returncode:
    print(a.stderr, b.stderr)


def sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


check("built twice, with other file modes, times, order, umask and folder, it is the same bytes", sha(DEB_A) == sha(DEB_B))
other = run(PYTHON, "-B", os.path.join(first, "tools", "build_deb.py"), os.path.join(work, "outC"), env=dict(ENV, SOURCE_DATE_EPOCH="1700000001"))
check("another SOURCE_DATE_EPOCH is another package (the time is in it)", sha(os.path.join(work, "outC", "pc-control.deb")) != sha(DEB_A))
check("a SOURCE_DATE_EPOCH that is not a number is refused",
      run(PYTHON, "-B", os.path.join(first, "tools", "build_deb.py"), os.path.join(work, "outD"), env=dict(ENV, SOURCE_DATE_EPOCH="soon")).returncode != 0)

# the commit's time is used when nothing says otherwise
if shutil.which("git"):
    repo = copy_tree("repo")
    git = {"PATH": os.environ["PATH"], "HOME": work, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.test",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.test",
           "GIT_AUTHOR_DATE": "2024-03-05T06:07:08+0000", "GIT_COMMITTER_DATE": "2024-03-05T06:07:08+0000"}
    for cmd in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "x"]):
        run("git", *cmd, env=git, cwd=repo)
    done = run(PYTHON, "-B", os.path.join(repo, "tools", "build_deb.py"), os.path.join(work, "outG"), env={"PATH": os.environ["PATH"], "TZ": "UTC"})
    listing = run("dpkg-deb", "-c", os.path.join(work, "outG", "pc-control.deb"), env=ENV).stdout
    check("without SOURCE_DATE_EPOCH the files carry the commit's time", done.returncode == 0 and " 2024-03-05 06:07 " in listing)

# ---------------------------------------------------------------- what is in it
listing = run("dpkg-deb", "-c", DEB_A, env=ENV).stdout.splitlines()
entries = []
for line in listing:
    m = re.match(r"([-dlh][-rwxsStT]{9}) (\S+)/(\S+)\s+(\d+) \S+ \S+ \.(/\S*?)(?: -> (.*))?$", line)
    entries.append(m.groups() if m else None)
check("the listing can all be read", all(entries) and len(entries) > 40)
ALLOWED = ("/opt/pc-control", "/usr/lib/systemd/system", "/usr/lib/systemd/system-sleep", "/usr/lib/systemd/sleep.conf.d",
           "/etc/polkit-1/rules.d", "/etc/pam.d/pc-login", "/etc/xdg/autostart")
PARENTS = {"/", "/etc", "/usr", "/usr/lib", "/usr/lib/systemd", "/opt", "/etc/polkit-1", "/etc/pam.d", "/etc/xdg"}
paths = [e[4].rstrip("/") or "/" for e in entries]
files = [e for e in entries if e[0][0] == "-"]
check("every file is under a place the package is meant to use",
      all(any(p == a or p.startswith(a + "/") for a in ALLOWED) for p in (e[4] for e in files)))
check("and every folder in it is one of those or their parents",
      all(any(p == a or p.startswith(a + "/") for a in ALLOWED) or p in PARENTS for p, e in zip(paths, entries) if e[0][0] == "d"))
check("everything is owned by root:root", all(e[1] == "root" and e[2] == "root" for e in entries))
check("nothing can be written by its group or others, and nothing is setuid, setgid or sticky",
      all(e[0][5] != "w" and e[0][8] != "w" and e[0][3] not in "sS" and e[0][6] not in "sS" and e[0][9] not in "tT" for e in entries))
check("folders are 755 and files 644 or 755 (scripts)",
      all(e[0] == "drwxr-xr-x" for e in entries if e[0][0] == "d") and all(e[0] in ("-rw-r--r--", "-rwxr-xr-x") for e in files))
check("no links, no byte-compiled files, nothing of the checkout's own",
      all(e[0][0] in "-d" for e in entries) and not [p for p in paths if "__pycache__" in p or p.endswith(".pyc") or ".git" in p])
check("every program is a plain file the installer made, and only the scripts are executable",
      {e[4] for e in files if e[0][3] == "x"} == {"/opt/pc-control/" + n + ".sh" for n in ("claude-code", "package", "review", "session", "tell-router")}
      | {"/usr/lib/systemd/system-sleep/pc-control"})
check("the polkit rule is still where an older install has it, the units are in the package's own folder",
      "/etc/polkit-1/rules.d/49-pc-control.rules" in paths and "/usr/lib/systemd/system/pc-panel.service" in paths
      and "/usr/lib/systemd/sleep.conf.d/50-pc-control.conf" in paths and not [p for p in paths if p.startswith("/etc/systemd")])

check("the package holds the updater, what it shares with the panel, and all six update units",
      {"/opt/pc-control/updater.py", "/opt/pc-control/updatestate.py", "/opt/pc-control/release.py", "/opt/pc-control/release-keys.pub",
       "/usr/lib/systemd/system/pc-control-update-check.service", "/usr/lib/systemd/system/pc-control-update.service",
       "/usr/lib/systemd/system/pc-control-update-auto.service", "/usr/lib/systemd/system/pc-control-update-mode-auto.service",
       "/usr/lib/systemd/system/pc-control-update-mode-tap.service", "/usr/lib/systemd/system/pc-control-update.timer"}
      <= {e[4] for e in files})

extracted = os.path.join(work, "x")
run("dpkg-deb", "-x", DEB_A, extracted)
meta = os.path.join(work, "meta")
run("dpkg-deb", "-e", DEB_A, meta)
check("it has no conffiles, so an update replaces every file", sorted(os.listdir(meta)) == ["control", "postinst", "postrm", "prerm"])


def field(name):
    return run("dpkg-deb", "-f", DEB_A, name).stdout.strip()


check("package, version, architecture, section and priority",
      (field("Package"), field("Version"), field("Architecture"), field("Section"), field("Priority"))
      == ("pc-control", open(os.path.join(ROOT, "VERSION")).read().strip()[1:], "all", "admin", "optional"))
check("the maintainer is the project's no-reply address, never a private one",
      field("Maintainer") == "kkijpin-eng <kkijpin-eng@users.noreply.github.com>")
check("it depends on what the programs use",
      field("Depends") == "python3, python3-dbus, python3-pam, python3-cryptography, ethtool, curl")
check("it has a description and a size", field("Description").startswith("control a PC") and int(field("Installed-Size")) > 100)
check("its maintainer scripts are the project's, mode 755",
      all(open(os.path.join(meta, n), "rb").read() == open(os.path.join(ROOT, "files", "debian", n), "rb").read()
          and stat.S_IMODE(os.stat(os.path.join(meta, n)).st_mode) == 0o755 for n in ("postinst", "prerm", "postrm")))
SOURCES = {d: s for d, s, _ in build_deb.files_of(ROOT)}
check("every file in it is the file in the repository",
      all(open(os.path.join(extracted, d), "rb").read() == open(s, "rb").read() for d, s in SOURCES.items()))
check("the package holds the verifier and the key list, and the project's repository",
      all(os.path.exists(os.path.join(extracted, "opt/pc-control", n)) for n in ("release.py", "release-keys.pub", "release.json", "VERSION", "package.sh")))
check("nothing in it is filled in per install: the login program reads install.json, the page is filled when served",
      b"@DESK_USER@" not in open(os.path.join(extracted, "opt/pc-control/pc-login.py"), "rb").read()
      and b"@PC_NAME@" in open(os.path.join(extracted, "opt/pc-control/login.html"), "rb").read())

# ---------------------------------------------------------------- scripts
if need("shellcheck"):
    done = run("shellcheck", os.path.join(ROOT, "files", "package.sh"), *(os.path.join(ROOT, "files", "debian", n) for n in ("postinst", "prerm", "postrm")))
    check("shellcheck has nothing to say about package.sh and the maintainer scripts", done.returncode == 0)
    if done.returncode:
        print(done.stdout)
for n in ("postinst", "prerm", "postrm"):
    check("%s is valid sh" % n, run("sh", "-n", os.path.join(ROOT, "files", "debian", n)).returncode == 0)
check("package.sh is valid sh", run("sh", "-n", os.path.join(ROOT, "files", "package.sh")).returncode == 0)
sources = "".join(open(os.path.join(ROOT, "files", p)).read() for p in ("package.sh", "debian/postinst", "debian/prerm", "debian/postrm"))
check("the scripts delete recursively only the one folder of byte-compiled files, and never chown or chmod a tree",
      all("__pycache__" in line for line in sources.splitlines() if re.search(r"\brm +-[a-z]*r", line))
      and not re.search(r"\b(chown|chmod) +-[a-zA-Z]*R", sources))
check("they never stop or restart the update units (which may be what is running them)",
      not re.search(r"(stop|restart|try-restart|kill)[^\n]*pc-control-update", sources)
      and not re.search(r"--now[^\n]*pc-control-update", sources) and "pc-control-*" not in sources)
check("the maintainer scripts are short and the same for every release (the work is in package.sh)",
      all(len(open(os.path.join(ROOT, "files", "debian", n)).read().splitlines()) <= 20 for n in ("postinst", "prerm", "postrm")))

# stand-ins for the programs the scripts call
STUBS = os.path.join(work, "stubs")
LOG = os.path.join(work, "calls.log")
os.makedirs(STUBS)
for name in ("systemctl", "useradd", "systemd-tmpfiles", "pkill", "id", "systemd-run"):
    body = '#!/bin/sh\necho "%s $* [etc/systemd/system: $(ls "${PC_CONTROL_ROOT:-/nonexistent}/etc/systemd/system" 2>/dev/null | tr "\\n" " ")]" >> "%s"\n' % (name, LOG)
    if name == "id":
        body += 'exit "${STUB_ID:-1}"\n'  # pcctl does not exist, unless a test says so
    if name == "systemctl":
        body += '[ "${STUB_FAIL:-}" = "$1" ] && exit 1\nexit 0\n'
    open(os.path.join(STUBS, name), "w").write(body)
    os.chmod(os.path.join(STUBS, name), 0o755)


def calls():
    return open(LOG).read().splitlines() if os.path.exists(LOG) else []


def forget():
    open(LOG, "w").close()


def script(root, *args, extra=None, name="package.sh"):
    env = {"PATH": STUBS + ":/usr/bin:/bin", "PC_CONTROL_ROOT": root}
    env.update(extra or {})
    return run("sh", os.path.join(ROOT, "files", name), *args, env=env)


def fresh_root(name, with_units=True):
    root = os.path.join(work, name)
    for d in ("etc/systemd/system", "opt/pc-control", "usr/lib/systemd/system", "var/lib/pc-panel", "etc/pc-control", "home/me"):
        os.makedirs(os.path.join(root, d))
    if with_units:
        for u in ("pc-state", "pc-login", "pc-panel"):
            shutil.copy(os.path.join(ROOT, "files", u + ".service"), os.path.join(root, "usr/lib/systemd/system"))
    return root


def tree_state(root, *folders):
    out = {}
    for f in folders:
        for base, dirs, names in os.walk(os.path.join(root, f)):
            for n in names:
                p = os.path.join(base, n)
                out[p] = (open(p, "rb").read(), os.lstat(p).st_mtime_ns)
    return out


def enables():
    return [c.split("[")[0].strip() for c in calls() if c.startswith("systemctl enable")]


# an update timer, once the package has one, is also started when the PC is set up
root = fresh_root("p-timer-start")
open(os.path.join(root, "usr/lib/systemd/system/pc-control-update.timer"), "w").write("[Timer]\n")
open(os.path.join(root, "etc/pc-control/config.json"), "w").write("{}")
forget()
script(root, "configure", "1.2")
check("the update timer is started (not just enabled) on a PC that is set up, and nothing else of the update units is touched",
      "systemctl start pc-control-update.timer" in [x.split(" [")[0] for x in calls()]
      and not [x for x in calls() if "pc-control-update" in x and re.search(r"stop|restart|--now", x)])

# a new install, not yet set up
root = fresh_root("p-fresh")
sentinels = {"var/lib/pc-panel/state": "keep", "home/me/notes.txt": "mine"}
for rel, text in sentinels.items():
    open(os.path.join(root, rel), "w").write(text)
os.makedirs(os.path.join(root, "opt/pc-control/__pycache__"))
open(os.path.join(root, "opt/pc-control/__pycache__/x.pyc"), "w").write("x")
open(os.path.join(root, "opt/pc-control/panel.py"), "w").write("code")
before = tree_state(root, "var/lib/pc-panel", "home", "etc/systemd")
forget()
done = script(root, "configure", "")
c = calls()
check("a first install succeeds", done.returncode == 0)
check("it makes the pcctl user, reloads systemd and enables the three services",
      any(x.startswith("useradd --system --user-group --no-create-home --shell /usr/sbin/nologin pcctl") for x in c)
      and any(x.startswith("systemctl daemon-reload") for x in c)
      and enables() == ["systemctl enable pc-state.service", "systemctl enable pc-login.service", "systemctl enable pc-panel.service"])
check("it does not start anything before setup has made the configuration",
      not [x for x in c if x.startswith(("systemctl start", "systemctl restart", "pkill"))])
check("it clears the byte-compiled files and leaves other files alone",
      not os.path.exists(os.path.join(root, "opt/pc-control/__pycache__")) and open(os.path.join(root, "opt/pc-control/panel.py")).read() == "code")
check("nothing under the panel's or the user's folders was touched", tree_state(root, "var/lib/pc-panel", "home", "etc/systemd") == before)
forget()
done = script(root, "configure", "1.2")
check("an upgrade enables nothing again (what you turned off stays off), and still reloads", enables() == []
      and any(x.startswith("systemctl daemon-reload") for x in calls()) and done.returncode == 0)
forget()
script(fresh_root("p-id"), "configure", "", extra={"STUB_ID": "0"})
check("a pcctl that exists is not made again", not [x for x in calls() if x.startswith("useradd")])

# set up already: new files are used at once
root = fresh_root("p-set-up")
open(os.path.join(root, "etc/pc-control/config.json"), "w").write("{}")
forget()
done = script(root, "configure", "1.1")
c = [x.split(" [")[0] for x in calls()]
check("when the PC is set up it starts pc-state, restarts the login and panel, and stops the desktop helpers",
      done.returncode == 0 and "systemctl start pc-state" in c and "systemctl restart pc-login pc-panel" in c
      and any(x.startswith("pkill -f ^/usr/bin/python3 /opt/pc-control/(launcher|blackout)") for x in c))

# an older setup.sh's files
root = fresh_root("p-legacy")
legacy_units = [os.path.join(root, "etc/systemd/system", u + ".service") for u in ("pc-state", "pc-login", "pc-panel")]
for p in legacy_units:
    open(p, "w").write("old")
os.symlink("/dev/null", os.path.join(root, "etc/systemd/system/pc-other.service"))  # not ours
open(os.path.join(root, "etc/systemd/system/unrelated.service"), "w").write("keep")
old_sleep = os.path.join(root, "etc/systemd/sleep.conf.d/50-pc-control.conf")
os.makedirs(os.path.dirname(old_sleep))
open(old_sleep, "w").write("old")
open(os.path.join(root, "etc/systemd/sleep.conf.d/60-mine.conf"), "w").write("mine")
package_owned = {}
for rel in ("etc/pam.d/pc-login", "etc/polkit-1/rules.d/49-pc-control.rules", "etc/xdg/autostart/pc-control-launcher.desktop",
            "usr/lib/systemd/system-sleep/pc-control"):  # the package puts new ones at these exact paths: never removed here
    os.makedirs(os.path.dirname(os.path.join(root, rel)), exist_ok=True)
    open(os.path.join(root, rel), "w").write("installed by the package")
    package_owned[rel] = "installed by the package"
open(os.path.join(root, "var/lib/pc-panel/state"), "w").write("keep")
open(os.path.join(root, "home/me/notes.txt"), "w").write("mine")
before = tree_state(root, "var/lib/pc-panel", "home")
forget()
done = script(root, "configure", "")
c = calls()
check("an older install is migrated", done.returncode == 0 and not any(os.path.exists(p) for p in legacy_units) and not os.path.exists(old_sleep))
disables = [x for x in c if x.startswith("systemctl disable")]
check("each service is disabled while its old file is still there, so its links go with it",
      len(disables) == 3 and all(("pc-%s.service" % n) in x.split("[")[1] for x, n in zip(disables, ("state", "login", "panel"))))
first_enable = next(i for i, x in enumerate(c) if x.startswith("systemctl enable"))
check("then the packaged services are enabled", len(enables()) == 3 and first_enable > c.index(disables[-1]))
check("only those exact paths went: other units, other sleep files, the package's own paths, the user's files all stay",
      os.path.islink(os.path.join(root, "etc/systemd/system/pc-other.service"))
      and open(os.path.join(root, "etc/systemd/system/unrelated.service")).read() == "keep"
      and open(os.path.join(root, "etc/systemd/sleep.conf.d/60-mine.conf")).read() == "mine"
      and all(open(os.path.join(root, rel)).read() == text for rel, text in package_owned.items())
      and tree_state(root, "var/lib/pc-panel", "home") == before)
forget()
done = script(root, "configure", "1.2")
check("running it again changes nothing more", done.returncode == 0 and not [x for x in calls() if x.startswith("systemctl disable")] and enables() == [])

# a masked old unit (a link) is the admin's own: left alone
root = fresh_root("p-masked")
os.symlink("/dev/null", os.path.join(root, "etc/systemd/system/pc-panel.service"))
script(root, "configure", "")
check("a link at an old unit's path is not removed", os.path.islink(os.path.join(root, "etc/systemd/system/pc-panel.service")))

# a failing step fails the whole thing, so that dpkg does not call the package configured
root = fresh_root("p-fail")
done = script(root, "configure", "", extra={"STUB_FAIL": "enable"})
check("a service that cannot be enabled makes the install fail", done.returncode != 0)
check("and it is tried again by the next run, not remembered as done",
      not os.path.exists(os.path.join(root, "var/lib/pc-control/enabled")) or "pc-state.service" not in open(os.path.join(root, "var/lib/pc-control/enabled")).read())

# removal
root = fresh_root("p-remove")
script(root, "configure", "")
forget()
done = script(root, "remove")
c = [x.split(" [")[0] for x in calls()]
check("removing disables and stops the three services and the helpers", done.returncode == 0
      and "systemctl disable --now pc-panel pc-login pc-state" in c and any(x.startswith("pkill -f ^/bin/sh /opt/pc-control/session") for x in c))
check("it disables the update timer without stopping it", "systemctl disable pc-control-update.timer" in c
      and not [x for x in c if "pc-control-update" in x and ("stop" in x or "--now" in x)])
forget()
script(root, "configure", "")
check("a package put back after a removal gets its services enabled again", len(enables()) == 3)
done = script(root, "frobnicate")
check("an action it does not know does nothing", done.returncode == 0 and "nothing to do" in done.stderr)

# the update timer, once the package has one
root = fresh_root("p-timer")
open(os.path.join(root, "usr/lib/systemd/system/pc-control-update.timer"), "w").write("[Timer]\n")
forget()
script(root, "configure", "1.2")
check("a unit the package gains later is enabled once, by the upgrade that brings it",
      enables() == ["systemctl enable pc-state.service", "systemctl enable pc-login.service", "systemctl enable pc-panel.service",
                    "systemctl enable pc-control-update.timer"])

# ---------------------------------------------------------------- the maintainer scripts
fake = os.path.join(work, "fake-package.sh")
open(fake, "w").write('#!/bin/sh\necho "package.sh $*" >> "%s"\n' % LOG)
os.chmod(fake, 0o755)
systemd_dir = os.path.join(work, "run-systemd")
os.makedirs(systemd_dir)


variants = []


def variant(name, **swaps):
    """A copy of a maintainer script that looks in a test folder, so that it can be run without touching this PC."""
    text = open(os.path.join(ROOT, "files", "debian", name)).read()
    for old, new in swaps.items():
        old = old.replace("_", "/") if old.startswith("_") else old
        assert text.count(old) >= 1, (name, old)
        text = text.replace(old, new)
    variants.append(name)
    path = os.path.join(work, "%s.%d.test" % (name, len(variants)))
    open(path, "w").write(text)
    return path


def maint(path, *args, env=None):
    forget()
    return run("sh", path, *args, env=dict({"PATH": STUBS + ":/usr/bin:/bin"}, **(env or {})))


post = variant("postinst", **{"/run/systemd/system": systemd_dir, "/opt/pc-control/package.sh": fake})
maint(post, "configure", "1.1")
check("postinst configure runs package.sh with the old version", calls() == ["package.sh configure 1.1"])
maint(post, "configure")
check("and with none the first time", calls() == ["package.sh configure "])
for action in ("abort-upgrade", "abort-remove", "abort-deconfigure"):
    maint(post, action, "1.1")
    check("postinst %s does nothing" % action, calls() == [])
post_nosystemd = variant("postinst", **{"/run/systemd/system": os.path.join(work, "no-such-folder"), "/opt/pc-control/package.sh": fake})
maint(post_nosystemd, "configure", "1.1")
check("postinst does nothing where systemd is not running", calls() == [])
pre = variant("prerm", **{"/run/systemd/system": systemd_dir, "/opt/pc-control/package.sh": fake})
maint(pre, "remove")
check("prerm remove runs package.sh remove", calls() == ["package.sh remove"])
for action in ("upgrade", "failed-upgrade", "deconfigure"):
    maint(pre, action, "1.3")
    check("prerm %s does nothing: an update does not stop the services it is replacing" % action, calls() == [])
fake_opt = os.path.join(work, "opt-pc-control")
fake_lib = os.path.join(work, "var-lib-pc-control")
post_rm = variant("postrm", **{"/opt/pc-control": fake_opt, "/var/lib/pc-control": fake_lib, "/run/systemd/system": systemd_dir})

# Installing into another folder (what dpkg --root does, and so what these tests do) must touch nothing real. These are
# copies that look at test folders, so that a script that failed to stop would still not reach this computer.
os.makedirs(os.path.join(fake_opt, "__pycache__"))
for path, args in ((post, ("configure", "1.1")), (pre, ("remove",)), (post_rm, ("remove",)), (post_rm, ("purge",))):
    maint(path, *args, env={"DPKG_ROOT": work})
    check("%s %s does nothing at all when installing into another folder (DPKG_ROOT)" % (os.path.basename(path).split(".")[0], args[0]),
          calls() == [] and os.path.exists(os.path.join(fake_opt, "__pycache__")))
shutil.rmtree(fake_opt)
for action, removed, kept_lib in (("remove", True, True), ("purge", True, False), ("upgrade", False, True), ("failed-upgrade", False, True),
                                  ("abort-install", False, True), ("disappear", False, True)):
    os.makedirs(os.path.join(fake_opt, "__pycache__"), exist_ok=True)
    os.makedirs(fake_lib, exist_ok=True)
    open(os.path.join(fake_opt, "__pycache__", "x.pyc"), "w").write("x")
    open(os.path.join(fake_lib, "enabled"), "w").write("x")
    maint(post_rm, action, "1.1")
    check("postrm %s: byte-compiled files %s, the record of enabled units %s" % (action, "removed" if removed else "left",
          "kept" if kept_lib else "removed"), (not os.path.exists(os.path.join(fake_opt, "__pycache__"))) == removed
          and os.path.exists(os.path.join(fake_lib, "enabled")) == kept_lib)
    shutil.rmtree(fake_opt, ignore_errors=True)
    shutil.rmtree(fake_lib, ignore_errors=True)
maint(post_rm, "remove")
check("postrm remove reloads systemd", any(c.startswith("systemctl daemon-reload") for c in calls()))

# ---------------------------------------------------------------- dpkg, in a folder, without root
# dpkg runs the real maintainer scripts. They must stop at DPKG_ROOT before they touch anything: if one does not, this
# computer's own /opt/pc-control/package.sh (once the package is installed here) would run with its real systemctl.
# So the guard is checked first, and without it dpkg is not run at all.
guards = {}
for n in ("postinst", "prerm", "postrm"):
    body = [l.strip() for l in open(os.path.join(ROOT, "files", "debian", n)).read().splitlines()
            if l.strip() and not l.strip().startswith("#")]
    guards[n] = body[:3] == ["set -e", body[1], body[2]] and body[1].startswith('[ -z "${DPKG_ROOT:-}" ] || exit 0')
check("each maintainer script's first command after set -e is the DPKG_ROOT guard", all(guards.values()))
if not all(guards.values()) or fails:
    print("The DPKG_ROOT guard is missing or a script check above failed: dpkg is NOT run, so that nothing real can be touched.")
    shutil.rmtree(work)
    print("failures:", fails)
    sys.exit(1)

dpkg_root = os.path.join(work, "target")
admin = os.path.join(dpkg_root, "var/lib/dpkg")
for d in ("info", "updates"):
    os.makedirs(os.path.join(admin, d))
for f in ("status", "available"):
    open(os.path.join(admin, f), "w").close()
LOCAL = {"PATH": STUBS + ":/usr/sbin:/usr/bin:/sbin:/bin", "DPKG_ROOT": dpkg_root, "LC_ALL": "C", "HOME": work}


def dpkg(*args):
    return run("dpkg", "--root=" + dpkg_root, "--force-not-root", "--force-script-chrootless", "--force-depends",
               "--log=" + os.path.join(work, "dpkg.log"), *args, env=LOCAL)


def status():
    out = run("dpkg-query", "--admindir=" + admin, "-W", "-f=${db:Status-Abbrev}|${Version}", "pc-control", env=LOCAL)
    return out.stdout if out.returncode == 0 else "gone"


def target(rel):
    return os.path.join(dpkg_root, rel)


forget()
done = dpkg("-i", DEB_A)
check("dpkg installs the package into a folder", done.returncode == 0 and status().startswith("ii |"))
if done.returncode:
    print(done.stdout, done.stderr)
check("every file arrived with its mode", all(os.path.exists(target(d)) and stat.S_IMODE(os.stat(target(d)).st_mode) == m
                                              for d, _, m in build_deb.files_of(ROOT)))
check("nothing was run on this computer: the scripts stopped at DPKG_ROOT, and none of the programs was called", calls() == [])

# a script that fails shows that scripts do run under these flags
bad_tree = copy_tree("bad")
open(os.path.join(bad_tree, "files", "debian", "postinst"), "w").write("#!/bin/sh\nexit 1\n")
open(os.path.join(bad_tree, "VERSION"), "w").write("v1.9\n")
bad_deb = build_deb.build(os.path.join(work, "outBad"), bad_tree)

# a same-version reinstall puts every file back (a checkout between releases has the same version)
open(target("opt/pc-control/panel.py"), "w").write("changed")
open(target("etc/pam.d/pc-login"), "w").write("edited by someone")
done = dpkg("-i", DEB_A)
check("installing the same version again puts every file back, an edited /etc file too (nothing is a conffile)",
      done.returncode == 0 and open(target("opt/pc-control/panel.py"), "rb").read() == open(os.path.join(ROOT, "files", "panel.py"), "rb").read()
      and open(target("etc/pam.d/pc-login"), "rb").read() == open(os.path.join(ROOT, "files", "pc-login.pam"), "rb").read())

# a newer version replaces files whatever was done to them
newer = copy_tree("newer")
open(os.path.join(newer, "VERSION"), "w").write("v1.3\n")
open(os.path.join(newer, "files", "pc-login.pam"), "a").write("# a fix\n")
DEB_NEW = build_deb.build(os.path.join(work, "outNew"), newer)
open(target("etc/pam.d/pc-login"), "w").write("edited by someone")
done = dpkg("-i", DEB_NEW)
check("an upgrade replaces the PAM file even when it was edited", done.returncode == 0 and status() == "ii |1.3"
      and open(target("etc/pam.d/pc-login")).read().endswith("# a fix\n"))
check("and the new VERSION file is in place", open(target("opt/pc-control/VERSION")).read() == "v1.3\n")

done = dpkg("-i", bad_deb)
check("an upgrade whose script fails leaves the package half-configured, which dpkg says", done.returncode != 0 and status().startswith("iF"))
done = dpkg("-i", DEB_A)
check("and the earlier package put back with dpkg -i is fine again (the rollback)", done.returncode == 0 and status() == "ii |" + field("Version")
      and open(target("opt/pc-control/VERSION")).read() == open(os.path.join(ROOT, "VERSION")).read())

done = dpkg("-r", "pc-control")
leftover = [d for d, _, _ in build_deb.files_of(ROOT) if os.path.lexists(target(d))]
check("removing takes every file away", done.returncode == 0 and status().startswith("rc") and not leftover)
done = dpkg("-P", "pc-control")
check("and purging takes the package off the list", done.returncode == 0 and status() == "gone")
check("still nothing was called on this computer", calls() == [])

# ---------------------------------------------------------------- the units and the permission rule
analyze = need("systemd-analyze")
if analyze:
    for unit in ("pc-state", "pc-login", "pc-panel", "pc-control-update-check", "pc-control-update", "pc-control-update-auto",
                 "pc-control-update-mode-auto", "pc-control-update-mode-tap"):
        done = run(analyze, "verify", "--man=no", os.path.join(extracted, "usr/lib/systemd/system", unit + ".service"),
                   env={"PATH": os.environ["PATH"], "LC_ALL": "C"})
        problems = [l for l in (done.stdout + done.stderr).splitlines()
                    if re.search(r"Unknown (key|section|lvalue)|Failed to parse|Invalid|Bad|not valid", l)]
        check("systemd finds nothing wrong in %s.service" % unit, not problems)
        if problems:
            print("\n".join(problems))

node = need("node")
if node:
    harness = r'''
const fs = require("fs");
let rule = null;
const polkit = { addRule: f => { rule = f; }, Result: { YES: "yes", NO: "no", AUTH_ADMIN: "auth_admin" } };
eval(fs.readFileSync(process.argv[2], "utf8"));
const asked = JSON.parse(process.argv[3]);
const out = rule({ id: asked.id, lookup: k => asked[k] }, { user: asked.user });
console.log(out === undefined ? "undecided" : out);
'''
    harness_file = os.path.join(work, "harness.js")
    open(harness_file, "w").write(harness)
    rules = os.path.join(extracted, "etc/polkit-1/rules.d/49-pc-control.rules")

    def asks(user, action, **more):
        return run(node, harness_file, rules, json.dumps(dict(more, user=user, id=action))).stdout.strip()

    allowed = ["suspend", "suspend-multiple-sessions", "suspend-ignore-inhibit", "power-off", "power-off-multiple-sessions",
               "reboot", "reboot-multiple-sessions"]
    check("the permission rule lets pcctl suspend, power off and restart",
          all(asks("pcctl", "org.freedesktop.login1." + a) == "yes" for a in allowed))
    check("and nobody else, and nothing else",
          asks("someone", "org.freedesktop.login1.power-off") == "undecided"
          and asks("root", "org.freedesktop.login1.reboot") == "undecided"
          and asks("pcctl", "org.freedesktop.login1.set-wall-message") == "undecided"
          and asks("pcctl", "org.freedesktop.login1.power-offX") == "undecided")

    start = "org.freedesktop.systemd1.manage-units"
    four = ["pc-control-update-check.service", "pc-control-update.service", "pc-control-update-mode-auto.service",
            "pc-control-update-mode-tap.service"]
    check("the rule lets pcctl start exactly the four update units",
          all(asks("pcctl", start, unit=u, verb="start") == "yes" for u in four))
    check("not the automatic run, the timer, the panel's own services, or a name that only looks like one",
          all(asks("pcctl", start, unit=u, verb="start") == "undecided"
              for u in ("pc-control-update-auto.service", "pc-control-update.timer", "pc-panel.service", "pc-login.service",
                        "ssh.service", "pc-control-update.service.d", "pc-control-update.servic", "pc-control-update.service ",
                        "xpc-control-update.service", "pc-control-update-check.service\n", "", "PC-CONTROL-UPDATE.SERVICE")))
    check("and only to start them: stop, restart, reload, kill and the like are refused, as is a request with no verb",
          all(asks("pcctl", start, unit="pc-control-update.service", verb=v) == "undecided"
              for v in ("stop", "restart", "try-restart", "reload", "kill", "reset-failed", "Start", "start ", "")) and
          asks("pcctl", start, unit="pc-control-update.service") == "undecided" and asks("pcctl", start, verb="start") == "undecided")
    check("other systemd actions on those units are refused, and so is anyone but pcctl",
          asks("pcctl", "org.freedesktop.systemd1.manage-unit-files", unit="pc-control-update.service", verb="start") == "undecided"
          and asks("pcctl", "org.freedesktop.systemd1.reload-daemon", unit="pc-control-update.service", verb="start") == "undecided"
          and all(asks(u, start, unit="pc-control-update.service", verb="start") == "undecided" for u in ("someone", "root", "pcctl2", "")))

    # the units say what the rule and the panel rely on
    unit_dir = os.path.join(extracted, "usr/lib/systemd/system")
    text = {n: open(os.path.join(unit_dir, n)).read() for n in os.listdir(unit_dir)}
    check("the timer starts the automatic run, never the install itself",
          "Unit=pc-control-update-auto.service" in text["pc-control-update.timer"] and "Persistent=true" in text["pc-control-update.timer"]
          and "OnCalendar=hourly" in text["pc-control-update.timer"] and "RandomizedDelaySec=" in text["pc-control-update.timer"])
    check("the check runs locked down and can only reach the network, not the home folders",
          all(w in text["pc-control-update-check.service"] for w in ("ProtectSystem=strict", "ProtectHome=yes", "CapabilityBoundingSet=\n",
                                                                  "NoNewPrivileges=yes", "PrivateDevices=yes", "SystemCallFilter=@system-service",
                                                                  "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6", "TimeoutStartSec=", "MemoryMax=")))
    check("the install has no time limit and fetches a fresh look first",
          "TimeoutStartSec=infinity" in text["pc-control-update.service"] and "Requires=pc-control-update-check.service" in text["pc-control-update.service"]
          and "After=pc-control-update-check.service" in text["pc-control-update.service"])
    check("the install is the one that is not given ProtectSystem, the capability cut or NoNewPrivileges (dpkg needs them)",
          not re.search(r"^(ProtectSystem|CapabilityBoundingSet|NoNewPrivileges|ProtectHome)=", text["pc-control-update.service"], re.M))
    check("each mode unit writes its own word and has no network",
          "updater.py mode auto" in text["pc-control-update-mode-auto.service"] and "updater.py mode tap" in text["pc-control-update-mode-tap.service"]
          and all("IPAddressDeny=any" in text["pc-control-update-mode-%s.service" % m] for m in ("auto", "tap")))
    check("every update unit runs the program with -I -B from the package, as root",
          all(re.search(r"^ExecStart=-?/usr/bin/(python3 -I -B /opt/pc-control/updater\.py|systemctl start pc-control-update-check\.service)", text[n], re.M)
              and not re.search(r"^User=", text[n], re.M) for n in text if n.startswith("pc-control-update") and n.endswith(".service")))

shutil.rmtree(work)
print("failures:", fails)
sys.exit(bool(fails))
