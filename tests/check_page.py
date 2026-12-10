#!/usr/bin/env python3
"""Check the page with node: that its script parses, and what it shows when the PC stops answering."""
import os
import subprocess
import sys
import tempfile

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "router")
sys.path.insert(0, ROOT)
import build

program = build.build()
assert "{{" not in program, "a placeholder was left in the router program"
for name in ("PAGE", "CSS", "JS"):
    assert "local %s = [==[" % name in program, name + " is missing"

with open(os.path.join(ROOT, "app.js")) as f:
    script = f.read()


def function(name):
    """One top-level function of the script, as text."""
    start = script.index("async function %s(" % name)
    return script[start:script.index("\n}\n", start) + 3]


# check() on its own, with stand-ins for everything it calls. `answers` are the PC's, newest last.
MISSED = function("check") + """
let pc = { session: true }, epoch = 0, leaving = '', upSince = 0, missed = 0, shown = [];
const waking = () => false, drawSessions = () => {}, cameBack = () => {}, connecting = () => {};
const show = state => shown.push(state), apply = state => { pc = state; shown.push('on'); };
let router = 'up', answers = [];
const askPC = async () => { if (!answers.pop()) throw 0; return { session: true }; };
const askRouter = async () => { if (!router) throw 0; return router; };
const same = (what, got, want) => {
  if (String(got) !== String(want)) { console.error('FAIL', what, got, 'not', want); process.exitCode = 1; }
  else console.log('ok  ', what);
};
(async () => {
  await check(); await check();
  same('two missed answers change nothing', shown, []);
  await check();
  same('a third shows it as off', shown, ['off']);
  pc = { session: true }; shown = [];
  await check(); answers = [true]; await check(); await check(); await check();
  same('an answer starts the count again', shown, ['on']);
  shown = []; missed = 0; router = 'down'; await check();
  same('off at once when the router cannot see it', shown, ['off']);
  pc = { session: true }; shown = []; router = null; await check();
  same('offline when the router does not answer', shown, ['offline']);
  pc = { session: true }; shown = []; router = 'up'; leaving = 'sleep'; await check();
  same('off at once after Sleep', shown, ['off']);
  pc = { session: true }; shown = []; leaving = 'restart'; await check();
  same('off at once after Restart', shown, ['off']);
})();
"""

failed = 0
for text, flags in ((script, ["--check"]), (MISSED, [])):
    with tempfile.NamedTemporaryFile("w", suffix=".js") as f:
        f.write(text)
        f.flush()
        failed |= subprocess.run(["node", *flags, f.name]).returncode
sys.exit(failed)
