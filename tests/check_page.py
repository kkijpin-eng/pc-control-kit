#!/usr/bin/env python3
"""Check the page with node: that its script parses, and what it shows when the PC stops answering."""
import json
import os
import re
import subprocess
import sys
import tempfile

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "router")
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "..", "files"))
import build
import models

program = build.build()
assert "{{" not in program, "a placeholder was left in the router program"
for name in ("PAGE", "CSS", "JS"):
    assert "local %s = [==[" % name in program, name + " is missing"

assert '"key":"fable","label":"Fable 5.2"' in program, "the model list is not in the page"
# the script as the page gets it, with the model list in
script = build.filled(build.read("app.js"))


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

# RustDesk and SSH live in the connect card, which is put away while the PC is not on.
for state in ("off", "waking", "checking", "offline"):
    assert "[data-state=%s] #connect" % state in css, "the ways in would show while the PC is " + state

# #rd and #ssh are the two things inside the connect card, so the rule above puts both away.
page = build.read("page.html")
connect = page[page.index('<section id="connect"'):]
connect = connect[:connect.index("</section>")]
for name in ("rd", "ssh"):
    assert 'id="%s"' % name in connect, "#%s is not inside #connect, so it would show while the PC is not on" % name

# The marker that hides Turn on, with the real functions that set and clear it.
RESTART = script[script.index("const RESTART_LIMIT"):script.index("let reloadPage")]
RESTART = """
let now = 1000000, pc = {}, epoch = 0, leaving = '', leftAt = 0, goneWhy = '', upSince = 0, missed = 0, wakingUntil = 0,
    rdId = '', router = 'up', panel = false, hidden = false;
Date.now = () => now;
const kept = {};
const sessionStorage = { getItem: k => kept[k] || null, setItem: (k, v) => kept[k] = v, removeItem: k => delete kept[k] };
const waking = () => false, drawSessions = () => {}, cameBack = () => {}, connecting = () => {}, say = () => {},
    heardSsh = () => {}, stopWaking = () => {}, drawId = () => {}, show = () => hidden = restarting(),
    askCatalogue = () => {}, showUpdated = () => {};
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

# The SSH card: what it takes from the PC, what it shows and what Copy hands over.
SSH = """
const kept = {}, copied = [], els = {};
const localStorage = { getItem: k => kept[k] || null, setItem: (k, v) => kept[k] = v };
const $ = id => els[id] || (els[id] = { hidden: false, textContent: '', setAttribute: () => {} });
const copy = (button, text) => copied.push(text);
""" + script[script.index("// How to SSH in."):script.index("// End of the SSH card.")] + """
const same = (what, got, want) => {
  if (got !== want) { console.error('FAIL', what, got, 'not', want); process.exitCode = 1; }
  else console.log('ok  ', what);
};
const tap = (id, row) => $('ssh').onclick({ target: { closest: () => ({ id, parentElement: { querySelector: () => ({ textContent: row }) } }) } });
same('no SSH card until the PC says how', $('ssh').hidden, true);
heardSsh(undefined);
same('older PC software changes nothing', $('ssh').hidden, true);
heardSsh('me@100.64.1.2');
same('then it shows', $('ssh').hidden, false);
same('hidden until asked', $('ssh-cmd').textContent, 'ssh **@***.**.*.*');
tap('ssh-copy');
same('Copy gives the real command anyway', copied.pop(), 'ssh me@100.64.1.2');
tap('', 'who');
same("a row's Copy gives its own command", copied.pop(), 'who');
$('ssh-show').onclick();
same('Show shows it', $('ssh-cmd').textContent, 'ssh me@100.64.1.2');
same('and that is remembered', kept['ssh-command'], 'shown');
for (const bad of ['me@100.64.1.2; rm -rf ~', '-oProxyCommand=x@100.64.1.2', 'me@host', 7, null]) heardSsh(bad);
same('anything but a plain name and address is refused', $('ssh-cmd').textContent, 'ssh me@100.64.1.2');
heardSsh('');
same('no SSH server any more: the card goes', $('ssh').hidden, true);
"""

# What the big word says, for every state the page can be in.
HEADLINE = script[script.index("const GONE ="):script.index("let wakingUntil")] + function("headline") + """
let pc = {}, restartingNow = false;
const restarting = () => restartingNow;
const same = (what, got, want) => {
  if (JSON.stringify(got) !== JSON.stringify(want)) { console.error('FAIL', what, got, 'not', want); process.exitCode = 1; }
  else console.log('ok  ', what);
};
same('off', headline('off'), ['Off', 'Asleep or shut down']);
goneWhy = 'sleep'; same('off after Sleep', headline('off'), ['Sleeping', 'Turn on to wake it']);
goneWhy = 'shutdown'; same('off after Shut down', headline('off'), ['Shut down', 'Turn on to start it']);
goneWhy = 'restart'; same('a restart no longer counted is just off', headline('off'), ['Off', 'Asleep or shut down']);
restartingNow = true; same('off while restarting', headline('off'), ['Restarting', 'This can take a minute']);
same('waking while restarting', headline('waking'), ['Restarting', 'This can take a minute']);
restartingNow = false; goneWhy = '';
same('waking', headline('waking'), ['Waking', 'This can take a minute']);
same('checking', headline('checking'), ['\u2026', 'Checking']);
same('offline', headline('offline'), ['Offline', 'Router not reachable']);
pc = { login: true }; same('on at the login screen', headline('on'), ['Ready to log in', '']);
pc = {}; same('on without a login screen', headline('on'), ['On', 'Desktop not ready']);
pc = { session: true }; same('session', headline('session'), ['On', 'Ready']);
pc = { session: true, screen_off: true }; same('screen off', headline('dark'), ['Screen off', 'PC is still working']);
pc = { session: true, locked: true }; same('locked', headline('session'), ['Locked', 'Ready']);
pc = { session: true, locked: true, screen_off: true }; same('locked beats screen off', headline('dark'), ['Locked', 'Screen is off']);
pc = { session: true }; leaving = 'sleep'; leftAt = Date.now();
same('going to sleep', headline('session'), ['Going to sleep', 'Just a moment']);
leaving = 'restart'; same('restarting', headline('session'), ['Restarting', 'Just a moment']);
leftAt = Date.now() - 61000; same('only for a minute', headline('session'), ['On', 'Ready']);
"""

# Which device this is, for the offline screen.
DEVICE = function("detectDevice") + """
let navigator = {};
const same = (what, got, want) => {
  if (got !== want) { console.error('FAIL', what, got, 'not', want); process.exitCode = 1; }
  else console.log('ok  ', what);
};
const is = (what, want, ua, more = {}) => { navigator = { userAgent: ua, maxTouchPoints: 0, ...more }; same(what, detectDevice(), want); };
is('an iPhone is a phone', 'phone', 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 Safari/604.1');
is('an Android phone is a phone', 'phone', 'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36');
is('an Android tablet is a tablet', 'tablet', 'Mozilla/5.0 (Linux; Android 14; SM-X900) AppleWebKit/537.36 Chrome/120 Safari/537.36');
is('an iPad is a tablet', 'tablet', 'Mozilla/5.0 (iPad; CPU OS 17_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 Safari/604.1');
is('an iPad that says Macintosh is a tablet', 'tablet', 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Safari/605.1.15', { maxTouchPoints: 5 });
is('a Mac is a computer', 'computer', 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Safari/605.1.15');
is('Linux is a computer', 'computer', 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36');
is('a browser that says it is mobile is a phone', 'phone', 'Mozilla/5.0 (X11; Linux x86_64) Chrome/120', { userAgentData: { mobile: true } });
"""

# The token figures: the largest unit that fits, up to three figures.
MILLION = function("million") + """
const same = (what, got, want) => {
  if (got !== want) { console.error('FAIL', what, got, 'not', want); process.exitCode = 1; }
  else console.log('ok  ', what);
};
for (const [n, want] of [[0, '0'], [950, '950'], [999, '999'], [1000, '1K'], [1234, '1.2K'], [12345, '12K'], [999499, '999K'],
    [999999, '1M'], [3400000, '3.4M'], [9950000, '10M'], [123456789, '123M'], [3e9, '3B'], [1.2e12, '1.2T'], [-1500, '\u22121.5K']])
  same('million(' + n + ')', million(n), want);
"""


# The options: the models and the rules for what a session is opened or changed with. The node script says
# what path each combination would send; the PC's own pattern says whether it would let that path through.
OPTIONS = script[script.index("// ---- The models and the options ----"):script.index("// End of the options logic.")]
OPTIONS = """
let pc = {};
const defaults = { model: 'sonnet', advisor: 'opus', remote: 'on', effort: 'default', ultra: false };
""" + OPTIONS + """
const failed = [];
const same = (what, got, want) => {
  if (JSON.stringify(got) !== JSON.stringify(want)) { console.error('FAIL', what, JSON.stringify(got), 'not', JSON.stringify(want)); process.exitCode = 1; failed.push(what); }
  else console.error('ok  ', what);
};
const FLAGS = {
  'a PC that knows nothing of efforts': {},
  'a PC with efforts': { efforts: true },
  'a PC with Ultracode at Extra only': { efforts: true, ultracode: true },
  'a PC with everything': { efforts: true, ultracode: true, ultracode_any_effort: true, catalogue: true, models: true, names: true, no_effort: ['haiku-4-5'] }
};
// every combination, for every flag set
const paths = [];
for (const [flags, set] of Object.entries(FLAGS)) {
  pc = set;
  const keys = [...Object.keys(MODELS), 'claude-opus-6', 'claude-sonnet-6-1', 'claude-fable-6-20260101', ...Object.keys(RETIRED)];
  for (const model of keys) for (const [advisor] of ADVISORS) for (const remote of ['on', 'off'])
    for (const effort of ['default', ...EFFORTS.map(e => e[0]), 'bogus']) for (const ultra of [false, true])
      paths.push({ flags, o: { model, advisor, remote, effort, ultra }, path: optionPath({ model, advisor, remote, effort, ultra }) });
}
// and again with Opus 4.6 retired: its name must never be sent, nor its ID typed
const retiredList = JSON.parse(JSON.stringify(CATALOGUE));
retiredList.models.find(m => m.key === 'opus-4-6').retired = true;
const keep = CATALOGUE;
useCatalogue(retiredList);
const retiredPaths = [];
for (const [flags, set] of Object.entries(FLAGS)) {
  pc = set;
  for (const model of ['opus-4-6', 'opus', 'claude-opus-4-6', 'claude-opus-6', 'sonnet'])
    for (const effort of ['default', 'high', 'xhigh']) for (const ultra of [false, true]) {
      const o = { model, advisor: 'opus', remote: 'on', effort, ultra };
      retiredPaths.push({ flags, o, path: optionPath(o) });
    }
}
useCatalogue(keep);
console.log(JSON.stringify({ paths, retiredPaths }));

const go = (flags, o) => { pc = FLAGS[flags]; return optionPath({ model: 'sonnet', advisor: 'opus', remote: 'on', effort: 'default', ultra: false, ...o }); };
const all = 'a PC with everything', old = 'a PC with Ultracode at Extra only', none = 'a PC that knows nothing of efforts';
same('nothing of efforts: nothing after remote', go(none, { effort: 'high', ultra: true }), 'sonnet/opus/on');
same('an effort alone', go('a PC with efforts', { effort: 'max' }), 'sonnet/opus/on/max');
same('default is said outright', go(all, {}), 'sonnet/opus/on/default');
same('Ultracode follows the effort, at any level', go(all, { effort: 'high', ultra: true }), 'sonnet/opus/on/high/ultracode');
same('Ultracode at the default level', go(all, { ultra: true }), 'sonnet/opus/on/default/ultracode');
same('Ultracode at Low', go(all, { effort: 'low', ultra: true }), 'sonnet/opus/on/low/ultracode');
same('older PC: Ultracode is at Extra', go(old, { effort: 'low', ultra: true }), 'sonnet/opus/on/xhigh/ultracode');
same('a PC with efforts only: no Ultracode', go('a PC with efforts', { effort: 'high', ultra: true }), 'sonnet/opus/on/high');
same('Ultracode off is not sent', go(all, { effort: 'high' }), 'sonnet/opus/on/high');
same('Opus 4.6 has no Ultracode', go(all, { model: 'opus-4-6', effort: 'high', ultra: true }), 'opus-4-6/opus/on/high');
same('Haiku 4.5 has none either', go(all, { model: 'haiku-4-5', ultra: true }), 'haiku-4-5/opus/on/default');
same('Opus 4.6 has no Extra', go(all, { model: 'opus-4-6', effort: 'xhigh' }), 'opus-4-6/opus/on/high');
same('a typed ID goes as it is when the PC takes them', go(all, { model: 'claude-opus-6', effort: 'high', ultra: true }), 'claude-opus-6/opus/on/high/ultracode');
same('and not when it does not', go('a PC with efforts', { model: 'claude-opus-6' }), 'sonnet/opus/on/default');
same('an advisor and Remote off', go(all, { advisor: 'fable', remote: 'off' }), 'sonnet/fable/off/default');
same('an effort that is not one is the default', go(all, { effort: 'ultracode' }), 'sonnet/opus/on/default');

// typed IDs
pc = FLAGS[all];
same('a typed ID is lower-cased', typedModel('  Claude-Opus-6 '), { id: 'claude-opus-6' });
same('a typed ID with a number', typedModel('claude-sonnet-6-1'), { id: 'claude-sonnet-6-1' });
same('one the list has is its own key', typedModel('claude-opus-4-8'), { key: 'opus-4-8' });
same('[1m] is not taken', typedModel('claude-opus-6[1m]'), { error: ID_HELP });
same('a word is not an ID', typedModel('opus'), { error: ID_HELP });
same('a long one is not an ID', typedModel('claude-a-b-c-d-e-f'), { error: ID_HELP });
same('no spaces', typedModel('claude-opus 6'), { error: ID_HELP });
same('an ID from a name', idFromName('Opus 6.1'), 'claude-opus-6-1');
same('a name that is not one', idFromName('Something odd'), '');

// what was saved, made right for today's list
const saved = o => { const d = savedOptions(o); delete d.from; return d; };
const fresh = { model: 'sonnet', advisor: 'opus', remote: 'on', effort: 'default', ultra: false };
same('nothing saved', saved(null), fresh);
same('not an object', saved('x'), fresh);
same('what was saved is kept', saved({ model: 'fable', advisor: 'off', remote: 'off', effort: 'max' }), { model: 'fable', advisor: 'off', remote: 'off', effort: 'max', ultra: false });
same('Ultracode as an effort is Extra with Ultracode on', saved({ model: 'opus', advisor: 'opus', remote: 'on', effort: 'ultracode' }), { model: 'opus', advisor: 'opus', remote: 'on', effort: 'xhigh', ultra: true });
same('the switch is kept', saved({ effort: 'low', ultra: true }), { ...fresh, effort: 'low', ultra: true });
same('a typed ID is kept', saved({ model: 'claude-opus-6' }).model, 'claude-opus-6');
same('a typed ID of the list is its key', saved({ model: 'claude-opus-4-8' }).model, 'opus-4-8');
same('[1m] is not kept', saved({ model: 'claude-opus-6[1m]' }).model, 'sonnet');
same('a name the list does not have is not kept', saved({ model: 'opus-9' }).model, 'sonnet');
same('a name that is not one', saved({ model: { a: 1 }, advisor: 7, remote: true, effort: 'huge', ultra: 'yes' }), fresh);
same('"constructor" is not a model', saved({ model: 'constructor', advisor: 'toString' }), fresh);
// a retired model moves to the main one of its family, and says which
const lineup = JSON.parse(JSON.stringify(CATALOGUE));
lineup.models.find(m => m.key === 'opus-4-6').retired = true;
const before = CATALOGUE;
useCatalogue(lineup);
{
  const m = savedOptions({ model: 'opus-4-6', advisor: 'opus', remote: 'on', effort: 'high' });
  same('a retired model becomes the main one of its family', [m.model, m.from], ['opus', 'Opus 4.6']);
  pc = FLAGS[all];
  same('a retired model is never sent', optionPath({ model: 'opus-4-6', advisor: 'opus', remote: 'on', effort: 'high', ultra: false }), 'opus/opus/on/high');
  same('not typed either', typedModel('claude-opus-4-6'), { error: 'Opus 4.6 has been retired and cannot be started.' });
  same('retired models stay named', nameOf('opus-4-6'), 'Opus 4.6');
  same('and are not on offer', 'opus-4-6' in MODELS, false);
}
// a model that is only in the PC's newer list: not known until it is asked for, then kept
const newer = JSON.parse(JSON.stringify(before));
newer.models.push({ key: 'opus-6', label: 'Opus 6', main: false, default_effort: 'high' });
useCatalogue(before);
same('before the PC list: not known', saved({ model: 'opus-6' }).model, 'sonnet');
useCatalogue(newer);
same('after it: kept', saved({ model: 'opus-6' }).model, 'opus-6');
useCatalogue(before);

// a session's own options, and what the sheet says about them
pc = FLAGS[all];
const sess = { pid: 1, name: 'x', model: 'Sonnet 5.5', model_key: 'sonnet', effort_key: 'medium', ultracode: false, advisor: 'Opus 5.5', advisor_key: 'opus', remote: true, live: true, advisor_locked: false };
same('options of a session', optionsOf(sess), { model: 'sonnet', advisor: 'opus', remote: 'on', effort: 'medium', ultra: false });
same('a session on a model the list lacks has the ID its name suggests', optionsOf({ ...sess, model: 'Opus 6', model_key: null }).model, 'claude-opus-6');
pc = FLAGS[none];
same('but not where the PC takes no IDs', optionsOf({ ...sess, model: 'Opus 6', model_key: null }).model, '');
same('a session that says nothing of its model gets the saved one', optionsOf({ pid: 2, name: 'y', phone: true }).model, 'sonnet');
pc = FLAGS[all];
const was = optionsOf(sess), now = o => actionFor(sess, was, { ...was, ...o });
same('New says Open', actionFor(null, was, was), ['Open', 'Used by New from now on.']);
same('nothing changed', now({}), ['Update', 'Applied while it runs.']);
same('another model costs', now({ model: 'opus' }), ['Update', 'Applied while it runs. The next reply uses more tokens.']);
same('so does Ultracode', now({ ultra: true }), ['Update', 'Applied while it runs. The next reply uses more tokens.']);
same('the default level is the level it stands for', actionFor(sess, { ...was, effort: 'default' }, { ...was, effort: 'medium' }), ['Update', 'Applied while it runs.']);
same('Remote off reopens', now({ remote: 'off' }), ['Reopen', 'Turning Remote Control off reopens it.']);
same('an advisor on a session that started without one reopens', actionFor({ ...sess, advisor_locked: true }, { ...was, advisor: 'off' }, { ...was, advisor: 'opus' }), ['Reopen', 'It started with the advisor off, so turning it on reopens it.']);
same('one that cannot be changed in place', actionFor({ ...sess, live: false }, was, was), ['Reopen', 'This one can only be reopened. It has to be idle.']);
useCatalogue(lineup);
same('a retired model is not sent unchanged', actionFor(sess, { ...was, model: 'opus-4-6' }, { ...was, model: 'opus-4-6' })[1], 'Pick another model first. This one has been retired.');
useCatalogue(before);
same('a model the page cannot name is not guessed', actionFor(sess, { ...was, model: '' }, { ...was, model: '' })[1], 'Pick a model first.');
"""

# ask(): with `strict`, an error answer or one without the figures throws, so the stats keep their old figures and try again.
ASK = function("ask") + """
let reply = null;
const post = async () => reply;
const same = (what, got, want) => {
  if (got !== want) { console.error('FAIL', what, got, 'not', want); process.exitCode = 1; }
  else console.log('ok  ', what);
};
const throws = async f => { try { await f(); return false; } catch (e) { return true; } };
(async () => {
  reply = { ok: true, status: 200, json: async () => ({ info: { a: 1 } }) };
  same('an answer with figures is returned', (await ask('stats', true)).a, 1);
  reply = { ok: false, status: 500, json: async () => ({ ok: false }) };
  same('an error answer is a failure when strict', await throws(() => ask('stats', true)), true);
  same('and nothing when not (the model list keeps its own rules)', await ask('models'), undefined);
  reply = { ok: true, status: 200, json: async () => ({ ok: true }) };
  same('an answer without figures is a failure when strict', await throws(() => ask('stats', true)), true);
})();
"""

# Updates: the card is in the page and placed by arrange(), and every update action the page sends is one the PC takes.
assert '<section id="updcard" class="card" hidden aria-live="polite"></section>' in page[page.index('<div id="stash"'):], \
    "the update card is not in the stash"
assert "p1.append(updcard, quick, usage, connect)" in function("arrange") and "p2.append(updcard, connect, usage, projects)" in function("arrange"), \
    "arrange() does not place the update card"
panel_py = open(os.path.join(ROOT, "..", "files", "panel.py")).read()
for path in ('"/api/update-check"', '"/api/update-install"', 'update-mode/(auto|tap)', '/api/device-remove/'):
    assert path in panel_py, "the PC no longer takes " + path
UPD_CODE = script[script.index("// ---- Updates, from the project's GitHub releases ----"):]
UPD_CODE = UPD_CODE[:UPD_CODE.index("\n// Look again now and then")]
for sent in ("post(path, undefined, 20000)", "updAction('update-install')", "updAction('update-check')", "updAction('update-mode/' + v)",
             "post('device-remove/' + encodeURIComponent(name)"):
    assert sent in UPD_CODE, "the page no longer sends " + sent
assert "{ value: 'auto'" in UPD_CODE and "{ value: 'tap'" in UPD_CODE, "the modes the page sends are not the PC's"
assert "style:" not in UPD_CODE and "setAttribute('style'" not in UPD_CODE, "the update code sets a style attribute, which the CSP drops"
assert "update.sh" not in function("versionLine").split("else if (pc.updates)")[1].split("else {")[0], \
    "a PC with updates is still told to run ./update.sh"

UPDATES = function("newer") + function("since") + function("versionLine") + \
    UPD_CODE[UPD_CODE.index("const UPD_BUSY"):UPD_CODE.index("let upd = null")] + function("updWhich") + \
    UPD_CODE[UPD_CODE.index("const updRetry"):UPD_CODE.index("\n", UPD_CODE.index("const updRetry"))] + """
const VERSION = 'v1.2';
let pc = { version: 'v1.2', updates: true, session: true }, upd = null, updDismissed = '';
let now = 1800000000 * 1000;
Date.now = () => now;
const el = (tag, words) => { const box = { text: words || '', append: (...k) => { box.text += k.map(x => typeof x === 'string' ? x : x.text).join(''); return box; } }; return box; };
const same = (what, got, want) => {
  if (got !== want) { console.error('FAIL', what, JSON.stringify(got), 'not', JSON.stringify(want)); process.exitCode = 1; }
  else console.log('ok  ', what);
};
const base = { current: 'v1.2', latest: 'v1.2', available: false, status: 'idle', failed_version: null, failed_at: 0, interrupted: false, mode: 'auto' };
upd = base; same('up to date: no card', updWhich(), '');
upd = { ...base, latest: 'v1.3', available: true }; same('a newer version: available', updWhich(), 'available');
upd = { ...base, latest: 'v1.2', available: true }; same('not newer than what the PC has: no card', updWhich(), '');
upd = { ...base, latest: 'v1.3', available: true, status: 'checking' }; same('a look is not an update', updWhich(), 'available');
for (const st of ['downloading', 'verifying', 'installing', 'router', 'starting'])
  { upd = { ...base, latest: 'v1.3', available: true, status: st }; same(st + ': updating', updWhich(), 'updating'); }
upd = { ...base, latest: 'v1.3', available: true, status: 'failed', failed_version: 'v1.3', failed_at: 5 };
same('a failed install: failed', updWhich(), 'failed');
same('and it is offered again only as Try again', updRetry(), true);
updDismissed = '5'; same('after Not now: no card, and not called ready', updWhich(), '');
same('still offered in Updates', updRetry(), true);
upd = { ...base, latest: 'v1.4', available: true, status: 'idle', failed_version: 'v1.3', failed_at: 5 };
same('a newer version than the failed one is ready', updWhich(), 'available');
same('and is not a retry', updRetry(), false);
updDismissed = '';
upd = { ...base, status: 'failed', failed_version: null, error: 'GitHub could not be reached' };
same('a failed look is not a failed update', updWhich(), '');
upd = { ...base, status: 'failed', interrupted: true, failed_at: 9 }; same('an interrupted update shows', updWhich(), 'failed');
upd = null; same('an older PC: nothing', updWhich(), '');
same('just now', since(now / 1000 - 30), 'just now');
same('one minute', since(now / 1000 - 60 * 1.4), 'just now');
same('minutes', since(now / 1000 - 600), '10 minutes ago');
same('an hour, not 61 minutes', since(now / 1000 - 3660), '1 hour ago');
same('hours', since(now / 1000 - 7200), '2 hours ago');
same('a day', since(now / 1000 - 86400 * 1.6), '2 days ago');
pc = { version: 'v1.3', updates: true, session: true }; same('PC ahead, with updates', versionLine().text, 'This page v1.2, the PC v1.3. The page catches up by itself in a few minutes.');
pc = { version: 'v1.1.1', updates: true, session: true }; same('PC behind, with updates', versionLine().text, 'This page v1.2, the PC v1.1.1. They match after the next update.');
pc = { version: 'v1.3', session: true }; same('an older PC is still told to run ./update.sh', versionLine().text, 'This page v1.2, the PC v1.3. Run ./update.sh on the main PC to update this page.');
pc = { version: 'v1.2', updates: true, session: true }; same('same version', versionLine().text, 'PC Control v1.2 on the PC and this page.');
"""

failed = 0
for text, flags in ((script, ["--check"]), (MISSED, []), (RESTART, []), (SSH, []), (HEADLINE, []), (DEVICE, []), (MILLION, []), (ASK, []), (UPDATES, [])):
    with tempfile.NamedTemporaryFile("w", suffix=".js") as f:
        f.write(text)
        f.flush()
        failed |= subprocess.run(["node", *flags, f.name]).returncode


# The paths the options build, against what the PC lets through (files/models.py options_pattern, as panel.py uses it).
with tempfile.NamedTemporaryFile("w", suffix=".js") as f:
    f.write(OPTIONS)
    f.flush()
    run = subprocess.run(["node", f.name], capture_output=True, text=True)
sys.stderr.write("".join(line + "\n" for line in run.stderr.splitlines() if not line.startswith("ok  ")))
if run.returncode:
    sys.exit(1)
for line in run.stderr.splitlines():
    if line.startswith("ok  "):
        print(line)
combos = json.loads(run.stdout)
retired_combos = combos["retiredPaths"]
combos = combos["paths"]
new_pattern = re.compile("/api/claude-code" + models.options_pattern("/"))
change_pattern = re.compile("/api/(claude-code-set|claude-code-update)/[0-9]{1,7}" + models.options_pattern("/"))
bad = [c for c in combos if not new_pattern.fullmatch("/api/claude-code/" + c["path"]) or not change_pattern.fullmatch("/api/claude-code-update/12345/" + c["path"])]
for c in bad:
    print("FAIL", c["flags"], c["o"], c["path"])
print("ok   %d option paths, each accepted by the PC's pattern" % len(combos) if not bad else "FAIL %d of %d option paths refused" % (len(bad), len(combos)))
failed |= 1 if bad else 0
# with Opus 4.6 retired the PC turns its name and its ID away, so the page must send neither
models.RETIRED["opus-4-6"] = models.MODELS.pop("opus-4-6")
try:
    gone = re.compile("/api/claude-code" + models.options_pattern("/"))
    assert not gone.fullmatch("/api/claude-code/opus-4-6/opus/on"), "the PC would still take a retired name"
    assert not gone.fullmatch("/api/claude-code/claude-opus-4-6/opus/on"), "the PC would still take a retired ID"
    refused = [c for c in retired_combos if not gone.fullmatch("/api/claude-code/" + c["path"])]
    for c in refused:
        print("FAIL", c["flags"], c["o"], c["path"])
    print("ok   %d paths with a retired model, none refused" % len(retired_combos) if not refused else "FAIL retired model paths refused")
    failed |= 1 if refused else 0
finally:
    models.MODELS["opus-4-6"] = models.RETIRED.pop("opus-4-6")
for refused in ("sonnet/opus/on/ultracode", "claude-opus-6[1m]/opus/on", "sonnet/opus/on/default/ultracode/x", "opus-9/opus/on", "sonnet/opus/maybe"):
    assert not new_pattern.fullmatch("/api/claude-code/" + refused), "the PC would take " + refused
print("ok   and the pattern refuses what the page must not send")
sys.exit(failed)
