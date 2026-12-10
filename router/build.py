#!/usr/bin/env python3
"""Put the page's files into the router program and print the result: one file, as the router runs it.

In pc-wake.lua, {{include app.js}} stands for that file. In the page's files, {{NAME}} stands for
the Lua variable of that name, which is filled in on the router."""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def read(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as f:
        return f.read()


def included(match):
    text = read(match[1])
    if "]==]" in text:
        sys.exit(match[1] + " contains ]==], which would end the Lua string early")
    return re.sub(r"\{\{([A-Z_]+)\}\}", r"]==] .. \1 .. [==[", text)


def build():
    return re.sub(r"\{\{include ([a-z.]+)\}\}", included, read("pc-wake.lua"))


if __name__ == "__main__":
    sys.stdout.write(build())
