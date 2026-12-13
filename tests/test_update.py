#!/usr/bin/env python3
"""update.sh in a pretend home, with stand-ins for everything that would touch the system."""
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
fails = 0


def check(name, ok):
    global fails
    fails += not ok
    print("ok  " if ok else "FAIL", name)


work = tempfile.mkdtemp(prefix="pc-update-")
home, bin_, conf, kit = (os.path.join(work, n) for n in ("home", "bin", "conf", "kit"))
for folder in (home, bin_, conf):
    os.makedirs(folder)
shutil.copytree(ROOT, kit, ignore=shutil.ignore_patterns(".git", "__pycache__"))
log = os.path.join(work, "calls")


def stub(name, body=""):
    with open(os.path.join(bin_, name), "w") as f:
        f.write('#!/bin/sh\necho "%s $*" >> "%s"\n%s\n' % (name, log, body))
    os.chmod(os.path.join(bin_, name), 0o755)


STATUS = ('{"CurrentTailnet": {"Name": "t"}, "User": {"1": {"LoginName": "me@x.test"}}, '
          '"Self": {"UserID": 1, "DNSName": "pc.t.ts.net."}}')
stub("systemctl")
stub("pkill")
stub("rustdesk")
stub("tailscale", "echo '%s'" % STATUS)
# Nothing is really run as root. `sudo install ... X .../installing.deb` keeps X, and `sudo dpkg ... installing.deb` keeps
# that as seen-N.deb, so the tests can open the very package the real dpkg would have been given.
SUDO = r'''case "$1" in
python3) echo me@x.test;;
install) prev=; for a; do case "$a" in */installing.deb) cp "$prev" "%(w)s/installing.deb";; esac; prev=$a; done;;
apt-get) [ -z "$FAIL_APT" ] || exit 1;;
dpkg) n=$(ls "%(w)s"/seen-* 2>/dev/null | wc -l); cp "%(w)s/installing.deb" "%(w)s/seen-$n.deb"; [ -z "$FAIL_DPKG" ] || exit 1;;
esac''' % {"w": work}
stub("sudo", SUDO)
stub("dpkg", "exit $DPKG_S_EXIT")  # `dpkg -s pc-control`: 0 if dpkg knows the package, 1 if not (an older install)
# The router, as far as setup.sh can tell over ssh. ROUTER_PM is what it has (apk, opkg or nothing), NO_USIGN and FETCH_RC make
# usign missing and uclient-fetch fail with that code. What is sent to the router on stdin is kept, named by its sha256.
stub("ssh", '''case "$*" in
*"status --json"*) echo '{"Self": {"DNSName": "router.t.ts.net."}}';;
*"command -v apk"*) echo "${ROUTER_PM-opkg}";;
*"command -v usign"*) [ -z "$NO_USIGN" ] || [ -f "%(w)s/usign-installed" ];;
*"uclient-fetch"*) rc=${FETCH_RC:-0}; [ ! -f "%(w)s/fetch-fixed" ] || rc=0; exit "$rc";;
*"add usign"*|*"install usign"*) [ -z "$FAIL_ROUTER_ADD" ] || exit 1; touch "%(w)s/usign-installed";;
*"add libustream"*|*"install libustream"*|*"add ca-bundle"*|*"install ca-bundle"*) [ -z "$FAIL_ROUTER_ADD" ] || exit 1; touch "%(w)s/fetch-fixed";;
*cat\\ *|*"sh -s"*) sum=$(sha256sum | cut -d' ' -f1); echo "stdin $sum" >> "%(w)s/calls";;
esac''' % {"w": work})
stub("ip", '''case "$*" in
*route*) echo "default via 192.0.2.1 dev lo";;
*) echo "1: lo inet 192.0.2.5/24 brd 192.0.2.255 scope global lo";;
esac''')
stub("cat", 'case "$1" in /sys/class/net/*) echo 02:00:00:00:00:01;; *) exec /bin/cat "$@";; esac')


temp = os.path.join(work, "tmp")
os.makedirs(temp)


def update(user="me", **more):
    open(log, "w").close()
    done = subprocess.run([os.path.join(kit, "update.sh")], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                          env=dict({"HOME": home, "PATH": bin_ + ":/usr/bin:/bin", "USER": user, "PC_CONTROL_CONF": conf,
                                    "TMPDIR": temp}, **more), timeout=120)
    with open(log) as f:
        return done, f.read()


def page(answers="", **more):
    """./setup.sh page: the router only. `answers` is what the person types (y for each question)."""
    open(log, "w").close()
    for n in ("usign-installed", "fetch-fixed"):
        if os.path.exists(os.path.join(work, n)):
            os.remove(os.path.join(work, n))
    done = subprocess.run([os.path.join(kit, "setup.sh"), "page"], capture_output=True, text=True, input=answers,
                          env=dict({"HOME": home, "PATH": bin_ + ":/usr/bin:/bin", "USER": "me", "PC_CONTROL_CONF": conf, "TMPDIR": temp,
                                    "ADDRESS": "192.0.2.1", "EXPECT": "me@x.test"}, **more), timeout=120)
    with open(log) as f:
        return done, f.read()


def sha(*parts):
    import hashlib
    return hashlib.sha256(b"".join(open(os.path.join(kit, *p), "rb").read() for p in parts)).hexdigest()


done, calls = update()
check("a computer that was never set up is told so", done.returncode != 0 and "run ./setup.sh" in done.stderr)

open(os.path.join(conf, "config.json"), "w").write("{}")
done, calls = update()
first_done, first_calls = done, calls
lines = calls.splitlines()


def at(text):
    """The number of the first call that has `text` in it, or 999."""
    return next((n for n, l in enumerate(lines) if text in l), 999)


check("the main PC is updated through the package, which is built from this checkout", done.returncode == 0
      and os.path.exists(os.path.join(work, "seen-0.deb")) and "dpkg --force-confnew -i /var/lib/pc-control-keep/installing.deb" in calls)
check("the user and the PC's name go in install.json, which is root's and not writable by others",
      "sudo tee /etc/pc-control/install.json" in calls and "sudo chown root:root /etc/pc-control/install.json" in calls
      and "sudo chmod 644 /etc/pc-control/install.json" in calls and "sed" not in calls)
check("the order: install.json, then what the package needs, then the package, then it is kept as installed.deb",
      at("tee /etc/pc-control/install.json") < at("apt-get install -y python3 python3-dbus python3-pam python3-cryptography ethtool curl")
      < at("dpkg --force-confnew -i") < at("mv -f /var/lib/pc-control-keep/installing.deb /var/lib/pc-control-keep/installed.deb") < 999)
check("the package is put in a folder only root can change before dpkg reads it",
      "sudo install -d -m 755 -o root -g root /var/lib/pc-control-keep" in calls and "install -m 644 -o root -g root" in calls)
check("nothing of the old setup is removed or copied by setup.sh itself: the package's own script does that",
      "sudo rm" not in calls and "systemctl restart" not in calls and "systemctl enable" not in calls and "sudo install -m 644 " + kit not in calls)


def package_of(n):
    deb = os.path.join(work, "seen-%d.deb" % n)

    def field(name):
        return subprocess.run(["dpkg-deb", "-f", deb, name], capture_output=True, text=True).stdout.strip()

    def member(path):
        tar = subprocess.run(["dpkg-deb", "--fsys-tarfile", deb], capture_output=True).stdout
        return subprocess.run(["tar", "-xO", "." + path], input=tar, capture_output=True).stdout
    return field, member


field, member = package_of(0)
check("what dpkg was given is the real package of this checkout", field("Package") == "pc-control" and field("Version") == open(os.path.join(kit, "VERSION")).read().strip()[1:]
      and member("/opt/pc-control/panel.py") == open(os.path.join(kit, "files", "panel.py"), "rb").read()
      and member("/opt/pc-control/updater.py") == open(os.path.join(kit, "files", "updater.py"), "rb").read())
check("it is the same for every PC: the user's and the PC's names are not in it (they are in install.json)",
      b"@DESK_USER@" in member("/opt/pc-control/login.html") and b"@PC_NAME@" in member("/opt/pc-control/login.html")
      and b"/home/me" not in member("/opt/pc-control/pc-login.py"))
check("the package's depends are what the setup installs first, from the package itself", "python3-cryptography" in field("Depends"))
check("the build leaves nothing behind in the temporary folder", os.listdir(temp) == [])
open(os.path.join(kit, "files", "panel.py"), "a").write("\n# a change between releases, with the same VERSION\n")
done, calls = update()
field, member = package_of(1)
check("the same version again, with a changed file, gives a package with the change, which dpkg -i (not apt) puts in",
      done.returncode == 0 and b"a change between releases" in member("/opt/pc-control/panel.py") and "apt-get install -y" in calls
      and "apt-get install -y " + kit not in calls and "dpkg --force-confnew -i" in calls and field("Version") == open(os.path.join(kit, "VERSION")).read().strip()[1:])
done, calls = update(FAIL_APT="1")
check("if apt cannot install what the package needs, nothing is changed: dpkg is never run and installed.deb is not touched",
      done.returncode != 0 and "dpkg" not in calls and "installed.deb" not in calls and "sudo rm" not in calls)
n_before = len([f for f in os.listdir(work) if f.startswith("seen-")])
done, calls = update(FAIL_DPKG="1")
check("if dpkg fails, installed.deb is not replaced, the half-copied file goes, and the answer is plain",
      done.returncode != 0 and "mv -f" not in calls and "sudo rm -f /var/lib/pc-control-keep/installing.deb" in calls and "could not be installed" in done.stderr)
check("(no temporary folder is left after a failure either)", os.listdir(temp) == [])
check("a page not yet recorded goes to the router, without questions", "ssh " in first_calls and "Page updated." in first_done.stdout)
stamp = os.path.join(home, ".local", "state", "pc-control", "router-page")
check("which page it was given is remembered", open(stamp).read().split()[0] == "192.0.2.1")
done, calls = update()
check("an unchanged page leaves the router alone", done.returncode == 0 and "ssh " not in calls and "already current" in done.stdout)
open(os.path.join(kit, "router", "pc-wake.lua"), "a").write("\n-- newer\n")
done, calls = update()
check("a changed page goes to the router again", done.returncode == 0 and "root@192.0.2.1" in calls)

# ---- the router: its updater, its keys, its version and cron come with the page
lines = first_calls.splitlines()
stdin_sums = [l.split()[1] for l in lines if l.startswith("stdin ")]
check("the router gets, in this order: the updater, the keys, and then the script that puts them in place",
      stdin_sums[-3:] == [sha(("router", "pc-wake-update")), sha(("files", "release-keys.pub")), sha(("router", "setup-on-router.sh"))])
at = lambda t: next((n for n, l in enumerate(lines) if t in l), 999)  # noqa: E731
check("and that comes after the program and its start script, with the version from VERSION",
      at("/etc/init.d/pc-wake restart") < at("pc-wake-update.setup") < at("release-keys.pub.setup") < at("sh -s v1.2") < 999
      and "sh -s " + open(os.path.join(kit, "VERSION")).read().strip() in first_calls)
check("before any of that it asked which package manager, whether usign is there, and whether the router can open https",
      at("command -v apk") < at("command -v usign") < at("uclient-fetch -q -O /dev/null https://github.com") < at("f=/etc/pc-wake/pc-wake.lua") < 999)
check("the first ssh call is the one that finds out whether there is a router at all, and a router that has opkg uses opkg", "opkg" not in first_calls.split("command -v apk")[0])

done, calls = page("y\n", ROUTER_PM="apk", NO_USIGN="1")
check("a router with apk (OpenWrt 25.12): usign is installed with apk, after being asked, and the rest goes on",
      done.returncode == 0 and "apk update && apk add usign" in calls and "opkg update" not in calls and "opkg install" not in calls and "sh -s v1.2" in calls and "Page updated." in done.stdout)
done, calls = page("", NO_USIGN="1")
check("usign not wanted: it stops, says why in plain words, and puts nothing on the router",
      done.returncode != 0 and "cannot check its updates" in done.stderr and "pc-wake-update.setup" not in calls and "f=/etc/pc-wake/pc-wake.lua" not in calls)
done, calls = page(ROUTER_PM="")
check("a router with neither apk nor opkg is not taken for OpenWrt", done.returncode != 0 and "does not look like OpenWrt" in done.stderr
      and "f=/etc/pc-wake/pc-wake.lua" not in calls and "install" not in calls.replace("command -v opkg", ""))
done, calls = page("")
check("a router that has usign is not asked to install it", done.returncode == 0 and "add usign" not in calls and "install usign" not in calls)

for code, words, asks in ((1, "no SSL library", True), (5, "did not trust github.com", True), (4, "could not reach github.com", False), (7, "code 7", False), (8, "code 8", False)):
    done, calls = page("n\n", FETCH_RC=str(code))
    check("https check, exit %d: says %r, and when the fix is refused the page still goes on the router, with no promise of updates" % (code, words),
          done.returncode == 0 and words in done.stdout and "cannot look for updates until this is fixed" in done.stdout
          and "sh -s v1.2" in calls and "libustream" not in calls and "ca-bundle" not in calls and calls.count("uclient-fetch") == 1)
    if not asks:
        done, calls = page("y\ny\n", FETCH_RC=str(code))
        check("https check, exit %d: nothing is offered (a yes changes nothing)" % code, "libustream" not in calls and "ca-bundle" not in calls and calls.count("uclient-fetch") == 1)
    if asks:
        done, calls = page("y\n", FETCH_RC=str(code))
        check("https check, exit %d, fix accepted: installs it, looks again, and is content" % code,
              done.returncode == 0 and ("add libustream-mbedtls ca-bundle" in calls or "install libustream-mbedtls ca-bundle" in calls if code == 1 else "ca-bundle" in calls)
              and "cannot look for updates" not in done.stdout and calls.count("uclient-fetch") == 2)
for code in (1, 5):
    done, calls = page("y\n", FETCH_RC=str(code), FAIL_ROUTER_ADD="1")
    check("https check, exit %d, and the package cannot be installed: it says so, says the page still works, and does not stop" % code,
          done.returncode == 0 and "could not be installed" in done.stdout and "cannot look for updates until this is fixed" in done.stdout
          and "sh -s v1.2" in calls and "Page updated." in done.stdout)
done, calls = page("y\n", NO_USIGN="1", FAIL_ROUTER_ADD="1")
check("(usign is required: if it cannot be installed, setup stops)", done.returncode != 0 and "sh -s v1.2" not in calls)
done, calls = page("y\ny\n", FETCH_RC="1", ROUTER_PM="apk")
check("https check with apk: the fix is installed with apk", "apk update && apk add libustream-mbedtls ca-bundle" in calls and "opkg update" not in calls and "opkg install" not in calls)
done, calls = page("")
check("https that works says nothing and asks nothing", done.returncode == 0 and "cannot" not in done.stdout and calls.count("uclient-fetch") == 1)

version_file = os.path.join(kit, "VERSION")
good_version = open(version_file).read()
for bad in ("v1.2; touch /tmp/pwned\n", "1.2\n", "v1.2\nv9\n", "$(id)\n", ""):
    open(version_file, "w").write(bad)
    done, calls = page("")
    check("a VERSION that is not a version number (%r) never reaches a shell on the router" % bad.strip(),
          done.returncode != 0 and "sh -s" not in calls and "pwned" not in calls and "VERSION" in done.stderr)
open(version_file, "w").write(good_version)

# a change to the updater, or to the keys, or to the script that sets it up, alone reaches the router
done, calls = update()
check("(the router is current again)", done.returncode == 0 and "ssh " not in calls and "already current" in done.stdout)
for label, path, text in (("the router's updater", ("router", "pc-wake-update"), "\n# changed\n"), ("the list of keys", ("files", "release-keys.pub"), "# changed\n"),
                          ("the script that sets the updater up", ("router", "setup-on-router.sh"), "\n# changed\n")):
    with open(os.path.join(kit, *path), "a") as f:
        f.write(text)
    done, calls = update()
    check("a change to %s alone puts the router's files on again (through the page's record of what it was given)" % label,
          done.returncode == 0 and "root@192.0.2.1" in calls and "Page updated." in done.stdout)

for path in (("router", "pc-wake-update"), ("files", "release-keys.pub"), ("router", "setup-on-router.sh")):
    shutil.copy(os.path.join(ROOT, *path), os.path.join(kit, *path))  # (the loop above changed the copies)
done, calls = update("Bad User")
check("a user name that is not plain is refused before anything is installed as root", done.returncode != 0 and "Unexpected characters" in done.stderr
      and "install.json" not in calls and "dpkg" not in calls and "apt-get" not in calls)

os.makedirs(os.path.join(home, ".config", "pc-control"))
aux_dir = os.path.join(home, ".local", "share", "pc-control")
units = os.path.join(home, ".config", "systemd", "user")
os.makedirs(aux_dir)
os.makedirs(units)
open(os.path.join(home, ".config", "pc-control", "aux.json"), "w").write("{}")
# a laptop set up the old way: report.py and stats.py right in the folder, and a timer that runs the first
open(os.path.join(aux_dir, "report.py"), "w").write("# the old report.py\n")
open(os.path.join(aux_dir, "stats.py"), "w").write("# the old stats.py\n")
open(os.path.join(units, "pc-control-report.service"), "w").write("[Service]\nExecStart=/usr/bin/python3 -I %h/.local/share/pc-control/report.py\n")
done, calls = update()
version = open(os.path.join(ROOT, "VERSION")).read().strip()
check("a laptop moves to a folder for its version, with a link to it, and sends again, with no sudo",
      done.returncode == 0 and os.readlink(os.path.join(aux_dir, "current")) == version
      and sorted(os.listdir(os.path.join(aux_dir, version))) == sorted(["report.py", "stats.py", "release.py", "release.json", "release-keys.pub", "VERSION"])
      and open(os.path.join(aux_dir, version, "VERSION")).read() == version + "\n"
      and "start pc-control-report.service" in calls and "sudo " not in calls)
check("the old files are gone: stats.py, and report.py is now a link to the current one (so a timer not yet changed works)",
      not os.path.lexists(os.path.join(aux_dir, "stats.py")) and os.path.islink(os.path.join(aux_dir, "report.py")))
service = open(os.path.join(units, "pc-control-report.service")).read()
check("its timer now runs current/report.py, with a time limit", "ExecStart=/usr/bin/python3 -I %h/.local/share/pc-control/current/report.py" in service
      and "TimeoutStartSec=" in service and "daemon-reload" in calls)
check("the version folder holds the project's own files", all(open(os.path.join(aux_dir, version, n), "rb").read() == open(os.path.join(ROOT, "files", n), "rb").read()
      for n in ("report.py", "stats.py", "release.py", "release.json", "release-keys.pub")))
done, calls = update()
check("updating again changes nothing that matters", done.returncode == 0 and os.listdir(os.path.join(aux_dir)).count(version) == 1
      and os.readlink(os.path.join(aux_dir, "current")) == version)
# an edited checkout at the same version gets a folder of its own, and the first is kept
with open(os.path.join(kit, "files", "stats.py"), "a") as f:
    f.write("\n# a change\n")
done, calls = update()
check("a changed checkout at the same version is put in beside the first (which is kept)", done.returncode == 0
      and os.readlink(os.path.join(aux_dir, "current")) == version + "-2" and os.path.isdir(os.path.join(aux_dir, version)))
shutil.copy(os.path.join(ROOT, "files", "stats.py"), os.path.join(kit, "files", "stats.py"))
def uninstall(answer, dpkg_s_exit="0"):
    open(log, "w").close()
    done = subprocess.run([os.path.join(kit, "uninstall.sh")], input=answer, capture_output=True, text=True,
                          env={"HOME": home, "PATH": bin_ + ":/usr/bin:/bin", "USER": "me", "PC_CONTROL_CONF": conf,
                               "DPKG_S_EXIT": dpkg_s_exit}, timeout=60)
    with open(log) as f:
        return done, f.read()


aux = os.path.join(home, ".config", "pc-control", "aux.json")
done, calls = uninstall("n\n")
check("saying no removes nothing", done.returncode == 0 and os.path.exists(aux) and "sudo " not in calls)
done, calls = uninstall("y\n")
check("a laptop removes only its own reporter, without sudo",
      done.returncode == 0 and not os.path.exists(aux) and "sudo " not in calls and "disable" in calls)
check("and everything it held: the folders of its versions, the link, the records", not os.path.exists(aux_dir) and not os.path.exists(os.path.join(units, "pc-control-report.timer")))
done, calls = uninstall("n\n")
check("on the main PC it asks first", done.returncode == 0 and "sudo " not in calls)
done, calls = uninstall("y\n")
check("and then removes the main install (nothing is really run here)", done.returncode == 0 and "sudo userdel pcctl" in calls)

done, calls = uninstall("y\n")
ls = calls.splitlines()
at_ = lambda t: next((n for n, l in enumerate(ls) if t in l), 999)  # noqa: E731
check("the main install is taken off by purging the package, after the services and the update timer are stopped and before the user goes",
      done.returncode == 0 and at_("systemctl disable --now pc-control-update.timer") < at_("sudo dpkg --purge pc-control") < at_("sudo userdel pcctl")
      and at_("systemctl disable --now pc-panel") < at_("sudo dpkg --purge pc-control") and at_("systemctl stop pc-control-update") < at_("dpkg --purge"))
check("and the updater's own folder and the package's record go with it", "/var/lib/pc-control-update" in calls and "/var/lib/pc-control" in calls.split("rm -rf")[-1]
      and "/var/lib/pc-control-keep" in calls.split("rm -rf")[-1])
done, calls = uninstall("y\n", dpkg_s_exit="1")
check("an install made before the package (dpkg does not know it) is removed the old way, with no purge", done.returncode == 0 and "dpkg --purge" not in calls
      and "sudo userdel pcctl" in calls and "sudo rm -f /usr/lib/systemd/system-sleep/pc-control" in calls)

# where the network connection cannot be changed back
stub("nmcli", "echo Wired")
stub("sudo", 'case "$1" in nmcli) exit 1;; esac')
done, calls = uninstall("y\n")
check("an uninstall carries on past the network connection", done.returncode == 0 and "Removed." in done.stdout
      and "sudo nmcli connection modify" in calls and "sudo userdel pcctl" in calls)
check("and ends what would start the helpers again first", 0 < calls.find("session") < calls.find("(launcher|blackout)\\.py"))

shutil.rmtree(work)
print("failures:", fails)
sys.exit(bool(fails))
