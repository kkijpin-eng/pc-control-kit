"""Run:  python3 -B -u tests/test_devices.py
Pairing, the checks on what other computers send, and the panel route. Uses throwaway folders."""
import http.client, json, os, socket, subprocess, sys, tempfile, time

work = tempfile.mkdtemp(prefix="pc-dev-test-")
os.environ["HOME"] = work
files = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "files")
sys.path.insert(0, files)
import devices as d, stats, report
d.DIR = os.path.join(work, "lib")

fails = 0
def check(name, ok):
    global fails; fails += not ok; print("ok  " if ok else "FAIL", name)
def refused(days):
    try:
        d.clean(days); return False
    except (ValueError, KeyError, TypeError):
        return True

good = {"2026-01-02": {"t": 10, "r": 1, "m": {"claude-opus-5-5": 10}, "h": {"9": 10}, "s": ["abcdef12"]}}
code = d.new_code()
check("a wrong code gives nothing", d.pair("AAAA-AAAA", "x") is None)
token = d.pair(code.lower(), "laptop")
check("the right code gives a token", bool(token))
check("a code works once", d.pair(code, "again") is None)
check("only a hash of the token is kept", token not in open(os.path.join(d.DIR, "tokens.json")).read())
code = d.new_code()
for _ in range(d.TRIES):
    d.pair("AAAA-AAAA", "x")
check("too many wrong tries end the code", d.pair(code, "x") is None)
code = d.new_code(); p = os.path.join(d.DIR, "pairing.json"); w = json.load(open(p)); w["until"] = 0; json.dump(w, open(p, "w"))
check("an old code is refused", d.pair(code, "x") is None)
check("bad names are refused", d.pair(d.new_code(), "../x") is None)
check("a wrong or missing token stores nothing", not d.receive("nope", good) and not d.receive("", good))
check("good counts are stored", d.receive(token, good) and d.reports()[0][0] == "laptop")
lower = {"2026-01-02": dict(good["2026-01-02"], t=3)}
check("a day never goes down", d.receive(token, lower) and d.reports()[0][1]["2026-01-02"]["t"] == 10)
day = good["2026-01-02"]
check("unexpected shapes are refused", all(refused(x) for x in (
    [], {"x": day}, {"2026-01-02": {**day, "extra": 1}}, {"2026-01-02": {**day, "t": -1}},
    {"2026-01-02": {**day, "t": 1.5}}, {"2026-01-02": {**day, "t": True}}, {"2026-01-02": {**day, "m": {"<b>": 1}}},
    {"2026-01-02": {**day, "h": {"99": 1}}}, {"2026-01-02": {**day, "s": ["/etc"]}})))
both = stats.combine(good, d.reports())
check("days add up across computers", both["2026-01-02"]["t"] == 20 and good["2026-01-02"]["t"] == 10)
# what an extra computer really sends is accepted, even with an odd line in a transcript
folder = os.path.join(work, ".claude", "projects", "x"); os.makedirs(folder)
open(os.path.join(folder, "a.jsonl"), "w").write(json.dumps({"timestamp": "2026-01-03T10:00:00Z", "uuid": "u",
    "message": {"id": "m", "model": "claude-opus-5-5", "usage": {"input_tokens": 4}}}) + "\n")
sent = []
report.send = lambda url, body, token=None: sent.append((url, body, token))
report.CONFIG = os.path.join(work, "aux.json"); json.dump({"url": "https://pc.x.ts.net", "token": token}, open(report.CONFIG, "w"))
report.report()
check("the real report passes the checks", sent[0][0].endswith("/api/device/usage") and d.receive(token, sent[0][1]["days"]))
named = {"2026-01-04": {**day, "p": {"Auction": 10}}}
check("project names arrive and add up", d.receive(token, named)
      and stats.combine({"2026-01-04": {**day, "p": {"Auction": 1}}}, d.reports())["2026-01-04"]["p"] == {"Auction": 11})
check("bad project names are refused", refused({"2026-01-04": {**day, "p": {"a\nb": 1}}})
      and refused({"2026-01-04": {**day, "p": {"x" * 49: 1}}}) and refused({"2026-01-04": {**day, "p": {"a": -1}}}))
import threading, datetime as dt
check("one bad day does not hold up the rest", d.receive(token, {"2031-01-01": day, "2026-01-06": day, "2026-01-07": {**day, "m": {"claude-x@1": 1}}})
      and {"2026-01-06"} == set(d.reports()[0][1]) & {"2031-01-01", "2026-01-06", "2026-01-07"})
names_day = lambda n: {**day, "p": {"p%d-%d" % (n, i): 1 for i in range(50)}}
d.receive(token, {(dt.date(2026, 2, 1) + dt.timedelta(i)).isoformat(): names_day(i) for i in range(20)})
check("project names cannot pile up without end", len({x for v in d.reports()[0][1].values() for x in v.get("p", {})}) <= d.MOST_NAMES)
real_read = d.read_report; d.reports(); d.read_report = lambda p: 1 / 0
check("a file that has not changed is not read again", d.reports()[0][0] == "laptop"); d.read_report = real_read
with d.changing():
    other_ = subprocess.Popen([sys.executable, "-B", "-c", "import sys; sys.path.insert(0, %r); import devices as d; d.DIR = %r\nwith d.changing(): pass" % (files, d.DIR)])
    try: other_.wait(1); waited = False
    except subprocess.TimeoutExpired: waited = True
check("the command and the panel never write at once", waited and other_.wait(5) == 0)
check("impossible, ancient and future dates are refused", all(refused({k: day}) for k in
      ("2026-02-30", "2000-01-01", "2099-01-01", "\u0662\u0660\u0662\u0666-01-02")))
many = [(dt.date.today() - dt.timedelta(i)).isoformat() for i in range(24)]
workers = [threading.Thread(target=d.receive, args=(token, {w: day})) for w in many]
[w.start() for w in workers]; [w.join() for w in workers]
check("uploads at the same moment lose nothing", set(many) <= set(dict(d.reports())["laptop"]))
code = d.new_code()
workers = [threading.Thread(target=d.pair, args=("AAAA-AAAA", "x")) for _ in range(40)]
[w.start() for w in workers]; [w.join() for w in workers]
check("guesses at the same moment are all counted", d.pair(code, "x") is None)
victim = os.path.join(work, "victim"); open(victim, "w").write("keep")
os.symlink(victim, os.path.join(d.DIR, "pairing.json.new")); os.symlink(victim, os.path.join(d.DIR, "tokens.json.new"))
d.new_code()
check("a planted link is not followed", open(victim).read() == "keep")
folder = os.path.join(d.DIR, "devices")
other = os.path.join(work, "other.json"); open(other, "w").write(json.dumps({"name": "x", "days": {}}))
os.symlink(other, os.path.join(folder, "aa-link.json")); os.mkfifo(os.path.join(folder, "aa-pipe.json"))
got = []
reader = threading.Thread(target=lambda: got.append([n for n, _ in d.reports()]), daemon=True); reader.start(); reader.join(5)
check("a link or a pipe among the device files is skipped", got and "x" not in got[0] and "laptop" in got[0])
os.remove(os.path.join(folder, "aa-link.json")); os.remove(os.path.join(folder, "aa-pipe.json"))
d.main(["remove", "laptop"])
check("a removed computer is forgotten", not d.receive(token, good) and not d.reports())
for bad in ("http://pc.x.ts.net", "evil.example.com", "pc.ts.net.evil.com", "a@pc.x.ts.net", "pc.x.ts.net:9"):
    try:
        ok = report.address(bad) == "https://pc.x.ts.net" and bad.startswith("http://")
    except ValueError:
        ok = True
    check("address " + bad, ok)

# The real panel, on a socket in the throwaway folder.
sock = os.path.join(work, "panel.sock")
config = os.path.join(work, "config.json")
json.dump({"allowed_logins": ["me@example.com"], "allowed_origins": ["https://r.example"]}, open(config, "w"))
src = open(os.path.join(files, "panel.py")).read()
src = src.replace("DEADLINE = 100", "DEADLINE = 2").replace("/etc/pc-control/config.json", config).replace("/run/pc-panel/panel.sock", sock)
check("test paths were swapped in", config in src and sock in src)
copy = os.path.join(work, "app"); os.makedirs(copy)
open(os.path.join(copy, "panel.py"), "w").write(src)
open(os.path.join(copy, "devices.py"), "w").write(open(os.path.join(files, "devices.py")).read()
                                                  .replace('"/var/lib/pc-panel"', repr(d.DIR)))
for kept in ("models.py", "models.json"):
    open(os.path.join(copy, kept), "w").write(open(os.path.join(files, kept)).read())
import shutil, stat
shutil.rmtree(os.path.join(d.DIR, "devices"), ignore_errors=True)  # as on a freshly set up PC
server = subprocess.Popen([sys.executable, "-I", "-B", os.path.join(copy, "panel.py")], stderr=subprocess.DEVNULL)
for _ in range(100):
    if os.path.exists(sock): break
    time.sleep(0.05)

import atexit
atexit.register(server.kill)  # never left running, even if a check blows up

def post(path, body, **headers):
    c = http.client.HTTPConnection("x"); c.sock = socket.socket(socket.AF_UNIX); c.sock.connect(sock)
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    try:
        c.request("POST", path, raw, {k.replace("_", "-"): v for k, v in headers.items()})
    except BrokenPipeError:
        pass  # refused before the body had arrived: the answer is still there to read
    r = c.getresponse(); return r.status, r.read()

me = {"Tailscale_User_Login": "me@example.com"}
code = d.new_code()
check("pairing needs your Tailscale login", post("/api/device/pair", {"code": code, "name": "l"})[0] == 403)
check("a browser cannot pair", post("/api/device/pair", {"code": code, "name": "l"}, Origin="https://r.example", **me)[0] == 403)
status, answer = post("/api/device/pair", {"code": code, "name": "l"}, **me)
check("pairing through the panel", status == 200)
auth = {"Authorization": "Bearer " + json.loads(answer)["token"], **me}
check("counts arrive through the panel", post("/api/device/usage", {"days": good}, **auth)[0] == 200 and d.reports()[0][0] == "l")
check("the folder can be entered, despite the panel's umask",
      stat.S_IMODE(os.stat(os.path.join(d.DIR, "devices")).st_mode) == 0o755)
check("no token, no entry", post("/api/device/usage", {"days": good}, **me)[0] == 403)
check("someone else's login is refused", post("/api/device/usage", {"days": good}, **{**auth, "Tailscale_User_Login": "x@y.z"})[0] == 403)
check("a length that is not plain digits gets an answer", post("/api/device/usage", b"", **{**auth, "Content-Length": b"\xb2"})[0] == 400)
check("junk and huge bodies are refused", post("/api/device/usage", b"{", **auth)[0] == 400
      and post("/api/device/usage", b"", **{**auth, "Content-Length": str(d.MAX_BODY + 1)})[0] == 413)
# slow requests are cut off and give their places back
def connect():
    c = socket.socket(socket.AF_UNIX); c.settimeout(10); c.connect(sock); return c
stalled = [connect() for _ in range(40)]
for c in stalled:
    try: c.sendall(b"P")
    except OSError: pass
time.sleep(4)
def closed(c):
    try:
        c.settimeout(5)
        while c.recv(4096): pass
        return True
    except socket.timeout: return False
    except OSError: return True
check("stalled requests are cut off", all(closed(c) for c in stalled))
[c.close() for c in stalled]
results = []
def quick(): results.append(post("/api/device/usage", {"days": good}, **auth)[0])
workers = [threading.Thread(target=quick) for _ in range(32)]
[w.start() for w in workers]; [w.join() for w in workers]
check("and every place is free again", results == [200] * 32)
name = {"2026-01-05": {**day, "p": {"\u0e42\u0e1b\u0e23\u0e40\u0e08\u0e01\u0e15\u0e4c": 5}}}
check("project names in any language are kept", post("/api/device/usage", {"days": name}, **auth)[0] == 200
      and any("2026-01-05" in days for _, days in d.reports()))
import report as rep
sent = rep.fit({dt.date.today().isoformat(): {**day, "p": {"x": 1}, "hs": {"aaaaaaaa": 1}}})
check("what a laptop sends is still accepted", post("/api/device/usage", {"days": sent}, **auth)[0] == 200)
server.terminate(); server.wait()
print("failures:", fails)
sys.exit(bool(fails))
