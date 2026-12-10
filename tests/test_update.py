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
stub("sudo", 'case "$1" in python3) echo me@x.test;; esac')  # nothing else is really run
stub("ssh", '''case "$*" in
*"status --json"*) echo '{"Self": {"DNSName": "router.t.ts.net."}}';;
*cat\\ *) cat >/dev/null;;
esac''')
stub("ip", '''case "$*" in
*route*) echo "default via 192.0.2.1 dev lo";;
*) echo "1: lo inet 192.0.2.5/24 brd 192.0.2.255 scope global lo";;
esac''')
stub("cat", 'case "$1" in /sys/class/net/*) echo 02:00:00:00:00:01;; *) exec /bin/cat "$@";; esac')


def update():
    open(log, "w").close()
    done = subprocess.run([os.path.join(kit, "update.sh")], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                          env={"HOME": home, "PATH": bin_ + ":/usr/bin:/bin", "USER": "me", "PC_CONTROL_CONF": conf},
                          timeout=60)
    with open(log) as f:
        return done, f.read()


done, calls = update()
check("a computer that was never set up is told so", done.returncode != 0 and "run ./setup.sh" in done.stderr)

open(os.path.join(conf, "config.json"), "w").write("{}")
done, calls = update()
check("the main PC gets the files", done.returncode == 0 and "session_wrap.py" in calls and "systemctl restart" in calls)
check("a page not yet recorded goes to the router, without questions", "ssh " in calls and "Page updated." in done.stdout)
stamp = os.path.join(home, ".local", "state", "pc-control", "router-page")
check("which page it was given is remembered", open(stamp).read().split()[0] == "192.0.2.1")
done, calls = update()
check("an unchanged page leaves the router alone", done.returncode == 0 and "ssh " not in calls and "already current" in done.stdout)
open(os.path.join(kit, "router", "pc-wake.lua"), "a").write("\n-- newer\n")
done, calls = update()
check("a changed page goes to the router again", done.returncode == 0 and "root@192.0.2.1" in calls)

os.makedirs(os.path.join(home, ".config", "pc-control"))
os.makedirs(os.path.join(home, ".local", "share", "pc-control"))
open(os.path.join(home, ".config", "pc-control", "aux.json"), "w").write("{}")
done, calls = update()
check("a laptop gets its two files and sends again, with no sudo",
      done.returncode == 0 and os.path.exists(os.path.join(home, ".local", "share", "pc-control", "stats.py"))
      and "start pc-control-report.service" in calls and "sudo " not in calls)
def uninstall(answer):
    open(log, "w").close()
    done = subprocess.run([os.path.join(kit, "uninstall.sh")], input=answer, capture_output=True, text=True,
                          env={"HOME": home, "PATH": bin_ + ":/usr/bin:/bin", "USER": "me", "PC_CONTROL_CONF": conf}, timeout=60)
    with open(log) as f:
        return done, f.read()


aux = os.path.join(home, ".config", "pc-control", "aux.json")
done, calls = uninstall("n\n")
check("saying no removes nothing", done.returncode == 0 and os.path.exists(aux) and "sudo " not in calls)
done, calls = uninstall("y\n")
check("a laptop removes only its own reporter, without sudo",
      done.returncode == 0 and not os.path.exists(aux) and "sudo " not in calls and "disable" in calls)
done, calls = uninstall("n\n")
check("on the main PC it asks first", done.returncode == 0 and "sudo " not in calls)
done, calls = uninstall("y\n")
check("and then removes the main install (nothing is really run here)", done.returncode == 0 and "sudo userdel pcctl" in calls)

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
