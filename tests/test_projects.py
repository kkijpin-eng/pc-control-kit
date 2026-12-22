"""Run:  python3 -B -u tests/test_projects.py
Everything happens in a throwaway home folder; your projects are never touched."""
import json, os, subprocess, sys, tempfile, threading, time

home = tempfile.mkdtemp(prefix="pc-projects-test-")
os.environ.update(HOME=home, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@x", GIT_COMMITTER_NAME="t",
                  GIT_COMMITTER_EMAIL="t@x", GIT_CONFIG_GLOBAL="/dev/null")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "files"))
import projects as p

fails = 0
def check(name, ok):
    global fails; fails += not ok; print("ok  " if ok else "FAIL", name)

def git(path, *a): subprocess.run(["git", "-C", path, *a], check=True, capture_output=True)

def repo(name, online=True, where="Documents"):
    path = os.path.join(home, where, name); os.makedirs(path)
    git(path, "init", "-q", "-b", "main")
    open(os.path.join(path, ".gitignore"), "w").write(".env\n")
    open(os.path.join(path, "a"), "w").write("1")
    git(path, "add", "-A"); git(path, "commit", "-qm", "one")
    if online:
        git(path, "remote", "add", "origin", "https://user:secret@example.test/me/" + name + ".git")
        git(path, "update-ref", "refs/remotes/origin/main", "HEAD")
    return path

def trust(*paths):
    with open(os.path.join(home, ".claude.json"), "w") as f:
        json.dump({"projects": {x: {"hasTrustDialogAccepted": True} for x in paths}}, f)
    p.cache["stamp"] = None

# There is no server to ask here: it has what was last pushed to it, unless a test says otherwise.
def server_has_what_was_pushed(path, name):
    out = subprocess.run(["git", "-C", path, "for-each-ref", "--format=%(refname) %(objectname)", "refs/remotes/" + name],
                         check=True, capture_output=True, text=True).stdout
    return {line.split()[0].replace("refs/remotes/" + name, "refs/heads"): line.split()[1] for line in out.splitlines()}

real_server_refs, p.server_refs = p.server_refs, server_has_what_was_pushed

def wait():
    for t in threading.enumerate():
        if t is not threading.current_thread(): t.join(5)

clean, dirty, unpushed, stashed, local = repo("clean"), repo("dirty"), repo("unpushed"), repo("stashed"), repo("local", online=False)
open(os.path.join(clean, ".env"), "w").write("x")
open(os.path.join(dirty, "new"), "w").write("x")
open(os.path.join(unpushed, "a"), "w").write("2"); git(unpushed, "commit", "-qam", "two")
open(os.path.join(stashed, "a"), "w").write("3"); git(stashed, "stash")
plain = os.path.join(home, "Documents", "plain"); os.makedirs(plain)
outside = repo("outside", where="elsewhere")
link = os.path.join(home, "Documents", "link"); os.symlink(outside, link)
docs = os.path.join(home, "Documents")
trust(clean, dirty, unpushed, stashed, local, plain, outside, link, docs, home)

ids = p.folders()
check("only real folders inside Documents are listed", sorted(os.path.basename(x) for x in ids.values()) == ["clean", "dirty", "local", "plain", "stashed", "unpushed"])
k = p.key
found = p.info(k(clean))
check("clean repo: nothing blocks", found["blockers"] == [] and found["lost"] == [])
check("clone command has no password", found["clone"] == "git clone https://example.test/me/clean.git")
check("ignored files are named", found["ignored"] == [".env"])
for path, word in ((dirty, "not committed"), (unpushed, "not pushed"), (stashed, "stash")):
    name = os.path.basename(path)
    check(name + " is refused", p.delete(k(path), name) is not True and os.path.isdir(path) and word in p.info(k(path))["lost"][0])
for path in (local, plain):
    name = os.path.basename(path)
    check(name + " cannot be deleted, even anyway", p.delete(k(path), name, True) is not True and os.path.isdir(path))
check("wrong name refused", p.delete(k(clean), "Clean", True) is not True and os.path.isdir(clean))
check("unknown id refused", p.delete(k(outside), "outside", True) is not True and os.path.isdir(outside))
busy = subprocess.Popen(["sleep", "20"], cwd=dirty); time.sleep(0.2)
check("folder in use is refused, even anyway", p.delete(k(dirty), "dirty", True) is not True and os.path.isdir(dirty))
busy.kill(); busy.wait()
check("force delete needs the right name", p.delete(k(plain), "Plain", True, True) is not True and os.path.isdir(plain))
busy = subprocess.Popen(["sleep", "20"], cwd=plain); time.sleep(0.2)
check("force delete removes a folder with no online copy, even in use", p.delete(k(plain), "plain", True, True) is True); wait()
busy.kill(); busy.wait()
check("force delete left nothing", not os.path.exists(plain))
check("force delete still refuses an unlisted folder", p.delete(k(outside), "outside", True, True) is not True and os.path.isdir(outside))
check("clean repo is deleted", p.delete(k(clean), "clean") is True); wait()
check("nothing left of it", not any("clean" in x for x in os.listdir(docs)))
check("delete anyway removes local work", p.delete(k(dirty), "dirty", True) is True); wait()
check("no list of deleted projects is kept", "deleted" not in p.load() and "deleted" not in p.listing())
check("outside folder untouched", os.path.isfile(os.path.join(outside, "a")))

# adding projects (no network: a local bare repo, and "file" is allowed for this test only)
for bad in ("ext::sh -c id", "file:///etc", "-oProxyCommand=id", "https://me:pw@host.test/a", "https://-x/a", "https://host.test/a b",
            "ssh://-oProxyCommand=id/a", "https://host.test/../..", "http://host.test/a"):
    check("address refused: " + bad, isinstance(p.clone("", bad), str))
for bad in ("..", ".hidden", "-x", "a/b", " x", "", "y" * 101):
    check("name refused: %r" % bad[:12], isinstance(p.new_project("", bad), str) and isinstance(p.new_project(bad + "/z", "ok"), str) if bad and bad != "a/b" else isinstance(p.new_project("", bad), str))
made = p.new_project("Sem 2/Web apps", "first one")
fresh_new = os.path.join(docs, "Sem 2", "Web apps", "first one")
check("new project and its new folders are created", made == {"made": "Documents/Sem 2/Web apps/first one"} and p.is_repo(fresh_new))
check("it is listed, not trusted", [r["trusted"] for r in p.listing()["list"] if r["name"] == "first one"] == [False])
check("same name again is refused", isinstance(p.new_project("Sem 2/Web apps", "first one"), str))
check("no project inside a project", isinstance(p.new_project("Sem 2/Web apps/first one", "inner"), str) and not os.path.exists(os.path.join(fresh_new, "inner")))
os.makedirs(os.path.join(docs, ".secret")); os.symlink(os.path.join(home, "elsewhere"), os.path.join(docs, "Sem 2", "away"))
folders_ = p.tree()
check("tree skips hidden folders, links and git projects", "" in folders_ and "Sem 2/Web apps" in folders_ and not any(w in f for f in folders_ for w in (".secret", "away", "link", "first one")))
check("saving through a link is refused", isinstance(p.new_project("Sem 2/away", "x"), str) and not os.path.exists(os.path.join(home, "elsewhere", "x")))
bare = os.path.join(home, "remote", "demo.git"); subprocess.run(["git", "clone", "-q", "--bare", clean if os.path.isdir(clean) else outside, bare], check=True, capture_output=True)
real_address, p.ADDRESS = p.ADDRESS, p.re.compile(r"file://.+")
p.PROTOCOLS += ["-c", "protocol.file.allow=always"]
check("nothing is cloned under a folder that is already trusted", "trusts" in str(p.clone("Cloned/here", "file://" + bare)))
trust(clean, dirty, unpushed, stashed, local, plain, outside, link)  # Documents and home no longer trusted
check("clone starts", p.clone("Cloned/here", "file://" + bare) == {"made": "Documents/Cloned/here/demo"}); wait()
check("clone arrives, no job left", os.path.isfile(os.path.join(docs, "Cloned", "here", "demo", "a")) and p.current_jobs() == [])
check("clone is listed", any(r["name"] == "demo" for r in p.listing()["list"]))
check("existing folder is refused", isinstance(p.clone("Cloned/here", "file://" + bare), str))
p.clone("Gone/deeper", "file://" + home + "/nothing.git"); wait()
failed = p.current_jobs()
check("failed clone says why", len(failed) == 1 and failed[0]["state"] == "failed" and failed[0]["error"])
check("failed clone leaves nothing behind", not os.path.exists(os.path.join(docs, "Gone")))
p.ADDRESS = real_address; del p.PROTOCOLS[-2:]; p.jobs.clear()
check("bad requests refused", all(p.add(x) == "Bad request" for x in (None, [], {"mode": "new"}, {"mode": "new", "parent": "", "name": 1}, {"mode": "x", "parent": "", "name": "a"})))

# reviews
started = []
real_popen = subprocess.Popen
p.subprocess.Popen = lambda c, **kw: started.append(c)
check("review: wrong name", p.start_review(k(unpushed), "x", True) is not True and not started)
check("review: not git", p.start_review(k(plain), "plain", True) is not True and not started)
p.set_left(0)
check("review: nothing free and no credits", p.start_review(k(unpushed), "unpushed", False) is not True and not started)
p.set_left(3)
check("review starts", p.start_review(k(unpushed), "unpushed", False) is True and "--trust-workspace" not in " ".join(started[0]))
check("review: not twice", p.start_review(k(unpushed), "unpushed", False) is not True and len(started) == 1)
base = started[0][-3]
check("shows running", p.last_review(k(unpushed), [])["state"] == "running")
open(base + ".log", "w").write("error: nothing to review"); open(base + ".status", "w").write("1")
p.settle([]); check("a failed run is shown and not counted", p.last_review(k(unpushed), [])["state"] == "failed" and p.runs_left(p.load()) == 3)
open(base + ".status", "w").write("0"); p.settle([]); p.settle([])
check("a finished run counts once", p.last_review(k(unpushed), [])["state"] == "finished" and p.runs_left(p.load()) == 2)
check("folders without git are listed too", "plain" in [x["name"] for x in p.listing()["list"]] or not os.path.isdir(plain))
check("listing", p.listing()["left"] == 2 and all(set(x) == {"id", "name", "git", "online", "review", "trusted", "short"} for x in p.listing()["list"]))
check("a finished review no longer blocks", p.running_pages([(1, ["/bin/bash", "/opt/pc-control/review.sh", base, "x"], "/")]) == [])
os.unlink(base + ".status")
check("an unfinished one still does", p.running_pages([(1, ["/bin/bash", "/opt/pc-control/review.sh", base, "x"], "/")]) == [base])
p.subprocess.Popen = real_popen
parent, child = repo("parent"), repo("parent/child"); open(os.path.join(child, "n"), "w").write("1")
open(os.path.join(parent, ".gitignore"), "a").write("child/\n"); git(parent, "commit", "-qam", "ignore"); git(parent, "update-ref", "refs/remotes/origin/main", "HEAD")
trust(parent, child)
check("work in a nested project blocks the parent", any(x.startswith("child:") for x in p.info(k(parent))["lost"]) and p.delete(k(parent), "parent") is not True)
fresh = repo("group/sub/fresh"); trust(unpushed); p.found_repos["at"] = -60.0
row_ = [x for x in p.listing()["list"] if x["name"] == "fresh"]
check("a new clone is listed as not trusted", len(row_) == 1 and row_[0]["trusted"] is False and not row_[0]["online"])
check("an untrusted one cannot be deleted or reviewed", p.delete(k(fresh), "fresh", True) is not True and p.start_review(k(fresh), "fresh", True) is not True and os.path.isdir(fresh))
check("an untrusted one can be opened, so Claude Code can ask", p.openable(k(fresh)) == fresh)
check("an unknown id opens nothing", p.openable("ffffffffffff") is None)
check("trust is never written", "fresh" not in open(os.path.join(home, ".claude.json")).read())
trust(fresh); check("deleting the last project removes the empty parents", p.delete(k(fresh), "fresh") is True); wait()
check("empty parents gone, Documents kept", not os.path.exists(os.path.join(docs, "group")) and os.path.isdir(docs))
kept = repo("group2/one"); open(os.path.join(docs, "group2", "notes.txt"), "w").write("x"); trust(kept)
p.delete(k(kept), "one"); wait(); check("a parent with other files stays", os.path.isfile(os.path.join(docs, "group2", "notes.txt")))
from datetime import datetime, timezone
now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
where = os.path.join(home, ".claude", "projects", "x"); os.makedirs(where)
def said(content, uid, kind="user"):
    return json.dumps({"type": kind, "uuid": uid, "timestamp": now, "message": {"content": content}}, separators=(",", ":")) + "\n"
p.began = time.time() - 5; p.active["at"] = -60.0; p.set_left(3)
open(os.path.join(where, "s.jsonl"), "w").write(said(p.LAUNCHED + " for x", "u1") + said("I saw " + p.LAUNCHED, "u2") + said(p.LAUNCHED, "u3", "assistant"))
p.in_session_reviews(); p.offsets.clear(); p.in_session_reviews()
check("a review started in a session counts once, quotes do not", p.runs_left(p.load()) == 2)
# short names and session numbers
one, two = repo("alpha/frontend"), repo("beta/frontend"); trust(one, two)
seen = p.names()
check("two folders with one name get different session names", len({seen[k(one)].casefold(), seen[k(two)].casefold()}) == 2)
check("short name saved", p.set_short(k(one), "Auction") is True and p.names()[k(one)] == "Auction")
check("same short name refused, any case", isinstance(p.set_short(k(two), "auction"), str))
check("another project's folder name refused", isinstance(p.set_short(k(two), "Auction"), str) and isinstance(p.set_short(k(one), "local"), str) and p.names()[k(one)] == "Auction")
check("unsafe short names refused", all(isinstance(p.set_short(k(two), bad), str) for bad in ("-x", "a b", "a/b", "y" * 25, ".x")))
check("session names count up", [p.session_name(one), p.session_name(one)] == ["Auction-01", "Auction-02"])
check("a name already running is skipped", p.session_name(one, {"Auction-03"}) == "Auction-04")
check("outside a project there is no name", p.session_name(home) is None)
every = p.every_project()
check("sessions are matched to their project", p.project_of(os.path.join(one, "src"), every, p.names()) == "Auction" and p.project_of(home, every, p.names()) is None)
check("clearing goes back to the folder name", p.set_short(k(one), "") is True and p.names()[k(one)].startswith("frontend"))
p.set_short(k(one), "Gone"); p.delete(k(one), "frontend", True); wait()
check("a deleted project's short name is forgotten", k(one) not in p.load().get("short", {}))

# work that a delete would lose, each in a project of its own
tree, backup, deps = repo("tree"), repo("backup"), repo("deps")
trust(tree, backup, deps)
git(tree, "worktree", "add", "-q", "--detach", os.path.join(home, "wt"))
git(backup, "commit", "-q", "--allow-empty", "-m", "two")
git(backup, "init", "-q", "--bare", "mirror.git")
open(os.path.join(backup, ".git", "info", "exclude"), "a").write("mirror.git/\n")
git(backup, "remote", "add", "bk", "./mirror.git"); git(backup, "push", "-q", "bk", "main"); git(backup, "fetch", "-q", "bk")
open(os.path.join(deps, ".git", "info", "exclude"), "a").write("node_modules/\n")
mine = os.path.join(deps, "node_modules", "mine"); os.makedirs(mine); git(mine, "init", "-q")
git(mine, "commit", "-q", "--allow-empty", "-m", "mine")
check("an extra worktree blocks deleting", any("worktree" in x for x in p.info(k(tree))["blockers"]))
check("a commit only on a folder remote counts as lost", "commit" in str(p.info(k(backup))["lost"]))
check("a repo under node_modules is seen", "mine" in str(p.info(k(deps))["blockers"]))
dash = repo("--allowedTools=Bash,x"); trust(tree, backup, deps, dash)
check("a session name never starts like an option", not p.session_name(dash).startswith(("-", ".")))

# deletes that used to lose work without saying so
def lost(path): return str(p.info(k(path))["lost"])
def bare_repo(name):
    path = os.path.join(home, "remote", name + ".git"); subprocess.run(["git", "init", "-q", "--bare", path], check=True); return path
inner_src = repo("inner-src", where="elsewhere")
sup, custom, masked, gone_branch, ahead, silent, many = (repo(x) for x in ("sup", "custom", "masked", "gone-branch", "ahead", "silent", "many"))
git(sup, "-c", "protocol.file.allow=always", "submodule", "add", "-q", inner_src, "sm")
git(sup, "commit", "-qm", "submodule"); git(sup, "update-ref", "refs/remotes/origin/main", "HEAD")
git(os.path.join(sup, "sm"), "commit", "-q", "--allow-empty", "-m", "only here")
git(sup, "add", "sm"); git(sup, "commit", "-qm", "bump"); git(sup, "update-ref", "refs/remotes/origin/main", "HEAD")
git(custom, "commit", "-q", "--allow-empty", "-m", "saved"); git(custom, "update-ref", "refs/custom/work", "HEAD"); git(custom, "reset", "-q", "--hard", "origin/main")
git(masked, "update-index", "--assume-unchanged", "a"); open(os.path.join(masked, "a"), "w").write("edited")
git(gone_branch, "checkout", "-q", "-b", "feature"); git(gone_branch, "commit", "-q", "--allow-empty", "-m", "f")
git(gone_branch, "update-ref", "refs/remotes/origin/feature", "HEAD")
open(os.path.join(many, ".git", "info", "exclude"), "a").write("*.tmp\n")
for i in range(20): open(os.path.join(many, "f%02d.tmp" % i), "w").close()
trust(sup, custom, masked, gone_branch, ahead, silent, many)
check("a submodule is never deleted without saying so", "submodule" in lost(sup) and p.delete(k(sup), "sup") is not True and os.path.isdir(sup))
check("a commit that only a custom ref names counts as lost", "1 commit" in lost(custom))
check("a change git was told to ignore counts as lost", "ignore changes" in lost(masked))
check("a branch the server has is not lost", p.info(k(gone_branch))["lost"] == [])
p.server_refs = lambda path, name: {"refs/heads/main": subprocess.check_output(["git", "-C", path, "rev-parse", "main"], text=True).strip()}
check("a branch deleted on the server is", "1 commit" in lost(gone_branch))
p.server_refs = lambda path, name: {"refs/heads/main": "0123456789" * 4}
check("a server that moved on might have replaced what was pushed", "git fetch" in lost(ahead) and p.delete(k(ahead), "ahead") is not True)
p.server_refs = lambda path, name: None
check("a server that does not answer has to be accepted", "did not answer" in lost(silent) and p.delete(k(silent), "silent") is not True)
p.server_refs = server_has_what_was_pushed
bare_path = bare_repo("real"); git(ahead, "push", "-q", bare_path, "main"); git(ahead, "remote", "add", "bare", bare_path)
check("the server is really asked", real_server_refs(ahead, "bare") == {"refs/heads/main": subprocess.check_output(["git", "-C", ahead, "rev-parse", "main"], text=True).strip()}
      and real_server_refs(ahead, "nowhere") is None)
empty = os.path.join(docs, "empty"); os.makedirs(empty); git(empty, "init", "-q"); git(empty, "remote", "add", "origin", "https://example.test/e.git")
trust(sup, custom, masked, gone_branch, ahead, silent, many, empty)
check("a project with no commits is left alone", p.info(k(empty))["blockers"])
names_ = p.info(k(many))["ignored"]; check("ignored files are never cut off silently", len(names_) == 9 and names_[-1] == "and 12 more")
for given, want in (("ssh://git@host.test/a/b.git", "ssh://git@host.test/a/b.git"), ("ssh://git:pw@host.test/a.git", "ssh://git@host.test/a.git"),
                    ("https://u:pw@host.test/a.git", "https://host.test/a.git"), ("git@host.test:a/b.git", "git@host.test:a/b.git")):
    git(ahead, "remote", "set-url", "origin", given); p.remotes.clear(); check("clone address of " + given, p.remote(ahead) == want)
real_rename = os.rename
def rename_and_save(a, b):  # an editor saving at the worst moment
    if ".deleting-" in b and ".deleting-" not in a: open(os.path.join(a, "saved-late"), "w").write("x")
    real_rename(a, b)
p.os.rename = rename_and_save
check("work saved at the last moment stops the delete", "changed" in str(p.delete(k(ahead), "ahead")) and os.path.isfile(os.path.join(ahead, "saved-late")))
p.os.rename = real_rename
ran_in = []; real_git = p.git; p.git = lambda path, *a, **kw: (ran_in.append(os.path.realpath(path)), real_git(path, *a, **kw))[1]
host = repo("host"); stranger = repo("host/stranger"); trust(host); p.delete(k(host), "host", True)
check("no git command runs in a project that is not trusted", host in ran_in and stranger not in ran_in and os.path.isdir(stranger))
p.git = real_git
left_over = os.path.join(docs, ".x.deleting-1"); elsewhere_ = os.path.join(home, "elsewhere", ".y.deleting-1")
for x in (left_over, elsewhere_): os.makedirs(os.path.join(x, "sub"))
p.save({**p.load(), "doomed": [left_over, elsewhere_]}); p.finish_erasing()
check("a delete cut short is finished, inside Documents only", not os.path.exists(left_over) and os.path.isdir(elsewhere_) and left_over not in p.load()["doomed"])
# looking at the list again costs no new walk
p.look_again(); p.listing(); walks = []; real_walk = os.walk; os.walk = lambda *a, **kw: (walks.append(a), real_walk(*a, **kw))[1]
real_folders_, looks = p.folders, []; p.folders = lambda: (looks.append(1), real_folders_())[1]
for _ in range(20): p.listing()
check("twenty looks at the list walk nothing and check trust once at most", not walks and len(looks) <= 1)
os.walk, p.folders = real_walk, real_folders_
fresh_ = repo("just-trusted"); trust(host, fresh_)
check("trusting a folder shows at once", "just-trusted" in [x["name"] for x in p.listing()["list"] if x["trusted"]])
p.new_project("", "just-made"); check("so does a new project", "just-made" in [x["name"] for x in p.listing()["list"]])

asked_, p.server_refs = [], lambda path, name: asked_.append(path)
outer, inner_ = repo("outer"), repo("outer/inner"); trust(outer, inner_)
check("with no network only one project waits for an answer", p.check_all(outer)[1] and len(asked_) == 1)
p.server_refs = server_has_what_was_pushed
p.find_repos(); p.look_again(); real_walk = os.walk
def walk_and_change(*a): yield from real_walk(*a); p.look_again()
os.walk = walk_and_change; p.find_repos(); os.walk = real_walk
check("a walk that something changed under is not kept", p.found_repos["at"] < 0)

print("failures:", fails)
sys.exit(bool(fails))
