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


changes = {"count": 0}  # how often something was changed from here


def find_repos():
    """Walk Documents for git projects. This takes a while, so it is not done on every look."""
    root, paths = os.path.join(HOME, "Documents"), []
    asked = changes["count"]
    for path, dirs, _ in os.walk(root):
        if ".git" in dirs and path != root:
            paths.append(path)
            dirs.clear()
            continue
        deep = path[len(root):].count(os.sep)
        dirs[:] = [d for d in dirs if deep < 4 and d != "node_modules" and not d.startswith(".")]
    if changes["count"] == asked:  # else what was found may already be wrong
        found_repos.update(at=time.monotonic(), paths=paths)


def untrusted_repos(trusted=None):
    """Git projects under Documents that Claude Code has not been told to trust yet.
    They are only named: no git command runs in a folder you have not trusted."""
    if found_repos["at"] < 0:  # nothing known yet, or something was changed from here
        find_repos()
    elif time.monotonic() - found_repos["at"] > 10:
        found_repos["at"] = time.monotonic()
        threading.Thread(target=find_repos, daemon=True).start()
    known = set((folders() if trusted is None else trusted).values())
    return [p for p in found_repos["paths"] if p not in known and os.path.isdir(p)]


GLANCE_KEPT = 5  # seconds
glanced = {"at": -60.0, "stamp": None, "trusted": {}, "untrusted": {}}


def glance():
    """(trusted, untrusted) projects, each {id: path}, for the page's status. Looked at again every
    few seconds, or at once when you trust a folder or change something from here. Whatever acts
    on a project looks for itself instead."""
    trusted_folders()  # brings the stamp up to date
    if time.monotonic() - glanced["at"] >= GLANCE_KEPT or glanced["stamp"] != cache["stamp"]:
        stamp, trusted = cache["stamp"], folders()
        glanced.update(at=time.monotonic(), stamp=stamp, trusted=trusted,
                       untrusted={key(p): p for p in untrusted_repos(trusted)})
    return glanced["trusted"], glanced["untrusted"]


def listed():
    """{id: path} of everything the card lists, as last seen."""
    trusted, untrusted = glance()
    return {**trusted, **untrusted}


def look_again():
    changes["count"] += 1
    glanced["at"] = found_repos["at"] = -60.0


def inherits_trust(path):
    """True if Claude Code would trust this folder only because of one above it, so it would
    run the folder's own settings and hooks without ever asking you."""
    trusted = trusted_folders()
    return path not in trusted and any(path != folder and inside(path, folder.rstrip(os.sep)) for folder in trusted)


def openable(ident):
    """A folder Claude Code may be opened in. In one not trusted yet, Claude Code itself asks first."""
    return folders().get(ident) or next((p for p in untrusted_repos() if key(p) == ident), None)


def nested_repos(path):
    """(folder, linked) for every git project inside this one. A linked one keeps its commits
    somewhere else: a submodule, or a worktree."""
    for root, dirs, files in os.walk(path):
        if root != path and (".git" in dirs or ".git" in files):
            yield root, ".git" in files
        dirs[:] = [d for d in dirs if d != ".git"]


def inside(path, folder):
    return path == folder or path.startswith(folder + os.sep)


# ---- git -----------------------------------------------------------------

# A password question would wait for an answer that nobody is there to give.
NEVER_ASK = {"GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "/bin/false", "SSH_ASKPASS_REQUIRE": "never"}


def git(path, *args, wait=5):
    """Output of a read-only git command, or None if it failed."""
    try:
        done = subprocess.run(
            ["/usr/bin/git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", path, *args],
            capture_output=True, text=True, timeout=wait, stdin=subprocess.DEVNULL, env={**os.environ, **NEVER_ASK})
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
        url = url.split("?", 1)[0].split("#", 1)[0]
        url = re.sub(r"^((?!ssh:)\w+://)[^/]*@", r"\1", url)
        url = re.sub(r"^(ssh://[^/:@]+):[^/]*@", r"\1@", url)  # ssh needs the user name
        # A folder on this PC is not somewhere it can be brought back from.
        if not re.match(r"(https?://|ssh://|git://|[\w.-]+@[\w.-]+:)", url):
            url = None
        remotes[path] = (stamp, url)
    return remotes[path][1]


def server_refs(path, remote_name):
    """{branch or tag: commit} as they are on the server now, or None if it does not answer."""
    out = git(path, "ls-remote", "--heads", "--tags", remote_name, wait=6)
    if out is None:
        return None
    return {ref: commit for commit, _, ref in (line.partition("\t") for line in out.splitlines())}


def tracked(path, remote_name):
    """{branch: commit} of the online branches as this PC last saw them."""
    prefix = "refs/remotes/" + remote_name + "/"
    lines = (git(path, "for-each-ref", "--format=%(refname) %(objectname)", prefix) or "").splitlines()
    return {ref[len(prefix):]: commit for ref, commit in (line.rsplit(" ", 1) for line in lines)}


def moved_on(path, remote_name, server):
    """Branches whose commit on the server this PC has never fetched. That may have been built on
    what was pushed from here, or may have replaced it."""
    heads = {name: server.get("refs/heads/" + name) for name in tracked(path, remote_name)}
    return [name for name, now in heads.items() if now and git(path, "cat-file", "-e", now) is None]


def online_commits(path, remote_name, server):
    """Commits that are online. One on a branch that was deleted there does not count any more; one
    on a branch that moved on does, and check() says that could not be confirmed."""
    unsure = moved_on(path, remote_name, server)
    return list(server.values()) + [commit for name, commit in tracked(path, remote_name).items() if name in unsure]


def unpushed(path, remote_name, server):
    """One line for every commit that is only on this PC, or None if git could not tell."""
    if server is None:
        safe = ["--remotes=" + remote_name]
    else:
        safe = online_commits(path, remote_name, server)
    # everything that names a commit, but not stashes, which are counted by themselves
    here = ["HEAD", "--exclude=refs/stash", "--exclude=refs/remotes/*", "--all"]
    return git(path, "log", "--oneline", "--ignore-missing", *here, "--not", *safe)


def hidden_changes(path):
    """Files git was told not to look at, which could hold changes it does not report."""
    out = git(path, "ls-files", "-v")
    return None if out is None else "\n".join(line for line in out.splitlines() if line[0].islower() or line[0] == "S")


NO_ANSWER = "Its online copy did not answer, so what is on it could not be checked."


def check(path, ask=True):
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
    server = server_refs(path, online) if ask else None
    work = ((git(path, "status", "--porcelain", "--untracked-files=normal", "--ignore-submodules=none"),
             "change not committed.", "changes not committed."),
            (unpushed(path, online, server), "commit not pushed.", "commits not pushed."),
            (git(path, "stash", "list"), "stash saved only here.", "stashes saved only here."),
            (hidden_changes(path), "file git was told to ignore changes in.",
             "files git was told to ignore changes in."))
    has_commits = git(path, "rev-parse", "--verify", "--quiet", "HEAD")
    if not has_commits or any(text is None for text, _, _ in work):
        return ["Git could not check it, so it was left alone."], []
    lost = []
    for text, one, many in work:
        n = len(text.strip().splitlines())
        if n:
            lost.append("{} {}".format(n, one if n == 1 else many))
    if server is None:
        lost.append(NO_ANSWER)
    elif moved_on(path, online, server):
        lost.append("Its online copy has changes this PC has not fetched, so whether your commits are still "
                    "there could not be checked. Run git fetch first.")
    return [], lost


def check_all(path):
    """The same, with every git project inside it, which would go with it."""
    blockers, lost = check(path)
    if blockers:
        return blockers, lost
    trusted = folders().values()
    for other, linked in nested_repos(path):
        name = os.path.basename(other)
        if linked:
            lost.append(name + " inside it is a submodule or worktree, whose own commits were not checked.")
        elif other not in trusted:
            blockers.append(name + " inside it is not trusted yet.")
        else:
            # With no network, waiting for every project in turn would take longer than the page does.
            inner_blockers, inner_lost = check(other, ask=NO_ANSWER not in lost)
            blockers += [name + ": " + b for b in inner_blockers]
            lost += [name + ": " + b for b in inner_lost]
    return blockers, lost


def own_repos(path):
    """This project and the ones inside it that you trust, by their place in it."""
    trusted = folders().values()
    return ["."] + [os.path.relpath(other, path) for other, linked in nested_repos(path) if other in trusted and not linked]


def snapshot(path, repos):
    """What git sees in a folder's projects, to notice work saved in the meantime."""
    looks = (("status", "--porcelain", "--untracked-files=normal"), ("for-each-ref",), ("rev-parse", "HEAD"))
    return [git(os.path.join(path, repo), *look) for repo in repos for look in looks]


MOST_IGNORED = 8


def ignored(path):
    """Files that are there but that git leaves out, so a clone would not bring them back."""
    out = git(path, "status", "--porcelain", "-z", "--ignored") or ""
    names = [entry[3:] for entry in out.split("\0") if entry.startswith("!! ")]
    more = len(names) - MOST_IGNORED
    return names[:MOST_IGNORED] + (["and {} more".format(more)] if more > 0 else [])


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


PROCESSES_KEPT = 6  # seconds: watch() looks every five
last_look = {"at": -60.0, "found": []}


def recent_processes():
    """processes(), as of a few seconds ago."""
    if time.monotonic() - last_look["at"] > PROCESSES_KEPT:
        last_look.update(found=list(processes()), at=time.monotonic())
    return last_look["found"]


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


records_seen = [None, [], {}]  # [when the folder last changed, every record, the newest of each project]
RECORD = re.compile(r"([0-9a-f]{12})-(\d+)\.start")


def review_records():
    """([(record, started)], {project id: the newest of them}) of reviews started from the page."""
    folder = os.path.join(STATE, "reviews")
    try:
        stamp = (folder, os.stat(folder).st_mtime_ns)
        if stamp != records_seen[0]:
            found = sorted((int(m[2]), m[1]) for m in map(RECORD.fullmatch, os.listdir(folder)) if m)
            records = [(os.path.join(folder, "{}-{}".format(ident, at)), at) for at, ident in found]
            records_seen[:] = [stamp, records, {ident: record for (_, ident), record in zip(found, records)}]
    except OSError:
        return [], {}
    return records_seen[1], records_seen[2]


def last_review(ident, procs):
    """{"state": running|finished|failed|stopped, "at": seconds} for the newest page run."""
    record, started = review_records()[1].get(ident, (None, None))
    if not record:
        return None
    status = read(record + ".status")
    if status is not None:
        return {"state": "finished" if status.strip() == "0" else "failed",
                "at": int(os.path.getmtime(record + ".status"))}
    if any(record in argv for _, argv, _ in procs) or time.time() - started < 10:
        return {"state": "running", "at": started}
    return {"state": "stopped", "at": started}


DAY = 86400
REALLY_RUNNING = 90  # seconds after which a review has surely been launched


def settle(procs):
    """Count the runs that really got going. Called every few seconds."""
    for record, started in review_records()[0]:
        if time.time() - started > DAY:  # long since counted or given up on
            continue
        status = read(record + ".status")
        finished = status is not None and status.strip() == "0"
        alive = status is None and any(record in argv for _, argv, _ in procs)
        if finished or (alive and time.time() - started > REALLY_RUNNING) \
                or "ultrareview launched" in (read(record + ".log") or "").lower():
            count(os.path.basename(record))
    for pid, _ in terminal_reviews(procs):
        try:
            began_at = os.stat("/proc/{}".format(pid)).st_ctime
        except OSError:
            continue
        if time.time() - began_at > REALLY_RUNNING:
            count("terminal-{}-{}".format(pid, int(began_at)))


LAUNCHED = "<local-command-stdout>Ultrareview launched"


active = {"at": -60.0, "paths": []}  # transcripts written to since we started


def active_transcripts():
    if time.monotonic() - active["at"] >= 60:
        found = []
        for path in glob.glob(os.path.join(HOME, ".claude", "projects", "*", "*.jsonl")):
            try:
                if os.stat(path).st_mtime >= began:
                    found.append(path)
            except OSError:
                continue
        active.update(at=time.monotonic(), paths=found)
    return active["paths"]


def launched_review(line):
    """The id of the review this line of a transcript says was launched, or None."""
    if LAUNCHED.encode() not in line:
        return None
    try:
        entry = json.loads(line)
        when = datetime.fromisoformat(entry["timestamp"].replace("Z", "+00:00")).timestamp()
        if entry["type"] == "user" and entry["message"]["content"].startswith(LAUNCHED) and when >= began:
            return "session-" + str(entry["uuid"])
    except (ValueError, KeyError, TypeError, AttributeError):
        pass
    return None


def in_session_reviews():
    """Count reviews started inside a Claude Code session, from what it wrote down."""
    for path in active_transcripts():
        try:
            size, start = os.stat(path).st_size, offsets.get(path, 0)
            if size == start:
                continue
            with open(path, "rb") as f:
                start = start if start < size else 0
                f.seek(start)
                for line in f:
                    if not line.endswith(b"\n"):
                        break
                    start += len(line)
                    run = launched_review(line)
                    if run:
                        count(run)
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

def check_delete(path):
    """(reasons it cannot be deleted, work that deleting would lose)."""
    blockers, lost = check_all(path)
    if not blockers and in_use(path):
        blockers = ["Something is still open in this folder."]
    return blockers, lost


def info(ident):
    """What the confirm screen needs to know before a delete."""
    path = folders().get(ident)
    if not path:
        return None
    blockers, lost = check_delete(path)
    url = remote(path) if is_repo(path) else None
    return {"blockers": blockers, "lost": lost, "ignored": ignored(path) if url else [],
            "clone": "git clone " + shlex.quote(url) if url else None,
            "inside": [os.path.basename(p) for p in folders().values() if p != path and inside(p, path)]}


def delete(ident, name, anyway=False, force=False):
    """Delete for good. Needs an online copy; `anyway` accepts losing work that is only here.
    `force` skips every check but the name: no online copy, not git, something open in it."""
    with lock:
        path = folders().get(ident)
        if not path or name != os.path.basename(path):
            return "The name does not match, so nothing was deleted"
        repos = own_repos(path)
        before = snapshot(path, repos)
        blockers, lost = ([], []) if force else check_delete(path)
        if blockers:
            return blockers[0] + " Nothing was deleted."
        if lost and not anyway:
            return lost[0] + " Nothing was deleted."
        # Renaming is instant; removing a big folder can take longer than the page waits.
        doomed = os.path.join(os.path.dirname(path), ".{}.deleting-{}".format(os.path.basename(path), int(time.time())))
        os.rename(path, doomed)
        # Out of everyone's way now, so this time nothing can slip in after the look.
        if not force and (in_use(doomed) or snapshot(doomed, repos) != before):
            if not os.path.lexists(path):
                os.rename(doomed, path)
                return "Something in it changed just now. Nothing was deleted."
            return "Something in it changed just now. It was kept, as " + os.path.basename(doomed)
        data = load()
        data.get("short", {}).pop(ident, None)  # nothing about a deleted project is kept
        data.setdefault("doomed", []).append(doomed)  # until it is really gone
        save(data)
        look_again()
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
    if os.path.lexists(folder):
        return print("launcher: could not remove everything in", folder)
    with lock:
        data = load()
        data["doomed"] = [other for other in data.get("doomed", []) if other != folder]
        save(data)
    prune(parent)


def finish_erasing():
    """Carry on with deletes that a restart interrupted."""
    for folder in load().get("doomed", []):
        if isinstance(folder, str) and re.fullmatch(r"\..+\.deleting-\d+", os.path.basename(folder)) \
                and folder.startswith(os.path.join(HOME, "Documents") + os.sep):
            erase(folder, os.path.dirname(folder))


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
        look_again()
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
    env = {**os.environ, **NEVER_ASK, "GIT_SSH_COMMAND": "ssh -o BatchMode=yes"}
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
    look_again()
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


# ---- what the page sees --------------------------------------------------

def listing():
    trusted, untrusted = glance()
    procs = recent_processes()
    # a review typed in a folder belongs to the closest listed project
    busy = {max((p for p in trusted.values() if inside(cwd, p)), key=len, default=None)
            for _, cwd in terminal_reviews(procs)}
    found = []
    for ident, path in trusted.items():
        review = {"state": "running", "at": None} if path in busy else last_review(ident, procs)
        found.append({"id": ident, "name": os.path.basename(path), "git": is_repo(path),
                      "online": bool(is_repo(path) and remote(path)), "review": review, "trusted": True})
    found += [{"id": ident, "name": os.path.basename(path), "git": True, "online": False,
               "review": None, "trusted": False} for ident, path in untrusted.items()]
    found.sort(key=lambda x: x["name"].lower())
    data = load()
    short = names(data, {**trusted, **untrusted})
    for item in found:
        item["short"] = short.get(item["id"], item["name"])
    return {"open": True, "add": True, "list": found, "left": runs_left(data), "jobs": current_jobs()}


def watch(seconds=5):
    threading.Thread(target=finish_erasing, daemon=True).start()
    while True:
        try:
            last_look.update(found=list(processes()), at=time.monotonic())
            settle(last_look["found"])
            in_session_reviews()
        except Exception as e:  # tried again in a moment
            print("launcher: review watch:", type(e).__name__, e)
        time.sleep(seconds)
