"""Looking at running programs, through /proc."""
import os
import subprocess
import time

TICKS = os.sysconf("SC_CLK_TCK")


def run(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout


def pids():
    return [int(name) for name in os.listdir("/proc") if name.isdigit()]


def command_line(pid):
    with open("/proc/{}/cmdline".format(pid), "rb") as f:
        return f.read()


def arguments(pid):
    """The arguments of one of OUR processes, each whole, else an empty list."""
    try:
        if os.stat("/proc/{}".format(pid)).st_uid != os.getuid():
            return []
        return [arg.decode(errors="replace") for arg in command_line(pid).split(b"\0") if arg]
    except OSError:
        return []


def words(pid):
    """The same, cut at spaces too: some programs rewrite their command line as one long text."""
    return " ".join(arguments(pid)).split()


def flag(args, name):
    """What follows `name` in a command line, or None."""
    return args[args.index(name) + 1] if name in args[:-1] else None


def started(pid):
    """Kernel start time, which tells a process apart from a later one with the same pid."""
    try:
        with open("/proc/{}/stat".format(pid), "rb") as f:
            return f.read().rsplit(b")", 1)[1].split()[19].decode()
    except (OSError, IndexError):
        return None


def uptime():
    with open("/proc/uptime") as f:
        return float(f.read().split()[0])


def started_at(pid):
    """The clock time a process started."""
    return time.time() - uptime() + int(started(pid)) / TICKS


def session_age():
    """Seconds since session.sh (our parent) started, which is when this desktop logged in."""
    return uptime() - int(started(os.getppid())) / TICKS


def is_connection(pid):
    """RustDesk runs a connection manager ('--cm') while somebody is connected. Another person's
    account on this PC cannot pass one of its own programs off as that."""
    try:
        owner = os.stat("/proc/{}".format(pid)).st_uid
        args = command_line(pid).split(b"\0")
    except OSError:
        return False
    return ((owner == os.getuid() or owner < 1000) and b"rustdesk" in os.path.basename(args[0]).lower()
            and (b"--cm" in args or b"--cm-no-ui" in args))


class First:
    """The first running process that `matches`, found without looking into every one each time.
    The one last found is asked first, and ones already ruled out are passed over, so a check
    costs as much as the new processes. All are looked into again every `again` seconds, for one
    that has become a match since: it can be seen between being started and being named."""

    def __init__(self, matches, again):
        self.matches, self.again = matches, again
        self.found, self.passed, self.since = None, set(), -again

    def __call__(self):
        if self.found is not None and self.matches(self.found):
            return self.found
        now = time.monotonic()
        if now - self.since >= self.again:
            self.passed, self.since = set(), now
        running = pids()
        self.found = next((pid for pid in running if pid not in self.passed and self.matches(pid)), None)
        if self.found is None:
            self.passed.update(running)
        return self.found


connection = First(is_connection, 2)  # asked twice a second, for as long as the PC is on


def remote_session():
    """True while RustDesk has an incoming connection."""
    return connection() is not None
