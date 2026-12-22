"""Run:  python3 -B -u tests/test_pc_control.py
Lock, screen, launch and kill commands are all faked; nothing on the PC changes."""
import builtins, io, json, os, pwd, socket, subprocess, signal, sys, threading, time
real_thread = threading.Thread
import shutil, tempfile
HERE = tempfile.mkdtemp(prefix="pc-control-test-"); os.environ["XDG_RUNTIME_DIR"] = HERE; os.environ["HOME"] = os.path.join(HERE, "home")  # nothing is written to the project
SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "files", "")
real_run, real_popen, real_kill, real_sleep = subprocess.run, subprocess.Popen, os.kill, time.sleep
fails = 0
def check(n, ok):
    global fails; fails += not ok
    if not ok: print("FAIL", n)
    else: print("ok  ", n)
st = {"locked": False, "bright": "1", "deactivate": True, "monitor": "On", "cm": False}
spawned, killed = [], []
def fake_run(cmd, **k):
    out = ""
    if cmd[0] == "cinnamon-screensaver-command":
        if cmd[1] == "--lock": st["locked"] = True
        if cmd[1] == "--deactivate" and st["deactivate"]: st["locked"] = False
        if cmd[1] == "-q": out = "The screensaver is " + ("active" if st["locked"] else "inactive")
    elif cmd[0] == "xrandr":
        if "--brightness" in cmd: st["bright"] = cmd[-1]
        else: out = "DP-2 connected"
    elif cmd[0] == "xset":
        if cmd[1] == "q": out = "Monitor is " + st["monitor"]
        else: st["monitor"] = "On" if cmd[-1] == "on" else "Off"
    return subprocess.CompletedProcess(cmd, 0, out, "")
class P:
    def __init__(s, c, **k): spawned.append(c); s.stdin = s
    def close(s): pass
    def wait(s, **k): pass
os.makedirs(os.environ["HOME"], exist_ok=True)
def load(f, upto):
    ns = {"__name__": "t"}; exec(compile(open(SRC + f).read().split(upto)[0], f, "exec"), ns); return ns
class Program:
    """Several modules as one: a name is read from the first that has it, and replaced in all of them."""
    def __init__(self, *names): self.modules = [__import__(name) for name in names]
    def __getitem__(self, k): return next(getattr(m, k) for m in self.modules if hasattr(m, k))
    def __setitem__(self, k, v):
        for m in [m for m in self.modules if hasattr(m, k)] or self.modules[:1]: setattr(m, k, v)
    def update(self, d=(), **kw):
        for k, v in {**dict(d), **kw}.items(): self[k] = v
sys.path.insert(0, SRC)
subprocess.run, subprocess.Popen = fake_run, P
os.kill = lambda p, s: killed.append(p)
time.sleep = lambda s: None
# blackout: lock state is never changed
b = Program("blackout")
for before, during in [(False, False), (True, True), (True, False), (False, True)]:
    st.update(locked=before); b["blank"](); black = st["bright"] == "0"; st["locked"] = during; b["restore"]()
    check(f"blackout {before}->{during}: blanks, restores, lock stays {during}", black and st["bright"] == "1" and st["locked"] == during)
b["remote_session"] = lambda: False
rm = os.path.join(HERE, "remote"); b["REMOTE"], b["WEB_LOGIN"] = rm, os.path.join(HERE, "web-none")
b["session_age"] = lambda: 5.0
check("desk login: not treated as remote", not b["logged_in_remotely"]())
open(rm, "w").close(); check("RustDesk at the login screen: remote", b["logged_in_remotely"]())
os.utime(rm, (time.time() - 100,) * 2); check("old RustDesk connection does not count", not b["logged_in_remotely"]())
b["grace"] = True; check("grace blacks a fresh remote login", b["wanted"]())
b["session_age"] = lambda: 31.0; check("grace ends after 30 s", not b["wanted"]())
b["session_age"] = lambda: 5.0; b["grace"] = True; b["remote_session"] = lambda: True; b["wanted"]()
b["remote_session"] = lambda: False; check("grace ends once RustDesk has reconnected", not b["wanted"]())
open(b["REQUEST"], "w").close(); b["blank"]()
try: b["stop"]()
except SystemExit: pass
check("restart while wanted stays black", st["bright"] == "0")
os.unlink(b["REQUEST"])
try: b["stop"]()
except SystemExit: pass
check("restored once not wanted", st["bright"] == "1")
# launcher
n = Program("launcher", "claude_sessions", "display", "transcripts", "masking", "plan", "models", "procs")
real_dbus = n["dbus"]
class Bus:
    broken = False
    def call_blocking(s, svc, path, iface, method, sig, args, timeout):
        if s.broken: raise real_dbus.DBusException("down")
        if method == "GetActive": return st["locked"]
        if method == "Lock": st["locked"] = True
        if method == "SetActive" and st["deactivate"]: st["locked"] = args[0]
fake_bus = Bus()
n["dbus"] = type("D", (), {"SessionBus": staticmethod(lambda: fake_bus), "DBusException": real_dbus.DBusException})
class Ev:
    def __init__(s): s.n = 0
    def wait(s, t): s.n += 1; return True
    def set(s): pass
n["threading"].Thread = lambda **k: type("T", (), {"start": lambda self: None, "join": lambda self, **k: None})()
def h(verb):
    r = json.loads(n["handle"](verb))
    return r if verb == b"status" else (b"ok" if r["ok"] else b"no")
st.update(locked=True); check("unlock works", h(b"unlock") == b"ok" and not st["locked"])
st.update(locked=True, deactivate=False); check("unlock that fails says so", h(b"unlock") == b"no" and st["locked"])
st.update(deactivate=True, locked=False); check("lock", h(b"lock") == b"ok" and st["locked"])
for lk in (True, False):
    st["locked"] = lk; h(b"screen-off"); a = os.path.exists(n["BLACK"]); h(b"screen-on")
    check(f"screen off/on leaves lock={lk}", a and not os.path.exists(n["BLACK"]) and st["locked"] == lk)
check("inhibitor requested", any("systemd-inhibit" in str(c[0]) for c in spawned))
for cm, want in ((False, "Off"), (True, "On")):
    st["monitor"] = "On"; n["remote_session"] = lambda: cm
    n["screen"].keep_dark(Ev()); check(f"monitor forced off unless RustDesk (rustdesk={cm})", st["monitor"] == want)
h(b"claude-code-close 1"); h(b"claude-code-close %d" % os.getppid())
check("close refuses pids that are not Claude sessions", not killed)
for bad in (b"claude-code-close -1", b"claude-code-close 12; rm", b"claude-code-close", b"nonsense"):
    check(f"rejects {bad!r}", h(bad) == b"no")
decoy = real_popen(["claude", "60"], executable="/usr/bin/sleep"); real_sleep(0.2)
os.makedirs(n["MINE"], exist_ok=True)
mk = os.path.join(n["MINE"], str(decoy.pid))
open(mk, "w").write("123"); check("stale marker (other start time) not closable", h(b"claude-code-close %d" % decoy.pid) == b"no" and not killed)
os.system(f"awk '{{print $22}}' /proc/{decoy.pid}/stat > {mk}")  # same awk as claude-code.sh
check("phone-opened session listed as mine", [s for s in n["sessions"]() if s["pid"] == decoy.pid and s["phone"]])
check("phone-opened session closable", h(b"claude-code-close %d" % decoy.pid) == b"ok" and killed == [decoy.pid])
real_kill(decoy.pid, signal.SIGTERM); decoy.wait(timeout=5)
spawned.clear(); h(b"claude-code"); h(b"claude-code"); check("double tap opens one", len(spawned) == 1)
n["opened_at"].clear(); h(b"claude-code"); check("later tap opens another", len(spawned) == 2)
check("opens in ~/Claude", "--working-directory=" + os.path.expanduser("~/Claude") in spawned[-1])
st["monitor"] = "unknown (DPMS is Disabled)"; n["remote_session"] = lambda: False
n["screen"].keep_dark(Ev()); check("forces off when DPMS state is not reported", st["monitor"] == "Off")
# titles and PC-opened sessions (decoy registry and transcripts)
home = os.path.join(HERE, "home"); reg = os.path.join(home, ".claude", "sessions"); proj = os.path.join(home, ".claude", "projects", "p")
os.makedirs(reg, exist_ok=True); os.makedirs(proj, exist_ok=True)
for f in os.listdir(reg): os.unlink(os.path.join(reg, f))
n["HOME"], n["REGISTRY"] = home, reg
sid = "11111111-2222-3333-4444-555555555555"; tp = os.path.join(proj, sid + ".jsonl")
other = real_popen(["claude", "60"], executable="/usr/bin/sleep"); real_sleep(0.2)
def entry(**kw):
    d = {"pid": other.pid, "procStart": n["started"](other.pid), "kind": "interactive", "entrypoint": "cli", "sessionId": sid, "name": "dir-30", "nameSource": "derived"}
    d.update(kw); json.dump(d, open(os.path.join(reg, "x.json"), "w"))
def line(t, k, v): return json.dumps({"type": t, k: v}, separators=(",", ":")) + "\n"
def one(): return [s for s in n["sessions"]() if s["pid"] == other.pid]
entry(); open(tp, "w").close(); n["titles"].clear()
check("no title yet -> New session, not dir-30", one()[0]["name"] == "New session" and not one()[0]["phone"])
open(tp, "w").write(line("ai-title", "aiTitle", "Old") + line("ai-title", "aiTitle", "Newest"))
check("newest ai-title wins", one()[0]["name"] == "Newest")
open(tp, "a").write("x" * 400000 + "\n"); check("title kept once it leaves the tail", one()[0]["name"] == "Newest")
n["titles"].clear(); check("title before the tail found on first read", one()[0]["name"] == "Newest")
open(tp, "a").write(line("custom-title", "customTitle", "Renamed") + line("ai-title", "aiTitle", "Later"))
check("custom title beats ai title", one()[0]["name"] == "Renamed")
killed.clear()
check("PC-opened listed session closable", h(b"claude-code-close %d" % other.pid) == b"ok" and killed == [other.pid])
killed.clear(); entry(procStart="1")
check("stale registry entry not closable", h(b"claude-code-close %d" % other.pid) == b"no" and not killed)
entry(sessionId="../../*"); check("bad session id gives no title", one()[0]["name"] == "New session")
entry(kind="background"); check("non-interactive not listed or closable", not one() and h(b"claude-code-close %d" % other.pid) == b"no")
real_kill(other.pid, signal.SIGTERM); other.wait(timeout=5)
fake_bus.broken = True; st.update(locked=True, deactivate=True); n["bus"] = None
check("D-Bus down: falls back to the command to unlock", h(b"unlock") == b"ok" and not st["locked"])
check("D-Bus down: falls back to lock", h(b"lock") == b"ok" and st["locked"])
fake_bus.broken = False
reply = json.loads(n["handle"](b"lock")); check("action reply carries state", reply["ok"] and reply["locked"] and "sessions" in reply)
sid2 = "99999999-2222-3333-4444-555555555555"; tp2 = os.path.join(proj, sid2 + ".jsonl"); n["titles"].clear(); n["paths"].clear()
open(tp2, "w").write(line("ai-title", "aiTitle", "A") + line("ai-title", "aiTitle", "B")[:-9]); check("half-written line ignored", n["title"](sid2) == "A")
open(tp2, "a").write(line("ai-title", "aiTitle", "B")[-9:]); check("finished line picked up", n["title"](sid2) == "B")
threading.Thread = real_thread
n["acting"].acquire()
a, b_ = socket.socketpair(); real_thread(target=n["serve"], args=(a, os.getuid()), daemon=True).start()
c, d_ = socket.socketpair(); real_thread(target=n["serve"], args=(c, os.getuid()), daemon=True).start()
b_.sendall(b"claude-desktop-close"); b_.shutdown(socket.SHUT_WR); d_.sendall(b"status"); d_.shutdown(socket.SHUT_WR); d_.settimeout(3); b_.settimeout(0.3)
check("status answered while an action is blocked", b"sessions" in d_.recv(65536))
try: b_.recv(10); blocked = False
except socket.timeout: blocked = True
check("actions still run one at a time", blocked)
n["acting"].release(); b_.settimeout(3); check("blocked action finishes", b'"ok": true' in b_.recv(65536))
e, f_ = socket.socketpair(); real_thread(target=n["serve"], args=(e, os.getuid() + 1), daemon=True).start()
f_.settimeout(3); check("wrong user gets nothing", f_.recv(10) == b"")
# lock after a web login
web = os.path.join(HERE, "web"); n["WEB_LOGIN"] = web
locks = []; real_lock, real_start = n["lock"], n["screen"].start
n["lock"] = lambda: (locks.append(1), True)[1]
for present, age, want, name in ((False, 5, 0, "no marker"), (True, 5, 1, "fresh login"), (True, 300, 0, "restart after update")):
    if present: open(web, "w").close()
    elif os.path.exists(web): os.unlink(web)
    locks.clear(); n["session_age"] = lambda: age; n["lock_after_web_login"](); check(f"web lock: {name}", len(locks) == want)
n["lock"] = real_lock
# login service, with PAM, loginctl and systemctl faked
import contextlib
A = load("pc-login.py", 'if __name__ == "__main__":')
PW = "s3cret-test-pw"
A["DROPIN"], A["MARKER"], A["COUNTER"], A["HOME"] = (os.path.join(HERE, x) for x in ("dropin", "marker", "counter", "home"))
A["os"] = type("O", (), {k: getattr(os, k) for k in dir(os)})
mounted = [True]; A["os"].path = type("OP", (), {"ismount": staticmethod(lambda p: mounted[0]), "exists": staticmethod(os.path.exists)})
A["time"] = type("Tm", (), {"sleep": staticmethod(lambda s: None), "monotonic": staticmethod(time.monotonic), "time": staticmethod(time.time)})
A["FAILS"] = os.path.join(tempfile.mkdtemp(), "fails")
cmds, closed, desk = [], [], [False]
class S:
    def close_session(s): closed.append(1)
A["pam_open"] = lambda p: S() if p == PW else None
def lrun(*c):
    cmds.append(c)
    if "restart" in c: desk[0] = True
    return ""
A["run"] = lrun; A["graphical_session"] = lambda: desk[0]
def attempt(pw, count="2"):
    open(A["COUNTER"], "w").write(count); said = []; cmds.clear(); closed.clear(); desk[0] = False
    with contextlib.redirect_stdout(io.StringIO()) as o, contextlib.redirect_stderr(io.StringIO()) as e:
        try: A["login"](pw, said.append)
        except Exception as x: said.append(b"raised")
    check("password not in commands or output", PW not in repr(cmds) + o.getvalue() + e.getvalue())
    return said
check("wrong password", attempt("nope") == [b"bad"] and not cmds)
check("good password restarts the login screen", attempt(PW)[:1] == [b"ok"] and ("/usr/bin/systemctl", "restart", "lightdm") in cmds)
check("drop-in removed and hold released", not os.path.exists(A["DROPIN"]) and closed == [1])
attempt(PW, "1"); check("keeps home mounted if the desktop holds no count", not closed and not os.path.exists(A["DROPIN"]))
mounted[0] = False; check("home not mounted: no desktop started", attempt(PW) == [b"error"] and not cmds and closed == [1]); mounted[0] = True
def boom(*c): raise OSError("boom")
A["run"] = boom; attempt(PW); check("drop-in removed after an error", not os.path.exists(A["DROPIN"])); A["run"] = lrun
for state_, started in (("active\n", False), ("failed\n", True)):
    def never(*c, state_=state_):
        cmds.append(c); return state_ if "is-active" in c else ""
    A["run"] = never; attempt(PW)
    check(f"no desktop, lightdm {state_.strip()}: started={started}", (("/usr/bin/systemctl", "start", "lightdm") in cmds) == started and closed == [1] and not os.path.exists(A["DROPIN"]))
A["run"] = lrun
desk[0] = True; check("refuses when already logged in", A["handle"](PW)[0] == b"session"); desk[0] = False
A["fails"][:] = [time.time()] * 5; check("refuses after five wrong passwords", A["handle"](PW)[0] == b"locked"); A["fails"].clear()
with contextlib.redirect_stdout(io.StringIO()):
    r, pid = A["handle"]("nope"); os.waitpid(pid, 0)
check("wrong password counted through the child", r == b"bad" and len(A["fails"]) == 1)
check("the lockout is remembered across restarts", len(A["load_fails"]()) == 1)
# session options: pills, the allowed values, and reopening
import datetime
def reply_line(model, advisor, when, side=False, effort=None):
    d = {"type": "assistant", "isSidechain": side, "message": {"model": model}, "timestamp": datetime.datetime.fromtimestamp(when, datetime.timezone.utc).isoformat().replace("+00:00", "Z")}
    if advisor: d["advisorModel"] = advisor
    if effort: d["effort"] = effort
    return json.dumps(d, separators=(",", ":")) + "\n"
sid3 = "33333333-2222-3333-4444-555555555555"; tp3 = os.path.join(proj, sid3 + ".jsonl"); n["titles"].clear(); n["paths"].clear()
work = os.path.join(home, "work"); os.makedirs(work, exist_ok=True)
peer = real_popen(["claude", "--model", "claude-opus-5-5", "--settings", '{"advisorModel": "fable"}', "60"], executable="/usr/bin/python3") if False else None
peer = real_popen(["claude", "60"], executable="/usr/bin/sleep"); real_sleep(0.2)
for f in os.listdir(reg): os.unlink(os.path.join(reg, f))
def ent(**kw):
    d = {"pid": peer.pid, "procStart": n["started"](peer.pid), "kind": "interactive", "entrypoint": "cli", "sessionId": sid3, "status": "idle", "cwd": work}
    d.update(kw); json.dump(d, open(os.path.join(reg, "y.json"), "w"))
def row(): return [x for x in n["sessions"]() if x["pid"] == peer.pid][0]
ent(); open(tp3, "w").close(); r0 = row()
check("no reply: settings are shown, remote off", r0["remote"] is False and r0["model_key"] in (None, "sonnet", "opus", "haiku", "fable"))
open(tp3, "w").write(reply_line("claude-sonnet-5-5", "claude-opus-5-5", time.time() + 1) + reply_line("claude-haiku-5-5", None, time.time() + 2, side=True))
ent(bridgeSessionId="b"); r1 = row()
check("pills from the newest main reply", (r1["model"], r1["advisor"], r1["remote"]) == ("Sonnet 5.5", "Opus 5.5", True))
open(tp3, "a").write(reply_line("claude-opus-5-5", None, time.time() + 3) + reply_line("claude-x", "y", time.time() + 4)[:-7])
r2 = row(); check("advisor off shows no pill; half line ignored", r2["model"] == "Opus 5.5" and r2["advisor"] is None and r2["advisor_key"] == "off")
n["titles"].clear()
open(tp3, "w").write(reply_line("claude-sonnet-5-5", "claude-opus-5-5", time.time() + 1) + json.dumps({"type": "ai-title", "aiTitle": "T"}, separators=(",", ":")) + "\n" + "x" * 400000 + "\n" + json.dumps({"type": "ai-title", "aiTitle": "T2"}, separators=(",", ":")) + "\n")
check("reply found even when a huge entry follows it", row()["model"] == "Sonnet 5.5" and row()["name"] == "T2")
def conf(trust): json.dump({"projects": {work: {"hasTrustDialogAccepted": trust}}}, open(os.path.join(home, ".claude.json"), "w"))
launched = []; real_launch = n["launch_code"]; n["launch_code"] = lambda *a: launched.append(a)
killed.clear(); gone = [False]; real_started = n["started"]
def change(*a):
    return json.loads(n["handle"](("claude-code-set %d %s %s %s" % a).encode()))
conf(False); ent(); a = change(peer.pid, "opus", "off", "on"); check("untrusted folder refused", not a["ok"] and "trusted" in a["message"] and not killed)
check("trust is never written", json.load(open(os.path.join(home, ".claude.json")))["projects"][work]["hasTrustDialogAccepted"] is False)
conf(True); ent(status="busy"); check("busy session refused", not change(peer.pid, "opus", "off", "on")["ok"] and not killed)
ent(status="waiting"); check("waiting session refused", not change(peer.pid, "opus", "off", "on")["ok"] and not killed)
ent(waitingFor="permission prompt"); check("session with an open prompt refused", not change(peer.pid, "opus", "off", "on")["ok"] and not killed)
ent(); check("unlisted pid refused", not change(1, "opus", "off", "on")["ok"] and not killed)
for bad in (b"claude-code-set %d gpt off on" % peer.pid, b"claude-code-set %d opus x;rm on" % peer.pid, b"claude-code opus opus maybe", b"claude-code --dangerously on on"):
    check(f"rejects {bad[-20:]!r}", json.loads(n["handle"](bad)) == {"ok": False} and not killed and not launched)
real_os_kill = os.kill
os.kill = lambda p, sig: (killed.append(p), real_kill(p, sig), peer.wait(timeout=5))
a = change(peer.pid, "opus", "fable", "off"); os.kill = real_os_kill
check("idle session is closed then reopened with its conversation", a["ok"] and killed == [peer.pid] and launched == [("opus", "fable", "off", work, sid3, "default", "")])
n["launch_code"] = real_launch; spawned.clear(); n["launch_code"]("fable", "off", "off", work, sid3, "xhigh")
check("effort is passed when chosen", spawned[-1][spawned[-1].index("--effort") + 1] == "xhigh")
spawned.clear(); n["launch_code"]("opus-4-6", "off", "off", work, sid3, "xhigh", "ultracode")
check("no Extra on 4.6: High instead", spawned[-1][spawned[-1].index("--effort") + 1] == "high" and "ultracode" not in " ".join(spawned[-1]))
spawned.clear(); n["launch_code"]("fable-5", "off", "off", work, sid3); check("older Fable passes no default level", "--effort" not in spawned[-1] and "claude-fable-5" in spawned[-1])
for m_ in ("haiku", "sonnet", "opus", "fable"):
    spawned.clear(); n["launch_code"](m_, "off", "off", work, sid3, "default"); check(m_ + " default is medium, said outright", spawned[-1][spawned[-1].index("--effort") + 1] == "medium")
spawned.clear(); n["launch_code"]("opus", "off", "on", work, None, "default", "", "Auction-01")
check("a chosen name is used for the session and Remote Control", spawned[-1][spawned[-1].index("--name") + 1] == "Auction-01" and spawned[-1][spawned[-1].index("--remote-control") + 1] == "Auction-01")
spawned.clear(); n["opened_at"].clear(); h(b"claude-code opus off off max"); check("new session with effort", spawned[-1][spawned[-1].index("--effort") + 1] == "max")
spawned.clear(); n["opened_at"].clear(); h(b"claude-code opus off off max ultracode"); check("ultracode goes into the session settings", '"ultracode": true' in spawned[-1][spawned[-1].index("--settings") + 1])
spawned.clear(); n["opened_at"].clear(); h(b"claude-code opus off off max"); check("ultracode is off unless asked", "ultracode" not in " ".join(spawned[-1]))
check("unknown extra word refused", json.loads(n["handle"](b"claude-code opus off off max turbo")) == {"ok": False})
check("unknown effort refused", json.loads(n["handle"](b"claude-code opus off off ultra")) == {"ok": False})
check("activity: idle, working, waiting, unknown", [n["activity"](e) for e in ({"status": "idle"}, {"status": "busy"}, {"status": "waiting"}, {"status": "idle", "waitingFor": "permission"}, {})] == ["idle", "working", "waiting", "waiting", None])
sid4 = "44444444-2222-3333-4444-555555555555"; sub_ = os.path.join(home, ".claude", "projects", "p4", sid4, "subagents", "workflows"); os.makedirs(sub_)
for name_, meta_ in (("agent-a", {"description": "Check the docs"}), ("agent-b", {"description": "Old one", "finished": True}), ("agent-c", {"agentType": "fork"}), ("agent-d", {"description": "Silent for hours"})):
    json.dump(meta_, open(os.path.join(sub_, name_ + ".meta.json"), "w")); open(os.path.join(sub_, name_ + ".jsonl"), "w").write("{}")
os.utime(os.path.join(sub_, "agent-d.jsonl"), (time.time() - 4000, time.time() - 4000))
real_at = n["started_at"]; n["started_at"] = lambda pid: time.time() - 9000
check("only unfinished, recent agents", sorted(a["name"] for a in n["subagents"](1, sid4)) == ["Check the docs", "fork"])
say_ = lambda *blocks: open(os.path.join(sub_, "agent-a.jsonl"), "w").write(json.dumps({"type": "assistant", "message": {"content": list(blocks)}}) + "\n")
say_({"type": "tool_use", "name": "Read", "input": {"file_path": "/x/notes.md"}})
check("agent: what it is doing", [a["doing"] for a in n["subagents"](1, sid4) if a["name"] == "Check the docs"] == ["Reading notes.md"])
say_({"type": "tool_use", "name": "Bash", "input": {"command": "sleep 99", "description": "Wait for the build"}})
keep_c = n["commands"]; n["commands"] = lambda pid: [("sleep 99", 5), ("curl -H 'Authorization: Bearer abc123' https://u:pw@x.test", 5)]
got_ = n["shells"](1, sid4)
check("shell: Claude's description is used", got_[0] == "Wait for the build")
check("shell: secrets are masked", "abc123" not in got_[1] and "pw@" not in got_[1] and "***" in got_[1])
n["commands"] = keep_c
for secret_ in ("export API_KEY=s3cr3t", "sshpass -p s3cr3t ssh x", "PASSWORD='s3cr3t' run", "--token s3cr3t",
                "Authorization: Basic s3cr3t", "Authorization: token s3cr3t", 'PASSWORD="two s3cr3t" go', "DB_PASS=s3cr3t run",
                "curl -u bob:s3cr3t https://x", "mysql -ps3cr3t db", "sshpass -ps3cr3t ssh x"):
    check("masks " + secret_.split("s3cr3t")[0].strip(), "s3cr3t" not in n["mask"](secret_))
n["started_at"] = lambda pid: time.time() + 60; check("agents from before the session started are ignored", n["subagents"](1, sid4) == [])
n["started_at"] = real_at
check("agents: bad session id", n["subagents"](1, "../x") == [])
real_settings = n["user_settings"]
n["user_settings"] = lambda: {"modelSettings": {"claude-opus-5-5": {"effortLevel": "high"}}}
check("default effort is Claude Code's own, whatever was saved", n["effort_defaults"]() == n["BUILTIN_EFFORT"] and all(n["BUILTIN_EFFORT"][k] == "medium" for k in ("haiku", "sonnet", "opus", "fable")))
check("older models: exact names only", [n["short"](x) for x in ("claude-opus-5", "claude-opus-5-5", "claude-opus-4-8[1m]", "claude-haiku-5-5", "opus", "claude-nope-9")] == ["opus-5", "opus", "opus-4-8", "haiku", "opus", None])
n["user_settings"] = real_settings
n["titles"].clear(); n["paths"].clear()
for eff_, want_ in (("high", "high"), ("silly", None)):
    open(tp3, "w").write(reply_line("claude-opus-5-5", None, time.time() + 5, effort=eff_)); n["titles"].clear()
    check("effort shown from reply: " + eff_, n["options"](os.getpid(), {"sessionId": sid3})["effort_key"] == want_)
spawned.clear(); n["launch_code"]("opus", "off", "off", work, sid3)
c = spawned[-1]; tail = c[c.index("/opt/pc-control/claude-code.sh") + 1:]
check("command holds only fixed values", tail[1:] == [work, "off", "--resume", sid3, "--model", "claude-opus-5-5", "--effort", "medium", "--settings", '{"remoteControlAtStartup": false}'])
spawned.clear(); n["opened_at"].clear(); h(b"claude-code sonnet opus on"); c = spawned[-1]
check("new session with options", "--remote-control" in c and "claude-sonnet-5-5" in c and '{"remoteControlAtStartup": true, "advisorModel": "opus"}' in c)
# usage figures
n["read_rustdesk_id_real"] = n["read_rustdesk_id"]; n["read_rustdesk_id"] = lambda: None
real_run = n["subprocess"].run
for out_, want in (("1111111111\n", "1111111111"), ("not an id\n", "1111111111"), ("123456789\n", "123456789")):
    n["subprocess"].run = lambda *a, _o=out_, **k: type("R", (), {"stdout": _o})()
    n["read_rustdesk_id_real"](); check("rustdesk id " + repr(out_), n["rustdesk"]["id"] == want)
n["subprocess"].run = real_run
conf_path = os.path.join(home, ".claude.json")
def cache(**u):
    json.dump({"cachedUsageUtilization": {"fetchedAtMs": 1000, "accountUuid": "SECRET-ACCOUNT", "utilization": u}}, open(conf_path, "w"))
    os.utime(conf_path, ns=(time.time_ns(), time.time_ns()))
n["usage_seen"][:] = [None, None]
cache(limits=[{"kind": "session", "percent": 230, "resets_at": "2026-12-10T03:50:00Z", "severity": "critical"}, {"kind": "weekly_all", "percent": -3, "resets_at": "x", "severity": "normal"}, {"kind": "mystery", "percent": 5, "resets_at": "x"}],
      extra_usage={"is_enabled": False, "disabled_reason": "out_of_credits"}, spend={"used": {"amount_minor": 150, "exponent": 2, "currency": "USD"}})
u = n["usage"]()
check("usage: clamped, known kinds only", [(x["name"], x["percent"], x["high"]) for x in u["limits"]] == [("Session", 100, True), ("Week", 0, False)])
check("usage: credits", u["credits"] == {"on": False, "used": "1.50 USD", "left": "0.00 USD", "empty": True})
check("usage: no account details", "SECRET" not in json.dumps(u))
check("balance shapes", n["money"]({"amount_minor": 2500, "exponent": 2, "currency": "USD"}) == "25.00 USD" and n["money"](None) is None and n["money"](7) is None)
open(conf_path, "w").write('{"cachedUsageUt'); check("usage: half-written file keeps last value", n["usage"]() == u)
n["usage_seen"][:] = [None, None]; json.dump({}, open(conf_path, "w")); check("usage: no cache, nothing shown", n["usage"]() is None)
ran_ = []; n["run_usage"] = lambda: ran_.append(1); n["CODE_DIR"] = home
n["threading"].Thread = lambda target=None, **k: type("T", (), {"start": lambda self: target()})()
n["usage_asked"] = -600.0; n["usage_running"] = False; n["freshen"](None); n["usage_running"] = False; n["freshen"](None); check("usage refresh at most once a minute", ran_ == [1])
n["usage_asked"] = -600.0; n["usage_running"] = True; n["freshen"](None); check("no second usage run while one is running", ran_ == [1])
n["usage_running"] = False
n["usage_asked"] = -600.0; n["usage_running"] = False; ran_.clear(); n["freshen"]({"at": time.time() * 1000}); check("fresh figures are not refetched", not ran_)
n["threading"].Thread = real_thread
# the launcher's project verbs, with files/ importable and a throwaway home
sys.path.insert(0, SRC); import projects as pj_
pj_.HOME, pj_.STATE = home, os.path.join(home, "state"); pj_.cache.update(stamp=None, paths=[])
n["projects"] = pj_; n["freshen"] = lambda s: None; n["check_rustdesk_id"] = lambda: None
j_ = lambda v: json.loads(n["handle"](v))
check("status lists projects", set(j_(b"status")["projects"]) == {"open", "add", "list", "left", "jobs"})
check("long names pass the name rule only if safe", n["good_name"]("Auction-01") and not any(n["good_name"](x) for x in ("", "-x", " x", "a\nb", "y" * 61)))
check("project-info answers", j_(b"project-info 0123456789ab") == {"ok": True, "info": None})
r_ = j_(b"project-delete 0123456789ab Nothing"); check("wrong project delete refused", r_["ok"] is False and "nothing was deleted" in r_["message"])
check("reviews-left sets the count", j_(b"reviews-left 1")["projects"]["left"] == 1)
opened_ = []; keep_ = n["launch_code"]; n["launch_code"] = lambda *a: opened_.append(a)
check("grouping: junk is refused", all(n["change_groups"](x) == "That cannot be done" for x in ("x", "[1]", '{"move": 1}', "[" * 5000)))
check("home sessions get a name", n["home_titles"]({"groups": {"home": [{"id": "0badc0de"}] * 40}})["groups"]["home"][0]["title"] == "Session 0badc0de")
# updating in place: which commands go in
keep_u = {k: n[k] for k in ("idle_entry", "options", "type_command", "advisor_disabled", "started", "CONTROL")}
typed_, now_ = [], {"model_key": "sonnet", "effort_key": "medium", "ultracode": False, "advisor_key": "opus", "remote": True}
ctl_ = tempfile.mkdtemp(); open(os.path.join(ctl_, "5.sock"), "w").close()
n.update(idle_entry=lambda p: ({"cwd": work}, None), options=lambda *a: dict(now_), started=lambda p: "1",
         type_command=lambda p, c: typed_.append(c) or True, advisor_disabled=lambda p: False, CONTROL=ctl_)
up = n["update_session"]
check("update: nothing changed, nothing typed", up(5, "sonnet", "opus", "on") is True and typed_ == [])
check("update: only what changed", up(5, "opus", "off", "on", "high", "", "New name") is True
      and typed_ == ["/model claude-opus-5-5", "/effort high", "/advisor off", "/rename New name"])
check("update: remembered until a reply says so", n["changed"][(5, "1")]["model"] == "opus")
typed_.clear(); check("update: ultracode is a switch of its own, beside the level", up(5, "sonnet", "opus", "on", "xhigh", "ultracode") is True and typed_ == ["/effort xhigh", "/effort ultracode on"])
typed_.clear(); check("update: ultracode at the level it already has", up(5, "sonnet", "opus", "on", "medium", "ultracode") is True and typed_ == ["/effort ultracode on"])
now_["ultracode"] = True; typed_.clear(); check("update: ultracode off keeps the level", up(5, "sonnet", "opus", "on", "medium") is True and typed_ == ["/effort ultracode off"])
now_["ultracode"] = False
typed_.clear(); check("update: turning Remote Control off is not typed", "reopen" in str(up(5, "sonnet", "opus", "off")) and typed_ == [])
n["advisor_disabled"] = lambda p: True
check("update: an advisor off from the start needs a reopen", "reopen" in str(up(5, "sonnet", "opus", "on")) and typed_ == [])
check("update: a session without the wrapper cannot", "reopened" in str(up(6, "opus", "opus", "on")) and typed_ == [])
n["advisor_disabled"] = lambda p: False; now_["remote"] = False
check("update: turning Remote Control on", up(5, "sonnet", "opus", "on", rename="a b!") is True and typed_[-1] == "/remote-control a-b")
n["type_command"] = lambda p, c: "Something is typed in it"
check("update: stops at the first refusal", up(5, "opus", "off", "on") == "Something is typed in it")
busy_ = [3]
def settling_(p):
    busy_[0] -= 1
    return (None, "It is busy") if busy_[0] > 0 and typed_ else ({"cwd": work}, None)
typed_.clear(); n.update(idle_entry=settling_, type_command=lambda p, c: typed_.append(c) or True)
real_sleep_ = n["time"].sleep; n["time"].sleep = lambda s: None
check("update: waits for idle between several changes", up(5, "opus", "off", "off", "high") is True and typed_ == ["/model claude-opus-5-5", "/effort high", "/advisor off"])
n["time"].sleep = real_sleep_
n.update(keep_u); n["changed"].clear()
real_folders = pj_.folders; pj_.found_repos.update(at=time.monotonic() + 999, paths=[]); pj_.folders = lambda: {"0123456789ab": "/x/y"}
id_ = pj_.key("/x/y"); pj_.folders = lambda: {id_: "/x/y"}
r9 = j_(("project-open %s opus off on high" % id_).encode())
check("opens in the project folder, named after it", r9["ok"] and opened_ == [("opus", "off", "on", "/x/y", None, "high", "", "y-01")])
check("unknown project opens nothing", not j_(b"project-open ffffffffffff opus off on")["ok"] and len(opened_) == 1)
# ---- continuing the last session
g_ = n["continue_code"].__globals__
made_ = []; n_keep = g_["launch_code"]; g_["launch_code"] = lambda *a: made_.append(a)
logs_ = os.path.join(g_["HOME"], ".claude", "projects", "continue-test")
os.makedirs(logs_, exist_ok=True); os.makedirs(g_["CODE_DIR"], exist_ok=True)
def log_(number, cwd, when, reply=True, how="cli"):
    sid = "cccccccc-0000-0000-0000-%012d" % number
    rows = [{"type": "user", "cwd": cwd, "entrypoint": how}]
    if reply:
        rows.append({"type": "assistant", "timestamp": "2026-01-01T00:00:00Z", "message": {"model": "claude-opus-5-5"}})
    path = os.path.join(logs_, sid + ".jsonl")
    open(path, "w").write("".join(json.dumps(r, separators=(",", ":")) + "\n" for r in rows))
    os.utime(path, (when, when))
    return sid
keep_dir = g_["CODE_DIR"]; g_["CODE_DIR"] = os.path.join(logs_, "plain"); os.makedirs(g_["CODE_DIR"], exist_ok=True)
plain_ = g_["CODE_DIR"]
g_["opened_at"].clear()
r_ = j_(b"claude-code-continue opus off on")
check("nothing to continue says so and opens nothing", not r_["ok"] and r_["message"] == g_["NOTHING"] and not made_)
log_(1, plain_, 1000); newer_ = log_(2, plain_, 2000)
log_(3, plain_, 3000, reply=False); log_(4, plain_, 4000, how="sdk-cli"); log_(5, "/somewhere/else", 5000)
check("continue reopens the newest answered terminal session there",
      j_(b"claude-code-continue opus off on")["ok"] and made_[-1][3:5] == (plain_, newer_))
j_(b"claude-code-continue opus off on"); check("continue: double tap opens one", len(made_) == 1)
g_["opened_at"].clear(); keep_entries = g_["entries"]; g_["entries"] = lambda: {9: {"sessionId": newer_}}
r_ = j_(b"claude-code-continue opus off on")
check("the last session, already open, is not opened again, nor an older one instead",
      not r_["ok"] and r_["message"] == g_["OPEN"] and len(made_) == 1)
g_["entries"] = keep_entries
check("continue in an unknown project opens nothing",
      not j_(b"project-continue ffffffffffff opus off on")["ok"] and len(made_) == 1)
proj_ = os.path.join(logs_, "proj"); os.makedirs(proj_)
mine_ = log_(6, proj_, 6000); keep_trust = g_["trusted"]; pj_.folders = lambda: {"0123456789ab": proj_}
g_["opened_at"].clear(); g_["trusted"] = lambda f: False
check("continue in a folder not trusted yet is refused",
      not j_(b"project-continue 0123456789ab opus off on")["ok"] and len(made_) == 1)
g_["trusted"] = lambda f: True
check("continue in a project reopens its own last session",
      j_(b"project-continue 0123456789ab opus off on high")["ok"] and made_[-1][3:5] == (proj_, mine_))
g_["trusted"] = keep_trust
check("continue refuses a path", j_(b"project-continue /etc opus off on") == {"ok": False})
g_["CODE_DIR"] = keep_dir; g_["launch_code"] = n_keep; shutil.rmtree(logs_)
pj_.folders = real_folders; n["launch_code"] = keep_
real_listing = pj_.listing; pj_.listing = lambda: 1 / 0
r_ = j_(b"status"); check("a broken project list leaves the page working", r_["projects"] is None and "sessions" in r_)
pj_.listing = real_listing
check("tree is answered without the status", set(j_(b"project-tree")) == {"ok", "info"})
r_ = j_(b'project-add {"mode":"new","parent":"","name":"../x"}'); check("bad project name refused", r_["ok"] is False and r_["message"])
check("broken add request refused", j_(b"project-add {nope")["ok"] is False)
real_add = pj_.add; asked_ = []; pj_.add = lambda q_: (asked_.append(q_), {"made": "Documents/a"})[1]
long_ = {"mode": "clone", "parent": "p" * 90, "url": "https://example.test/" + "u" * 370}
class Pipe_:  # hands the request over in small pieces, as a socket may
    def __init__(self, data): self.parts = [data[i:i + 300] for i in range(0, len(data), 300)]; self.sent = b""
    def recv(self, size): return self.parts.pop(0) if self.parts else b""
    def sendall(self, data): self.sent = data
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def settimeout(self, t): pass
    def getsockopt(self, *a): return struct.pack("3i", 1, 1000, 1000)
import struct
pipe_ = Pipe_(b"project-add " + json.dumps(long_).encode()); n["serve"](pipe_, 1000)
check("a long request in pieces arrives whole", json.loads(pipe_.sent)["ok"] and asked_ == [long_]); asked_.clear()
r_ = j_(b"project-add " + json.dumps(long_).encode()); check("add passes the request through", r_["ok"] and r_["message"] == "~/Documents/a" and asked_ == [long_])
pj_.add = real_add
# what a session was started with, where a value has spaces in it
def fake_claude(*args):
    return real_popen(["claude", *args], executable="/usr/bin/python3", stdin=subprocess.DEVNULL)
waiting_ = os.path.join(HERE, "wait.py"); open(waiting_, "w").write("import time\ntime.sleep(60)\n")
for f in os.listdir(reg): os.unlink(os.path.join(reg, f))
spaced = fake_claude(waiting_, "--settings", '{"remoteControlAtStartup": true, "ultracode": true, "advisorModel": "sonnet"}', "--name", "My big project"); real_sleep(0.3)
sid5 = "55555555-2222-3333-4444-555555555555"
json.dump({"pid": spaced.pid, "procStart": n["started"](spaced.pid), "kind": "interactive", "entrypoint": "cli", "sessionId": sid5, "status": "idle", "cwd": work}, open(os.path.join(reg, "z.json"), "w"))
r5 = [x for x in n["sessions"]() if x["pid"] == spaced.pid][0]
check("a name with spaces is whole", r5["name"] == "My big project")
check("the settings it was started with are read", r5["ultracode"] is True and r5["advisor_key"] == "sonnet")
# reopening would stop what runs in it
json.dump({"projects": {work: {"hasTrustDialogAccepted": True}}}, open(os.path.join(home, ".claude.json"), "w"))
killed.clear(); keep_c = n["commands"]; n["commands"] = lambda pid: [("make", 3)]
a = change(spaced.pid, "opus", "off", "on"); check("a session with a shell running is not reopened", not a["ok"] and "running" in a["message"] and not killed)
n["commands"] = keep_c
n["changed"][(spaced.pid, "0")] = {"at": 1}; n["remember"](spaced.pid, "opus", "/model claude-opus-5-5")
check("nothing is remembered about sessions that ended", list(n["changed"]) == [(spaced.pid, n["started"](spaced.pid))]); n["changed"].clear()
settings_file = os.path.join(home, ".claude", "settings.json")
open(settings_file, "w").write("[]"); check("odd settings do not hide a session", [x for x in n["sessions"]() if x["pid"] == spaced.pid] and n["user_settings"]() == {})
open(settings_file, "w").write('{"model": "opus"}'); check("changed settings are seen at once", n["user_settings"]() == {"model": "opus"}); os.unlink(settings_file)
check("no settings file means no settings", n["user_settings"]() == {})
real_kill(spaced.pid, signal.SIGTERM); spaced.wait(timeout=5)
# a poll looks for a transcript once, not once for every question about it
import glob as glob_
looks_, real_glob = [], glob_.glob
open(os.path.join(proj, sid5 + ".jsonl"), "w").write(reply_line("claude-opus-5-5", None, time.time()))
glob_.glob = lambda *a, **k: (looks_.append(a), real_glob(*a, **k))[1]
for _ in range(10): n["transcript"](sid5); n["now_doing"](sid5); n["agent_files"](sid5, ".jsonl"); n["shells"](os.getpid(), sid5)
glob_.glob = real_glob
check("a transcript is looked for once", len(looks_) == 1)
other_dir = os.path.join(home, ".claude", "projects", "p9"); os.makedirs(other_dir); moved = os.path.join(other_dir, sid5 + ".jsonl")
os.rename(os.path.join(proj, sid5 + ".jsonl"), moved); check("and found again where it moved to", n["transcript_path"](sid5) == moved)
told = lambda command, why: json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": command, "description": why}}]}}) + "\n"
open(moved, "a").write(told("make", "Build")); first_ = n["descriptions"](moved)
open(moved, "a").write(told("make", "Build again") + told("ls", "List")[:-5]); second_ = n["descriptions"](moved)
check("descriptions follow a growing transcript, the newest counting", first_ == {"make": "Build"} and second_ == {"make": "Build again"})
# it always answers, and Lock never waits
c, d_ = socket.socketpair(); real_thread(target=n["serve"], args=(c, os.getuid()), daemon=True).start()
keep_state = n["state"]; n["state"] = lambda: 1 / 0
d_.sendall(b"status"); d_.shutdown(socket.SHUT_WR); d_.settimeout(5); got_ = d_.recv(65536); n["state"] = keep_state
check("a fault is answered, not met with silence", json.loads(got_)["ok"] is False)
fake_bus.broken = True; n["bus"] = None; keep_run = n["run"]
def hung(*c): raise subprocess.TimeoutExpired(c, 5)
n["run"] = hung; check("a hung screensaver does not take the page down", "sessions" in j_(b"status")); n["run"] = keep_run; fake_bus.broken = False
n["acting"].acquire(); st["locked"] = False; done_ = []
real_thread(target=lambda: done_.append(h(b"lock")), daemon=True).start()
for _ in range(50):
    if done_: break
    real_sleep(0.1)
check("Lock does not wait for a session that is being changed", done_ == [b"ok"] and st["locked"]); n["acting"].release()
named_ = []; keep_up = n["update_session"]; n["update_session"] = lambda *a: named_.append(a) or True
pipe_ = Pipe_(b"claude-code-update 55 opus off on high name=" + "\u0e42".encode() * 60); pipe_.parts = [b"claude-code-update 55 opus ", b"off on high name=", "\u0e42".encode() * 60]
n["serve"](pipe_, 1000); check("any request may come in pieces", json.loads(pipe_.sent)["ok"] and named_ == [(55, "opus", "off", "on", "high", "", "\u0e42" * 60)])
n["update_session"] = keep_up
# secrets
for secret_ in ("gpg --passphrase s3cr3t -d x", "curl -H 'Cookie: sid=s3cr3t; b=s3cr3t' https://x", "docker login -u me -p s3cr3t reg", "SSH_PRIVATE_KEY=s3cr3t run", "STRIPE_KEY=s3cr3t run"):
    check("masks " + secret_.split("s3cr3t")[0].strip(), "s3cr3t" not in n["mask"](secret_))
check("ordinary text is left alone", n["mask"]("Run the tests in tests/test_stats.py -p 3") == "Run the tests in tests/test_stats.py -p 3")
t0 = time.monotonic(); n["mask"]("mysql " * 20000); check("masking a huge command is quick", time.monotonic() - t0 < 0.5)
# RustDesk: not just any program that calls itself that
import importlib.util
spec_ = importlib.util.spec_from_file_location("fresh_procs", SRC + "procs.py"); pr_ = importlib.util.module_from_spec(spec_); spec_.loader.exec_module(pr_)
real_line, real_stat = pr_.command_line, os.stat
pr_.command_line = lambda pid: b"/usr/bin/rustdesk\0--cm\0"; owner_ = [0]
pr_.os = type("O", (), {**{k: getattr(os, k) for k in dir(os)}, "stat": staticmethod(lambda p: type("S", (), {"st_uid": owner_[0]})())})
check("RustDesk counts when it is yours or the system's", pr_.is_connection(5) and (owner_.__setitem__(0, os.getuid()) or pr_.is_connection(5)))
owner_[0] = os.getuid() + 1 if os.getuid() >= 1000 else 1001; check("another account's program does not", not pr_.is_connection(5))
owner_[0] = 0; scans_ = []; pr_.pids = lambda: (scans_.append(1), [5])[1]; pr_.connection = pr_.First(pr_.is_connection, 2)
check("a connection is looked for once", all(pr_.remote_session() for _ in range(5)) and len(scans_) == 1)
pr_.command_line = lambda pid: b"x\0"; check("and its end is noticed", not pr_.remote_session())
pr_.os, pr_.command_line = os, real_line
# looking for one process among many: ruled-out ones are passed over, and looked into again now and then
seen_, here_, want_ = [], [[1, 2, 3]], [set()]
pr_.pids = lambda: here_[0]
first_ = pr_.First(lambda pid: (seen_.append(pid), pid in want_[0])[1], 5)
first_(); first_(); check("a process ruled out is not looked into again", first_() is None and seen_ == [1, 2, 3])
here_[0] = [1, 2, 3, 4]; want_[0] = {4}; check("a new one is found at once", first_() == 4 and seen_ == [1, 2, 3, 4])
del seen_[:]; check("the one found is asked first, and alone", first_() == 4 and seen_ == [4])
want_[0] = {2}; first_.since -= 6; check("one that has become a match is found within the interval", first_() == 2)
pr_.pids = lambda: []
# an agent's note is read again only when it changes; shell logs only for a command not yet explained
import claude_sessions as cs_
note_ = os.path.join(HERE, "note.meta.json"); open(note_, "w").write('{"finished": false}')
a_ = cs_.note_about(note_); check("an unchanged note is not read again", cs_.note_about(note_) is a_)
open(note_, "w").write('{"finished": true}'); check("a rewritten one is", cs_.note_about(note_) == {"finished": True})
kept_ = (cs_.commands, cs_.transcript_path, cs_.agent_files, cs_.descriptions)
gone_through, run_ = [], [[("make test", 3)]]
cs_.commands = lambda pid: run_[0]; cs_.transcript_path = lambda sid: "log"; cs_.agent_files = lambda sid, end: []
cs_.descriptions = lambda path: (gone_through.append(path), {"make test": "Run the tests", "ls": "List"})[1]
check("a running command is explained", [cs_.shells(1, "s_"), cs_.shells(1, "s_")] == [["Run the tests"]] * 2 and len(gone_through) == 1)
run_[0] = [("make test", 5), ("ls", 1)]; check("a new command is looked up", cs_.shells(1, "s_") == ["Run the tests", "List"] and len(gone_through) == 2)
del gone_through[:]; run_[0] = [("sleep 99", 2)]; cs_.shells(1, "s_"); cs_.shells(1, "s_")
check("a command just started is looked up until its description has had time to arrive", len(gone_through) == 2)
run_[0] = [("sleep 99", 20)]; check("an unexplained one is then looked up once", [cs_.shells(1, "s_") for _ in range(3)] == [["sleep 99"]] * 3 and len(gone_through) == 3)
run_[0] = []; cs_.shells(1, "s_"); check("nothing is remembered once it ends", "s_" not in cs_.purposes)
cs_.commands, cs_.transcript_path, cs_.agent_files, cs_.descriptions = kept_
# how to SSH in
import plan as pl_
was_ = (pl_.SSHD, pl_.tailscale_address)
pl_.SSHD, pl_.tailscale_address = note_, lambda: "100.64.1.2"
check("the SSH login is your name at the tailnet address", pl_.ssh_login() == pwd.getpwuid(os.getuid()).pw_name + "@100.64.1.2")
pl_.tailscale_address = lambda: None; check("not offered without Tailscale", pl_.ssh_login() == "")
pl_.SSHD, pl_.tailscale_address = os.path.join(HERE, "no-sshd"), lambda: "100.64.1.2"; check("nor without an SSH server", pl_.ssh_login() == "")
pl_.SSHD, pl_.tailscale_address = was_
# everything that is imported is installed (the package's own list, which setup.sh installs from)
import ast
sys.path.insert(0, SRC + "../tools"); import build_deb as bd_
here_ = {f[:-3] for f in os.listdir(SRC) if f.endswith(".py")}; listed_ = set(bd_.PROGRAM)
used_ = {a.name if isinstance(x, ast.Import) else x.module for f in listed_ for x in ast.walk(ast.parse(open(SRC + f + ".py").read())) if isinstance(x, (ast.Import, ast.ImportFrom)) for a in x.names}
check("every module the programs use is installed", used_ & here_ <= listed_ and {"launcher", "panel", "procs", "updater", "updatestate"} <= listed_)
# a password check that never ends
with contextlib.redirect_stdout(io.StringIO()):
    A["ANSWER_WITHIN"] = 0.5; keep_login = A["login"]; A["login"] = lambda p, r: real_sleep(60)
    A["fails"].clear(); A["os"].kill = staticmethod(real_kill); t0 = time.monotonic(); r, pid = A["handle"]("x"); os.waitpid(pid, 0); A["login"] = keep_login
check("a stuck password check is given up", r == b"error" and time.monotonic() - t0 < 10)
# panel (undo the faked Thread, which is shared with the server)
threading.Thread = real_thread
cfg = json.dumps({"allowed_logins": ["me@x"], "allowed_origins": ["http://pc"], "login_origin": "https://self", "wake_url": "http://r/"})
ro = builtins.open
builtins.open = lambda p, *a, **k: io.StringIO(cfg) if p == "/etc/pc-control/config.json" else ro(p, *a, **k)
q = {"__name__": "p", "__file__": SRC + "panel.py"}; exec(ro(SRC + "panel.py").read(), q)
ran, verbs = [], []
q["subprocess"].run = lambda c, **k: (ran.append(c), subprocess.CompletedProcess(c, 0, "", ""))[1]
q["launcher"] = lambda v, *wait: (verbs.append(v), json.dumps({"locked": True, "sessions": [{"pid": 5, "name": "x" * 3000, "mine": False}], **({} if v == b"status" else {"ok": True})}).encode())[1]
os.chdir(HERE); os.path.exists("p.sock") and os.unlink("p.sock")
srv = q["Server"]("p.sock", q["Handler"]); threading.Thread = threading.Thread
t = type(threading.current_thread())
import _thread; _thread.start_new_thread(srv.serve_forever, ())
def req(m, p, h_=()):
    s = socket.socket(socket.AF_UNIX); s.connect("p.sock")
    s.sendall((f"{m} {p} HTTP/1.0\r\n" + "".join(x + "\r\n" for x in h_) + "\r\n").encode()); d = b""
    while c := s.recv(4096): d += c
    return d.split()[1].decode(), d.split(b"\r\n\r\n", 1)[1]
L, O, X = "Tailscale-User-Login: me@x", "Origin: http://pc", "X-PC-Control: 1"
for m, p, hd, w in [("GET", "/api/status", [], "403"), ("GET", "/api/unlock", [L], "405"), ("POST", "/api/unlock", [L, X], "403"),
    ("POST", "/api/unlock", [L, X, "Origin: http://evil"], "403"), ("POST", "/api/unlock", [O, X], "403"), ("POST", "/api/unlock", [L, O, X], "200"),
    ("GET", "/api/claude-code-close/5", [L], "405"), ("POST", "/api/claude-code-close/5", [L, O, X], "200"), ("POST", "/api/claude-code-close/5a", [L, O, X], "404"),
    ("POST", "/api/claude-code-continue/opus/off/on", [L, O, X], "200"), ("POST", "/api/project-continue/0123456789ab/opus/off/on", [L, O, X], "200"),
    ("POST", "/api/project-continue/xyz/opus/off/on", [L, O, X], "404"),
    ("POST", "/api/claude-code-close/12345678", [L, O, X], "404"), ("POST", "/api/black-on", [L, O, X], "404"), ("POST", "/api/screen-off", [L, O, X], "200"),
    ("POST", "/api/sleep", [L, O, X], "200"),
    ("GET", "/api/restart", [L], "405"), ("POST", "/api/restart", [O, X], "403"), ("POST", "/api/restart", [L, O], "403"),
    ("POST", "/api/restart", [L, X], "403"), ("POST", "/api/restart", [L, X, "Origin: http://evil"], "403"),
    ("POST", "/api/restart", [L, O, X], "200")]:
    g = req(m, p, hd)[0]; check(f"panel {m} {p} -> {w} (got {g})", g == w)
body = json.loads(req("GET", "/api/status", [L])[1]); check("status passes through long reply", body["session"] and body["locked"] and len(body["sessions"][0]["name"]) == 3000)
r = req("POST", "/api/lock", [L, O, X])[1]; check("POST returns state", json.loads(r)["state"]["session"] and json.loads(r)["message"] == "Done")
s_ = socket.socket(socket.AF_UNIX); s_.connect("p.sock"); s_.sendall(f"OPTIONS /api/lock HTTP/1.0\r\n{L}\r\n{O}\r\n\r\n".encode())
raw = b""
while c_ := s_.recv(4096): raw += c_
got = []; q["log_in"] = lambda pw: (got.append(pw), b"ok")[1]
S_ = "Origin: https://self"
def post(headers, body=b""):
    s = socket.socket(socket.AF_UNIX); s.connect("p.sock")
    s.sendall(("POST /api/login HTTP/1.0\r\n" + "".join(h + "\r\n" for h in headers) + "\r\n").encode() + body); d = b""
    while c := s.recv(4096): d += c
    return d.split()[1].decode()
check("login: router page refused", post([L, O, X, "Content-Length: 2"]) == "403" and not got)
check("login: no Tailscale identity refused", post([S_, X, "Content-Length: 2"]) == "403" and not got)
check("login: missing length refused", post([L, S_, X]) == "400")
check("login: oversize refused", post([L, S_, X, "Content-Length: 513"]) == "400" and not got)
check("login: password passed on", post([L, S_, X, "Content-Length: 2"], b"pw") == "200" and got == [b"pw"])
check("other actions refused from the PC's own origin", req("POST", "/api/lock", [L, S_, X])[0] == "403")
lc = {"out": ""}
def fake_loginctl(c, **k):
    out = "c2 113 lightdm seat0\n" if "list-sessions" in c else lc["out"]
    return subprocess.CompletedProcess(c, 0, out, "")
q["subprocess"].run = fake_loginctl; q["LOGIN_SOCK"] = "p.sock"
units_ = os.path.join(HERE, "units"); os.makedirs(units_); q["UNIT_DIR"] = units_  # no updater units here: whatever is installed on this computer does not count
def down(v, *wait): raise OSError
q["launcher"] = down
for out, want, name in (("Type=x11\nClass=greeter\n", True, "login screen"), ("Type=x11\nClass=user\n", False, "logged in, desktop helper down"), ("Type=tty\nClass=user\n", True, "only a text session")):
    lc["out"] = out; q["login_seen"]["at"] = -60; got_ = json.loads(req("GET", "/api/status", [L])[1]); check(f"login offered at {name}: {want}", got_ == {"session": False, "login": want, "updates": False})
q["launcher"] = lambda v, *wait: json.dumps({"ok": True}).encode()
for p_, w_ in (("/api/claude-code/opus/off/on", "200"), ("/api/claude-code-set/55/haiku/fable/off", "200"), ("/api/claude-code/opus/off/on/high", "200"), ("/api/claude-code/opus/off/on/default", "200"), ("/api/claude-code/opus/off/on/ultra", "404"), ("/api/claude-code/opus/off/on/max/ultracode", "200"), ("/api/claude-code/opus/off/on/max/turbo", "404"), ("/api/claude-code/opus/off/on/ultracode", "404"), ("/api/claude-code/gpt/off/on", "404"), ("/api/reviews-left/2", "200"), ("/api/claude-code/opus-4-8/off/on/high", "200"), ("/api/claude-code/opusplan/off/on", "200"), ("/api/claude-code/opus-3/off/on", "404"), ("/api/project-open/0123456789ab/opus/off/on", "200"), ("/api/project-open/0123456789ab/gpt/off/on", "404"), ("/api/project-info/0123456789ab", "200"), ("/api/project-info/../x", "404"), ("/api/project-delete/zz", "404"), ("/api/claude-code-set/55/opus/off/maybe", "404")):
    g = req("POST", p_, [L, O, X])[0]; check(f"panel {p_} -> {w_} (got {g})", g == w_)
q["launcher"] = lambda v, *wait: (verbs.append(v), json.dumps({"ok": True, "sessions": []}).encode())[1]
def named(path, body, extra=()):
    s = socket.socket(socket.AF_UNIX); s.connect("p.sock")
    s.sendall(("POST %s HTTP/1.0\r\n%s\r\nContent-Length: %d\r\n\r\n" % (path, "\r\n".join([L, O, X, *extra]), len(body.encode()))).encode() + body.encode()); d = b""
    while (c := s.recv(4096)): d += c
    return d.split()[1].decode()
for kind in ("delete", "delete-anyway", "delete-force", "review"):
    check("panel passes typed name for " + kind, named("/api/project-%s/0123456789ab" % kind, "Dating App") == "200" and verbs[-1] == ("project-%s 0123456789ab Dating App" % kind).encode())
before = len(verbs)
for bad in ("", "a/b", "x\ny", "n" * 201):
    check("panel refuses name " + repr(bad[:6]), named("/api/project-delete/0123456789ab", bad) == "400" and len(verbs) == before)
def added(body): return named("/api/project-add", body)
check("panel passes an add request", added('{"mode":"new","parent":"a b","name":"c"}') == "200" and verbs[-1] == b'project-add {"mode": "new", "parent": "a b", "name": "c"}')
before = len(verbs)
check("panel refuses broken or oversize add", added("nope") == "400" and added("x" * 1501) == "400" and len(verbs) == before)
def with_body(path, body): return named(path, body)
check("panel passes a short name", with_body("/api/project-short/0123456789ab", '{"name":"Auction"}') == "200" and verbs[-1] == b"project-short 0123456789ab Auction")
check("panel passes a cleared short name", with_body("/api/project-short/0123456789ab", '{"name":""}') == "200" and verbs[-1] == b"project-short 0123456789ab ")
check("panel passes a new session name", with_body("/api/claude-code-set/55/opus/off/on", '{"name":"My work"}') == "200" and verbs[-1] == b"claude-code-set 55 opus off on name=My work")
before = len(verbs)
check("panel refuses bad names", all(with_body("/api/claude-code-set/55/opus/off/on", b_) == "400" for b_ in ('{"name":""}', '{"x":1}', 'no', '{"name":"%s"}' % ("y" * 61))) and len(verbs) == before)
check("panel serves stats", req("POST", "/api/stats", [L, O, X])[0] == "200" and verbs[-1] == b"stats")
check("panel serves session stats", req("POST", "/api/session-stats/55", [L, O, X])[0] == "200" and verbs[-1] == b"session-stats 55")
check("stats need the header", req("POST", "/api/stats", [L, O])[0] == "403" and req("POST", "/api/session-stats/x", [L, O, X])[0] == "404")
check("panel serves the folder tree", req("POST", "/api/project-tree", [L, O, X])[0] == "200" and verbs[-1] == b"project-tree")
check("a body that stops short gets an answer", (lambda s: (s.connect("p.sock"), s.sendall(("POST /api/project-add HTTP/1.0\r\n%s\r\nContent-Length: 20\r\n\r\n{" % "\r\n".join([L, O, X])).encode()), s.shutdown(socket.SHUT_WR), s.recv(4096).split()[1])[-1])(socket.socket(socket.AF_UNIX)) == b"400")
check("every model the launcher knows can be picked", all(req("POST", "/api/claude-code/%s/off/on" % m_, [L, O, X])[0] == "200" for m_ in n["MODELS"]))
asked_ = []; q["launcher"] = down; q["subprocess"].run = lambda c, **k: (asked_.append(c), subprocess.CompletedProcess(c, 0, "", ""))[1]; q["login_seen"]["at"] = -60
for _ in range(10): req("GET", "/api/status", [L])
check("ten status checks ask who is logged in once", len(asked_) == 1)
q2 = {"__name__": "p", "__file__": SRC + "panel.py"}; exec(ro(SRC + "panel.py").read(), q2)
slow_ = os.path.join(HERE, "slow.sock"); sl = socket.socket(socket.AF_UNIX); sl.bind(slow_); sl.listen(1); q2["LAUNCH_SOCK"] = slow_
t0 = time.monotonic()
try: q2["launcher"](b"status", 0.3); gave_up = False
except OSError: gave_up = True
check("a status that is slow to come is given up", gave_up and time.monotonic() - t0 < 3 and q2["STATUS_WAIT"] < 10)
check("preflight cached", b"Access-Control-Max-Age: 600" in raw)
check("sleep and restart turn the screen on, and refused requests run nothing", verbs.count(b"screen-on") == 2 and ran == [["/usr/bin/systemctl", "suspend"], ["/usr/bin/systemctl", "reboot"]])
# what the router is told when the PC goes away, with stand-ins for systemd and the network
bin_ = os.path.join(HERE, "bin"); os.makedirs(bin_)
for name_, text_ in (("systemctl", 'echo "$JOBS"'), ("python3", "echo https://router.example:8765/"), ("curl", 'echo "$@"')):
    with open(os.path.join(bin_, name_), "w") as f: f.write("#!/bin/sh\n" + text_ + "\n")
    os.chmod(os.path.join(bin_, name_), 0o755)
def notice(arg, jobs):
    # real_popen: the other ways of running a program are stand-ins by now
    out = real_popen(["sh", SRC + "tell-router.sh", arg], stdout=subprocess.PIPE, text=True, env={"PATH": bin_ + ":/usr/bin:/bin", "JOBS": jobs}).communicate(timeout=10)[0]
    return out.rsplit("/", 1)[-1].strip() if out else None
for jobs_, want_ in (("1 reboot.target start waiting", "restart"), ("1 kexec.target start waiting", "restart"),
        ("1 poweroff.target start waiting", "shutdown"), ("1 halt.target start waiting", "shutdown"), ("1 pc-state.service stop running", None)):
    check(f"going away with {jobs_.split()[1]}: the router hears {want_}", notice("shutdown", jobs_) == want_)
check("sleep is passed on as it is", notice("sleep", "") == "sleep")
# updates: what the page is shown, and the only things a request can start (nothing is run; systemctl is a stand-in)
us_ = q["updatestate"]; state_dir_ = os.path.join(HERE, "upd-state"); os.makedirs(state_dir_); us_.STATE_DIR = state_dir_
UNITS_ = ["pc-control-update-check.service", "pc-control-update.service", "pc-control-update-mode-auto.service", "pc-control-update-mode-tap.service"]
sysd_ = {"active": "inactive", "fail": False, "calls": []}
def fake_systemctl(c, **k):
    sysd_["calls"].append(c)
    if c[1] == "is-active": return subprocess.CompletedProcess(c, 0, "\n".join([sysd_["active"]] * 2) + "\n", "")
    if c[1] == "start" and sysd_["fail"]: return subprocess.CompletedProcess(c, 1, "", "denied")
    if c[1] == "start" and c[-1].startswith("pc-control-update-mode-"):  # the mode unit, which really writes the file
        open(os.path.join(state_dir_, "mode"), "w").write(c[-1].split("-")[-1].split(".")[0] + "\n")
    return subprocess.CompletedProcess(c, 0, "", "")
q["subprocess"].run = fake_systemctl
def starts_(): return [c for c in sysd_["calls"] if c[1] == "start"]
def upd(state=None, **mode):
    for f_ in ("state.json", "mode"):
        if os.path.lexists(os.path.join(state_dir_, f_)): os.unlink(os.path.join(state_dir_, f_))
    if state is not None: open(os.path.join(state_dir_, "state.json"), "w").write(state if isinstance(state, str) else json.dumps(state))
    if "mode" in mode: open(os.path.join(state_dir_, "mode"), "w").write(mode["mode"])
    sysd_["calls"].clear(); sysd_["fail"] = False
def view_(): return json.loads(req("GET", "/api/update", [L])[1])

check("updates: this PC has no updater units, so it says so, and the status says so", view_() == {"supported": False} and json.loads(req("GET", "/api/status", [L])[1])["updates"] is False)
check("  and then a request for one is not found, and nothing is started", all(req("POST", p_, [L, O, X])[0] == "404" for p_ in ("/api/update-check", "/api/update-install", "/api/update-mode/auto")) and not starts_())
for n_ in UNITS_ + ["pc-control-update-auto.service", "pc-control-update.timer"]: open(os.path.join(units_, n_), "w").close()
upd()
check("updates: with the units, the page is told it is supported, in auto mode, with nothing known yet",
      view_()["supported"] is True and view_()["mode"] == "auto" and view_()["status"] == "idle" and view_()["available"] is False and view_()["latest"] is None)
q["launcher"] = down
check("the status says so with or without a desktop session", json.loads(req("GET", "/api/status", [L])[1])["updates"] is True)
q["launcher"] = lambda v, *wait: json.dumps({"locked": False, "sessions": []}).encode()
check("  (and when the desktop answers, the same flag is in its answer)", json.loads(req("GET", "/api/status", [L])[1])["updates"] is True)
check("GET /api/update needs the Tailscale login", req("GET", "/api/update")[0] == "403")
check("what the updater wrote is shown, field by field", (lambda v: (v["latest"], v["current"], v["available"], v["ready"], v["status"], v["notes"]["v"], v["checked_at"]))(
    (upd({"status": "idle", "latest": "v1.3", "current": "v1.2", "available": True, "ready": True, "checked_at": 99, "notes": {"v": "v1.3", "when": "x", "update": ["a"], "groups": [["T", ["i"]]]}}), view_())[1])
    == ("v1.3", "v1.2", True, True, "idle", "v1.3", 99))
check("a state that was changed to something else is shown as nothing known (junk, a link, a pipe, a huge file)",
      all((upd(t_), view_())[1]["status"] == "idle" and view_()["latest"] is None for t_ in ("{", "[1]", "x" * 40000, "")))
upd(); os.symlink("/etc/hostname", os.path.join(state_dir_, "state.json"))
check("  (a link)", view_()["latest"] is None and view_()["status"] == "idle")
os.unlink(os.path.join(state_dir_, "state.json")); os.mkfifo(os.path.join(state_dir_, "state.json"))
check("  (a pipe, which is not waited on)", view_()["latest"] is None)
os.unlink(os.path.join(state_dir_, "state.json"))
evil_ = {"status": "idle", "latest": "v1.3<script>", "current": "1.2", "step": "x" * 200, "error": "a\nb", "try_later": "t" * 400, "available": "yes",
         "ready": 1, "checked_at": "now", "notes": {"v": "v1.3", "when": "x", "update": ["a" * 400], "groups": []}, "failed_version": "v9", "previous_version": "<b>", "extra": "x"}
upd(evil_); got_ = view_()
check("every field is checked before the page sees it", got_["latest"] is None and got_["current"] is None and got_["step"] == "" and got_["error"] is None and got_["try_later"] is None
      and got_["available"] is False and got_["ready"] is False and got_["checked_at"] == 0 and got_["notes"] is None and got_["failed_version"] == "v9"
      and got_["previous_version"] is None and "extra" not in got_ and "boot_id" not in got_ and "previous_sha256" not in got_)
upd({"status": "installing", "step": "Installing v1.3", "latest": "v1.3"}); sysd_["active"] = "activating"
check("an update that is under way is shown as it is while its unit runs", view_()["status"] == "installing" and view_()["interrupted"] is False)
sysd_["active"] = "inactive"
got_ = view_()
check("but one that says it is under way while no unit runs is shown as interrupted", got_["status"] == "failed" and got_["interrupted"] is True and "interrupted" in got_["error"])
upd({"status": "idle"}); sysd_["calls"].clear(); view_()
check("systemd is asked only when the state says something is under way", not [c for c in sysd_["calls"] if c[1] == "is-active"])
upd({"status": "checking", "boot_id": "other-boot"}); sysd_["active"] = "active"
check("an update from before a restart is interrupted even if a unit is running now", view_()["status"] == "failed" and view_()["interrupted"] is True)
upd({"status": "checking", "boot_id": us_.boot_id()}); check("(and one of this boot, with a unit running, is not)", view_()["status"] == "checking" and view_()["interrupted"] is False)
upd(None, mode="tap\n"); check("the mode comes from the root-owned file", view_()["mode"] == "tap")
upd(None, mode="whatever\n"); check("a mode that is not auto or tap is shown as tap", view_()["mode"] == "tap")

# the requests
sysd_["active"] = "inactive"
upd(); sysd_["calls"].clear()
for m_, p_, hd_, w_ in [("GET", "/api/update-check", [L], "405"), ("GET", "/api/update-install", [L], "405"), ("GET", "/api/update-mode/tap", [L], "405"),
                       ("POST", "/api/update-check", [], "403"), ("POST", "/api/update-check", [L], "403"), ("POST", "/api/update-check", [L, X], "403"),
                       ("POST", "/api/update-check", [L, O], "403"), ("POST", "/api/update-check", [L, X, "Origin: http://evil"], "403"),
                       ("POST", "/api/update-check", [L, S_, X], "403"), ("POST", "/api/update-mode/tap", [L, O], "403"),
                       ("POST", "/api/update-mode/other", [L, O, X], "404"), ("POST", "/api/update-mode/", [L, O, X], "404"), ("POST", "/api/update-mode/AUTO", [L, O, X], "404"),
                       ("POST", "/api/update-mode/auto/x", [L, O, X], "404"), ("POST", "/api/update-mode/auto?x=1", [L, O, X], "404"), ("POST", "/api/update-check/x", [L, O, X], "404"),
                       ("POST", "/api/update-check?unit=x", [L, O, X], "404"), ("POST", "/api/update", [L, O, X], "404"), ("POST", "/api/update-auto", [L, O, X], "404"),
                       ("POST", "/api/update-install", [L, O, X], "409")]:
    g_ = req(m_, p_, hd_)[0]; check(f"panel {m_} {p_} {'+'.join(h_.split(':')[0] for h_ in hd_)} -> {w_} (got {g_})", g_ == w_)
check("none of those started anything", not starts_())
sysd_["calls"].clear()
check("update-check starts the check unit, no-block, by its full name, and nothing else", req("POST", "/api/update-check", [L, O, X])[0] == "200"
      and starts_() == [["/usr/bin/systemctl", "start", "--no-block", "pc-control-update-check.service"]])
sysd_["calls"].clear(); upd({"status": "idle", "available": True, "ready": True, "latest": "v1.3"})
check("update-install starts the install unit when one is waiting", req("POST", "/api/update-install", [L, O, X])[0] == "200"
      and starts_() == [["/usr/bin/systemctl", "start", "--no-block", "pc-control-update.service"]])
sysd_["calls"].clear(); upd({"status": "idle", "available": True, "ready": False, "latest": "v1.3"})
check("  (also when the download is not ready yet: the unit looks again first)", req("POST", "/api/update-install", [L, O, X])[0] == "200" and len(starts_()) == 1)
sysd_["calls"].clear(); upd({"status": "idle", "available": False, "latest": "v1.2"})
r_ = req("POST", "/api/update-install", [L, O, X])
check("update-install with no update waiting is refused, and nothing is started", r_[0] == "409" and not starts_() and "No update is waiting" in json.loads(r_[1])["message"])
sysd_["calls"].clear(); upd({"status": "failed", "available": False, "resume": "v1.3", "latest": "v1.3"})
check("an install that was cut off can be finished with Update now, though nothing newer is waiting", req("POST", "/api/update-install", [L, O, X])[0] == "200" and len(starts_()) == 1
      and view_()["resume"] == "v1.3")
sysd_["calls"].clear(); upd({"status": "installing", "available": True, "ready": True, "latest": "v1.3"}); sysd_["active"] = "activating"
r_ = req("POST", "/api/update-install", [L, O, X])
check("during an update neither another install nor a look is started", r_[0] == "409" and not starts_() and req("POST", "/api/update-check", [L, O, X])[0] == "200" and not starts_())
sysd_["active"] = "inactive"; sysd_["calls"].clear()
r_ = req("POST", "/api/update-install", [L, O, X])
check("(an interrupted update is not under way, so the install may be asked for again)", r_[0] == "200" and len(starts_()) == 1)
for w_, unit_ in (("auto", "pc-control-update-mode-auto.service"), ("tap", "pc-control-update-mode-tap.service")):
    upd(None, mode=("tap" if w_ == "auto" else "auto") + "\n")
    r_ = req("POST", "/api/update-mode/" + w_, [L, O, X])
    check("update-mode/%s starts only %s, and the answer already shows the new mode" % (w_, unit_),
          r_[0] == "200" and starts_() == [["/usr/bin/systemctl", "start", "--no-block", unit_]] and json.loads(r_[1])["update"]["mode"] == w_)
check("a request with a body is refused, so nothing in a request can be passed on",
      all((upd({"status": "idle", "available": True}), named(p_, '{"unit": "ssh.service"}'))[1] == "400" and not starts_() for p_ in ("/api/update-check", "/api/update-install", "/api/update-mode/auto")))
upd(); sysd_["fail"] = True
r_ = req("POST", "/api/update-check", [L, O, X])
check("if systemd refuses, the page is told, in plain words", r_[0] == "500" and "Could not" in json.loads(r_[1])["message"])
sysd_["fail"] = False; sysd_["calls"].clear()
q["subprocess"].run = lambda c, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired(c, 1))
check("and if it does not answer", req("POST", "/api/update-check", [L, O, X])[0] == "500")
q["subprocess"].run = fake_systemctl
check("the refused requests of an older page still work: a path the panel does not know is not found", req("POST", "/api/update-now", [L, O, X])[0] == "404")
check("the only systemctl calls the updates ever make are is-active and start of the four units",
      all(c[:2] == ["/usr/bin/systemctl", "is-active"] and set(c[2:]) <= set(UNITS_[:2]) or (c[:3] == ["/usr/bin/systemctl", "start", "--no-block"] and c[3] in UNITS_) for c in sysd_["calls"]))

# install.json: which user's desktop the login program serves, and the name the login page shows
inst = os.path.join(HERE, "install.json")
q["INSTALL"] = inst
def install_json(text): open(inst, "w").write(text)
install_json(json.dumps({"desk_user": "me", "pc_name": "my-pc"}))
page_ = req("GET", "/login", [L])
check("login page: this PC's name and the user are filled in when it is served",
      page_[0] == "200" and b"Log in to my-pc" in page_[1] and b'value="me"' in page_[1] and b"@PC_NAME@" not in page_[1] and b"@DESK_USER@" not in page_[1])
for text_ in ("", "[]", "{}", '{"desk_user": "me"}', '{"desk_user": "me", "pc_name": "x", "more": 1}', '{"desk_user": "<script>", "pc_name": "x"}',
              '{"desk_user": "me", "pc_name": "a\\"><script>"}', '{"desk_user": "Me", "pc_name": "x"}', '{"desk_user": "me", "pc_name": "My-PC"}',
              '{"desk_user": 5, "pc_name": "x"}', '{"desk_user": "me", "pc_name": ""}', '{"desk_user": "me", "pc_name": "' + "x" * 64 + '"}', "not json", "\xff"):
    install_json(text_)
    got_ = req("GET", "/login", [L])
    check("login page: install.json %r is refused, nothing of it is shown" % text_[:24], got_[0] == "503" and b"<script" not in got_[1] and b"Log in" not in got_[1])
os.unlink(inst)
check("login page: no install.json means not set up", req("GET", "/login", [L])[0] == "503")
check("login page: still needs the Tailscale login", req("GET", "/login")[0] == "403")

# pc-login.py reads install.json as root: the file must be root's own, plain, and name a person's account
W = load("pc-login.py", 'if __name__ == "__main__":')
me = pwd.getpwuid(os.getuid()).pw_name
people = {me: 1000, "other": 1001, "root": 0, "daemon": 1}
def fake_getpwnam(name):
    if name not in people: raise KeyError(name)
    return type("E", (), {"pw_uid": people[name]})
W["pwd"] = type("P", (), {"getpwnam": staticmethod(fake_getpwnam)})
home_ = os.path.join(HERE, "root-etc"); os.makedirs(home_, mode=0o755, exist_ok=True); os.chmod(home_, 0o755)
ij = os.path.join(home_, "install.json")
def write_install(text, mode=0o644):
    if os.path.lexists(ij): os.unlink(ij)
    fd_ = os.open(ij, os.O_WRONLY | os.O_CREAT, mode); os.write(fd_, text if isinstance(text, bytes) else text.encode()); os.close(fd_); os.chmod(ij, mode)
def read_install(owner=None):
    try: return W["read_install"](ij, os.getuid() if owner is None else owner)
    except SystemExit as e: return str(e)
write_install(json.dumps({"desk_user": "other", "pc_name": "my-pc"}))
check("install.json: the user and the name come back", read_install() == ("other", "my-pc"))
check("install.json: a file in a folder that is not root's is refused", "root's" in read_install(owner=os.getuid() + 1))
write_install(json.dumps({"desk_user": "other", "pc_name": "my-pc"}), 0o664)
check("install.json: a file others in the group can write is refused", "not root's own file" in read_install())
write_install(json.dumps({"desk_user": "other", "pc_name": "my-pc"}), 0o646)
check("install.json: a file anyone can write is refused", "not root's own file" in read_install())
os.chmod(home_, 0o775)
write_install(json.dumps({"desk_user": "other", "pc_name": "my-pc"}))
check("install.json: a folder others can write in is refused", "folder is not root's" in read_install())
os.chmod(home_, 0o755)
for text_, why in ((json.dumps({"desk_user": "root", "pc_name": "x"}), "not a person's account"), (json.dumps({"desk_user": "daemon", "pc_name": "x"}), "not a person's account"),
                   (json.dumps({"desk_user": "nobody-here", "pc_name": "x"}), "KeyError"),
                   (json.dumps({"desk_user": "Other", "pc_name": "x"}), "plain form"), (json.dumps({"desk_user": "o ther", "pc_name": "x"}), "plain form"),
                   (json.dumps({"desk_user": "../x", "pc_name": "x"}), "plain form"), (json.dumps({"desk_user": "", "pc_name": "x"}), "plain form"),
                   (json.dumps({"desk_user": "a" * 33, "pc_name": "x"}), "plain form"), (json.dumps({"desk_user": "other", "pc_name": "My-PC"}), "plain form"),
                   (json.dumps({"desk_user": "other", "pc_name": "a_b"}), "plain form"), (json.dumps({"desk_user": "other", "pc_name": "x" * 64}), "plain form"),
                   (json.dumps({"desk_user": "other", "pc_name": "<b>"}), "plain form"), (json.dumps({"desk_user": "other", "pc_name": 5}), "plain form"),
                   (json.dumps({"desk_user": "other"}), "exactly"), (json.dumps({"desk_user": "other", "pc_name": "x", "extra": 1}), "exactly"),
                   ("[]", "exactly"), ("not json", "Expecting"), ("", "Expecting"), (b"\xff\xfe", "codec"),
                   (json.dumps({"desk_user": "other", "pc_name": "x", "pad": "x" * 5000}), "not root's own file")):
    write_install(text_); got_ = read_install()
    check("install.json: %r is refused (%s)" % (text_[:30], why), isinstance(got_, str) and why in got_)
os.unlink(ij); os.symlink("/etc/hostname", ij)
check("install.json: a link is not followed", "cannot use" in read_install())
os.unlink(ij); os.mkfifo(ij)
check("install.json: a pipe is refused, and not waited on", "not root's own file" in read_install())
os.unlink(ij)
check("install.json: a missing file is refused", "cannot use" in read_install())
W["configure"]("other")
check("the program's paths follow the user from install.json", (W["USER"], W["HOME"], W["COUNTER"]) == ("other", "/home/other", "/dev/shm/ecryptfs-other-Private"))
dropin_ = os.path.join(HERE, "dropin-left"); open(dropin_, "w").close()
W["INSTALL"], W["DROPIN"] = ij, dropin_
try: W["main"](); stopped_ = False
except SystemExit as e: stopped_ = "cannot use" in str(e)
check("without a usable install.json the program stops before it does anything", stopped_ and os.path.exists(dropin_))
print("failures:", fails)
os._exit(bool(fails))
