#!/usr/bin/env python3
"""Run:  python3 -B tests/test_workflows.py
The release's safety rests on how .github/workflows/release.yml is laid out: where the signing key can be read, which job can
write to the repository, and that every action is a fixed commit. Nothing here runs a workflow; it reads the two files as text
(no YAML library) and holds them to those rules, so a later edit that loosens one fails here."""
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
fails = 0


def check(name, ok):
    global fails
    fails += not ok
    print("ok  " if ok else "FAIL", name)


def text_of(name):
    with open(os.path.join(ROOT, ".github", "workflows", name)) as f:
        return f.read()


def jobs_of(text):
    """{job name: its lines}, for the jobs: block (jobs are the keys indented by two spaces)."""
    lines = text.split("\n")
    start = lines.index("jobs:") + 1
    found, name = {}, None
    for line in lines[start:]:
        m = re.match(r"^  ([A-Za-z0-9_-]+):\s*(#.*)?$", line)
        if m:
            name = m.group(1)
            found[name] = []
        elif name:
            found[name].append(line)
    return found


def steps_of(lines):
    """The job's steps, each as one string: a step starts at a line that begins with '      - '."""
    steps, now = [], None
    for line in lines:
        if line.startswith("      - "):
            now = [line]
            steps.append(now)
        elif now is not None:
            now.append(line)
    return ["\n".join(s) for s in steps]


release, ci = text_of("release.yml"), text_of("ci.yml")
jobs = jobs_of(release)
check("the release has the jobs it is built from", set(jobs) == {"version", "checks", "build", "compare", "sign", "publish"})

for name, text in (("release.yml", release), ("ci.yml", ci)):
    uses = re.findall(r"^\s*(?:-\s*)?uses:\s*(\S+)", text, re.M)
    outside = [u for u in uses if not u.startswith("./")]
    check(name + ": every action is a full 40 character commit, not a tag a maintainer could move",
          bool(outside) and all(re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+@[0-9a-f]{40}", u) for u in outside))
    check(name + ": every checkout keeps no credentials in the folder",
          all("persist-credentials: false" in s for j in jobs_of(text).values() for s in steps_of(j) if "actions/checkout@" in s))
check("the workflow-wide permission is read only", re.search(r"^permissions:\n  contents: read\n", release, re.M) is not None)
check("ci.yml uses no secret and writes nothing", "secrets." not in ci and "write" not in ci.replace("workflow_call", ""))

keys = [(job, s) for job, lines in jobs.items() for s in steps_of(lines) if "secrets.RELEASE_KEY" in s]
check("the signing key is named once in the whole release workflow", release.count("secrets.RELEASE_KEY") == 1)
check("... in one step, of the `sign` job", len(keys) == 1 and keys[0][0] == "sign")
step = keys[0][1] if keys else ""
check("... which signs the manifest and nothing else", "tools/sign.py" in step and re.findall(r"sign\.py\s+(\S+)", step) == ['"$RUNNER_TEMP/release/manifest"']
      and "RELEASE_KEY: ${{ secrets.RELEASE_KEY }}" in step and "env:" in step.split("run:")[0])
check("... and the key is not set at job or workflow level (every step of the job would see it)",
      all(len(l) - len(l.lstrip()) >= 10 for l in jobs["sign"] if l.lstrip().startswith("RELEASE_KEY")) and not any("RELEASE_KEY" in l for l in release.split("jobs:")[0].split("\n") if not l.startswith("#")))

writers = [job for job, lines in jobs.items() if any(re.match(r"^\s+contents:\s*write\s*$", l) for l in lines)]
check("only the publish job can write to the repository", writers == ["publish"] and not re.search(r"^\s*[a-z-]+:\s*write\s*$", release.split("jobs:")[0], re.M))
envs = [job for job, lines in jobs.items() if any(l.startswith("    environment:") for l in lines)]
check("only the signing job waits on the `release` environment (the reviewer), and it is that one", envs == ["sign"]
      and any(l.startswith("    environment: release") for l in jobs["sign"]))
check("the publish job has no key and runs no signing", not any("RELEASE_KEY" in l or "sign.py" in l for l in jobs["publish"]))
check("the jobs that build, and the one that publishes, wait for the ones before them",
      "needs: [version, sign]" in "\n".join(jobs["publish"]) and "needs: [version, compare]" in "\n".join(jobs["sign"]))
check("the signing job only signs a commit that is on main", "merge-base --is-ancestor" in release and "origin/main" in release
      and "git fetch" not in release)  # fetch-depth: 0 already has origin/main, and that step has no credentials to fetch again
publish = "\n".join(s for s in steps_of(jobs["publish"]) if "gh release create" in s)
check("gh runs from a folder that is not a checkout, so it is told the repository", "cd \"$RUNNER_TEMP\"" in publish and "GH_REPO: ${{ github.repository }}" in publish)
check("the release is made as a draft and published last", publish.index("--draft ") < publish.index("--draft=false"))
check("typed text (the version) is never put straight into a script", not re.search(r"run:[^\n]*\$\{\{\s*inputs\.", release)
      and "WANTED: ${{ inputs.version || github.ref_name }}" in release)

check("the release is built without the tests' --allow-undated, so a CHANGELOG that is not dated stops it",
      "tools/build_release.py" in release and "allow-undated" not in release and "allow-undated" not in ci)

print("failures:", fails)
sys.exit(bool(fails))
