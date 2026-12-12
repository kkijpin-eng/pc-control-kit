#!/usr/bin/env python3
"""Holds the terminal of a Claude Code session opened from the phone, so its settings can be
changed while it runs. It passes everything through untouched, and takes a handful of Claude
Code's own commands from the launcher: nothing else can be typed through it.

  session_wrap.py <record directory> <claude> [arguments...]

The socket is in your private runtime directory, so only your own account can reach it.
"""
import fcntl
import os
import pty
import re
import select
import signal
import socket
import sys
import termios
import time
import tty

ALLOWED = re.compile(
    r"/model (?:claude-[a-z0-9-]{1,40}|opusplan)"
    r"|/effort (?:low|medium|high|xhigh|max|ultracode on|ultracode off)"
    r"|/advisor (?:off|opus|sonnet|fable)"
    r"|/rename [^\x00-\x1f\x7f-\x9f]{0,59}[^\x00-\x1f\x7f-\x9f\\]"  # a last \ would not send
    r"|/remote-control [A-Za-z0-9._-]{1,60}")
# Claude Code asks this before changing model or effort in a conversation already under way.
CONFIRM = ("Switchmodel?", "Changeeffortlevel?")
# What it says once a change has gone in. Spaces are left out: the screen is drawn in pieces.
DONE = {"/model": ("Setmodelto",), "/effort": ("Seteffortlevelto", "Ultracodeon", "Ultracodeoff"),
        "/advisor": ("Advisorsetto", "Advisordisabled"), "/rename": ("Sessionrenamedto",),
        "/remote-control": ("remote-controlisactive",)}
ESCAPES = re.compile(rb"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|P[^\x1b]*\x1b\\|O.|.)", re.S)
# What a terminal says by itself. Every other key counts as you doing something.
REPLIES = re.compile(rb"\x1b(?:\[[?>][0-9;]*(?:c|u|\$y)|\[[0-9]+;[0-9]+R|\[[IO]|\[<[0-9;]*[Mm]"
                     rb"|\][^\x07\x1b]*(?:\x07|\x1b\\)|P[^\x1b]*\x1b\\)")
PASTE = (b"\x1b[200~", b"\x1b[201~")
QUIET = 3  # seconds without a key press before a command may be typed


class Box:
    """Whether you may have something half typed or a menu open. Wrong only on the careful side."""
    def __init__(self):
        self.dirty, self.unsure, self.pasting, self.last, self.before = False, False, False, 0.0, 0

    def keys(self, data):
        for part in re.split(b"(" + b"|".join(map(re.escape, PASTE)) + b")", data):
            if part == PASTE[0]:
                self.pasting = self.dirty = True
            elif part == PASTE[1]:
                self.pasting = False
            elif part and not self.pasting:
                self.typed(part)

    def typed(self, data):
        keys = REPLIES.sub(b"", data)
        if keys:
            self.last = time.monotonic()
        # Esc, arrows, Tab and Ctrl keys can open a menu or bring back text that Enter would act on,
        # and nothing on screen is read to find out: only Ctrl+C is taken to have put that right.
        if ESCAPES.search(keys) or any(b < 32 and b not in (3, 8, 13) for b in ESCAPES.sub(b"", keys)):
            self.unsure = True
        for byte in ESCAPES.sub(b"", keys):
            if byte == 3:
                self.dirty = self.unsure = False
            elif byte == 13:
                self.dirty = self.before == 92  # a line ending in \ carries on
            elif byte >= 32 and byte != 127:
                self.dirty = True
            self.before = byte

    def free(self):
        return not (self.dirty or self.unsure or self.pasting) and time.monotonic() - self.last >= QUIET


def drawn(output):
    return re.sub(r"\s+", "", ESCAPES.sub(b"", output).decode("utf-8", "replace"))


def seen(output):
    """The confirmation question in what was just drawn, if there is one."""
    return any(question in drawn(output) for question in CONFIRM)


def done(command, output):
    return any(words in drawn(output) for words in DONE[command.split(" ", 1)[0]])


def winsize(source, target):
    try:
        fcntl.ioctl(target, termios.TIOCSWINSZ, fcntl.ioctl(source, termios.TIOCGWINSZ, b"\0" * 8))
    except OSError:
        pass


def listen(record, pid):
    folder = os.path.join(os.path.dirname(record), "pc-control-ctl")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    os.chmod(folder, 0o700)
    path = os.path.join(folder, "{}.sock".format(pid))
    if os.path.lexists(path):
        os.unlink(path)
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(path)
    os.chmod(path, 0o600)
    server.listen(4)
    return server, path


def note(record, pid):
    """The same line the panel has always read to know a session came from the phone."""
    with open("/proc/{}/stat".format(pid)) as f:
        start = f.read().rsplit(")", 1)[1].split()[19]
    os.makedirs(record, mode=0o700, exist_ok=True)
    with open(os.path.join(record, str(pid)), "w") as f:
        f.write(start + "\n")


def relay(master, server):
    box, to_child = Box(), b""
    job = None  # {"conn", "command", "step": "enter"|"watch"|"confirmed", "at", "out"}

    def finish(answer):
        nonlocal job
        try:
            job["conn"].sendall(answer)
        except OSError:
            pass
        job["conn"].close()
        job = None

    while True:
        reading = [master] + ([0] if len(to_child) < 65536 else []) + ([server] if server and not job else [])
        wait = max(0.0, job["at"] - time.monotonic()) if job else None
        try:
            ready, writable, _ = select.select(reading, [master] if to_child else [], [], wait)
        except InterruptedError:
            continue
        if master in writable:
            to_child = to_child[os.write(master, to_child):]
        if master in ready:
            try:
                data = os.read(master, 65536)
            except OSError:
                data = b""
            if not data:
                break
            view = memoryview(data)
            while view:
                view = view[os.write(1, view):]
            if job and job["step"] != "enter":
                job["out"] = (job["out"] + data)[-65536:]
                if done(job["command"], job["out"]):
                    finish(b"ok")
                elif job["step"] == "watch" and seen(job["out"]):
                    to_child += b"\r"  # you asked for this change from the page
                    job.update(step="confirmed", at=time.monotonic() + 6, out=b"")
        if 0 in ready:
            data = os.read(0, 65536)
            if not data:
                break
            box.keys(data)
            to_child += data
            if job and job["step"] == "enter" and not box.free():
                finish(b"typed")  # you started typing: leave it to you
        if server in ready:
            conn = server.accept()[0]
            conn.settimeout(1)
            try:
                command = conn.recv(256).decode("utf-8")
            except (OSError, UnicodeError):
                command = ""
            job = {"conn": conn, "command": command, "step": "enter", "at": time.monotonic() + 0.4, "out": b""}
            if not ALLOWED.fullmatch(command):
                finish(b"bad")
            elif not box.free():
                finish(b"typed")
            else:
                # Typed first, sent a moment later: all at once it would read as a paste.
                to_child += command.encode()
        elif job and time.monotonic() >= job["at"]:
            if job["step"] == "enter":
                to_child += b"\r"
                job.update(step="watch", at=time.monotonic() + 6)
            else:
                finish(b"unconfirmed")  # nothing said it happened, so do not claim it did
    if job:
        finish(b"closed")


def main():
    record, claude, args = sys.argv[1], sys.argv[2], sys.argv[2:]
    plain = lambda: os.execv(claude, args)
    if not os.isatty(0) or not os.isatty(1):
        note(record, os.getpid())
        plain()
    try:
        before = termios.tcgetattr(0)
        ready_read, ready_write = os.pipe()
        pid, master = pty.fork()
    except OSError:
        note(record, os.getpid())
        plain()
    if pid == 0:
        os.close(ready_write)
        os.read(ready_read, 1)  # until the window size is set
        os.close(ready_read)
        try:
            plain()
        finally:
            os._exit(127)
    os.close(ready_read)
    winsize(0, master)
    server = path = None
    try:
        note(record, pid)
        server, path = listen(record, pid)
    except OSError as e:
        print("pc-control: settings cannot be changed in place:", e, file=sys.stderr)
    os.write(ready_write, b"x")
    os.close(ready_write)

    def stop(number, _):
        try:
            os.kill(pid, number)
        except OSError:
            pass

    for number in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(number, stop)
    signal.signal(signal.SIGWINCH, lambda *_: winsize(0, master))
    try:
        tty.setraw(0)
        relay(master, server)
    except OSError:
        pass  # the terminal went away
    finally:
        try:
            termios.tcsetattr(0, termios.TCSADRAIN, before)
        except (OSError, termios.error):
            pass
        os.close(master)  # a session still running is told its terminal has closed
        if path:
            try:
                os.unlink(path)
            except OSError:
                pass
    status = os.waitpid(pid, 0)[1]
    code = os.waitstatus_to_exitcode(status)
    sys.exit(code if code >= 0 else 128 - code)


if __name__ == "__main__":
    main()
