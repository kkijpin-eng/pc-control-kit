#!/usr/bin/env python3
"""Read CHANGELOG.md, the one place release notes are written.

    python3 tools/changelog.py v1.2     prints that version's GitHub release text

The page gets the same notes when it is built (router/build.py)."""
import os
import re
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")


def read(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as f:
        return f.read()


def version():
    """This version, as in VERSION: v1.2."""
    v = read("VERSION").strip()
    if not re.fullmatch(r"v\d+(\.\d+){0,2}", v):
        sys.exit("VERSION should look like v1.2, not " + repr(v))
    return v


def notes():
    """[{"v", "when", "update": [lines], "groups": [[title, [items]]]}], newest first.
    Text keeps its `code` marks; the page and the release each draw them their own way."""
    out, entry, group = [], None, None
    for n, line in enumerate(read("CHANGELOG.md").splitlines(), 1):
        line = line.rstrip()
        if m := re.fullmatch(r"## (v\d+(?:\.\d+){0,2})", line):
            entry, group = {"v": m[1], "when": "", "update": [], "groups": []}, None
            out.append(entry)
        elif entry is None or not line:
            continue
        elif line.startswith("### "):
            group = [line[4:].strip(), []]
            entry["groups"].append(group)
        elif line.startswith("> "):
            entry["update"].append(line[2:].strip())
        elif line.startswith("- ") and group:
            group[1].append(line[2:].strip())
        elif not entry["when"] and not entry["groups"] and not entry["update"]:
            entry["when"] = line.strip()
        else:
            sys.exit("CHANGELOG.md line %d is not a heading, a > line or a - item: %r" % (n, line))
    if not out:
        sys.exit("CHANGELOG.md has no versions")
    if out[0]["v"] != version():
        sys.exit("CHANGELOG.md starts with %s but VERSION says %s" % (out[0]["v"], version()))
    return out


def release_text(v):
    """The GitHub release text for version v: what changed, how to update, then the usual parts."""
    entry = next((e for e in notes() if e["v"] == v), None)
    if not entry:
        sys.exit(v + " is not in CHANGELOG.md")
    parts = ["## What changed in " + v]
    for title, items in entry["groups"]:
        parts.append("\n### " + title)
        parts += ["- " + i for i in items]
    if entry["update"]:
        parts.append("\n## How to update")
        parts.append("\n".join(entry["update"]))
    return read(".github/release-notes.md").replace("<!-- what changed -->", "\n".join(parts))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.stdout.write(release_text(sys.argv[1]))
