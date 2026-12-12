#!/usr/bin/env python3
"""The terminal wrapper, run in a real terminal around a stand-in for Claude Code."""
import fcntl, os, pty, select, shutil, signal, socket, struct, sys, tempfile, termios, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "files"))
import session_wrap as w

fails = 0
def check(name, ok):
    global fails; fails += not ok; print("ok  " if ok else "FAIL", name)

for good in ("/model claude-opus-5-5", "/effort ultracode on", "/effort ultracode off", "/advisor off", "/rename My work", "/remote-control my-pc"):
    check("allowed: " + good, bool(w.ALLOWED.fullmatch(good)))
for bad in ("hello", "/bash ls", "/effort ultracode", "/effort ultracode maybe", "!ls", "/model x; ls", "/model claude-x\r!ls", "/rename a\nb", "/rename a\x1b[31m",
            "/advisor off ", "/permissions", "/remote-control a b"):
    check("refused: " + ascii(bad), not w.ALLOWED.fullmatch(bad))

box = w.Box(); box.keys(b"hel"); check("typing makes the box dirty", box.dirty and not box.free())
box.keys(b"\r"); check("sending it cleans the box", not box.dirty)
for name, keys in (("Esc twice", b"\x1b\x1b"), ("Ctrl+R", b"\x12"), ("Tab", b"\t"), ("Shift+Tab", b"\x1b[Z"), ("an arrow", b"\x1b[A"),
                   ("a CSI-u key", b"\x1b[104u"), ("Ctrl+J", b"\n")):
    box = w.Box(); box.keys(keys); box.keys(b"\r"); box.last = 0
    check("not free after " + name, not box.free())
    box.keys(b"\x03"); box.last = 0; check("Ctrl+C frees it after " + name, box.free())
box = w.Box(); box.keys(b"a\\\r"); box.last = 0; check("a line carried on is still half typed", not box.free())
box.keys(b"\x03"); box.last = 0; check("clearing and waiting frees it", box.free())
box.keys(b"\x1b[I\x1b[?62;c\x1b[<0;1;1M\x1b]11;rgb:0/0/0\x07"); check("what the terminal says by itself is not typing", box.free())
box.keys(b"\x1b[200~a\rb\x1b[201~"); check("a pasted new line does not send", box.dirty)
check("the confirmation is recognised through drawing codes", w.seen(b"\x1b[1mSwitch\x1b[3Cmodel?\x1b[0m"))

work = tempfile.mkdtemp(prefix="pc-wrap-")
record = os.path.join(work, "pc-control-claude")
fake = os.path.join(work, "claude")
log = os.path.join(work, "got")
with open(fake, "w") as f:
    f.write('''#!/usr/bin/env python3
import os, sys, tty, fcntl, termios, struct
tty.setraw(0)
rows, cols = struct.unpack("HHHH", fcntl.ioctl(0, termios.TIOCGWINSZ, bytes(8)))[:2]
print("ready", rows, cols, sys.argv[1:], flush=True)
line = last = b""
while True:
    c = os.read(0, 1)
    if c in (b"", b"q") and not line: break
    if c != b"\\r": line += c; continue
    open(%r, "ab").write(line + b"\\n")
    if line.startswith(b"/model"): os.write(1, b"Switch model?")
    elif line.startswith(b"/effort"): os.write(1, b"Set effort level to x")
    elif not line and last.startswith(b"/model"): os.write(1, b"Set model to x")
    last = line
    line = b""
sys.exit(7)
''' % log)
os.chmod(fake, 0o755)

pid, term = pty.fork()
if pid == 0:
    fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", 33, 101, 0, 0))
    os.execv(sys.executable, [sys.executable, "-I", "-B", os.path.join(HERE, "..", "files", "session_wrap.py"), record, fake, "--x"])
seen = b""
def read(seconds, until=None):
    global seen
    end = time.time() + seconds
    while time.time() < end and not (until and until in seen):
        if select.select([term], [], [], 0.05)[0]:
            try: seen += os.read(term, 4096)
            except OSError: return
read(10, b"ready 33 101")
check("claude starts with the window's size and its arguments", b"ready 33 101 ['--x']" in seen)
child = int(os.listdir(record)[0])
start = open("/proc/%d/stat" % child).read().rsplit(")", 1)[1].split()[19]
check("claude is recorded as opened from the phone", open(os.path.join(record, str(child))).read().strip() == start)
sock = os.path.join(work, "pc-control-ctl", "%d.sock" % child)
check("the socket is private", os.stat(sock).st_mode & 0o777 == 0o600 and os.stat(os.path.dirname(sock)).st_mode & 0o777 == 0o700)

def ask(command):
    s = socket.socket(socket.AF_UNIX); s.settimeout(10); s.connect(sock); s.sendall(command.encode())
    answer, end = None, time.time() + 10
    s.setblocking(False)
    while answer is None and time.time() < end:
        read(0.1)
        try: answer = s.recv(16)
        except BlockingIOError: pass
    return answer
def got():
    return open(log, "rb").read().split(b"\n")[:-1] if os.path.exists(log) else []

check("anything but its commands is refused", ask("rm -rf /") == b"bad" and got() == [])
check("silence is not taken for success", ask("/advisor off") == b"unconfirmed")
os.remove(log)
check("a command is typed and sent", ask("/effort high") == b"ok" and got() == [b"/effort high"])
os.write(term, b"half"); read(0.5)
check("never typed on top of your own text", ask("/effort low") == b"typed" and got() == [b"/effort high"])
os.write(term, b"\r"); read(w.QUIET + 0.5)
check("your typing passes straight through", got()[-1] == b"half")
check("and the confirmation is answered once", ask("/model claude-opus-5-5") == b"ok" and got()[-2:] == [b"/model claude-opus-5-5", b""])
os.write(term, b"q"); read(5)
status = os.waitpid(pid, 0)[1]
check("claude's exit code is passed on", os.waitstatus_to_exitcode(status) == 7)
check("the socket is removed afterwards", not os.path.exists(sock))
shutil.rmtree(work)
print("failures:", fails)
sys.exit(bool(fails))
