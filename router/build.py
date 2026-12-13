#!/usr/bin/env python3
"""Put the page's files into the router program and print the result: one file, as the router runs it.

In pc-wake.lua, {{include app.js}} stands for that file. In the page's files, {{NAME}} stands for
the Lua variable of that name, which is filled in on the router. {{models}} stands for the list of
Claude models the PC offers, from files/models.json, so the page and the PC share the one list;
{{version}} and {{notes}} for this version and the release notes, from VERSION and CHANGELOG.md."""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "files"))
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import changelog  # noqa: E402
import models  # noqa: E402


def data():
    """What the page is built with, as JSON."""
    return {name: json.dumps(value, separators=(",", ":"), ensure_ascii=False) for name, value in
            (("models", models.for_page()), ("version", changelog.version()), ("notes", changelog.notes()))}


def filled(text):
    """A page file with the {{models}}, {{version}} and {{notes}} in."""
    found = data()
    return re.sub(r"\{\{([a-z]+)\}\}", lambda m: found[m[1]], text)


def read(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as f:
        return f.read()


def included(match):
    text = filled(read(match[1]))
    if "]==]" in text:
        sys.exit(match[1] + " contains ]==], which would end the Lua string early")
    return re.sub(r"\{\{([A-Z_]+)\}\}", r"]==] .. \1 .. [==[", text)


def build():
    """The router program. The same bytes wherever and whenever it is built: what differs between routers is read from
    /etc/pc-wake/site.lua when it runs. {{version}} is filled in before the files are included, so only the program's
    own text is looked at for it."""
    return re.sub(r"\{\{include ([a-z.]+)\}\}", included, filled(read("pc-wake.lua")))


if __name__ == "__main__":
    sys.stdout.write(build())
