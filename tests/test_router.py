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
local function accept()
	at = at + 1
	local step = STEPS[at]
	if not step then os.exit(0) end
	now, neigh = 1000 + step[1], step[2]
	return {
		setopt = yes,
		recv = function() return step[3] end,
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


def run(steps):
    """steps: (seconds, what the neighbour table says, request) -> (status line, headers, body) for each."""
    with tempfile.TemporaryDirectory() as where:
        program, harness = os.path.join(where, "pc-wake.lua"), os.path.join(where, "run.lua")
        with open(program, "w", encoding="utf-8") as f:
            f.write(build.build())
        listed = ",".join("{%d,%s,%s}" % (t, json.dumps(n), json.dumps(r)) for t, n, r in steps)
        with open(harness, "w", encoding="utf-8") as f:
            f.write(HARNESS + "STEPS = {" + listed + "}\nassert(loadfile(arg[1]))()\n")
        out = subprocess.run([LUA, harness, program], capture_output=True, timeout=30, check=True).stdout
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
print("failures:", fails)
sys.exit(bool(fails))
