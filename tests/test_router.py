#!/usr/bin/env python3
"""Run:  python3 -B tests/test_router.py
The router program, run by lua with a pretend network and clock. Needs lua5.1, as the router has."""
import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "router"))
import build

LUA = shutil.which("lua5.1")
if not LUA:
    if os.environ.get("CI"):
        sys.exit("lua5.1 is missing")
    print("skipped: lua5.1 is not installed")
    sys.exit(0)

# Stands in for nixio, the clock, the neighbour table and site.lua, then hands the program one request after another.
HARNESS = r"""
local now, neigh, at = 1000, "REACHABLE", 0
os.time = function() return now end
io.popen = function() return { read = function() return neigh end, close = function() end } end
dofile = function() return { login = "me@example.com", page_origin = "https://router.example:8765",
	pc_host = "pc.example", mac = "00:11:22:33:44:55", pc_ip = "192.0.2.10", broadcast = "192.0.2.255" } end
local yes = function() return true end
-- the folders the server reads and writes: FILES is what is there, and what is written is reported when the requests run out
local wrote = {}
io.open = function(path, mode)
	if mode == "w" or mode == "wb" then
		if FAILING_WRITE then return nil end
		return { write = function(self, data) wrote[path] = (wrote[path] or "") .. data return self end, close = function() return true end }
	end
	local data = FILES[path]
	if not data then return nil end
	return { read = function(_, n) return type(n) == "number" and data:sub(1, n) or data end, close = function() end }
end
os.rename = function(from, to)
	if wrote[from] == nil then return nil, "no such file" end
	wrote[to], wrote[from] = wrote[from], nil
	return true
end
os.remove = function(path) wrote[path] = nil return true end
local function accept()
	at = at + 1
	local step = STEPS[at]
	if not step then
		io.write("\2")
		for path, data in pairs(wrote) do io.write(path, "\t", data, "\n") end
		os.exit(0)
	end
	now, neigh = 1000 + step[1], step[2]
	return {
		setopt = yes,
		recv = function() local r = step[3] step[3] = nil return r end,  -- the request once, then the client has sent all it will
		send = function(_, data) io.write(data) return #data end,
		close = function() io.write("\0") end,
	}
end
package.preload.nixio = function()
	return {
		syslog = function() end,
		getuid = function() return 1000 end,
		socket = function()
			return { setopt = yes, bind = yes, listen = yes, close = function() end, accept = accept,
				sendto = function(_, data) return #data end }
		end,
	}
end
"""

fails = 0


def check(name, ok):
    global fails
    fails += not ok
    print("ok  " if ok else "FAIL", name)


def request(path, method="GET", extra=(), login="me@example.com"):
    lines = [method + " " + path + " HTTP/1.1", "Tailscale-User-Login: " + login, *extra]
    return "\r\n".join(lines) + "\r\n\r\n"


def lua_string(text):
    return '"' + "".join(c if c.isalnum() or c in " /.-_:{},@'" else "\\%03d" % ord(c) for c in text) + '"'


def run(steps, files=None, wrote=None, failing_write=False):
    """steps: (seconds, what the neighbour table says, request) -> (status line, headers, body) for each.
    files: {path: text} the server can read; wrote, if given, is filled with {path: text} that it wrote."""
    with tempfile.TemporaryDirectory() as where:
        program, harness = os.path.join(where, "pc-wake.lua"), os.path.join(where, "run.lua")
        with open(program, "w", encoding="utf-8") as f:
            f.write(build.build())
        listed = ",".join("{%d,%s,%s}" % (t, json.dumps(n), json.dumps(r)) for t, n, r in steps)
        pretend = "{" + ",".join("[%s]=%s" % (lua_string(k), lua_string(v)) for k, v in (files or {}).items()) + "}"
        with open(harness, "w", encoding="utf-8") as f:
            f.write("FILES = %s\nFAILING_WRITE = %s\n" % (pretend, "true" if failing_write else "false")
                    + HARNESS + "STEPS = {" + listed + "}\nassert(loadfile(arg[1]))()\n")
        out = subprocess.run([LUA, harness, program], capture_output=True, timeout=30, check=True).stdout
    out, _, written = out.partition(b"\2")
    if wrote is not None:
        for line in written.decode().splitlines():
            path, _, data = line.partition("\t")
            wrote[path] = data
    answers = []
    for raw in out.split(b"\0")[:-1]:
        head, _, body = raw.partition(b"\r\n\r\n")
        first, *lines = head.decode().split("\r\n")
        answers.append((first.split(" ", 1)[1], dict(line.split(": ", 1) for line in lines), body.decode()))
    return answers


def told(kind):
    return request("/power/" + kind, "POST", ["X-PC-Control: 1"])


STATUS = request("/status")
said = [body for _, _, body in run([
    (0, "REACHABLE", STATUS), (1, "REACHABLE", told("restart")), (5, "FAILED", STATUS), (181, "FAILED", STATUS),
    (183, "FAILED", STATUS),
    (200, "FAILED", told("restart")), (210, "FAILED", STATUS), (240, "REACHABLE", STATUS),
    (300, "FAILED", told("sleep")), (2000, "FAILED", STATUS),
])]
check("a restart is reported while the PC is away", said[2] == "down restart" and said[3] == "down restart")
check("a restart that takes too long is dropped", said[4] == "down")
check("the PC coming back ends it", said[6] == "down restart" and said[7] == "up")
check("a sleep is reported however long it lasts", said[9] == "down sleep")

first = run([(0, "REACHABLE", request("/app.js")), (1, "REACHABLE", request("/app.css")), (2, "REACHABLE", request("/"))])
tag = first[0][1].get("ETag", "")
check("the script and style carry their own tags", tag and first[1][1].get("ETag") not in (None, tag))
check("they are checked on every load", first[0][1]["Cache-Control"] == "private, no-cache")
check("the page, which shows the RustDesk ID, is never kept", first[2][1]["Cache-Control"] == "no-store" and "ETag" not in first[2][1])
same = "If-None-Match: " + tag
again = run([
    (0, "REACHABLE", request("/app.js", extra=[same])),
    (1, "REACHABLE", request("/app.js", extra=['If-None-Match: "1-2"'])),
    (2, "REACHABLE", request("/app.js", extra=[same], login="other@example.com")),
])
check("a copy that is still good is not sent again", again[0][0].startswith("304") and not again[0][2])
check("an old copy is replaced", again[1][0] == "200 OK" and again[1][2] == first[0][2] and len(first[0][2]) > 10000)
check("someone else learns nothing", again[2][0].startswith("403"))

# ---------------------------------------------------------------- updates (the updater itself is router/pc-wake-update)
VERSION = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "VERSION")).read().strip()
CHECK = "/var/run/pc-wake/req/check"
ASK = ["X-PC-Control: 1", "Origin: https://router.example:8765"]


def raw(path, method="GET", lines=()):
    """A request with no Tailscale header unless `lines` brings one."""
    return "\r\n".join([method + " " + path + " HTTP/1.1", *lines]) + "\r\n\r\n"


def asked(*requests, **more):
    """(answers, what the server wrote) for these requests."""
    wrote = {}
    return run([(i, "REACHABLE", r) for i, r in enumerate(requests)], wrote=wrote, **more), wrote


answers, wrote = asked(raw("/health"))
check("the updater's question, without a Tailscale header, is answered with the version and nothing else",
      answers[0][0] == "200 OK" and answers[0][2] == "ok " + VERSION and wrote == {})
answers, wrote = asked(raw("/health", lines=["Tailscale-User-Login: other@example.com"]), raw("/health", lines=["Tailscale-User-Login: me@example.com"]),
                       raw("/health", lines=["Tailscale-User-Login: me@example.com", "Tailscale-User-Login: me@example.com"]),
                       raw("/health", lines=["Tailscale-User-Login: "]), raw("/health", "POST"), raw("/health?x=1"), raw("/health/"))
check("with any Tailscale header it is checked like every other request: someone else is refused", answers[0][0].startswith("403") and "ok" not in answers[0][2])
check("the right person gets nothing there either", answers[1][0].startswith("404"))
check("two login headers, an empty one: refused", answers[2][0].startswith("403") and answers[3][0].startswith("403"))
check("only a plain GET of exactly /health, with no header, is the updater's: POST and other paths are refused", answers[4][0].startswith("403")
      and answers[5][0].startswith("403") and answers[6][0].startswith("403"))
check("the question gives away nothing to the page", "Content-Security-Policy" in run([(0, "REACHABLE", raw("/health"))])[0][1])

told_ok = request("/update", "POST", ASK)
answers, wrote = asked(told_ok)
check("the PC's POST /update leaves the one file for the updater, and says so", answers[0][0] == "200 OK" and answers[0][2] == "Asked"
      and wrote == {CHECK: "1"})
check("(the PC's own request, as the updater sends it, has no Origin header)", asked(request("/update", "POST", ["X-PC-Control: 1"]))[1] == {CHECK: "1"})
answers, wrote = asked(request("/update", "POST", ["X-PC-Control: 1", "Content-Length: 40", "X-Version: v999", "Cookie: a=b"]),
                       request("/update?url=http://evil.example/x&version=v9", "POST", ASK), request("/update/../etc", "POST", ASK))
check("nothing in a request changes what is written: extra headers are ignored, a path with more in it is not /update",
      answers[0][0] == "200 OK" and not answers[1][0].startswith("200") and not answers[2][0].startswith("200") and wrote == {CHECK: "1"})
for label, req in (("with no X-PC-Control header", request("/update", "POST", ["Origin: https://router.example:8765"])),
                   ("with X-PC-Control: 0", request("/update", "POST", ["X-PC-Control: 0"])),
                   ("with X-PC-Control twice", request("/update", "POST", ["X-PC-Control: 1", "X-PC-Control: 1"])),
                   ("from another origin", request("/update", "POST", ["X-PC-Control: 1", "Origin: https://evil.example"])),
                   ("as a GET", request("/update", "GET", ASK)), ("as a PUT", request("/update", "PUT", ASK)),
                   ("by someone else", request("/update", "POST", ASK, login="other@example.com")),
                   ("with no login at all", raw("/update", "POST", ASK))):
    answers, wrote = asked(req)
    check("an update request %s is refused and writes nothing" % label, answers[0][0].startswith("403") and wrote == {})
answers, wrote = asked(told_ok, failing_write=True)
check("if the file cannot be left, it says so", answers[0][0].startswith("500") and wrote == {})

GOOD = '{"state":"available","version":"v1.2","available":"v1.3","checked":1800000000,"failed":"","message":"A newer version, v1.3, is waiting. It goes on when the PC updates."}'
STATUS_FILE = "/var/run/pc-wake/update-status"
answers, _ = asked(request("/update-status"), files={STATUS_FILE: GOOD + "\n"})
body = json.loads(answers[0][2])
check("the update status is passed on with the version of this program", answers[0][0] == "200 OK" and answers[0][1]["Content-Type"].startswith("application/json")
      and body == {"version": VERSION, "update": json.loads(GOOD)})
HINT = GOOD.replace("A newer version, v1.3, is waiting. It goes on when the PC updates.", "The router's list of keys is damaged. Run ./setup.sh page on the PC.")
answers, _ = asked(request("/update-status"), files={STATUS_FILE: HINT})
check("a status that tells the person what to run (./setup.sh page) reaches the page", json.loads(answers[0][2])["update"] == json.loads(HINT))
answers, _ = asked(request("/update-status"))
check("with no status file yet, the update is null", json.loads(answers[0][2]) == {"version": VERSION, "update": None})
answers, _ = asked(raw("/update-status"), request("/update-status", login="other@example.com"), request("/update-status", "POST", ASK))
check("the update status is only for the person logged in, and only to read", answers[0][0].startswith("403") and answers[1][0].startswith("403")
      and answers[2][0].startswith("405"))
for label, text in (("markup in it", GOOD.replace("waiting", "<script>x</script>")), ("a quote and a backslash", GOOD.replace("waiting", 'wa\\"x')),
                    ("not a JSON object", "hello"), ("text after the line is dropped, but only the first line counts", GOOD + "\nsecond"),
                    ("over 400 bytes", GOOD[:-2] + " " * 400 + '"}'), ("an empty file", "")):
    answers, _ = asked(request("/update-status"), files={STATUS_FILE: text})
    body = json.loads(answers[0][2])
    if label.startswith("text after"):
        check("the status file: " + label, body["update"] == json.loads(GOOD))
    else:
        check("the status file with " + label + " is not passed on", body["update"] is None and answers[0][0] == "200 OK")
answers, _ = asked(request("/update-status?x=1"), request("/update-status/"))
check("only the exact path is the status", answers[0][0].startswith("404") and answers[1][0].startswith("404"))
answers, _ = asked(request("/status"), files={STATUS_FILE: GOOD})
check("/status is as it was: just up or down", answers[0][2] == "up")

# ---------------------------------------------------------------- the release's files, brought by the PC (see pc-wake-update)
KEPT = "/var/run/pc-wake/req/"
PC = ["X-PC-Control: 1"]


def pushed(name, body, extra=PC, length=None, **kw):
    size = ["Content-Length: %d" % (len(body.encode()) if length is None else length)] if length != "none" else []
    return request("/release/" + name, "POST", [*extra, *size], **kw) + body


answers, wrote = asked(pushed("manifest", "pc-control v1.3 released"), pushed("pc-wake.lua", "local VERSION = 1"))
check("the PC's copy of a release file is kept in req under its own name, whole, and nothing else is",
      [a[0] for a in answers] == ["200 OK", "200 OK"] and wrote == {KEPT + "manifest": "pc-control v1.3 released", KEPT + "pc-wake.lua": "local VERSION = 1"})
for label, req, code in (
        ("a file that is not one of the router's", pushed("notes.json", "x"), "403"),
        ("a name with a folder in it", pushed("..%2Fversion", "x"), "40"),
        ("a path that goes up", request("/release/../version", "POST", PC + ["Content-Length: 1"]) + "x", "40"),
        ("from a page (it has an Origin)", pushed("manifest", "x", extra=PC + ["Origin: https://router.example:8765"]), "403"),
        ("with no X-PC-Control header", pushed("manifest", "x", extra=[]), "403"),
        ("as a GET", request("/release/manifest", "GET", PC), "403"),
        ("by someone else", pushed("manifest", "x", login="other@example.com"), "403"),
        ("with no login at all", raw("/release/manifest", "POST", PC + ["Content-Length: 1"]) + "x", "403"),
        ("in chunks (no length given up front)", pushed("manifest", "1\r\nx\r\n0\r\n\r\n", extra=PC + ["Transfer-Encoding: chunked"]), "403"),
        ("with no length", pushed("manifest", "x", length="none"), "413"),
        ("empty", pushed("manifest", "", length=0), "413"),
        ("bigger than a manifest may be", pushed("manifest", "x", length=16385), "413"),
        ("with a length that is not a number", pushed("manifest", "x", extra=PC + ["Content-Length: 1e3"], length="none"), "413"),
        ("with two lengths", pushed("manifest", "x", extra=PC + ["Content-Length: 1"]), "413"),
        ("that stops short", pushed("manifest", "abc", length=10), "400")):
    answers, wrote = asked(req)
    check("a release file %s is refused and nothing is kept" % label, answers[0][0].startswith(code) and wrote == {})
answers, wrote = asked(pushed("manifest", "x"), failing_write=True)
check("if it cannot be kept, it says so", answers[0][0].startswith("500") and wrote == {})
print("failures:", fails)
sys.exit(bool(fails))
