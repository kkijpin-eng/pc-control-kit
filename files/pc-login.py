#!/usr/bin/python3
"""Log the desktop user in at the login screen, for the panel. Runs as root.

The password arrives on a socket only the panel's user (pcctl) can use. It is
handed to PAM (which also unlocks the encrypted home folder) and is never
stored, logged, or put in a command line.
"""
import json
import os
import pwd
import re
import select
import signal
import socket
import stat
import struct
import subprocess
import sys
import time

INSTALL = "/etc/pc-control/install.json"  # written by setup.sh: which user's desktop this logs in
USER = HOME = COUNTER = ""  # set from it when the program starts, by configure()
RUN = "/run/pc-login"
SOCK = RUN + "/login.sock"
MARKER = RUN + "/web"  # tells the new desktop session to lock itself
REMOTE = RUN + "/remote"  # last time RustDesk had a connection at the login screen
DROPIN = "/etc/lightdm/lightdm.conf.d/99-pc-control-once.conf"  # exists only during a login
MAX_FAILS, LOCKOUT = 5, 900
ANSWER_WITHIN = 30  # seconds to check a password: the panel waits 40
FAILS = "/var/lib/pc-login/fails"  # kept across restarts, so a reboot does not reset the lockout


def load_fails():
    try:
        with open(FAILS) as f:
            return [float(line) for line in f.read().split()][-MAX_FAILS:]
    except (OSError, ValueError):
        return []


def save_fails():
    try:
        with open(FAILS, "w") as f:
            f.write("\n".join(map(str, fails)))
    except OSError as e:
        print("pc-login: could not save the lockout:", type(e).__name__, file=sys.stderr)


fails = load_fails()  # clock times of recent wrong passwords


def read_install(path=INSTALL, owner=0):
    """(desk user, PC name) from install.json. This program runs as root and puts the user in paths and commands,
    so the file must be root's own, not writable by others, and hold exactly the two values in their plain form."""
    try:
        parent = os.lstat(os.path.dirname(path))
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
            info = os.fstat(f.fileno())
            data = f.read(4097)
        if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != owner or parent.st_mode & 0o022:
            raise ValueError("its folder is not root's")
        if not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_mode & 0o022 or len(data) > 4096:
            raise ValueError("it is not root's own file")
        found = json.loads(data.decode("ascii"))
        if not isinstance(found, dict) or set(found) != {"desk_user", "pc_name"}:
            raise ValueError("it does not hold exactly desk_user and pc_name")
        user, name = found["desk_user"], found["pc_name"]
        if not (isinstance(user, str) and re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", user, re.ASCII)
                and isinstance(name, str) and re.fullmatch(r"[a-z0-9-]{1,63}", name, re.ASCII)):
            raise ValueError("a value is not in its plain form")
        if pwd.getpwnam(user).pw_uid < 1000:
            raise ValueError("the user is not a person's account")
    except (OSError, KeyError, ValueError) as e:  # KeyError: no such user. Never started on a guess.
        raise SystemExit("pc-login: cannot use %s: %s" % (path, e if isinstance(e, ValueError) else type(e).__name__))
    return user, name


def configure(user):
    global USER, HOME, COUNTER
    USER, HOME = user, "/home/" + user
    COUNTER = "/dev/shm/ecryptfs-" + user + "-Private"  # how many sessions hold the home folder


def run(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=30).stdout


def graphical_session():
    for line in run("/usr/bin/loginctl", "list-sessions", "--no-legend").splitlines():
        if not line.strip():
            continue
        p = dict(l.split("=", 1) for l in run("/usr/bin/loginctl", "show-session", line.split()[0],
                 "-p", "Name", "-p", "Type", "-p", "Class").splitlines() if "=" in l)
        if p.get("Name") == USER and p.get("Class") == "user" and p.get("Type") in ("x11", "wayland"):
            return True
    return False


def rustdesk_processes():
    """(uid, arguments) of RustDesk processes that do not belong to the desktop user."""
    mine = pwd.getpwnam(USER).pw_uid
    found = set()
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                args = f.read().split(b"\0")
            uid = os.stat(f"/proc/{pid}").st_uid
        except OSError:
            continue
        if uid != mine and b"rustdesk" in os.path.basename(args[0]).lower():
            found.add((uid, b" ".join(args).decode(errors="replace").strip()))
    return found


WATCH_EVERY = 2  # seconds
seen = set()


def watch():
    """Note RustDesk connections made at the login screen, so the new desktop knows
    whether the person logging in was remote."""
    global seen
    now = rustdesk_processes()
    if now != seen:
        # never the command lines themselves: one could carry a password
        print("rustdesk outside the desktop:", sorted((uid, bool({"--cm", "--cm-no-ui"} & set(a.split()))) for uid, a in now), flush=True)
        seen = now
    if any({"--cm", "--cm-no-ui"} & set(args.split()) for _, args in now):
        with open(REMOTE, "w"):
            pass


def holders():
    try:
        with open(COUNTER) as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return 0


def pam_open(password):
    """Check the password and open a PAM session, which mounts the home folder."""
    import PAM

    def answer(_auth, queries, *_):
        return [(password if kind == PAM.PAM_PROMPT_ECHO_OFF else "", 0) for _, kind in queries]

    auth = PAM.pam()
    auth.start("pc-login", USER, answer)
    try:
        auth.authenticate()
        auth.acct_mgmt()
    except PAM.error:
        return None
    auth.setcred(PAM.PAM_ESTABLISH_CRED)
    auth.open_session()
    return auth


def remove(path):
    if os.path.exists(path):
        os.unlink(path)


def ensure_login_screen():
    """A failed login must leave a login screen behind. A running one is left alone."""
    if run("/usr/bin/systemctl", "is-active", "lightdm").strip() != "active":
        run("/usr/bin/systemctl", "reset-failed", "lightdm")
        run("/usr/bin/systemctl", "start", "lightdm")


def login(password, report):
    """Runs in a child process. report() answers the panel as early as possible."""
    session = pam_open(password)
    if session is None:
        return report(b"bad")
    try:
        if not os.path.ismount(HOME):
            return report(b"error")  # never start a desktop on a locked home folder
        report(b"ok")
        open(MARKER, "w").close()
        try:
            with open(DROPIN, "w") as f:
                f.write(f"[Seat:*]\nautologin-user={USER}\nautologin-user-timeout=0\n")
            run("/usr/bin/systemctl", "restart", "lightdm")
            for _ in range(60):
                time.sleep(1)
                if graphical_session():
                    print("desktop session started")
                    return
            print("desktop session did not appear", file=sys.stderr)
            remove(MARKER)
        finally:
            remove(DROPIN)
            if not graphical_session():
                ensure_login_screen()
    finally:
        # Drop our hold on the home folder, unless that would unmount it under a
        # desktop that never took a hold of its own.
        if graphical_session() and holders() <= 1:
            print("keeping the home folder mounted: the desktop holds no count of its own", file=sys.stderr)
        else:
            session.close_session()


def handle(password):
    """Returns (reply for the panel, child pid to wait for or None)."""
    now = time.time()
    fails[:] = [min(t, now) for t in fails if now - t < LOCKOUT]
    if len(fails) >= MAX_FAILS:
        return b"locked", None
    if graphical_session():
        return b"session", None
    read, write = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(read)
        sent = []

        def report(word):
            if not sent:
                sent.append(os.write(write, word))
                os.close(write)

        try:
            login(password, report)
        except Exception as e:  # the type only: messages must never carry input
            print("login failed:", type(e).__name__, file=sys.stderr)
            report(b"error")
        sys.stdout.flush()
        os._exit(0)
    os.close(write)
    if select.select([read], [], [], ANSWER_WITHIN)[0]:
        result = os.read(read, 16) or b"error"
    else:  # stuck: without this, nobody could log in from the phone until a restart
        os.kill(pid, signal.SIGKILL)
        result = b"error"
    os.close(read)
    if result == b"bad":
        fails.append(now)
        save_fails()
    return result, pid


def main():
    configure(read_install(INSTALL)[0])
    remove(DROPIN)  # left over from a power cut
    allowed = pwd.getpwnam("pcctl")
    remove(SOCK)
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(SOCK)
    os.chown(SOCK, 0, allowed.pw_gid)
    os.chmod(SOCK, 0o660)
    server.listen(4)
    server.settimeout(WATCH_EVERY)  # a login is taken at once, whatever this is
    while True:
        try:
            watch()
        except OSError as e:
            print("pc-login:", type(e).__name__, file=sys.stderr)
        try:
            conn, _ = server.accept()
        except socket.timeout:
            continue
        child = None
        with conn:
            try:
                conn.settimeout(5)
                creds = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
                if struct.unpack("3i", creds)[1] != allowed.pw_uid:
                    continue
                password = conn.recv(1024).decode()
                if password:
                    result, child = handle(password)
                    print("login attempt:", result.decode(), flush=True)
                    conn.sendall(result)
                del password
            except (OSError, UnicodeError, subprocess.SubprocessError) as e:
                print("pc-login:", type(e).__name__, file=sys.stderr)
        if child:
            os.waitpid(child, 0)


if __name__ == "__main__":
    main()
