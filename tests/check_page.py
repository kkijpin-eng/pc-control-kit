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
    start = script.index("function %s(" % name)
    if script[:start].endswith("async "):
        start -= len("async ")
    return script[start:script.index("\n}\n", start) + 3]


# check() on its own, with stand-ins for everything it calls. `answers` are the PC's, newest last.
MISSED = function("check") + """
let pc = { session: true }, epoch = 0, leaving = '', upSince = 0, missed = 0, shown = [];
const waking = () => false, drawSessions = () => {}, cameBack = () => {}, connecting = () => {};
const show = state => shown.push(state), apply = state => { pc = state; shown.push('on'); };
let router = 'up', answers = [], restart = null;
const keepRestart = () => {};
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

css = program[program.index("local CSS"):program.index("local JS")]
assert css.index("#wake{display:flex}") < css.index("[data-restarting] #wake{display:none}"), \
    "Turn on would show during a restart"

# The marker that hides Turn on, with the real functions that set and clear it.
RESTART = script[script.index("const RESTART_LIMIT"):script.index("let reloadPage")]
RESTART = """
let now = 1000000, pc = {}, epoch = 0, leaving = '', leftAt = 0, goneWhy = '', upSince = 0, missed = 0, wakingUntil = 0,
    rdId = '', router = 'up', panel = false, hidden = false;
Date.now = () => now;
const kept = {};
const sessionStorage = { getItem: k => kept[k] || null, setItem: (k, v) => kept[k] = v, removeItem: k => delete kept[k] };
const waking = () => false, drawSessions = () => {}, cameBack = () => {}, connecting = () => {}, say = () => {},
    stopWaking = () => {}, drawId = () => {}, show = () => hidden = restarting();
const askPC = async () => { if (!panel) throw 0; return { session: true }; };
const document = { body: { dataset: {} } }, POST = {};
const timed = async () => ({ ok: true, text: async () => router });
""" + RESTART + "".join(function(n) for n in ("left", "apply", "askRouter", "check")) + """
const same = (what, got, want) => {
  if (got !== want) { console.error('FAIL', what, got, 'not', want); process.exitCode = 1; }
  else console.log('ok  ', what);
};
const after = async (seconds, say, up) => { now += seconds * 1000; router = say; panel = up; await check(); };
(async () => {
  await after(0, 'up', true);
  left('restart');
  same('Restart hides Turn on', hidden, true);
  await after(5, 'up restart', true);
  same('still hidden while the PC is on its way down', hidden, true);
  await after(5, 'down restart', false);
  await after(30, 'up', false);
  same('still hidden once the network is back but the PC is not', hidden, true);
  same('and across a reload', JSON.parse(kept.restarting).away, true);
  await after(20, 'up', true);
  same('the answer ends it', restart, null);
  await after(300, 'down restart', false);
  same('a restart made elsewhere hides it too', hidden, true);
  await after(179, 'down restart', false);
  same('hidden up to the limit', hidden, true);
  await after(2, 'down restart', false);
  same('offered again when the PC does not come back', hidden, false);
  await after(5, 'down', false);
  await after(5, 'down restart', false);
  same('the next restart is noticed', hidden, true);
  await after(5, 'down shutdown', false);
  same('a shut down since then offers it', hidden, false);
  panel = true; pc = {}; await check();
  left('shutdown'); same('Shut down offers it', hidden, false);
  left('sleep'); same('Sleep offers it', hidden, false);
  left('restart'); await after(61, 'up', true);
  same('a restart that never happened is forgotten', restart, null);
})();
"""

failed = 0
for text, flags in ((script, ["--check"]), (MISSED, []), (RESTART, [])):
    with tempfile.NamedTemporaryFile("w", suffix=".js") as f:
        f.write(text)
        f.flush()
        failed |= subprocess.run(["node", *flags, f.name]).returncode
sys.exit(failed)
