#!/usr/bin/python3
"""Runs inside the desktop session. Accepts only the fixed verbs below, from pcctl only."""
import functools
import glob
import json
import os
import pwd
import re
import socket
import struct
import sys
import threading

import devices
import projects
import stats
from claude_sessions import (HOME, change_session, close_desktop, close_session, continue_code, continue_in_project,
                             desktop_pid, effort_defaults,
                             open_code, open_desktop, open_in_project, session_stats, sessions, update_session)
from display import BLACK, lock, lock_after_web_login, locked, screen, unlock
from masking import mask
from models import NO_EFFORT, for_page, options_pattern, pretty
from plan import can_pay, check_rustdesk_id, freshen, rustdesk, ssh_login, usage
from transcripts import title, transcript

SOCK = "/run/pc-control/launch.sock"


def installed_version():
    """This install's version, from the VERSION file setup put next to it: v1.2. None if it is not there."""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "VERSION")) as f:
            v = f.read().strip()
    except OSError:
        return None
    return v if re.fullmatch(r"v\d+(\.\d+){0,2}", v) else None


VERSION = installed_version()
MOST_REQUEST = 8192  # bytes
stats.by_project = True


# ---- what the page is told -----------------------------------------------

def project_names():
    """({id: path}, {id: name}) of the listed projects. A fault never takes the session list down."""
    try:
        every = projects.listed()
        return every, projects.names(None, every)
    except Exception as e:
        print("launcher: project names:", type(e).__name__, e, file=sys.stderr)
        return {}, {}


def project_list():
    """A fault here must never take the rest of the page down with it."""
    try:
        return projects.listing()
    except Exception as e:
        print("launcher: project list:", type(e).__name__, e, file=sys.stderr)
        return None


def state():
    """Everything the page shows. The flags say what this version can do: the page on the router
    may be older or newer."""
    return {"screen_off": os.path.exists(BLACK), "locked": locked(), "claude_desktop": bool(desktop_pid()),
            "sessions": sessions(*project_names()), "projects": project_list(),
            "usage": usage(), "rustdesk_id": rustdesk["id"], "ssh": ssh_login(),
            "effort_defaults": effort_defaults(), "no_effort": list(NO_EFFORT),
            "efforts": True, "ultracode": True, "names": True, "models": True, "stats": True,
            "catalogue": True, "ultracode_any_effort": True, "continue": True, "version": VERSION}


def status():
    now = state()
    freshen(now["usage"])
    check_rustdesk_id()
    return now


# ---- the stats -----------------------------------------------------------

MOST_HOME_SESSIONS = 30


def home_titles(report):
    """Name the home folder sessions that can be filed under a project."""
    home = report.get("groups", {}).get("home", [])
    del home[MOST_HOME_SESSIONS:]
    for item in home:
        found = glob.glob(os.path.join(HOME, ".claude", "projects", "*", item["id"] + "-*.jsonl"))
        session_id = os.path.basename(found[0])[:-len(".jsonl")] if found else None
        name = transcript(session_id).get("custom-title") or title(session_id)
        item["title"] = mask(name) if name else "Session " + item["id"]
    return report


def usage_report():
    report = stats.report(others=devices.reports())
    for period in report["periods"].values():
        period["models"] = [[pretty(model), n] for model, n in period["models"]]
    return home_titles(report)


def change_groups(text):
    """One change to how the stats group projects. Checked against what there really is."""
    try:
        request = json.loads(text)
        if not isinstance(request, dict) or not all(isinstance(v, str) for v in request.values()):
            raise ValueError
    except (ValueError, RecursionError):
        return "That cannot be done"
    mine = stats.update()
    home_sessions = {session for day in mine.values() for session in day.get("hs", {})}
    return stats.regroup(request, stats.stored_names(mine, devices.reports()), home_sessions)


# ---- the verbs -----------------------------------------------------------
# An action returns True, or what went wrong, or {"message": what to say} when it worked.

def chosen(model, advisor, remote, effort, ultra):
    return model, advisor, remote, effort or "default", ultra or ""


def act_change(pid, *choices_and_name):
    *choices, name = choices_and_name
    return change_session(int(pid), *chosen(*choices), name)


def act_update(pid, *choices_and_name):
    *choices, name = choices_and_name
    return update_session(int(pid), *chosen(*choices), name)


def act_add(text):
    try:
        request = json.loads(text)
    except (ValueError, RecursionError):
        request = None
    made = projects.add(request)
    return made if isinstance(made, str) else {"message": "~/" + made["made"]}


OPTIONS = options_pattern(" ")
PID, PROJECT, TYPED = r"(\d{1,7})", "([0-9a-f]{12})", r"([^\x00-\x1f/]{1,200})"
NEW_NAME = r"(?: name=([^\x00-\x1f]{1,60}))?"


def verbs(*table):
    return [(re.compile(pattern, re.S), does) for pattern, does in table]


# Only looked at: answered without waiting for an action that is under way.
QUESTIONS = verbs(
    ("stats", usage_report),
    ("models", for_page),
    ("session-stats " + PID, lambda pid: session_stats(int(pid))),
    ("project-tree", lambda: {"folders": projects.tree()}),
    ("project-info " + PROJECT, lambda ident: projects.info(ident)))

# These have a lock of their own: Lock must never wait for a session that is being changed.
SCREEN_ACTIONS = verbs(
    ("lock", lock),
    ("unlock", unlock),
    ("screen-off", screen.start),
    ("screen-on", screen.end))

ACTIONS = verbs(
    ("claude-code", open_code),
    ("claude-code" + OPTIONS, lambda *choices: open_code(*chosen(*choices))),
    ("claude-code-continue" + OPTIONS, lambda *choices: continue_code(*chosen(*choices))),
    ("claude-code-close " + PID, lambda pid: close_session(int(pid))),
    ("claude-code-set " + PID + OPTIONS + NEW_NAME, act_change),
    ("claude-code-update " + PID + OPTIONS + NEW_NAME, act_update),
    ("claude-desktop", open_desktop),
    ("claude-desktop-close", close_desktop),
    ("project-open " + PROJECT + OPTIONS, lambda ident, *choices: open_in_project(ident, *chosen(*choices))),
    ("project-continue " + PROJECT + OPTIONS,
     lambda ident, *choices: continue_in_project(ident, *chosen(*choices))),
    ("project-add (.*)", act_add),
    ("project-short " + PROJECT + " (.{0,40})", lambda ident, name: projects.set_short(ident, name)),
    ("project-delete " + PROJECT + " " + TYPED, lambda ident, name: projects.delete(ident, name)),
    ("project-delete-anyway " + PROJECT + " " + TYPED, lambda ident, name: projects.delete(ident, name, True)),
    ("project-delete-force " + PROJECT + " " + TYPED, lambda ident, name: projects.delete(ident, name, True, True)),
    ("project-review " + PROJECT + " " + TYPED, lambda ident, name: projects.start_review(ident, name, can_pay())),
    ("reviews-left ([0-9])", lambda n: projects.set_left(n)))

REGROUP = verbs(("stats-group (.*)", change_groups))

acting = threading.Lock()  # one action at a time; status never waits for it
screen_acting = threading.Lock()


def find(table, text):
    """What `text` asks for, ready to be called, or None if it is not in this table."""
    for pattern, does in table:
        match = pattern.fullmatch(text)
        if match:
            return functools.partial(does, *match.groups())
    return None


def act(does, lock):
    """Do it, and say how it went as the page expects to hear it."""
    with lock:
        result = does()
    if isinstance(result, dict):
        return {"ok": True, **result}
    return {"ok": result is True, **({"message": result} if isinstance(result, str) else {})}


def answer(text):
    if text == "status":
        return status()
    if does := find(QUESTIONS, text):
        return {"ok": True, "info": does()}
    if does := find(SCREEN_ACTIONS, text):
        return {**act(does, screen_acting), **state()}
    if does := find(ACTIONS, text):
        return {**act(does, acting), **state()}
    if does := find(REGROUP, text):
        return {**act(does, acting), "info": usage_report()}
    return {"ok": False}


def handle(verb):
    return json.dumps(answer(verb.decode("utf-8", "replace"))).encode()


# ---- the socket ----------------------------------------------------------

def read_request(conn):
    """All of it: the panel closes its side once it has sent everything."""
    data = b""
    while len(data) < MOST_REQUEST:
        more = conn.recv(MOST_REQUEST)
        if not more:
            break
        data += more
    return data


def serve(conn, allowed_uid):
    with conn:
        try:
            conn.settimeout(3)
            creds = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
            if struct.unpack("3i", creds)[1] != allowed_uid:
                return
            request = read_request(conn)
        except OSError as e:
            return print("launcher:", e, file=sys.stderr)
        try:
            reply = handle(request)
        except Exception as e:  # always answer: silence would look like nobody is logged in
            print("launcher:", type(e).__name__, e, file=sys.stderr)
            reply = json.dumps({"ok": False, "message": "That did not work. Try again."}).encode()
        try:
            conn.settimeout(10)
            conn.sendall(reply)
        except OSError:
            pass  # the panel stopped waiting


def main():
    try:
        allowed_uid = pwd.getpwnam("pcctl").pw_uid
    except KeyError:
        sys.exit("pcctl user missing")
    if os.path.exists(SOCK):
        os.unlink(SOCK)
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(SOCK)
    os.chmod(SOCK, 0o660)  # group pcctl is inherited from the setgid directory
    server.listen(16)
    if os.path.exists(BLACK):  # restarted while the screen was off: carry on
        screen.start()
    for background in (lock_after_web_login, projects.watch, stats.watch):
        threading.Thread(target=background, daemon=True).start()
    while True:
        conn, _ = server.accept()
        threading.Thread(target=serve, args=(conn, allowed_uid), daemon=True).start()


if __name__ == "__main__":
    main()
