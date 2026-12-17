"""The Claude Code sessions on this PC: listing, opening, changing and closing them."""
import functools
import glob
import json
import os
import re
import shlex
import signal
import socket
import subprocess
import time

import projects
import stats
from masking import mask
from models import BUILTIN_EFFORT, EFFORTS, effort_for, has_ultracode, model_id, pretty, short
from procs import First, arguments, flag, started, started_at, words
from transcripts import agent_files, descriptions, doing, is_session_id, now_doing, title, transcript, transcript_path

HOME = os.path.expanduser("~")
RUNTIME = os.environ.get("XDG_RUNTIME_DIR", "/tmp")
MINE = os.path.join(RUNTIME, "pc-control-claude")  # one file per Claude Code opened from the phone
CONTROL = os.path.join(RUNTIME, "pc-control-ctl")  # one socket per session that can be updated
REGISTRY = os.path.join(HOME, ".claude", "sessions")  # Claude Code's own record of what is running
CODE_DIR = os.path.join(HOME, "Claude")  # Claude Code remembers trust for this folder, never for HOME
DESKTOP_EXE = os.path.realpath("/usr/bin/claude-desktop")
DOUBLE_TAP = 5  # seconds
opened_at = {}


def is_claude(pid):
    args = words(pid)
    return pid > 1 and bool(args) and os.path.basename(args[0]) == "claude"


# ---- which are running ---------------------------------------------------

def mine():
    """Claude Code processes that were opened from the phone and are still running."""
    found = set()
    for name in os.listdir(MINE) if os.path.isdir(MINE) else []:
        if not name.isdigit():
            continue
        record = os.path.join(MINE, name)
        try:
            with open(record) as f:
                when = f.read().strip()
            if when and when != started(name):
                os.unlink(record)  # long gone
        except OSError:
            continue
        if when and when == started(name) and is_claude(int(name)):
            found.add(int(name))
    return found


def entries():
    """{pid: Claude Code's record} of every interactive session that is really running."""
    found = {}
    for name in os.listdir(REGISTRY) if os.path.isdir(REGISTRY) else []:
        if not name.endswith(".json"):
            continue
        try:
            with open(os.path.join(REGISTRY, name)) as f:
                entry = json.load(f)
            pid = int(entry["pid"])
            if (entry.get("kind") == "interactive" and entry.get("entrypoint") == "cli"
                    and str(entry.get("procStart")) == started(pid) and is_claude(pid)):
                found[pid] = entry
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return found


def sessions(every=None, names=None):
    """Every interactive Claude Code on this PC, with what each is running. `every` and `names`
    are the listed projects and what they are called, to say which one a session is in."""
    ours = mine()
    found = {pid: {"name": "New session"} for pid in ours}
    for pid, entry in entries().items():
        try:
            cwd = entry.get("cwd")
            found[pid] = {"name": shown_name(pid, entry), **options(pid, entry),
                          "project": projects.project_of(cwd, every, names)
                          if every and isinstance(cwd, str) else None}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return [{"pid": pid, "phone": pid in ours, **what} for pid, what in sorted(found.items())][:20]


# ---- names ---------------------------------------------------------------

def good_name(name):
    return 0 < len(name) <= 60 and name == name.strip() and name.isprintable() and not name.startswith("-")


def shown_name(pid, entry):
    """A name someone chose (or the page gave) comes before Claude Code's own title."""
    session_id = entry.get("sessionId")
    chosen = entry.get("name") if entry.get("nameSource") != "derived" else None
    name = (transcript(session_id).get("custom-title") or flag(arguments(pid), "--name")
            or title(session_id) or chosen or "New session")
    return str(name)[:60]


def chosen_name(entry, pid):
    """The name this session was given by you or by the page, never an automatic title."""
    name = (transcript(entry.get("sessionId")).get("custom-title")
            or (entry.get("name") if entry.get("nameSource") == "user" else None)
            or flag(arguments(pid), "--name"))
    return name if isinstance(name, str) and good_name(name) else None


# ---- what one is running with --------------------------------------------

settings_seen = [None, {}]  # [(mtime, size) of settings.json, what it holds]
changed = {}  # (pid, start) -> what was last changed in place, until a reply says so itself


def user_settings():
    try:
        path = os.path.join(HOME, ".claude", "settings.json")
        info = os.stat(path)
        stamp = (path, info.st_mtime_ns, info.st_size)
        if stamp != settings_seen[0]:
            with open(path) as f:
                settings = json.load(f)
            settings_seen[:] = [stamp, settings if isinstance(settings, dict) else {}]
    except (OSError, ValueError):
        return {}
    return settings_seen[1]


def launch_settings(args):
    """The settings a session was started with: yours, then those on its command line."""
    try:
        given = json.loads(flag(args, "--settings") or "{}")
    except ValueError:
        given = {}
    return {**user_settings(), **(given if isinstance(given, dict) else {})}


def advisor_disabled(pid):
    try:
        with open("/proc/{}/environ".format(pid), "rb") as f:
            return b"CLAUDE_CODE_DISABLE_ADVISOR_TOOL=1" in f.read().split(b"\0")
    except OSError:
        return False


def effort_defaults():
    """The level "(default)" means on the page. Your saved per-model levels are not used from there."""
    return dict(BUILTIN_EFFORT)


def reply_since(session_id, moment):
    """The newest reply, if it came after `moment`."""
    reply = transcript(session_id).get("reply")
    return reply if reply and reply[2] >= moment else None


def in_use(pid, entry):
    """(model, advisor, effort, ultracode): its latest reply, else what it was started with or
    changed to since."""
    args = arguments(pid)
    settings = launch_settings(args)
    model = flag(args, "--model") or settings.get("model")
    advisor = None if advisor_disabled(pid) else settings.get("advisorModel")
    effort = flag(args, "--effort")
    ultracode = settings.get("ultracode") is True
    on_plan = flag(args, "--model") == "opusplan"
    try:
        reply = reply_since(entry.get("sessionId"), started_at(pid))
    except (OSError, TypeError, ValueError):
        reply = None
    if reply:
        model, advisor, _, effort = reply

    change = changed.get((pid, started(pid)), {})
    answered = bool(reply) and reply[2] > change.get("at", 0)  # the reply already shows the change
    if "model" in change:
        on_plan = change["model"] == "opusplan"
        model = model if answered else model_id(change["model"])
    if "ultracode" in change:  # replies never say, so the last change stands
        ultracode = change["ultracode"]
    if "effort" in change and not answered:
        effort = change["effort"]
    if "advisor" in change and not answered:
        advisor = None if change["advisor"] == "off" else change["advisor"]
    if on_plan:  # replies name Opus or Sonnet; the session is still on the plan setting
        model = "opusplan"
    return model, advisor, effort, ultracode


def activity(entry):
    """"waiting" for you, "working", "idle", or None if Claude Code does not say."""
    status = entry.get("status")
    if status == "waiting" or entry.get("waitingFor"):
        return "waiting"
    if not isinstance(status, str):
        return None
    return "idle" if status == "idle" else "working"


def options(pid, entry):
    """What the page shows about a session."""
    model, advisor, effort, ultracode = in_use(pid, entry)
    session_id, now = entry.get("sessionId"), activity(entry)
    return {"model": pretty(str(model)) if model else None, "model_key": short(model),
            "advisor": pretty(str(advisor)) if advisor else None, "advisor_key": short(advisor) or "off",
            "effort_key": effort if effort in EFFORTS else None, "ultracode": ultracode,
            "activity": now, "doing": now_doing(session_id) if now == "working" else None,
            "agents": subagents(pid, session_id), "shells": shells(pid, session_id),
            "live": os.path.exists(control_socket(pid)),
            "advisor_locked": advisor_disabled(pid),
            "remote": bool(entry.get("bridgeSessionId"))}


# ---- its agents and shells -----------------------------------------------

SILENT = 1800  # seconds after which an agent that says nothing was surely stopped
MOST_SHOWN = 12
MOST_NOTES = 2000  # kept in memory
notes = {}  # an agent's note -> ((when written, size), what it says)


def note_about(path):
    """What an agent's note says. Read again only when it has been written again."""
    info = os.stat(path)
    stamp = (info.st_mtime_ns, info.st_size)
    seen = notes.get(path)
    if seen and seen[0] == stamp:
        return seen[1]
    with open(path) as f:
        about = json.load(f)
    if len(notes) >= MOST_NOTES:
        notes.clear()
    notes[path] = (stamp, about)
    return about


def subagents(pid, session_id):
    """Agents this session has running now, from the notes Claude Code keeps beside its transcript."""
    found = []
    try:
        since = max(started_at(pid), time.time() - SILENT)  # older: left over from an earlier run
    except (OSError, TypeError, ValueError):
        return []
    for note in agent_files(session_id, ".meta.json"):
        log = note[:-len(".meta.json")] + ".jsonl"
        try:
            about = note_about(note)
            # most are finished: those cost one look at the note, and nothing more
            if about.get("finished") is True or os.path.getmtime(log if os.path.exists(log) else note) < since:
                continue
            found.append({"id": os.path.basename(log)[:-len(".jsonl")],
                          "name": mask(about.get("description") or about.get("agentType") or "Agent"),
                          "doing": doing(log)})
        except (OSError, ValueError, AttributeError):
            continue
    return found[:MOST_SHOWN]


def children(pid):
    found = []
    try:
        for task in os.listdir("/proc/{}/task".format(pid)):
            with open("/proc/{}/task/{}/children".format(pid, task)) as f:
                found += [int(child) for child in f.read().split()]
    except (OSError, ValueError):
        pass
    return found


@functools.lru_cache(maxsize=64)
def command_in(script):
    """The command a shell was started to run, out of its wrapper. The same shell is asked about
    every few seconds, and taking a long one apart each time is the slow part."""
    try:
        parts = shlex.split(script)
        return parts[len(parts) - parts[::-1].index("eval")]
    except (ValueError, IndexError):
        return ""


def commands(pid):
    """[(command, seconds it has run)] of the shells this session is running, in the front or the
    background."""
    found = []
    for child in children(pid):
        # Claude Code's command shells load its shell snapshot; MCP servers do not.
        script = next((arg for arg in arguments(child) if "shell-snapshots" in arg), None)
        if script is None:
            continue
        try:
            age = max(0, int(time.time() - started_at(child)))
        except (OSError, TypeError, ValueError):
            continue  # just ended
        found.append((command_in(script), age))
    return found[:MOST_SHOWN]


purposes = {}  # session id -> {a running command: what Claude said it is for, or None}
WRITTEN_BY = 10  # seconds a command has run before its description will not turn up any more


def shells(pid, session_id):
    """What each running shell is for: Claude's own description, else the command itself."""
    running = commands(pid)
    if not running:
        purposes.pop(session_id, None)
        return []
    why = purposes.get(session_id, {})
    # The logs are gone through only for a command not looked up before: there can be hundreds.
    if any(command.strip() not in why for command, _ in running):
        said, path = {}, transcript_path(session_id)
        for log in ([path] if path else []) + agent_files(session_id, ".jsonl"):
            for command, text in descriptions(log).items():
                said.setdefault(command, text)
        why = {**said, **why}
    # Only what is running is remembered, so a command run again later is looked up again. One
    # with no description is remembered too, once it is too old for one still to be on its way.
    purposes[session_id] = {command.strip(): why.get(command.strip()) for command, age in running
                            if command.strip() in why or age >= WRITTEN_BY}
    return [mask(why.get(command.strip()) or command or "A command") for command, _ in running]


def session_stats(pid):
    """How long a session and its agents and shells have run, and the tokens used."""
    entry = entries().get(pid)
    if not entry:
        return None
    try:
        session_id, now = entry.get("sessionId"), time.time()
        found = stats.session(session_id)
        live = {agent["id"] for agent in subagents(pid, session_id)}

        def age(moment):
            return max(0, int(now - moment)) if moment else None

        return {"running": age(found["started"] or started_at(pid)), "tokens": found["tokens"],
                "agents": {name: {"running": age(agent["started"]), "tokens": agent["tokens"]}
                           for name, agent in found["agents"].items() if name in live},
                "shells": [seconds for _, seconds in commands(pid)]}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


# ---- opening -------------------------------------------------------------

def spawn(command, cwd=HOME):
    subprocess.Popen(command, cwd=cwd, start_new_session=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def double_tap(what):
    """True if this was asked for a moment ago."""
    now = time.monotonic()
    if now - opened_at.get(what, -60) < DOUBLE_TAP:
        return True
    opened_at[what] = now
    return False


def launch_code(model, advisor, remote, folder=None, resume=None, effort="default", ultra="", name=None):
    """Open a terminal running Claude Code. Every value comes from a fixed list or is checked."""
    folder = folder or CODE_DIR
    args = ["--resume", resume] if resume else []
    args += ["--model", model_id(model)]
    level = effort_for(model, effort)
    if level:
        args += ["--effort", level]
    settings = {"remoteControlAtStartup": remote == "on"}
    if ultra == "ultracode" and has_ultracode(model, effort):
        settings["ultracode"] = True
    if advisor != "off":
        settings["advisorModel"] = advisor
    args += ["--settings", json.dumps(settings)]
    if name:
        args += ["--name", name]
    if remote == "on":
        args += ["--remote-control", name or time.strftime(socket.gethostname().lower() + "-%H%M%S")]
    os.makedirs(MINE, mode=0o700, exist_ok=True)
    spawn(["/usr/bin/gnome-terminal", "--working-directory=" + folder, "--",
           "/opt/pc-control/claude-code.sh", MINE, folder, advisor, *args], folder)


def open_code(model="sonnet", advisor="opus", remote="on", effort="default", ultra=""):
    if not double_tap("code"):
        os.makedirs(CODE_DIR, mode=0o700, exist_ok=True)
        launch_code(model, advisor, remote, None, None, effort, ultra)
    return True


def open_in_project(ident, model, advisor, remote, effort="default", ultra=""):
    """A new Claude Code session in a listed project folder. Trust is never answered or written here."""
    folder = projects.openable(ident)
    if not folder:
        return "That project is gone"
    if projects.inherits_trust(folder):
        return "Open this one on the PC first: Claude Code would trust it without asking"
    if not double_tap(ident):
        name = projects.session_name(folder, {s["name"] for s in sessions()})
        launch_code(model, advisor, remote, folder, None, effort, ultra, *([name] if name else []))
    return True


# ---- continuing ----------------------------------------------------------

def started_in(path):
    """(folder, how it was started) from the top of a transcript."""
    try:
        with open(path, "rb") as f:
            for _, line in zip(range(40), f):
                try:
                    entry = json.loads(line)
                    if isinstance(entry.get("cwd"), str):
                        return entry["cwd"], entry.get("entrypoint")
                except (ValueError, AttributeError):
                    continue
    except OSError:
        pass
    return None, None


def last_session(folder):
    """The id of the newest conversation had in a terminal in exactly this folder that has a reply,
    open or not. None if there is none."""

    def written(path):
        try:
            return os.path.getmtime(path)
        except OSError:
            return 0

    found = glob.glob(os.path.join(HOME, ".claude", "projects", "*", "*.jsonl"))
    for path in sorted(found, key=written, reverse=True):
        session_id = os.path.basename(path)[:-len(".jsonl")]
        if not is_session_id(session_id):
            continue
        cwd, how = started_in(path)
        if cwd == folder and how in (None, "cli") and transcript(session_id).get("reply"):
            return session_id
    return None


NOTHING = "There is no session to continue here"
OPEN = "Your last session here is already open"


def is_open(session_id):
    """Opening it again would put two terminals on one conversation."""
    return any(entry.get("sessionId") == session_id for entry in entries().values())


def resume_in(folder, session_id, model, advisor, remote, effort, ultra):
    name = transcript(session_id).get("custom-title")
    name = name if isinstance(name, str) and good_name(name) else None
    launch_code(model, advisor, remote, folder, session_id, effort, ultra, *([name] if name else []))


def continue_code(model="sonnet", advisor="opus", remote="on", effort="default", ultra=""):
    """Reopen the last session that was not in a project: one from the folder New uses."""
    if double_tap("continue"):
        return True
    session_id = last_session(CODE_DIR)
    if not session_id or not os.path.isdir(CODE_DIR) or is_open(session_id):
        opened_at.pop("continue", None)
        return OPEN if session_id and is_open(session_id) else NOTHING
    resume_in(CODE_DIR, session_id, model, advisor, remote, effort, ultra)
    return True


def continue_in_project(ident, model, advisor, remote, effort="default", ultra=""):
    """Reopen the last session of a listed project folder."""
    folder = projects.openable(ident)
    if not folder:
        return "That project is gone"
    if projects.inherits_trust(folder) or not trusted(folder):
        return "Open this one on the PC first: its folder is not trusted yet"
    if double_tap("continue " + ident):
        return True
    session_id = last_session(folder)
    if not session_id or is_open(session_id):
        opened_at.pop("continue " + ident, None)
        return OPEN if session_id else NOTHING
    resume_in(folder, session_id, model, advisor, remote, effort, ultra)
    return True


# ---- closing and changing ------------------------------------------------

GONE = "That session is gone"


def close_session(pid):
    if pid not in mine() and pid not in entries():  # only a live, verified Claude Code session
        return False
    os.kill(pid, signal.SIGTERM)
    return True


def idle_entry(pid):
    """(Claude Code's record of a session that can be changed now, None), or (None, why not)."""
    entry = entries().get(pid)
    if not entry:
        return None, "Still starting. Try again in a moment." if pid in mine() else GONE
    if entry.get("status") != "idle" or entry.get("waitingFor"):
        return None, "It is busy or waiting for an answer. Try again when it is idle."
    return entry, None


def trusted(folder):
    """True only if you have already told Claude Code you trust this folder. Never set here."""
    try:
        with open(os.path.join(HOME, ".claude.json")) as f:
            return json.load(f)["projects"][folder]["hasTrustDialogAccepted"] is True
    except (OSError, ValueError, KeyError, TypeError):
        return False


def change_session(pid, model, advisor, remote, effort="default", ultra="", rename=None):
    """Close an idle session and reopen the same conversation with other options."""
    entry, why = idle_entry(pid)
    if why:
        return why
    folder, session_id = entry.get("cwd"), entry.get("sessionId")
    if not isinstance(folder, str) or not os.path.isdir(folder) or not trusted(folder):
        return "Its folder is not trusted yet, so it cannot be reopened from here"
    if not is_session_id(session_id):
        return "That session cannot be reopened"
    if rename is not None and not good_name(rename):
        return "That name cannot be used"
    if commands(pid) or subagents(pid, session_id):  # it can be idle and still have these
        return "It has agents or shells running, which reopening would stop"
    resume = session_id if transcript(session_id).get("reply") else None  # nothing to resume yet
    name = rename or chosen_name(entry, pid)
    start = started(pid)
    os.kill(pid, signal.SIGTERM)
    for _ in range(80):
        if started(pid) != start:
            launch_code(model, advisor, remote, folder, resume, effort, ultra, *([name] if name else []))
            return True
        time.sleep(0.1)
    return "It did not close, so nothing was changed"


ANSWERS = {b"typed": "Keys were pressed in it on the PC. Press Ctrl+C there, then try again.",
           b"unconfirmed": "Claude Code did not say it changed. Check it on the PC, or reopen it.",
           b"bad": "That cannot be changed here", b"closed": "That session closed"}


def control_socket(pid):
    return os.path.join(CONTROL, "{}.sock".format(pid))


def type_command(pid, command):
    """True, or why the command did not go in."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(20)
            s.connect(control_socket(pid))
            s.sendall(command.encode())
            answer = s.recv(16)
    except OSError:
        return "It could not be updated"
    return True if answer == b"ok" else ANSWERS.get(answer, "It could not be updated")


def wanted_effort(model, effort, ultra):
    """(the /effort level, whether Ultracode is on) for these choices. The level is None where there
    is nothing to say. Ultracode is a switch of its own: it never changes the level."""
    return effort_for(model, effort), ultra == "ultracode" and has_ultracode(model)


def commands_to_type(pid, entry, now, model, advisor, remote, effort, ultra, rename):
    """Claude Code's own commands that turn what a session runs with `now` into what was chosen."""
    wanted = []
    if model != now["model_key"]:
        wanted.append("/model " + model_id(model))
    level, ultracode = wanted_effort(model, effort, ultra)
    if level and (level != now["effort_key"] or model != now["model_key"]):
        wanted.append("/effort " + level)
    if ultracode != bool(now["ultracode"]):
        wanted.append("/effort ultracode " + ("on" if ultracode else "off"))
    if advisor != now["advisor_key"]:
        wanted.append("/advisor " + advisor)
    if rename:
        wanted.append("/rename " + rename)
    if remote == "on" and not now["remote"]:
        spoken = re.sub(r"[^A-Za-z0-9._-]+", "-", rename or chosen_name(entry, pid) or "").strip("-.")
        wanted.append("/remote-control " + (spoken[:60] or socket.gethostname().lower()[:40]))
    return wanted


def remember(pid, model, command):
    """Keep what was just changed, for the page to show until a reply says so itself."""
    for gone in [key for key in changed if started(key[0]) != key[1]]:
        del changed[gone]
    record = changed.setdefault((pid, started(pid)), {})
    word, _, value = command.partition(" ")
    if word == "/model":
        record["model"] = model
    elif word == "/effort" and value.startswith("ultracode "):
        record["ultracode"] = value == "ultracode on"
    elif word == "/effort":
        record["effort"] = value
    elif word == "/advisor":
        record["advisor"] = value
    record["at"] = time.time()


def wait_until_idle(pid):
    """Claude Code takes a moment to say it is idle again after each command. Returns what is wrong."""
    for _ in range(30):
        _, why = idle_entry(pid)
        if not why or why == GONE:
            break
        time.sleep(0.3)
    return why


def update_session(pid, model, advisor, remote, effort="default", ultra="", rename=None):
    """Change a running session with Claude Code's own commands, without reopening it."""
    entry, why = idle_entry(pid)
    if why:
        return why
    if not os.path.exists(control_socket(pid)):
        return "This one can only be reopened"
    now = options(pid, entry)
    if advisor != "off" and advisor_disabled(pid):
        return "Turning the advisor on needs it reopened"
    if remote == "off" and now["remote"]:
        return "Turning Remote Control off needs it reopened"
    if rename is not None and not good_name(rename):
        return "That name cannot be used"
    wanted = commands_to_type(pid, entry, now, model, advisor, remote, effort, ultra, rename)
    for number, command in enumerate(wanted):
        why = wait_until_idle(pid) if number else idle_entry(pid)[1]
        if why:
            return why
        done = type_command(pid, command)
        if done is not True:
            return done
        remember(pid, model, command)
    return True


# ---- Claude Desktop ------------------------------------------------------

def is_desktop(pid):
    """The main Claude Desktop process (helpers carry --type=)."""
    try:
        if os.readlink("/proc/{}/exe".format(pid)) != DESKTOP_EXE:
            return False
    except OSError:
        return False
    return not any(word.startswith("--type=") for word in words(pid))


desktop_pid = First(is_desktop, 6)  # asked with every status check


def open_desktop():
    if not desktop_pid() and not double_tap("desktop"):
        spawn(["/usr/bin/claude-desktop"])
    return True


def close_desktop():
    pid = desktop_pid()
    if pid:
        os.kill(pid, signal.SIGTERM)  # a polite request; never SIGKILL
    opened_at.pop("desktop", None)
    return True
