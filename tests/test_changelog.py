"""Run:  python3 -B -u tests/test_changelog.py
The release notes: one file, read the same way for the page and for each GitHub release."""
import os, re, shutil, subprocess, sys, tempfile

root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(root, "tools"))
import changelog as c

fails = 0
def check(name, ok):
    global fails
    print(("ok  " if ok else "FAIL") + " " + name)
    fails += not ok

notes = c.notes()
check("VERSION is a version", re.fullmatch(r"v\d+(\.\d+){0,2}", c.version()) is not None)
check("the newest notes are for this version", notes[0]["v"] == c.version())
check("newest first, each version once", len({n["v"] for n in notes}) == len(notes) and notes[-1]["v"] == "v1")
check("every version says when", all(n["when"] for n in notes))
check("every version has changes", all(n["groups"] and all(items for _, items in n["groups"]) for n in notes))
check("marks come in pairs", all(t.count("`") % 2 == 0 for n in notes for t in n["update"] + [i for _, g in n["groups"] for i in g]))
check("nothing the router could take for the end of the page", "]==]" not in open(os.path.join(root, "CHANGELOG.md")).read())

text = c.release_text(notes[0]["v"])
check("the release says what changed", "## What changed in " + notes[0]["v"] in text and "<!--" not in text)
check("  and how to update", "## How to update" in text)
check("  and keeps the usual parts", "## Needs" in text and "## Install" in text)
check("v1 has nothing to update from", "## How to update" not in c.release_text("v1"))
out = subprocess.run([sys.executable, "-I", os.path.join(root, "tools", "changelog.py"), "v9"], capture_output=True, text=True)
check("a version that is not there stops it", out.returncode != 0 and "v9 is not in CHANGELOG.md" in out.stderr)

# a copy with mistakes in it
work = tempfile.mkdtemp()
for name in ("VERSION", "CHANGELOG.md", ".github/release-notes.md", "tools/changelog.py"):
    os.makedirs(os.path.dirname(os.path.join(work, name)) or work, exist_ok=True)
    shutil.copy(os.path.join(root, name), os.path.join(work, name))
def run_copy(version, log):
    open(os.path.join(work, "VERSION"), "w").write(version)
    open(os.path.join(work, "CHANGELOG.md"), "w").write(log)
    return subprocess.run([sys.executable, "-I", os.path.join(work, "tools", "changelog.py"), "v2"], capture_output=True, text=True)
r = run_copy("v2\n", "## v2\nToday\n\n### New\n- a `b`\n")
check("a plain one reads", r.returncode == 0 and "- a `b`" in r.stdout)
r = run_copy("v3\n", "## v2\nToday\n\n### New\n- a\n")
check("VERSION ahead of the notes stops it", r.returncode != 0 and "VERSION says v3" in r.stderr)
r = run_copy("v2\n", "## v2\nToday\n\n### New\n- a\nstray words\n")
check("a stray line stops it", r.returncode != 0 and "line 6" in r.stderr)
r = run_copy("2\n", "## v2\nToday\n")
check("a VERSION without its v stops it", r.returncode != 0)
shutil.rmtree(work)

print("failures:", fails)
sys.exit(1 if fails else 0)
