"""Project list for the page: delete finished projects, and run Ultrareview on them.

Only folders under ~/Documents that you have told Claude Code you trust are listed.
The page sends a short ID and the typed name, never a path."""
import glob
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import threading
import time
from datetime import datetime

HOME = os.path.expanduser("~")
STATE = os.path.join(HOME, ".local", "state", "pc-control")
CLAUDE = os.path.join(HOME, ".local", "bin", "claude")
FREE_RUNS = 3
lock = threading.RLock()
cache = {"stamp": None, "paths": []}
remotes = {}
found_repos = {"at": -60.0, "paths": []}
offsets = {}
began = time.time()
last_start = -60.0


# ---- which folders -------------------------------------------------------

def key(path):
    return hashlib.sha256(os.fsencode(path)).hexdigest()[:12]


def trusted_folders():
    conf = os.path.join(HOME, ".claude.json")
    try:
        info = os.stat(conf)
        stamp = (info.st_mtime_ns, info.st_size)
        if stamp != cache["stamp"]:
            with open(conf) as f:
                projects = json.load(f)["projects"]
            cache["paths"] = [p for p, v in projects.items() if v.get("hasTrustDialogAccepted") is True]
            cache["stamp"] = stamp
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass  # caught mid-write: keep the last list
    return cache["paths"]


def folders():
    """{id: path}. Real folders strictly inside ~/Documents, never reached through a link."""
    root = os.path.join(HOME, "Documents") + os.sep
    return {key(p): p for p in trusted_folders()
            if p.startswith(root) and os.path.realpath(p) == p and os.path.isdir(p)}


def untrusted_repos():
    """Git projects under Documents that Claude Code has not been told to trust yet.
    They are only named: no git command runs in a folder you have not trusted."""
    if time.monotonic() - found_repos["at"] > 10:
        root, paths = os.path.join(HOME, "Documents"), []
        for path, dirs, _ in os.walk(root):
            if ".git" in dirs and path != root:
                paths.append(path)
                dirs.clear()
                continue
            deep = path[len(root):].count(os.sep)
            dirs[:] = [d for d in dirs if deep < 4 and d != "node_modules" and not d.startswith(".")]
        found_repos.update(at=time.monotonic(), paths=paths)
    trusted = set(folders().values())
    return [p for p in found_repos["paths"] if p not in trusted and os.path.isdir(p)]


def inherits_trust(path):
    """True if Claude Code would trust this folder only because of one above it, so it would
    run the folder's own settings and hooks without ever asking you."""
    trusted = trusted_folders()
    return path not in trusted and any(path != folder and inside(path, folder.rstrip(os.sep)) for folder in trusted)


def openable(ident):
    """A folder Claude Code may be opened in. In one not trusted yet, Claude Code itself asks first."""
    return folders().get(ident) or next((p for p in untrusted_repos() if key(p) == ident), None)


def nested_repos(path):
    for root, dirs, _ in os.walk(path):
        if ".git" in dirs and root != path:
            yield root
        dirs[:] = [d for d in dirs if d != ".git"]


def inside(path, folder):
    return path == folder or path.startswith(folder + os.sep)


# ---- git -----------------------------------------------------------------

def git(path, *args):
    """Output of a read-only git command, or None if it failed."""
    try:
        done = subprocess.run(
            ["/usr/bin/git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", path, *args],
            capture_output=True, text=True, timeout=5, stdin=subprocess.DEVNULL,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None
    return done.stdout if done.returncode == 0 else None


def is_repo(path):
    return os.path.isdir(os.path.join(path, ".git"))


def remote(path):
    """The address to clone from, with any password removed. None if there is none."""
    try:
        stamp = os.stat(os.path.join(path, ".git", "config")).st_mtime_ns
    except OSError:
        return None
    if remotes.get(path, (None,))[0] != stamp:
        names = (git(path, "remote") or "").split()
        name = "origin" if "origin" in names else names[0] if names else None
        url = (git(path, "remote", "get-url", name) or "").strip() if name else ""
        url = re.sub(r"^(\w+://)[^/]*@", r"\1", url.split("?", 1)[0].split("#", 1)[0])
        # A folder on this PC is not somewhere it can be brought back from.
        if not re.match(r"(https?://|ssh://|git://|[\w.-]+@[\w.-]+:)", url):
            url = None
        remotes[path] = (stamp, url)
    return remotes[path][1]


def check(path):
    """(reasons it can never be deleted from here, work that deleting would lose)."""
    if not is_repo(path):
        return ["It is not a git project, so it could not be brought back."], []
    if not remote(path):
        return ["It has no online copy to clone from."], []
    names = (git(path, "remote") or "").split()
    online = "origin" if "origin" in names else names[0]  # the one remote() offers to clone from
    trees = git(path, "worktree", "list", "--porcelain")
    if trees is None or sum(line.startswith("worktree ") for line in trees.splitlines()) > 1:
        return ["It has extra git worktrees, which could hold work saved nowhere else."], []
    status = git(path, "status", "--porcelain", "--untracked-files=normal")
    unpushed = git(path, "log", "--oneline", "HEAD", "--branches", "--tags", "--not", "--remotes=" + online)
    stashes = git(path, "stash", "list")
    if status is None or unpushed is None or stashes is None:
        return ["Git could not check it, so it was left alone."], []
    lost = []
    for text, one, many in ((status, "change not committed.", "changes not committed."),
                            (unpushed, "commit not pushed.", "commits not pushed."),
                            (stashes, "stash saved only here.", "stashes saved only here.")):
        n = len(text.strip().splitlines())
        if n:
            lost.append("{} {}".format(n, one if n == 1 else many))
    return [], lost


def ignored(path):
    out = git(path, "status", "--porcelain", "--ignored") or ""
    return [line[3:].strip('"') for line in out.splitlines() if line.startswith("!! ")][:8]


# ---- processes -----------------------------------------------------------

def processes():
    """(pid, argv, cwd) for your own processes."""
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            if os.stat("/proc/" + entry).st_uid != os.getuid():
                continue
            with open("/proc/" + entry + "/cmdline", "rb") as f:
                argv = [w.decode(errors="replace") for w in f.read().split(b"\0") if w]
            cwd = os.readlink("/proc/" + entry + "/cwd")
        except OSError:
            continue
        yield int(entry), argv, cwd


def in_use(path):
    return any(inside(cwd, path) for _, _, cwd in processes())


def terminal_reviews(procs):
    """Ultrareviews typed into a terminal (not the ones started from the page)."""
    wrapped = any("/opt/pc-control/review.sh" in argv for _, argv, _ in procs)
    found = []
    for pid, argv, cwd in procs:
        words = argv[1:] if os.path.basename(argv[0] if argv else "") in ("node", "bun") else argv
        if len(words) > 1 and os.path.basename(words[0]) == "claude" and words[1] == "ultrareview" \
                and "--help" not in words and "-h" not in words:
            if not (wrapped and parent_is_wrapper(pid)):
                found.append((pid, cwd))
    return found


def parent_is_wrapper(pid):
    try:
        with open("/proc/{}/stat".format(pid)) as f:
            parent = f.read().rsplit(")", 1)[1].split()[1]
        with open("/proc/{}/cmdline".format(parent), "rb") as f:
            return b"/opt/pc-control/review.sh" in f.read()
    except (OSError, IndexError):
        return False


# ---- remembered state ----------------------------------------------------

def load():
    try:
        with open(os.path.join(STATE, "state.json")) as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return {}


def save(data):
    os.makedirs(STATE, mode=0o700, exist_ok=True)
    temp = os.path.join(STATE, "state.new")
    with open(temp, "w") as f:
        json.dump(data, f)
    os.replace(temp, os.path.join(STATE, "state.json"))


def runs_left(data):
    value = data.get("left")
    return value if isinstance(value, int) and 0 <= value <= 9 else FREE_RUNS


def set_left(value):
    with lock:
        save({**load(), "left": max(0, min(9, int(value)))})
    return True


def count(run_id):
    """Take one free run off, once per run."""
    with lock:
        data = load()
        counted = data.get("counted") or []
        if run_id not in counted:
            save({**data, "left": max(0, runs_left(data) - 1), "counted": (counted + [run_id])[-500:]})


# ---- reviews -------------------------------------------------------------

def read(path):
    try:
        with open(path, errors="replace") as f:
            return f.read(200000)
    except OSError:
        return None


def last_review(ident, procs):
    """{"state": running|finished|failed|stopped, "at": seconds} for the newest page run."""
    bases = sorted(glob.glob(os.path.join(STATE, "reviews", ident + "-*.start")))
    if not bases:
        return None
    base = bases[-1][:-6]
    try:
        started = int(base.rsplit("-", 1)[1])
    except (ValueError, IndexError):
        return None
    status = read(base + ".status")
    if status is not None:
        ok = status.strip() == "0"
        ended = int(os.path.getmtime(base + ".status"))
        return {"state": "finished" if ok else "failed", "at": ended}
    if any(base in argv for _, argv, _ in procs) or time.time() - started < 10:
        return {"state": "running", "at": started}
    return {"state": "stopped", "at": started}


def settle(procs):
    """Count the runs that really got going. Called every few seconds."""
    for start in glob.glob(os.path.join(STATE, "reviews", "*.start")):
        base = start[:-6]
        try:
            started = int(base.rsplit("-", 1)[1])
        except (ValueError, IndexError):
            continue
        if time.time() - started > 86400:  # long since counted or given up on
            continue
        status = read(base + ".status")
        alive = status is None and any(base in argv for _, argv, _ in procs)
        if (status is not None and status.strip() == "0") or (alive and time.time() - started > 90) \
                or "ultrareview launched" in (read(base + ".log") or "").lower():
            count(os.path.basename(base))
    for pid, _ in terminal_reviews(procs):
        try:
            age = time.time() - os.stat("/proc/{}".format(pid)).st_ctime
        except OSError:
            continue
        if age > 90:
            count("terminal-{}-{}".format(pid, int(os.stat("/proc/{}".format(pid)).st_ctime)))


LAUNCHED = "<local-command-stdout>Ultrareview launched"


def in_session_reviews():
    """Count reviews started inside a Claude Code session, from what it wrote down."""
    for path in glob.glob(os.path.join(HOME, ".claude", "projects", "*", "*.jsonl")):
        try:
            info = os.stat(path)
            if info.st_mtime < began:
                continue
            start = offsets.get(path, 0)
            with open(path, "rb") as f:
                f.seek(start if start <= info.st_size else 0)
                for line in f:
                    if not line.endswith(b"\n"):
                        break
                    start += len(line)
                    if LAUNCHED.encode() not in line:
                        continue
                    try:
                        entry = json.loads(line)
                        said = entry["message"]["content"]
                        when = datetime.fromisoformat(entry["timestamp"].replace("Z", "+00:00")).timestamp()
                        if entry["type"] == "user" and said.startswith(LAUNCHED) and when >= began:
                            count("session-" + str(entry["uuid"]))
                    except (ValueError, KeyError, TypeError, AttributeError):
                        continue
            offsets[path] = start
        except OSError:
            continue


def running_pages(procs):
    """Records of page-started reviews that have not ended yet."""
    return [argv[i + 1] for _, argv, _ in procs for i, w in enumerate(argv[:-1])
            if w == "/opt/pc-control/review.sh" and not os.path.exists(argv[i + 1] + ".status")]


def start_review(ident, name, can_pay):
    global last_start
    path = folders().get(ident)
    if not path or name != os.path.basename(path):
        return "The name does not match, so nothing was started"
    if not is_repo(path):
        return "Only git projects can be reviewed"
    procs = list(processes())
    if time.monotonic() - last_start < 60 or terminal_reviews(procs) or running_pages(procs):
        return "A review is already open on the PC"
    if runs_left(load()) == 0 and not can_pay:
        return "No free runs left and usage credits are off"
    last_start = time.monotonic()
    where = os.path.join(STATE, "reviews")
    os.makedirs(where, mode=0o700, exist_ok=True)
    base = os.path.join(where, "{}-{}".format(ident, int(time.time())))
    open(base + ".start", "w").close()
    subprocess.Popen(["/usr/bin/gnome-terminal", "--working-directory=" + path, "--",
                      "/opt/pc-control/review.sh", base, path, CLAUDE],
                     cwd=path, start_new_session=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return True


# ---- delete --------------------------------------------------------------

def info(ident):
    """What the confirm screen needs to know before a delete."""
    path = folders().get(ident)
    if not path:
        return None
    blockers, lost = check(path)
    if not blockers:
        for other in nested_repos(path):  # a project inside this one would go with it
            if other not in folders().values():
                blockers.append(os.path.basename(other) + " inside it is not trusted yet.")
                continue
            inner_blockers, inner_lost = check(other)
            blockers += [os.path.basename(other) + ": " + b for b in inner_blockers]
            lost += [os.path.basename(other) + ": " + b for b in inner_lost]
    if not blockers and in_use(path):
        blockers = ["Something is still open in this folder."]
    url = remote(path) if is_repo(path) else None
    return {"blockers": blockers, "lost": lost, "ignored": ignored(path) if url else [],
            "clone": "git clone " + shlex.quote(url) if url else None,
            "inside": [os.path.basename(p) for p in folders().values() if p != path and inside(p, path)]}


def delete(ident, name, anyway=False):
    """Delete for good. Needs an online copy; `anyway` accepts losing work that is only here."""
    with lock:
        path = folders().get(ident)
        if not path or name != os.path.basename(path):
            return "The name does not match, so nothing was deleted"
        found = info(ident)
        if found["blockers"]:
            return found["blockers"][0] + " Nothing was deleted."
        if found["lost"] and not anyway:
            return found["lost"][0] + " Nothing was deleted."
        # Renaming is instant; removing a big folder can take longer than the page waits.
        doomed = os.path.join(os.path.dirname(path), ".{}.deleting-{}".format(os.path.basename(path), int(time.time())))
        os.rename(path, doomed)
        data = load()
        if data.get("short", {}).pop(ident, None) is not None:
            save(data)  # nothing about a deleted project is kept
    threading.Thread(target=erase, args=(doomed, os.path.dirname(path))).start()
    return True


def prune(folder):
    """Remove folders the delete left empty, never Documents itself. rmdir cannot remove anything in use."""
    documents = os.path.join(HOME, "Documents")
    while folder.startswith(documents + os.sep):
        try:
            os.rmdir(folder)
        except OSError:
            return
        folder = os.path.dirname(folder)


def erase(folder, parent):
    failed = []
    shutil.rmtree(folder, onerror=lambda f, p, e: failed.append(p))
    if failed:
        print("launcher: could not remove everything in", folder)
    else:
        prune(parent)


# ---- add a project -------------------------------------------------------

jobs = {}  # clones running or just failed: id -> {name, state, percent, error, at}
ADDRESS = re.compile(r"(https://[A-Za-z0-9][A-Za-z0-9.-]*(:\d+)?/|ssh://([A-Za-z0-9._-]+@)?[A-Za-z0-9][A-Za-z0-9.-]*(:\d+)?/"
                     r"|git@[A-Za-z0-9][A-Za-z0-9.-]*:)[A-Za-z0-9._~/-]+")
PROTOCOLS = ["-c", "protocol.allow=never", "-c", "protocol.https.allow=always", "-c", "protocol.ssh.allow=always"]


def tree():
    """Folders a project can be saved in, as paths below ~/Documents ("" is Documents itself).
    Hidden folders, links, other disks and anything that is a git project are left out."""
    root = os.path.join(HOME, "Documents")
    try:
        device = os.stat(root).st_dev
    except OSError:
        return []
    found, size = [], [0]

    def walk(path, rel, depth):
        size[0] += len(json.dumps(rel)) + 2
        if len(found) >= 300 or size[0] > 24000:  # the panel carries at most 32 KB
            return
        found.append(rel)
        if depth == 3:
            return
        try:
            entries = sorted(os.scandir(path), key=lambda e: e.name.lower())
        except OSError:
            return
        for e in entries:
            try:
                if e.name.startswith(".") or e.name in ("node_modules", "venv") or not e.is_dir(follow_symlinks=False) \
                        or e.stat(follow_symlinks=False).st_dev != device or is_repo(e.path):
                    continue
            except OSError:
                continue
            walk(e.path, rel + "/" + e.name if rel else e.name, depth + 1)

    walk(root, "", 0)
    return found


def good_name(name):
    return (isinstance(name, str) and 0 < len(name) <= 100 and name == name.strip() and name.isprintable()
            and "/" not in name and name[0] not in ".-")


def make_parents(rel):
    """The folder to save into, creating new ones. Returns (path, created) or raises ValueError."""
    parts = rel.split("/") if rel else []
    if len(parts) > 3 or not all(good_name(x) for x in parts):
        raise ValueError("That folder name cannot be used")
    path, created = os.path.join(HOME, "Documents"), []
    try:
        for part in parts:
            path = os.path.join(path, part)
            if not os.path.lexists(path):
                os.mkdir(path)
                created.append(path)
            if os.path.islink(path) or not os.path.isdir(path) or is_repo(path):
                raise ValueError("A project cannot be saved inside " + part)
    except (ValueError, OSError) as e:
        unmake(created)
        raise ValueError(str(e) if isinstance(e, ValueError) else "Could not create the folder")
    return path, created


def unmake(created):
    for folder in reversed(created):
        try:
            os.rmdir(folder)  # only ever removes an empty folder
        except OSError:
            pass


def shown(path):
    return os.path.relpath(path, HOME)


def new_project(parent, name):
    if not good_name(name):
        return "That project name cannot be used"
    with lock:
        try:
            where, created = make_parents(parent)
        except ValueError as e:
            return str(e)
        path = os.path.join(where, name)
        try:
            os.mkdir(path)
        except OSError:
            unmake(created)
            return "Something with that name is already there"
        if git(path, "init", "-q", "-b", "main") is None:
            unmake(created + [path])
            return "Git could not start the project"
        found_repos["at"] = -60.0
    return {"made": shown(path)}


def clone_name(url):
    name = re.split(r"[/:]", url.rstrip("/"))[-1]
    return name[:-4] if name.endswith(".git") else name


def why(output):
    low = output.lower()
    for words, reason in ((("authentication failed", "could not read username", "permission denied", "terminal prompts disabled"), "sign-in needed on the PC"),
                          (("host key verification",), "connect to that host once from the PC first"),
                          (("not found", "does not appear to be a git"), "repository not found"),
                          (("could not resolve", "unable to access", "connection"), "could not reach the server")):
        if any(w in low for w in words):
            return reason
    return "git could not clone it"


def clone(parent, url):
    if not isinstance(url, str) or len(url) > 400 or not ADDRESS.fullmatch(url) or ".." in url:
        return "Use an https:// or SSH address, without a password in it"
    name = clone_name(url)
    if not good_name(name):
        return "That address has no usable project name"
    with lock:
        if any(j["state"] == "cloning" for j in jobs.values()):
            return "Another clone is still running"
        try:
            where, created = make_parents(parent)
        except ValueError as e:
            return str(e)
        path = os.path.join(where, name)
        if inherits_trust(path):
            unmake(created)
            return "Claude Code already trusts a folder above that one, so clone somewhere else"
        if os.path.lexists(path):
            unmake(created)
            return "Something with that name is already there"
        ident = key(path)
        jobs[ident] = {"name": name, "state": "cloning", "percent": None, "error": None, "at": time.time()}
    threading.Thread(target=run_clone, args=(ident, url, path, created), daemon=True).start()
    return {"made": shown(path)}


def run_clone(ident, url, path, created):
    # Cloned under a hidden name first, so a half-finished project is never listed.
    temp = os.path.join(os.path.dirname(path), ".{}.cloning-{}".format(os.path.basename(path), int(time.time())))
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "/bin/false", "SSH_ASKPASS_REQUIRE": "never",
           "GIT_SSH_COMMAND": "ssh -o BatchMode=yes"}
    tail, ok = "", False
    try:
        proc = subprocess.Popen(["/usr/bin/git", *PROTOCOLS, "clone", "--progress", "--no-recurse-submodules", "--", url, temp],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env)
        limit = threading.Timer(1800, proc.kill)
        limit.start()
        while True:
            chunk = proc.stderr.read1(4096).decode(errors="replace")
            if not chunk:
                break
            tail = (tail + chunk)[-4000:]
            percent = re.findall(r"Receiving objects:\s+(\d+)%", chunk)
            if percent:
                jobs[ident]["percent"] = int(percent[-1])
        ok = proc.wait() == 0
        limit.cancel()
        if ok:
            if os.path.lexists(path):
                ok, tail = False, "exists"
            else:
                os.rename(temp, path)
    except OSError as e:
        ok, tail = False, str(e)
    found_repos["at"] = -60.0
    if ok:
        jobs.pop(ident, None)
        return
    shutil.rmtree(temp, ignore_errors=True)
    unmake(created)
    jobs[ident].update(state="failed", error=why(tail), at=time.time())


def current_jobs():
    for ident, j in list(jobs.items()):
        if j["state"] == "failed" and time.time() - j["at"] > 300:
            jobs.pop(ident, None)
    return [{"name": j["name"], "state": j["state"], "percent": j["percent"], "error": j["error"]} for j in list(jobs.values())]


def add(request):
    """{"mode": "new"|"clone", "parent": "a/b", "name" or "url": ...}"""
    if not isinstance(request, dict) or not all(isinstance(v, str) for v in request.values()):
        return "Bad request"
    if set(request) == {"mode", "parent", "name"} and request["mode"] == "new":
        return new_project(request["parent"], request["name"])
    if set(request) == {"mode", "parent", "url"} and request["mode"] == "clone":
        return clone(request["parent"], request["url"])
    return "Bad request"


# ---- what the page sees --------------------------------------------------

# ---- short names and session numbers -------------------------------------

SHORT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,23}")  # never starts with "-", which would read as an option


def every_project():
    """{id: path} of everything the card lists."""
    return {**folders(), **{key(p): p for p in untrusted_repos()}}


def names(data=None, every=None):
    """{id: name used for its sessions}, no two alike. Chosen short names are given out first."""
    data = load() if data is None else data
    every = every_project() if every is None else every
    chosen, found, taken = data.get("short", {}), {}, set()
    for ident, path in sorted(every.items(), key=lambda kv: (kv[0] not in chosen, kv[1])):
        base = chosen.get(ident) or os.path.basename(path).lstrip("-.") or "project"
        name, n = base, 1
        while name.casefold() in taken:
            n += 1
            name = "{}-{}".format(base, n)
        taken.add(name.casefold())
        found[ident] = name
    return found


def set_short(ident, value):
    """Give a project a short name, or go back to its folder name with ""."""
    with lock:
        every = every_project()
        if ident not in every:
            return "That project is gone"
        if value and not SHORT.fullmatch(value):
            return "Use up to 24 letters, numbers, dots, dashes or underscores, starting with a letter or number"
        data = load()
        if value:  # clearing is always fine: names() never hands out the same name twice
            others = names(data, every)
            for other, path in every.items():
                if other != ident and value.casefold() in (others[other].casefold(), os.path.basename(path).casefold()):
                    return "Another project already uses " + value
        chosen = data.setdefault("short", {})
        chosen.pop(ident, None)
        if value:
            chosen[ident] = value
        save(data)
    return True


def project_of(cwd, every, named):
    """The name of the closest listed project a folder is in, or None."""
    best = max((i for i, p in every.items() if inside(cwd, p)), key=lambda i: len(every[i]), default=None)
    return named.get(best)


def session_name(folder, running=()):
    """"Name-01" for a new session in a listed project, or None elsewhere. Numbers are not reused."""
    with lock:
        every = every_project()
        ident = key(folder)
        if ident not in every:
            return None
        data = load()
        prefix = names(data, every)[ident]
        used = data.setdefault("numbers", {})
        n = used.get(prefix.casefold(), 0) + 1
        while "{}-{:02d}".format(prefix, n) in running:
            n += 1
        used[prefix.casefold()] = n
        save(data)
    return "{}-{:02d}".format(prefix, n)


def listing():
    procs = list(processes())
    typed = [cwd for _, cwd in terminal_reviews(procs)]
    found, every = [], folders()
    # a review typed in a folder belongs to the closest listed project
    busy = {max((p for p in every.values() if inside(cwd, p)), key=len, default=None) for cwd in typed}
    for ident, path in sorted(every.items(), key=lambda kv: os.path.basename(kv[1]).lower()):
        review = last_review(ident, procs)
        if path in busy:
            review = {"state": "running", "at": None}
        found.append({"id": ident, "name": os.path.basename(path), "git": is_repo(path),
                      "online": bool(is_repo(path) and remote(path)), "review": review, "trusted": True})
    found += [{"id": key(p), "name": os.path.basename(p), "git": True, "online": False,
               "review": None, "trusted": False} for p in untrusted_repos()]
    found.sort(key=lambda x: x["name"].lower())
    data = load()
    short = names(data)
    for item in found:
        item["short"] = short.get(item["id"], item["name"])
    return {"open": True, "add": True, "list": found, "left": runs_left(data), "jobs": current_jobs()}


def watch(seconds=5):
    while True:
        try:
            settle(list(processes()))
            in_session_reviews()
        except (OSError, ValueError) as e:
            print("launcher: review watch:", e)
        time.sleep(seconds)
