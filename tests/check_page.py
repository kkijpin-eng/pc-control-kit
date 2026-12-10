#!/usr/bin/env python3
"""Take the page's script out of the router program and have node check that it parses."""
import os
import re
import subprocess
import sys
import tempfile

with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "router", "pc-wake.lua")) as f:
    source = f.read()


def block(name):
    start = source.index("local %s = [==[" % name) + len("local %s = [==[" % name)
    text = source[start:source.index("\nlocal ", start)].rstrip().removesuffix("]==]")
    return re.sub(r"\]==\] \.\. [A-Z_]+ \.\. \[==\[", "placeholder", text)


for name in ("PAGE", "CSS", "JS"):
    assert "]==]" not in block(name), name + " ends early"
with tempfile.NamedTemporaryFile("w", suffix=".js") as f:
    f.write(block("JS"))
    f.flush()
    sys.exit(subprocess.run(["node", "--check", f.name]).returncode)
