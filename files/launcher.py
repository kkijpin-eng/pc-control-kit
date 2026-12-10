#!/usr/bin/python3
"""Runs inside the desktop session. Accepts only the fixed verbs below, from pcctl only."""
import dbus
import glob
import json
import os
import pwd
import re
import shlex
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
from datetime import datetime

try:
    import projects
except ImportError:  # not installed yet: the page just hides the card
    projects = None
try:
    import stats
except ImportError:
    stats = None
try:
    import devices
except ImportError:
    devices = None

SOCK = "/run/pc-control/launch.sock"
HOME = os.path.expanduser("~")
RUNTIME = os.environ.get("XDG_RUNTIME_DIR", "/tmp")
BLACK = os.path.join(RUNTIME, "pc-control-black-request")  # blackout.py blanks while it exists
MINE = os.path.join(RUNTIME, "pc-control-claude")  # one file per Claude Code opened from the phone
WEB_LOGIN = "/run/pc-login/web"  # written by pc-login.py
REGISTRY = os.path.join(HOME, ".claude", "sessions")
CODE_DIR = os.path.join(HOME, "Claude")  # Claude Code remembers trust for this folder, never for HOME
DESKTOP_EXE = os.path.realpath("/usr/bin/claude-desktop")
opened_at = {}
# The only values that can reach Claude Code's command line.
MODELS = {"sonnet": "claude-sonnet-5-5", "opus": "claude-opus-5-5",
          "haiku": "claude-haiku-5-5", "fable": "claude-fable-5-2",
          # under "More models" on the page
          "opus-5": "claude-opus-5", "opus-4-8": "claude-opus-4-8", "opus-4-7": "claude-opus-4-7",
          "opus-4-6": "claude-opus-4-6", "opusplan": "opusplan", "sonnet-5": "claude-sonnet-5",
          "sonnet-4-6": "claude-sonnet-4-6", "haiku-4-5": "claude-haiku-4-5", "fable-5-1": "claude-fable-5-1", "fable-5": "claude-fable-5"}
NO_XHIGH = ("opus-4-6", "sonnet-4-6")  # these stop at High, then Max
NO_EFFORT = ("haiku-4-5",)  # has no effort levels at all
ADVISORS = ("off", "opus", "fable", "sonnet")
EFFORTS = ("low", "medium", "high", "xhigh", "max")

def run(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout


bus_lock = threading.Lock()
bus = None


def screensaver(method, signature="", *args):
    """The same D-Bus call cinnamon-screensaver-command makes, without starting a program."""
    global bus
    with bus_lock:
        try:
            if bus is None:
                bus = dbus.SessionBus()
            return bus.call_blocking("org.cinnamon.ScreenSaver", "/org/cinnamon/ScreenSaver",
                                     "org.cinnamon.ScreenSaver", method, signature, args, timeout=2)
        except dbus.DBusException:
            bus = None
            raise


def locked():
    try:
        return bool(screensaver("GetActive"))
    except dbus.DBusException:
        return "is active" in run("cinnamon-screensaver-command", "-q")


def settle(want):
    """Wait, in small steps, until the lock state is `want`."""
    for _ in range(8):
        if locked() == want:
            return True
        time.sleep(0.05)
    return False


def lock():
    """True only once the screen reports locked."""
    for _ in range(6):
        try:
            screensaver("Lock", "s", "")
        except dbus.DBusException:
            run("cinnamon-screensaver-command", "--lock")
        if settle(True):
            return True
    return False


def unlock():
    """One-tap unlock from the phone (the owner's explicit choice)."""
    try:
        screensaver("SetActive", "b", False)
    except dbus.DBusException:
        run("cinnamon-screensaver-command", "--deactivate")
    return any(settle(False) for _ in range(6))


def remote_session():
    """True while RustDesk has an incoming connection."""
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                args = f.read().split(b"\0")
        except OSError:
            continue
        if b"rustdesk" in os.path.basename(args[0]).lower() and (b"--cm" in args or b"--cm-no-ui" in args):
            return True
    return False


class ScreenOff:
    """Monitor off and picture black, PC kept awake. Never touches the lock."""

    def __init__(self):
        self.stop = None
        self.thread = None
        self.inhibitor = None

    def start(self):
        open(BLACK, "w").close()
        if self.stop:
            return True
        # 'cat' exits when our end of the pipe closes, so a crash releases the inhibitor.
        self.inhibitor = subprocess.Popen(
            ["/usr/bin/systemd-inhibit", "--what=sleep:idle", "--mode=block", "--who=pc-control",
             "--why=Screen off: work still running", "/bin/cat"],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.keep_dark, args=(self.stop,), daemon=True)
        self.thread.start()
        return True

    def keep_dark(self, stop):
        while True:
            try:
                # Any input wakes the monitor, so turn it off again. During a RustDesk
                # session the black picture is enough and this would only flicker.
                if not remote_session() and "Monitor is Off" not in run("xset", "q"):
                    run("xset", "dpms", "force", "off")
            except (OSError, subprocess.SubprocessError) as e:
                print("screen-off:", e, file=sys.stderr)
            if stop.wait(0.5):
                return

    def end(self):
        if os.path.exists(BLACK):
            os.unlink(BLACK)
        if not self.stop:
            return True
        self.stop.set()
        self.stop = None
        self.thread.join(timeout=6)  # it must not force the monitor off again after we wake it
        run("xset", "dpms", "force", "on")
        self.inhibitor.stdin.close()
        self.inhibitor.wait(timeout=5)
        return True


def words(pid):
    """Command line of one of OUR processes, else an empty list."""
    try:
        if os.stat(f"/proc/{pid}").st_uid != os.getuid():
            return []
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return f.read().replace(b"\0", b" ").split()
    except OSError:
        return []


def started(pid):
    """Kernel start time, which tells a process apart from a later one with the same pid."""
    try:
        with open(f"/proc/{pid}/stat", "rb") as f:
            return f.read().rsplit(b")", 1)[1].split()[19].decode()
    except (OSError, IndexError):
        return None


def is_claude(pid):
    w = words(pid)
    return pid > 1 and bool(w) and os.path.basename(w[0]) == b"claude"


def mine():
    """Claude Code processes that were opened from the phone and are still running."""
    found = set()
    for name in os.listdir(MINE) if os.path.isdir(MINE) else []:
        if not name.isdigit():
            continue
        try:
            with open(os.path.join(MINE, name)) as f:
                when = f.read().strip()
        except OSError:
            continue
        if when and when == started(name) and is_claude(int(name)):
            found.add(int(name))
    return found


titles = {}  # transcript path -> (bytes already read, {entry type: title})
paths = {}  # session id -> transcript path
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
TITLE_KEYS = {"custom-title": "customTitle", "ai-title": "aiTitle"}  # best first


def read_titles(path, start):
    """(newest titles and reply from byte `start` on, offset after the last whole line)."""
    found, end, reply = {}, start, None
    with open(path, "rb") as f:
        f.seek(start)
        for line in f:
            if not line.endswith(b"\n"):
                break  # still being written; read it next time
            end += len(line)
            if b'"type":"assistant"' in line and b'"isSidechain":true' not in line and b'"model":"<synthetic>"' not in line:
                reply = line
            if b'-title"' not in line:
                continue
            try:
                entry = json.loads(line)
                kind = entry["type"]
                value = entry[TITLE_KEYS[kind]]
            except (ValueError, KeyError, TypeError):
                continue
            if isinstance(value, str) and value.strip():
                found[kind] = value.strip()
    try:
        entry = json.loads(reply or b"null")
        if entry["type"] == "assistant":
            when = datetime.fromisoformat(entry["timestamp"].replace("Z", "+00:00")).timestamp()
            found["reply"] = (str(entry["message"]["model"]), entry.get("advisorModel"), when, entry.get("effort"))
    except (ValueError, KeyError, TypeError, AttributeError):
        pass
    return found, end


def transcript(session_id):
    """{titles..., reply} from a session's transcript, reading only what is new."""
    if not isinstance(session_id, str) or not UUID.fullmatch(session_id):
        return {}
    path = paths.get(session_id)
    if not path:
        matches = glob.glob(os.path.join(HOME, ".claude", "projects", "*", session_id + ".jsonl"))
        if not matches:
            return {}
        path = paths[session_id] = matches[0]
    try:
        size = os.stat(path).st_size
        old = titles.get(path)
        if old is None:
            # First look: the end of the file is usually enough.
            found, end = read_titles(path, max(0, size - 262144))
            if "reply" not in found or not any(k in found for k in TITLE_KEYS):
                found, end = read_titles(path, 0)
            titles[path] = old = (end, found)
        elif size != old[0]:
            found, end = read_titles(path, old[0] if size > old[0] else 0)
            titles[path] = old = (end, {**old[1], **found})
    except OSError:
        paths.pop(session_id, None)
        return {}
    return old[1]


def title(session_id):
    """The session's title as Claude Code shows it, or None if it has none yet."""
    found = transcript(session_id)
    return next((found[kind] for kind in TITLE_KEYS if kind in found), None)


def pretty(model):
    """claude-sonnet-5-5 -> Sonnet 5.5; anything unexpected is shown as it is."""
    m = re.fullmatch(r"claude-([a-z]+)-(\d)(?:-(\d{1,2}))?(?:-\d{8})?(?:\[1m\])?", model)
    if m:
        return m[1].title() + " " + m[2] + ("." + m[3] if m[3] else "")
    if model == "opusplan":
        return "Opus Plan"
    return model.title() if model in MODELS else model[:24]


def short(model):
    """The menu's name for a model id or alias, or None."""
    if not isinstance(model, str):
        return None
    bare = re.sub(r"(-\d{8})?(\[1m\])?$", "", model)
    return next((k for k, full in MODELS.items() if bare in (k, full)), None)


def user_settings():
    try:
        with open(os.path.join(HOME, ".claude", "settings.json")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def started_at(pid):
    with open("/proc/uptime") as f:
        up = float(f.read().split()[0])
    return time.time() - up + int(started(pid)) / os.sysconf("SC_CLK_TCK")


def advisor_disabled(pid):
    try:
        with open(f"/proc/{pid}/environ", "rb") as f:
            return b"CLAUDE_CODE_DISABLE_ADVISOR_TOOL=1" in f.read().split(b"\0")
    except OSError:
        return False


# Claude Code's own default for each of these models (its model configuration docs).
# Where the docs do not say (older Fable), nothing is marked and nothing is passed.
BUILTIN_EFFORT = {**dict.fromkeys(("haiku", "sonnet", "opus", "fable", "opusplan"), "medium"),
                  **dict.fromkeys(("opus-5", "sonnet-5", "opus-4-8", "opus-4-6", "sonnet-4-6"), "high"),
                  "opus-4-7": "xhigh"}


def effort_defaults():
    """The level "(default)" means on the page. Your saved per-model levels are not used from there."""
    return dict(BUILTIN_EFFORT)


def activity(entry):
    """"waiting" for you, "working", "idle", or None if Claude Code does not say."""
    status = entry.get("status")
    if status == "waiting" or entry.get("waitingFor"):
        return "waiting"
    if not isinstance(status, str):
        return None
    return "idle" if status == "idle" else "working"


def recent(path, size=262144):
    """The last entries of a transcript, newest first."""
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.fstat(f.fileno()).st_size - size))
            lines = f.read().split(b"\n")
    except OSError:
        return
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and entry.get("type") in ("assistant", "user"):
            yield entry


def blocks(entry):
    content = (entry.get("message") or {}).get("content")
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


SECRETS = (
    (r"(://)[^/\s]+@", r"\1***@"),
    (r"(?i)(authorization[\"']?\s*[:=]\s*[\"']?(?:bearer |basic |token )?)[^\s\"']+", r"\1***"),
    (r"(?i)(bearer )[^\s\"']+", r"\1***"),
    (r"(sshpass\s+-p\s*)(?:\"[^\"]*\"?|'[^']*'?|\S+)", r"\1***"),
    # a quoted value is hidden whole, spaces and all
    (r"(?i)((?:password|passwd|token|secret|api[_-]?key)[\w-]*[\"']?\s*[=: ]\s*|(?:pass|pwd)[\"']?[=:]\s*)(?:\"[^\"]*\"?|'[^']*'?|[^\s\"']+)", r"\1***"),
    (r"(\s(?:-u|--user)[\s=]+[^\s:]+:)\S+", r"\1***"),
    (r"(\bmysql\w*\b.*?\s-p)[^\s-]\S*", r"\1***"),
    (r"\b(?:gh[pousr]_|github_pat_|sk-|xox[abpr]-|AKIA|eyJ)[A-Za-z0-9._-]{12,}", "***"),
)


def mask(text):
    """Hide anything that looks like a password or key before it leaves the PC."""
    text = " ".join(str(text).split())
    for pattern, becomes in SECRETS:
        text = re.sub(pattern, becomes, text)
    return text[:100]


def phrase(tool, given):
    name = lambda: os.path.basename(str(given.get("file_path") or "a file"))
    if given.get("description"):
        return mask(given["description"])
    if tool == "Read":
        return "Reading " + mask(name())
    if tool in ("Edit", "Write", "NotebookEdit"):
        return "Editing " + mask(name())
    if tool in ("Grep", "Glob"):
        return "Searching files"
    if tool == "WebSearch":
        return "Searching the web: " + mask(given.get("query", ""))
    if tool == "WebFetch":
        return "Reading a web page"
    return "Using " + str(tool).split("__")[-1][:40]


def doing(path):
    """One line on what the writer of this transcript is up to."""
    for entry in recent(path):
        try:
            if entry["type"] == "user":
                return "Thinking"
            last = blocks(entry)[-1]
            if last["type"] == "tool_use":
                return phrase(last["name"], last.get("input") or {})
            return "Writing" if last["type"] == "text" else "Thinking"
        except (KeyError, IndexError, TypeError, AttributeError):
            continue
    return "Starting"


def agent_notes(session_id, suffix):
    if not isinstance(session_id, str) or not UUID.fullmatch(session_id):
        return []
    root = os.path.join(HOME, ".claude", "projects", "*", session_id, "subagents")
    return glob.glob(os.path.join(root, "**", "*" + suffix), recursive=True)


def subagents(pid, session_id):
    """Agents this session has running now, from the notes Claude Code keeps beside its transcript."""
    found = []
    try:
        since = started_at(pid)
        for meta in agent_notes(session_id, ".meta.json"):
            log = meta[:-len(".meta.json")] + ".jsonl"
            try:
                last = os.path.getmtime(log if os.path.exists(log) else meta)
                # left over from an earlier run, or silent so long it was surely stopped
                if last < since or time.time() - last > 1800:
                    continue
                with open(meta) as f:
                    d = json.load(f)
                if d.get("finished") is not True:
                    found.append({"id": os.path.basename(log)[:-6], "name": mask(d.get("description") or d.get("agentType") or "Agent"),
                                  "doing": doing(log)})
            except (OSError, ValueError, AttributeError):
                continue
    except (OSError, TypeError, ValueError):
        pass
    return found[:12]


def commands(pid, ages=None):
    """The command lines of the shells this session is running, in the front or the background."""
    found = []
    try:
        for task in os.listdir("/proc/{}/task".format(pid)):
            with open("/proc/{}/task/{}/children".format(pid, task)) as f:
                for child in f.read().split():
                    try:  # whole arguments: words() also splits on spaces
                        with open("/proc/{}/cmdline".format(int(child)), "rb") as c:
                            args = [w.decode(errors="replace") for w in c.read().split(b"\0")]
                    except OSError:
                        continue
                    # Claude Code's command shells load its shell snapshot; MCP servers do not.
                    script = next((a for a in args if "shell-snapshots" in a), None)
                    if script is None:
                        continue
                    if ages is not None:
                        ages.append(max(0, int(time.time() - started_at(int(child)))))
                    try:
                        parts = shlex.split(script)
                        found.append(parts[len(parts) - parts[::-1].index("eval")])
                    except (ValueError, IndexError):
                        found.append("")
    except (OSError, ValueError):
        pass
    return found[:12]


described = {}  # log -> (stamp, {command: Claude's description of it})


def descriptions(path):
    try:
        info = os.stat(path)
    except OSError:
        return {}
    stamp = (info.st_mtime_ns, info.st_size)
    if described.get(path, (None,))[0] != stamp:
        found = {}
        for entry in recent(path, 1048576):
            for block in blocks(entry):
                given = block.get("input")
                if block.get("type") == "tool_use" and isinstance(given, dict) and given.get("description"):
                    found.setdefault(str(given.get("command")).strip(), given["description"])
        if len(described) > 500:
            described.clear()
        described[path] = (stamp, found)
    return described[path][1]


def shells(pid, session_id):
    """What each running shell is for: Claude's own description, else the command itself."""
    running = commands(pid)
    if not running:
        return []
    why = {}
    matches = glob.glob(os.path.join(HOME, ".claude", "projects", "*", str(session_id) + ".jsonl"))
    for path in (matches if UUID.fullmatch(str(session_id)) else []) + agent_notes(session_id, ".jsonl"):
        for command, text in descriptions(path).items():
            why.setdefault(command, text)
    return [mask(why.get(c.strip()) or c or "A command") for c in running]


def now_doing(session_id):
    if not isinstance(session_id, str) or not UUID.fullmatch(session_id):
        return None
    matches = glob.glob(os.path.join(HOME, ".claude", "projects", "*", session_id + ".jsonl"))
    return doing(matches[0]) if matches else None


def options(pid, entry):
    """What a session is running with: its latest reply, else how it was started."""
    args = [w.decode(errors="replace") for w in words(pid)]
    flag = lambda name: args[args.index(name) + 1] if name in args[:-1] else None
    settings = user_settings()
    try:
        settings = {**settings, **json.loads(flag("--settings") or "{}")}
    except (ValueError, TypeError):
        pass
    model = flag("--model") or settings.get("model")
    advisor = None if advisor_disabled(pid) else settings.get("advisorModel")
    reply = transcript(entry.get("sessionId")).get("reply")
    effort = flag("--effort")
    try:
        if reply and reply[2] >= started_at(pid):  # answered since it started
            model, advisor, effort = reply[0], reply[1], reply[3]
    except (OSError, TypeError, ValueError):
        pass
    ultracode = settings.get("ultracode") is True
    launched_plan = flag("--model") == "opusplan"
    record = changed.get((pid, started(pid)))
    if record:
        try:
            answered = bool(reply) and reply[2] > record["at"]
        except TypeError:
            answered = False
        if "model" in record:
            launched_plan = record["model"] == "opusplan"
            if not answered:
                model = MODELS[record["model"]]
        if "effort_key" in record:
            ultracode = record["ultracode"]
            if not answered:
                effort = record["effort_key"]
        if "advisor" in record and not answered:
            advisor = None if record["advisor"] == "off" else record["advisor"]
    if launched_plan:  # replies name Opus or Sonnet; the session is still on the plan setting
        model = "opusplan"
    return {"model": pretty(str(model)) if model else None, "model_key": short(model),
            "advisor": pretty(str(advisor)) if advisor else None, "advisor_key": short(advisor) or "off",
            "effort_key": effort if effort in EFFORTS else None,
            "activity": activity(entry),
            "agents": subagents(pid, entry.get("sessionId")), "shells": shells(pid, entry.get("sessionId")),
            "doing": now_doing(entry.get("sessionId")) if activity(entry) == "working" else None,
            "ultracode": ultracode,
            "live": os.path.exists(os.path.join(CONTROL, "{}.sock".format(pid))),
            "advisor_locked": advisor_disabled(pid),
            "remote": bool(entry.get("bridgeSessionId"))}


def sessions():
    """Every interactive Claude Code on this PC, with what each is running."""
    ours = mine()
    every, short_names = {}, {}
    if projects:
        try:
            every = projects.every_project()
            short_names = projects.names(None, every)
        except Exception as e:  # never take the session list down
            print("launcher: project names:", type(e).__name__, e, file=sys.stderr)
    names = {pid: {"name": "New session"} for pid in ours}
    for entry in os.listdir(REGISTRY) if os.path.isdir(REGISTRY) else []:
        if not entry.endswith(".json"):
            continue
        try:
            with open(os.path.join(REGISTRY, entry)) as f:
                d = json.load(f)
            pid = int(d["pid"])
            if (d.get("kind") == "interactive" and d.get("entrypoint") == "cli"
                    and str(d.get("procStart")) == started(pid) and is_claude(pid)):
                chosen = d.get("name") if d.get("nameSource") != "derived" else None
                args = [w.decode(errors="replace") for w in words(pid)]
                given = args[args.index("--name") + 1] if "--name" in args[:-1] else None
                # A name someone chose (or the page gave) comes before Claude Code's own title.
                shown = transcript(d.get("sessionId")).get("custom-title") or given or title(d.get("sessionId")) or chosen
                cwd = d.get("cwd")
                names[pid] = {"name": str(shown or "New session")[:60], **options(pid, d),
                              "project": projects.project_of(cwd, every, short_names) if every and isinstance(cwd, str) else None}
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return [{"pid": p, "phone": p in ours, **n} for p, n in sorted(names.items())][:20]


def close_session(pid):
    if pid not in {s["pid"] for s in sessions()}:  # only a live, verified Claude Code session
        return False
    os.kill(pid, signal.SIGTERM)
    return True


desktop_seen = None


def desktop_pid():
    global desktop_seen
    if desktop_seen and is_desktop(desktop_seen):
        return desktop_seen
    desktop_seen = next((int(p) for p in os.listdir("/proc") if p.isdigit() and is_desktop(int(p))), None)
    return desktop_seen


def is_desktop(pid):
    """The main Claude Desktop process (helpers carry --type=)."""
    try:
        if os.readlink(f"/proc/{pid}/exe") != DESKTOP_EXE:
            return False
    except OSError:
        return False
    return not any(w.startswith(b"--type=") for w in words(pid))


def spawn(name, command, cwd=HOME):
    if time.monotonic() - opened_at.get(name, -60) < 5:  # double tap
        return True
    opened_at[name] = time.monotonic()
    subprocess.Popen(command, cwd=cwd, start_new_session=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return True


def launch_code(model, advisor, remote, folder=None, resume=None, effort="default", ultra="", name=None):
    """Open a terminal running Claude Code. Every value comes from a fixed list or is checked."""
    folder = folder or CODE_DIR
    args = ["--resume", resume] if resume else []
    args += ["--model", MODELS[model]]
    if effort == "default":
        effort = effort_defaults().get(model)  # said outright, so the page's "(default)" is true
    if model in NO_EFFORT:
        effort, ultra = None, ""
    elif effort == "xhigh" and model in NO_XHIGH:
        effort, ultra = "high", ""
    if effort in EFFORTS:
        args += ["--effort", effort]
    settings = {"remoteControlAtStartup": remote == "on"}
    if ultra == "ultracode":
        settings["ultracode"] = True
    if advisor != "off":
        settings["advisorModel"] = advisor
    args += ["--settings", json.dumps(settings)]
    if name:
        args += ["--name", name]
    if remote == "on":
        args += ["--remote-control", name or time.strftime(socket.gethostname().lower() + "-%H%M%S")]
    os.makedirs(MINE, mode=0o700, exist_ok=True)
    command = ["/usr/bin/gnome-terminal", "--working-directory=" + folder, "--",
               "/opt/pc-control/claude-code.sh", MINE, folder, advisor, *args]
    subprocess.Popen(command, cwd=folder, start_new_session=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def open_code(model="sonnet", advisor="opus", remote="on", effort="default", ultra=""):
    if time.monotonic() - opened_at.get("code", -60) < 5:  # double tap
        return True
    opened_at["code"] = time.monotonic()
    os.makedirs(CODE_DIR, mode=0o700, exist_ok=True)
    launch_code(model, advisor, remote, None, None, effort, ultra)
    return True


def trusted(folder):
    """True only if you have already told Claude Code you trust this folder. Never set here."""
    try:
        with open(os.path.join(HOME, ".claude.json")) as f:
            return json.load(f)["projects"][folder]["hasTrustDialogAccepted"] is True
    except (OSError, ValueError, KeyError, TypeError):
        return False


def session_stats(pid):
    """How long a session and its agents and shells have run, and the tokens used."""
    entry = None
    try:
        with open(os.path.join(REGISTRY, "{}.json".format(pid))) as f:
            entry = json.load(f)
        if str(entry.get("procStart")) != started(pid) or not is_claude(pid):
            return None
        found = stats.session(entry.get("sessionId"))
        now = time.time()
        age = lambda moment: max(0, int(now - moment)) if moment else None
        shell_ages = []
        commands(pid, shell_ages)
        live = {x["id"] for x in subagents(pid, entry.get("sessionId"))}
        return {"running": age(found["started"] or started_at(pid)), "tokens": found["tokens"],
                "agents": {k: {"running": age(a["started"]), "tokens": a["tokens"]} for k, a in found["agents"].items()
                           if k in live},
                "shells": shell_ages[:12]}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


if stats:
    stats.by_project = True


def home_titles(report):
    """Name the home folder sessions that can be filed under a project."""
    home = report.get("groups", {}).get("home", [])
    del home[30:]
    for item in home:
        found = glob.glob(os.path.join(HOME, ".claude", "projects", "*", item["id"] + "-*.jsonl"))
        full = os.path.basename(found[0])[:-6] if found else None
        shown = transcript(full).get("custom-title") or title(full) if full else None
        item["title"] = mask(shown) if shown else "Session " + item["id"]
    return report


def change_groups(text):
    """One change to how the stats group projects. Checked against what there really is."""
    try:
        request = json.loads(text)
        if not isinstance(request, dict) or not all(isinstance(v, str) for v in request.values()):
            raise ValueError
    except (ValueError, RecursionError):
        return "That cannot be done"
    mine = stats.update()
    return stats.regroup(request, stats.stored_names(mine, devices.reports() if devices else []),
                         {s for day in mine.values() for s in day.get("hs", {})})


def usage_report():
    report = stats.report(others=devices.reports() if devices else ())
    for period in report["periods"].values():
        period["models"] = [[pretty(model), n] for model, n in period["models"]]
    return home_titles(report)


def good_name(name):
    return 0 < len(name) <= 60 and name == name.strip() and name.isprintable() and not name.startswith("-")


def chosen_name(entry, pid):
    """The name this session was given by you or by the page, never an automatic title."""
    args = [w.decode(errors="replace") for w in words(pid)]
    name = transcript(entry.get("sessionId")).get("custom-title") \
        or (entry.get("name") if entry.get("nameSource") == "user" else None) \
        or (args[args.index("--name") + 1] if "--name" in args[:-1] else None)
    return name if isinstance(name, str) and good_name(name) else None


def idle_entry(pid):
    """(Claude Code's record of a session that can be changed now, None), or (None, why not)."""
    if pid not in {s["pid"] for s in sessions()}:
        return None, "That session is gone"
    entry = None
    for name in os.listdir(REGISTRY):
        try:
            with open(os.path.join(REGISTRY, name)) as f:
                d = json.load(f)
            if int(d["pid"]) == pid and str(d.get("procStart")) == started(pid):
                entry = d
        except (OSError, ValueError, KeyError, TypeError):
            continue
    if not entry:
        return None, "Still starting. Try again in a moment."
    if entry.get("status") != "idle" or entry.get("waitingFor"):
        return None, "It is busy or waiting for an answer. Try again when it is idle."
    return entry, None


CONTROL = os.path.join(RUNTIME, "pc-control-ctl")  # one socket per session that can be updated
changed = {}  # (pid, start) -> what was last changed in place, until a reply says so itself
ANSWERS = {b"typed": "Keys were pressed in it on the PC. Press Ctrl+C there, then try again.",
           b"unconfirmed": "Claude Code did not say it changed. Check it on the PC, or reopen it.",
           b"bad": "That cannot be changed here", b"closed": "That session closed"}


def type_command(pid, command):
    """True, or why the command did not go in."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(20)
            s.connect(os.path.join(CONTROL, "{}.sock".format(pid)))
            s.sendall(command.encode())
            answer = s.recv(16)
    except OSError:
        return "It could not be updated"
    return True if answer == b"ok" else ANSWERS.get(answer, "It could not be updated")


def wanted_effort(model, effort, ultra):
    """The /effort argument for these choices, or None where there is nothing to say."""
    if model in NO_EFFORT:
        return None
    level = effort_defaults().get(model) if effort == "default" else effort
    if level == "xhigh" and model in NO_XHIGH:
        return "high"
    if ultra == "ultracode":
        return "ultracode"
    return level if level in EFFORTS else None


def update_session(pid, model, advisor, remote, effort="default", ultra="", rename=None):
    """Change a running session with Claude Code's own commands, without reopening it."""
    entry, why = idle_entry(pid)
    if why:
        return why
    if not os.path.exists(os.path.join(CONTROL, "{}.sock".format(pid))):
        return "This one can only be reopened"
    now = options(pid, entry)
    if advisor != "off" and advisor_disabled(pid):
        return "Turning the advisor on needs it reopened"
    if remote == "off" and now["remote"]:
        return "Turning Remote Control off needs it reopened"
    if rename is not None and not good_name(rename):
        return "That name cannot be used"
    commands = []
    if model != now["model_key"]:
        commands.append("/model " + MODELS[model])
    level = wanted_effort(model, effort, ultra)
    current = "ultracode" if now["ultracode"] else now["effort_key"]
    if level and (level != current or model != now["model_key"]):
        commands.append("/effort " + level)
    if advisor != now["advisor_key"]:
        commands.append("/advisor " + advisor)
    if rename:
        commands.append("/rename " + rename)
    if remote == "on" and not now["remote"]:
        spoken = re.sub(r"[^A-Za-z0-9._-]+", "-", rename or chosen_name(entry, pid) or "").strip("-.")
        commands.append("/remote-control " + (spoken[:60] or socket.gethostname().lower()[:40]))
    for number, command in enumerate(commands):
        # Claude Code takes a moment to say it is idle again after each command: wait for that.
        for _ in range(30 if number else 1):
            entry, why = idle_entry(pid)
            if not why or why == "That session is gone":
                break
            time.sleep(0.3)
        if why:
            return why
        done = type_command(pid, command)
        if done is not True:
            return done
        word, _, value = command.partition(" ")
        record = changed.setdefault((pid, started(pid)), {})
        if word == "/model":
            record["model"] = model
        elif word == "/effort":
            record.update(effort_key=None if value == "ultracode" else value, ultracode=value == "ultracode")
        elif word == "/advisor":
            record["advisor"] = value
        record["at"] = time.time()
    return True


def change_session(pid, model, advisor, remote, effort="default", ultra="", rename=None):
    """Close an idle session and reopen the same conversation with other options."""
    entry, why = idle_entry(pid)
    if why:
        return why
    folder, session_id = entry.get("cwd"), entry.get("sessionId")
    if not isinstance(folder, str) or not os.path.isdir(folder) or not trusted(folder):
        return "Its folder is not trusted yet, so it cannot be reopened from here"
    if not isinstance(session_id, str) or not UUID.fullmatch(session_id):
        return "That session cannot be reopened"
    resume = session_id if transcript(session_id).get("reply") else None  # nothing to resume yet
    if rename is not None and not good_name(rename):
        return "That name cannot be used"
    name = rename or chosen_name(entry, pid)
    os.kill(pid, signal.SIGTERM)
    for _ in range(80):
        if started(pid) is None:
            launch_code(model, advisor, remote, folder, resume, effort, ultra, *([name] if name else []))
            return True
        time.sleep(0.1)
    return "It did not close, so nothing was changed"


def open_desktop():
    return True if desktop_pid() else spawn("desktop", ["/usr/bin/claude-desktop"])


def close_desktop():
    pid = desktop_pid()
    if pid:
        os.kill(pid, signal.SIGTERM)  # a polite request; never SIGKILL
    opened_at.pop("desktop", None)
    return True


screen = ScreenOff()
ACTIONS = {
    b"screen-off": screen.start,
    b"screen-on": screen.end,
    b"lock": lock,
    b"unlock": unlock,
    b"claude-code": open_code,
    b"claude-desktop": open_desktop,
    b"claude-desktop-close": close_desktop,
}


usage_seen = [None, None]  # [(mtime, size) of .claude.json, what the page is told]
usage_asked = -60.0
usage_running = False
LIMITS = {"session": "Session", "weekly_all": "Week"}


def money(amount):
    """{amount_minor, exponent, currency} -> "1.50 USD", or None for any other shape."""
    try:
        return "{:.2f} {}".format(int(amount["amount_minor"]) / 10 ** int(amount["exponent"]),
                                  str(amount.get("currency", ""))[:3])
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return None


def usage():
    """Plan limits and usage credits, from the figures Claude Code caches for itself.
    Only these fields leave the PC; no account details, and no login token is touched."""
    path = os.path.join(HOME, ".claude.json")
    try:
        info = os.stat(path)
        stamp = (info.st_mtime_ns, info.st_size)
        if stamp != usage_seen[0]:
            with open(path) as f:
                cached = json.load(f)["cachedUsageUtilization"]
            data = cached["utilization"]
            limits = [{"name": LIMITS[x["kind"]], "percent": max(0, min(100, round(x["percent"]))),
                       "resets": str(x["resets_at"])[:40], "high": x.get("severity") != "normal"}
                      for x in data.get("limits") or [] if x.get("kind") in LIMITS]
            credits = None
            extra, spend = data.get("extra_usage") or {}, data.get("spend") or {}
            if "is_enabled" in extra:
                empty = extra.get("disabled_reason") == "out_of_credits"
                left = money(spend.get("balance"))
                if left is None and empty:
                    left = "0.00 USD"
                credits = {"on": extra["is_enabled"] is True, "used": money(spend.get("used")),
                           "left": left, "empty": empty}
            usage_seen[:] = [stamp, {"limits": limits, "credits": credits, "at": int(cached["fetchedAtMs"])}]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass  # missing, or caught mid-write: keep what we had
    return usage_seen[1]


def run_usage():
    """Claude Code's own /usage command updates its cache. It costs nothing."""
    global usage_running
    try:
        # an empty private folder: -p skips the trust question, so nothing in it may be anyone's
        empty = os.path.join(HOME, ".local", "state", "pc-control", "usage")
        os.makedirs(empty, mode=0o700, exist_ok=True)
        subprocess.run([os.path.join(HOME, ".local", "bin", "claude"), "-p", "/usage", "--no-session-persistence"],
                       cwd=empty, capture_output=True, timeout=90, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as e:
        print("launcher: usage refresh:", type(e).__name__, file=sys.stderr)
    finally:
        usage_running = False


rustdesk = {"id": None, "asked": None}


def read_rustdesk_id():
    try:
        out = subprocess.run(["/usr/bin/rustdesk", "--get-id"], capture_output=True, text=True,
                             timeout=15, stdin=subprocess.DEVNULL).stdout.split()
    except (OSError, subprocess.SubprocessError) as e:
        return print("launcher: rustdesk id:", type(e).__name__, file=sys.stderr)
    if out and re.fullmatch(r"\d{6,12}", out[-1]):
        rustdesk["id"] = out[-1]


def check_rustdesk_id():
    """Ask RustDesk for its ID every few seconds while the page is open, without making it wait."""
    if rustdesk["asked"] is None or time.monotonic() - rustdesk["asked"] >= 10:
        rustdesk["asked"] = time.monotonic()
        threading.Thread(target=read_rustdesk_id, daemon=True).start()


def freshen(seen):
    """While the page is open, keep the figures about a minute fresh, without waiting.
    Claude Code does not fetch new ones much more often than that."""
    global usage_asked, usage_running
    if usage_running or (seen and time.time() * 1000 - seen["at"] < 60000):
        return
    if time.monotonic() - usage_asked < 60 or not os.path.isdir(CODE_DIR):
        return
    usage_asked = time.monotonic()
    usage_running = True
    threading.Thread(target=run_usage, daemon=True).start()


def project_list():
    """A fault here must never take the rest of the page down with it."""
    try:
        return projects.listing() if projects else None
    except Exception as e:
        print("launcher: project list:", type(e).__name__, e, file=sys.stderr)
        return None


def state():
    return {"screen_off": os.path.exists(BLACK), "locked": locked(),
            "claude_desktop": bool(desktop_pid()), "sessions": sessions(), "usage": usage(),
            "rustdesk_id": rustdesk["id"], "efforts": True, "ultracode": True, "names": True, "models": True, "no_effort": list(NO_EFFORT), "stats": bool(stats),
            "effort_defaults": effort_defaults(),
            "projects": project_list()}


acting = threading.Lock()  # one action at a time; status never waits for it


OPTIONS = "({}) ({}) (on|off)(?: (default|{})(?: (ultracode))?)?".format("|".join(MODELS), "|".join(ADVISORS), "|".join(EFFORTS))


def project_action(text):
    """Verbs for the project list, or None if this is not one."""
    named = re.fullmatch(r"project-(delete|delete-anyway|review) ([0-9a-f]{12}) ([^\x00-\x1f/]{1,200})", text)
    info = re.fullmatch(r"project-info ([0-9a-f]{12})", text)
    left = re.fullmatch(r"reviews-left ([0-9])", text)
    add = text[12:] if text.startswith("project-add ") else None
    short_name = re.fullmatch(r"project-short ([0-9a-f]{12}) (.{0,40})", text)
    if projects and short_name:
        ok = projects.set_short(short_name[1], short_name[2])
        why = {"message": ok} if isinstance(ok, str) else {}
        return {"ok": ok is True, **why, **state()}
    if projects and text == "project-tree":
        return {"ok": True, "info": {"folders": projects.tree()}}
    if projects and add is not None:
        try:
            request = json.loads(add)
        except ValueError:
            request = None
        with acting:
            made = projects.add(request)
        why = {"message": made} if isinstance(made, str) else {"message": "~/" + made["made"]}
        return {"ok": not isinstance(made, str), **why, **state()}
    if not projects or not (named or info or left):
        return None
    if info:
        return {"ok": True, "info": projects.info(info[1])}
    with acting:
        if left:
            ok = projects.set_left(left[1])
        elif named[1].startswith("delete"):
            ok = projects.delete(named[2], named[3], named[1] == "delete-anyway")
        else:
            credits = (usage() or {}).get("credits") or {}
            ok = projects.start_review(named[2], named[3], bool(credits.get("on") and not credits.get("empty")))
    why = {"message": ok} if isinstance(ok, str) else {}
    return {"ok": ok is True, **why, **state()}


def open_in_project(ident, model, advisor, remote, effort="default", ultra=""):
    """A new Claude Code session in a listed project folder. Trust is never answered or written here."""
    folder = projects.openable(ident) if projects else None
    if not folder:
        return "That project is gone"
    if projects.inherits_trust(folder):
        return "Open this one on the PC first: Claude Code would trust it without asking"
    if time.monotonic() - opened_at.get(ident, -60) >= 5:  # double tap
        opened_at[ident] = time.monotonic()
        name = projects.session_name(folder, {s["name"] for s in sessions()})
        launch_code(model, advisor, remote, folder, None, effort, ultra, *([name] if name else []))
    return True


def handle(verb):
    if verb == b"status":
        now = state()
        freshen(now["usage"])
        check_rustdesk_id()
        return json.dumps(now).encode()
    text = verb.decode("utf-8", "replace")
    if stats and text.startswith("stats-group "):
        with acting:
            ok = change_groups(text[12:])
        why = {"message": ok} if isinstance(ok, str) else {}
        return json.dumps({"ok": ok is True, **why, "info": usage_report()}).encode()
    if stats and text == "stats":
        return json.dumps({"ok": True, "info": usage_report()}).encode()
    one = re.fullmatch(r"session-stats (\d{1,7})", text)
    if stats and one:
        return json.dumps({"ok": True, "info": session_stats(int(one[1]))}).encode()
    answer = project_action(text)
    if answer is not None:
        return json.dumps(answer).encode()
    close = re.fullmatch(r"claude-code-close (\d{1,7})", text)
    new = re.fullmatch("claude-code " + OPTIONS, text)
    change = re.fullmatch(r"claude-code-(set|update) (\d{1,7}) " + OPTIONS + r"(?: name=([^\x00-\x1f]{1,60}))?", text)
    here = re.fullmatch(r"project-open ([0-9a-f]{12}) " + OPTIONS, text)
    if not (close or new or change or here or verb in ACTIONS):
        return json.dumps({"ok": False}).encode()
    with acting:
        if close:
            ok = close_session(int(close[1]))
        elif here:
            ok = open_in_project(*(g for g in here.groups() if g))
        elif new:
            ok = open_code(*(g for g in new.groups() if g))
        elif change:
            how, pid, model, advisor, remote, effort, ultra, rename = change.groups()
            ok = (change_session if how == "set" else update_session)(int(pid), model, advisor, remote, effort or "default", ultra or "", rename)
        else:
            ok = ACTIONS[verb]()
    why = {"message": ok} if isinstance(ok, str) else {}
    return json.dumps({"ok": ok is True, **why, **state()}).encode()


def session_age():
    """Seconds since session.sh (our parent) started, which is when this desktop logged in."""
    with open(f"/proc/{os.getppid()}/stat", "rb") as f:
        ticks = int(f.read().rsplit(b")", 1)[1].split()[19])
    with open("/proc/uptime") as f:
        return float(f.read().split()[0]) - ticks / os.sysconf("SC_CLK_TCK")


def lock_after_web_login():
    """Logged in from the phone: nobody is at the desk, so lock straight away."""
    try:
        recent = time.time() - os.stat(WEB_LOGIN).st_mtime < 120
    except OSError:
        return
    if not recent or session_age() >= 60:  # not for a restart after an update
        return
    for _ in range(20):
        try:
            if lock():
                return
        except (OSError, subprocess.SubprocessError, dbus.DBusException, ValueError, KeyError, TypeError) as e:
            print("launcher: lock after web login:", e, file=sys.stderr)
        time.sleep(1)
    screen.start()  # could not lock: at least keep the picture off


def serve(conn, allowed_uid):
    with conn:
        try:
            conn.settimeout(3)
            creds = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
            if struct.unpack("3i", creds)[1] != allowed_uid:
                return
            data = conn.recv(8192)
            # Requests carrying a name or address may arrive in pieces; the panel closes its side.
            if data.startswith((b"project-add ", b"project-short ", b"claude-code-set ")):
                while len(data) < 8192:
                    more = conn.recv(8192)
                    if not more:
                        break
                    data += more
            conn.sendall(handle(data))
        except (OSError, subprocess.SubprocessError, dbus.DBusException, ValueError, KeyError, TypeError) as e:
            print("launcher:", e, file=sys.stderr)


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

threading.Thread(target=lock_after_web_login, daemon=True).start()
if projects:
    threading.Thread(target=projects.watch, daemon=True).start()
if stats:
    threading.Thread(target=stats.watch, daemon=True).start()

while True:
    conn, _ = server.accept()
    threading.Thread(target=serve, args=(conn, allowed_uid), daemon=True).start()
