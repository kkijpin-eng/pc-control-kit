const PC = 'https://' + '{{PC_HOST}}';
const POST = { method: 'POST', headers: { 'X-PC-Control': '1' } };  // what both servers ask of an action
const $ = id => document.getElementById(id);
const BULB = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 18h6M10 21.5h4M8 13a6 6 0 1 1 8 0c-.8.7-1 1.4-1 2H9c0-.6-.2-1.3-1-2Z"/></svg>';
const KEYBOARD = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2" y="6" width="20" height="12" rx="3"/><path d="M6 10h.01M10 10h.01M14 10h.01M18 10h.01M8 14h8"/></svg>';
const tiles = [...document.querySelectorAll('[data-action]')];
const GONE = { sleep: ['Sleeping', 'Turn on to wake it'], shutdown: ['Shut down', 'Turn on to start it'], restart: ['Restarting', 'This can take a minute'] };
const LEAVING = { sleep: 'Going to sleep', shutdown: 'Shutting down', restart: 'Restarting' };
let goneWhy = '', leaving = '', leftAt = 0;

const TEXT = {
  off: ['Off', 'Asleep or shut down'],
  waking: ['Waking', 'This can take a minute'],
  on: ['On', 'Log in to open apps'],
  session: ['On', 'Ready'],
  dark: ['Screen off', 'PC is still working'],
  offline: ['Offline', 'Router not reachable']
};

let wakingUntil = 0,
    armed = null,
    armTimer = 0,
    closing = 0,
    pc = {},
    epoch = 0,
    inflight = null,
    msgTimer = 0;
const gone = new Map();  // sessions just closed: hidden until the PC confirms

const label = (b, main, sub) => {
  b.querySelector('b').textContent = main;
  b.querySelector('small').textContent = sub;
};

const original = new Map(tiles.map(b => [b, [b.querySelector('b').textContent, b.querySelector('small').textContent]]));

// The big word says what the PC is doing right now.
function headline(state) {
  if ((state === 'off' || state === 'waking') && restarting()) return GONE.restart;
  // A restart's own words are only used above: past the limit it is just off.
  if (state === 'off') return (goneWhy !== 'restart' && GONE[goneWhy]) || TEXT.off;
  if (state !== 'on' && state !== 'session' && state !== 'dark') return TEXT[state];
  if (leaving && Date.now() - leftAt < 60000) return [LEAVING[leaving], 'Just a moment'];
  if (state === 'on')
    return pc.login ? ['Login screen', 'Log in to open apps'] : ['On', 'Desktop not ready'];
  if (pc.locked) return ['Locked', pc.screen_off ? 'Screen is off' : 'Ready'];
  if (pc.screen_off) return ['Screen off', 'PC is still working'];
  return ['On', 'Ready'];
}

// Remember a Sleep, Shut down or Restart pressed here, and let the router know.
function left(kind) {
  leaving = goneWhy = kind;
  leftAt = Date.now();
  if (kind === 'restart') startRestart();
  else endRestart();
  show(document.body.dataset.state);
  timed('/power/' + kind, POST).catch(() => {});
}

function show(state) {
  document.body.dataset.state = state;
  // Only offered when the PC says nobody is logged in.
  document.body.toggleAttribute('data-login', state === 'on' && !!pc.login);
  document.body.toggleAttribute('data-restarting', restarting());
  const [title, detail] = headline(state);
  $('title').textContent = title;
  $('detail').textContent = detail;
  $('title').classList.toggle('long', title.length > 11);
  $('wake').disabled = state === 'waking';
  const session = state === 'session' || state === 'dark';
  for (const b of tiles) {
    const ok = b.dataset.needs === 'on' || session;
    b.disabled = !ok;
    if (b === armed) continue;
    let [main, sub] = original.get(b);
    if (b === $('screen')) {
      b.dataset.action = pc.screen_off ? 'screen-on' : 'screen-off';
      b.classList.toggle('active', !!pc.screen_off);
      if (pc.screen_off) sub = 'On';
    }
    if (b === $('lock')) {
      b.classList.toggle('active', !!pc.locked);
      b.dataset.action = pc.locked ? 'unlock' : 'lock';
      if (pc.locked) {
        b.dataset.confirm = 'Tap again to unlock';
        sub = 'Locked';
      } else delete b.dataset.confirm;
    }
    if (b === $('desktop')) {
      const open = !!pc.claude_desktop;
      b.classList.toggle('active', open);
      b.dataset.action = open ? 'claude-desktop-close' : 'claude-desktop';
      if (open) {
        b.dataset.confirm = 'Tap again to close';
        sub = 'Open';
      } else delete b.dataset.confirm;
    }
    label(b, main, ok ? sub : 'Log in first');
  }
  $('new').disabled = !session;
  $('newmore').disabled = !session;
}

function drawUsage() {
  const u = pc.usage, box = $('usage'), bars = $('bars');
  box.hidden = !u;
  bars.textContent = '';
  if (!u) return;
  const clock = { hour: '2-digit', minute: '2-digit' };
  for (const l of u.limits) {
    const row = document.createElement('div'),
        top = document.createElement('div'),
        name = document.createElement('b'),
        value = document.createElement('span'),
        bar = document.createElement('progress');
    const when = new Date(l.resets), soon = when - Date.now() < 864e5;
    row.className = 'bar';
    name.textContent = l.name;
    value.textContent = l.percent + '% \u00b7 resets '
      + (soon
        ? when.toLocaleTimeString([], clock)
        : when.toLocaleDateString([], { month: 'short', day: 'numeric' }));
    bar.max = 100;
    bar.value = l.percent;
    if (l.high) bar.className = 'high';
    top.append(name, value);
    row.append(top, bar);
    bars.append(row);
  }
  const c = u.credits, parts = [], cash = v => v.endsWith(' USD') ? '$' + v.slice(0, -4) : v;
  $('money').hidden = !c;
  if (c) {
    $('left').textContent = c.left ? cash(c.left) : 'Not reported';
    parts.push(c.on ? 'Credits on' : 'Credits off');
    if (c.used) parts.push(cash(c.used) + ' used');
  }
  parts.push(new Date(u.at).toLocaleTimeString([], clock));
  $('credits').textContent = parts.join(' \u00b7 ');
}

// 'Opus 5.5' -> 'opus', so each model has its own colour.
const family = name => (String(name).toLowerCase().match(/sonnet|opus|haiku|fable/) || ['other'])[0];
const DOING = { working: 'Working\u2026', waiting: 'Waiting for you', idle: 'Idle' };

const REVIEW = {
  running: 'Reviewing…',
  finished: 'Review finished',
  failed: 'Review failed',
  stopped: 'Review stopped'
};

const clockTime = s => new Date(s * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });

const el = (tag, text, cls) => {
  const e = document.createElement(tag);
  if (text) e.textContent = text;
  if (cls) e.className = cls;
  return e;
};

function copyButton(text) {
  const b = el('button', 'Copy');
  b.type = 'button';
  b.onclick = async () => {
    try {
      await navigator.clipboard.writeText(text);
      b.textContent = 'Copied';
    } catch (e) { b.textContent = 'Failed'; }
  };
  return b;
}

let drawn = '';

function drawProjects() {
  const p = pc.projects, box = $('projects');
  box.hidden = !p;
  // Only rebuild when something changed, so a tap is never lost mid-redraw.
  const now = JSON.stringify([p, p && p.list.map(x => x.review && x.review.state === 'running' && Math.floor(Date.now() / 60000))]);
  if (!p || now === drawn) return;
  drawn = now;
  $('add').hidden = !p.add;
  $('runs').textContent = p.left ? p.left + ' free Ultrareview' + (p.left > 1 ? 's' : '') + ' left' : 'Uses usage credits';
  const list = $('plist');
  list.textContent = '';
  for (const x of p.list) {
    const li = el('li'), info = el('div');
    info.append(el('span', x.name));
    const r = x.review;
    if (r) {
      let text = REVIEW[r.state];
      if (r.state === 'running' && r.at)
        text += ' ' + Math.max(0, Math.floor((Date.now() / 1000 - r.at) / 60)) + ' min';
      else if (r.at) text += ' ' + clockTime(r.at);
      info.append(el('div', text, 'doing ' + (r.state === 'running' ? 'working' : r.state === 'failed' ? 'waiting' : 'idle')));
    } else if (x.trusted === false)
      info.append(el('small', 'Not trusted yet'));
    else if (!x.git) info.append(el('small', 'Not a git project'));
    const more = el('button', '⋯');
    more.setAttribute('aria-label', 'Options for ' + x.name);
    more.onclick = () => openProject(x);
    li.append(info, more);
    list.append(li);
  }
  for (const j of p.jobs || []) {
    const li = el('li'), info = el('div');
    info.append(el('span', j.name));
    info.append(el(
      'div',
      j.state === 'cloning'
        ? 'Cloning\u2026' + (j.percent === null ? '' : ' ' + j.percent + '%')
        : 'Clone failed: ' + j.error,
      'doing ' + (j.state === 'cloning' ? 'working' : 'waiting')
    ));
    li.append(info);
    list.prepend(li);
  }
  if (!p.list.length && !(p.jobs || []).length) list.append(el('li', 'No project folders'));
}

let project = null, mode = '', holdTimer = 0;

const closeProject = () => {
  $('psheet').hidden = true;
  clearTimeout(holdTimer);
  project = null;
};

function say2(text, cls) {
  $('p-body').append(el('p', text, cls));
}

function openProject(x) {
  project = x;
  mode = '';
  $('p-title').textContent = x.name;
  $('p-body').textContent = '';
  $('p-confirm').hidden = true;
  $('p-hold').hidden = true;
  $('p-name').value = '';
  if (x.trusted === false) {
    say2('Claude Code has to ask you if you trust this folder. Open it, then connect with RustDesk and answer on the PC.');
    const b = el('button', 'Open on the PC', 'wide');
    b.type = 'button';
    b.onclick = async () => {
      closeProject();
      say('Opening\u2026');
      const ok = await send('project-open/' + x.id + '/' + optionPath(defaults));
      say(ok ? 'Now answer the prompt with RustDesk' : 'Request failed');
    };
    $('p-body').append(b);
    $('psheet').hidden = false;
    return;
  }
  if (pc.projects.open) {
    const b = el('button', 'Open Claude Code here', 'wide');
    b.type = 'button';
    b.onclick = () => openHere(x);
    $('p-body').append(b);
  }
  if (x.git) {
    const b = el('button', 'Ultrareview…', 'wide');
    b.type = 'button';
    b.onclick = () => askReview(x);
    $('p-body').append(b);
  }
  if (pc.names) {
    const b = el('button', 'Short name: ' + x.short, 'wide');
    b.type = 'button';
    b.onclick = () => askShort(x);
    $('p-body').append(b);
  }
  if (x.online) {
    const b = el('button', 'Delete from PC…', 'wide danger');
    b.type = 'button';
    b.onclick = () => askDelete(x);
    $('p-body').append(b);
  } else say2('It has no online copy, so it cannot be deleted from here.');
  $('psheet').hidden = false;
}

// Sessions started in a project are named after this, plus a number.
function askShort(x) {
  mode = '';
  $('p-title').textContent = 'Short name';
  $('p-body').textContent = '';
  say2('New sessions here are named like ' + x.short + '-01.');
  const input = el('input'),
      save = el('button', 'Save', 'wide'),
      error = el('p', '', 'warn');
  input.id = 'p-short';
  input.value = x.short;
  input.maxLength = 24;
  input.autocomplete = 'off';
  input.autocapitalize = 'off';
  input.spellcheck = false;
  input.setAttribute('aria-label', 'Short name');
  save.type = 'button';
  const keep = async () => {
    save.disabled = true;
    error.textContent = '';
    epoch++;
    try {
      const r = await post('project-short/' + x.id, JSON.stringify({ name: input.value.trim() }), 8000);
      const body = await r.json();
      epoch++;
      if (body.state) apply(body.state);
      if (r.ok) {
        closeProject();
        say('Saved');
      } else {
        error.textContent = body.message;
        save.disabled = false;
      }
    } catch (e) {
      error.textContent = 'No answer from the PC.';
      save.disabled = false;
    }
  };
  save.onclick = keep;
  input.onkeydown = e => {
    if (e.key === 'Enter') {
      e.preventDefault();
      keep();
    }
  };
  $('p-body').append(input, save, error);
}

// Same options as New.
async function openHere(x) {
  closeProject();
  const had = new Set((pc.sessions || []).map(s => s.pid));
  say('Opening\u2026');
  if (!await send('project-open/' + x.id + '/' + optionPath(defaults)))
    say('Request failed');
  else await follow(() => (pc.sessions || []).some(s => !had.has(s.pid)));
}

function confirmWith(x, what, label) {
  mode = what;
  $('p-confirm').hidden = false;
  $('p-ask').textContent = 'Type ' + x.name + ' to continue';
  const b = $('p-hold');
  b.hidden = false;
  b.disabled = true;
  b.textContent = label;
}

function askReview(x) {
  $('p-title').textContent = 'Ultrareview ' + x.name;
  $('p-body').textContent = '';
  const left = pc.projects.left,
      c = pc.usage && pc.usage.credits,
      payable = c && c.on && !c.empty;
  say2('Uploads this project to Anthropic and reviews the current branch.');
  if (left) {
    say2('Should use 1 of your ' + left + ' free runs.', 'warn');
    say2('After those, each run costs real money.');
  } else {
    // The balance Claude Code reports, in dollars.
    const have = c && c.left ? (c.left.endsWith(' USD') ? '$' + c.left.slice(0, -4) : c.left) : 'not reported';
    if (payable) say2('Uses usage credits.', 'warn');
    say2('Credits left: ' + have);
    if (!payable) return say2('Credits are off. Cannot run.', 'warn');
  }
  confirmWith(x, 'review', 'Hold 3 seconds to start');
}

async function askDelete(x) {
  $('p-title').textContent = 'Delete ' + x.name;
  $('p-body').textContent = '';
  say2('Checking…');
  let found = null;
  try {
    const r = await post('project-info/' + x.id, undefined, 40000);
    found = (await r.json()).info;
  } catch (e) {}
  if (project !== x) return;
  $('p-body').textContent = '';
  if (!found) return say2('Could not check it. Try again.', 'warn');
  if (found.blockers.length) {
    for (const b of found.blockers) say2(b, 'warn');
    return say2('Deleting is blocked.');
  }
  if (!found.lost.length) return showDelete(x, found, 'delete');
  for (const b of found.lost) say2(b, 'warn');
  say2('This work is only on this PC. git clone cannot bring it back. Push it first if you want to keep it.');
  const anyway = el('button', 'Delete anyway\u2026', 'wide danger');
  anyway.type = 'button';
  anyway.onclick = () => showDelete(x, found, 'delete-anyway');
  $('p-body').append(anyway);
}

function showDelete(x, found, what) {
  $('p-body').textContent = '';
  say2('Deletes the folder for good. It does not go to the Trash.', 'warn');
  if (what === 'delete-anyway') say2('Lost forever: ' + found.lost.join(' '), 'warn');
  say2('To bring it back, run this:');
  const code = el('code', found.clone), copy = copyButton(found.clone);
  copy.className = 'wide';
  $('p-body').append(code, copy);
  if (found.ignored.length)
    say2('git clone will not bring back: ' + found.ignored.join(', '), 'warn');
  if (found.inside.length)
    say2('Also deletes the folder inside it: ' + found.inside.join(', '));
  confirmWith(x, what, 'Hold 3 seconds to delete');
}

$('p-name').oninput = () => {
  $('p-hold').disabled = !project || $('p-name').value !== project.name;
};

async function confirmed() {
  const x = project, what = mode, name = $('p-name').value;
  closeProject();
  say(what !== 'review' ? 'Deleting…' : 'Starting the review…');
  epoch++;
  try {
    const r = await post('project-' + what + '/' + x.id, name, 40000);
    const body = await r.json();
    epoch++;
    if (body.state) apply(body.state);
    say(!r.ok ? body.message : what !== 'review' ? x.name + ' was deleted' : 'Review started');
  } catch (e) { say('No answer from the PC. Check the list.'); }
}

const hold = $('p-hold');

const letGo = () => {
  clearTimeout(holdTimer);
  hold.classList.remove('holding');
};

hold.onpointerdown = () => {
  if (hold.disabled) return;
  hold.classList.add('holding');
  holdTimer = setTimeout(() => {
    letGo();
    confirmed();
  }, 3000);
};

hold.onpointerup = hold.onpointerleave = hold.onpointercancel = letGo;
hold.oncontextmenu = e => e.preventDefault();
$('p-cancel').onclick = closeProject;

$('psheet').onclick = e => {
  if (e.target === $('psheet')) closeProject();
};

for (const [id, step] of [['less', -1], ['more-runs', 1]])
  $(id).onclick = () => {
    if (pc.projects) send('reviews-left/' + Math.max(0, Math.min(9, pc.projects.left + step)));
  };
let detail = 0, detailDrawn = '';  // the session whose pop-up is open

function openDetail(pid) {
  detail = pid;
  detailDrawn = '';
  spent = null;
  askSpent();
  drawDetail();
  $('dsheet').hidden = !detail;
}

const closeDetail = () => {
  detail = 0;
  $('dsheet').hidden = true;
};

// Asked for only while a session's pop-up or the stats page is open, so the status stays quick.
let spent = null;

const amount = n => n >= 1e9
  ? (n / 1e9).toFixed(1) + 'B'
  : n >= 1e6 ? (n / 1e6).toFixed(1) + 'M' : n >= 1e3 ? Math.round(n / 1e3) + 'k' : String(n);

const span = s => s == null
  ? '\u2013'
  : s < 60
  ? s + 's'
  : s < 3600
  ? Math.floor(s / 60) + 'm ' + String(s % 60).padStart(2, '0') + 's'
  : s < 86400
  ? Math.floor(s / 3600) + 'h ' + String(Math.floor(s / 60) % 60).padStart(2, '0') + 'm'
  : Math.floor(s / 86400) + 'd ' + Math.floor(s / 3600) % 24 + 'h';

async function ask(path) {
  const r = await post(path, undefined, 12000);
  return (await r.json()).info;
}

async function askSpent() {
  const pid = detail;
  if (!pid || !pc.stats) return;
  try {
    const got = await ask('session-stats/' + pid);
    if (detail === pid && got) {
      spent = got;
      drawDetail();
    }
  } catch (e) {}
}

setInterval(() => {
  if (!document.hidden) askSpent();
}, 5000);

let figures = null, range = 'Week';

// Hold a bar to read it, slide to move along. The figures go in the card's heading, clear of the finger.
function holdBars(card, chart, data) {
  const head = card.children[0],
      big = card.children[1],
      was = [head.textContent, big.textContent],
      cols = [...chart.querySelectorAll('i')];
  let held = false;
  const show = e => {
    const box = chart.getBoundingClientRect(),
        n = Math.max(0, Math.min(cols.length - 1, Math.floor((e.clientX - box.left) / box.width * cols.length)));
    // short rows of bars do not fill the width evenly, so take the nearest one
    let best = n, far = 1e9;
    cols.forEach((c, k) => {
      const r = c.getBoundingClientRect(), d = Math.abs(r.left + r.width / 2 - e.clientX);
      if (d < far) {
        far = d;
        best = k;
      }
    });
    const [, v, name] = data[best];
    head.textContent = name || 'Tokens';
    big.textContent = amount(v);
    chart.classList.add('held');
    cols.forEach((c, k) => c.classList.toggle('on', k === best));
  };
  const stop = () => {
    held = false;
    chart.classList.remove('held');
    [head.textContent, big.textContent] = was;
  };
  chart.onpointerdown = e => {
    held = true;
    chart.setPointerCapture(e.pointerId);
    show(e);
  };
  chart.onpointermove = e => {
    if (held) show(e);
  };
  chart.onpointerup = chart.onpointercancel = chart.onlostpointercapture = stop;
  chart.oncontextmenu = e => e.preventDefault();
}

function drawStats() {
  const tabs = $('st-tabs'), body = $('st-body');
  tabs.textContent = '';
  body.textContent = '';
  for (const name of ['Day', 'Week', 'Month', 'Year', 'YTD', 'All'].filter(n => !figures || figures.periods[n])) {
    const b = el('button', name === 'All' ? 'All time' : name);
    b.type = 'button';
    b.setAttribute('aria-pressed', name === range);
    b.onclick = () => {
      range = name;
      drawStats();
    };
    tabs.append(b);
  }
  if (!figures)
    return body.append(el('p', figures === false ? 'Could not read the stats.' : 'Counting\u2026'));
  // Two columns on a wide window. On a phone: the total, the counts, then the models, then the longer list.
  const x = figures.periods[range],
      top = el('div', '', 'card total'),
      left = el('div', '', 'col'),
      right = el('div', '', 'col');
  body.append(left, right);
  top.append(el('small', 'Total tokens \u00b7 ' + x.caption), el('div', amount(x.total), 'hero'));
  const peak = Math.max(1, ...x.bars.map(b => b[1])),
      bars = el('div', '', 'bars'),
      axis = el('div', '', range === 'Week' ? 'axis' : 'axis ends');
  bars.append(el('span', 'Peak ' + amount(peak === 1 ? 0 : peak), 'peak'));
  for (const [label, v] of x.bars) {
    const i = el('i', '');
    i.style.height = v ? Math.max(2, v / peak * 100) + '%' : '0';
    bars.append(i);
    axis.append(el('span', label));
  }
  top.append(bars, axis);
  holdBars(top, bars, x.bars);
  left.append(top);
  const three = el('div', '', 'three');
  for (const [label, v] of [['Sessions', x.sessions], ['Replies', x.replies.toLocaleString()], ['Active days', x.days]]) {
    const c = el('div', '', 'card');
    c.append(el('small', label), el('b', String(v)));
    three.append(c);
  }
  right.append(three);
  const split = (title, rows, into, kind) => {
    const card = el('div', '', 'card ' + kind);
    card.append(el('small', title));
    for (const [name, v] of rows) {
      const row = el('div', '', 'm');
      row.append(el('span', name), el('span', amount(v) + ' \u00b7 ' + Math.round(v / (x.total || 1) * 100) + '%'));
      const track = el('div', '', 'track'), fill = el('i', '');
      fill.style.width = (v ? Math.max(1, v / (x.total || 1) * 100) : 0) + '%';
      track.append(fill);
      card.append(row, track);
    }
    into.append(card);
    return card;
  };
  if (x.models.length) split('By model', x.models, left, 'models');
  if (x.projects && x.projects.length) {
    const card = split('By project', x.projects, right, 'projects');
    if (figures.groups) {
      const head = el('div', '', 'cardhead'), b = el('button', 'Group');
      b.type = 'button';
      b.onclick = openGroup;
      head.append(card.firstChild, b);
      card.prepend(head);
    }
  }
}

// Grouping the By project rows: tick what belongs together, name it, done. The PC checks and keeps it.
let ticked = new Map(), typedName = '', busyGroup = false;

function openGroup() {
  ticked = new Map();
  typedName = '';
  $('g-note').textContent = '';
  drawGroup();
  $('gsheet').hidden = false;
}

const closeGroup = () => $('gsheet').hidden = true;

async function regroup(changes) {
  if (busyGroup) return;
  busyGroup = true;
  let problem = '';
  try {
    for (const change of changes) {
      const r = await post('stats-group', JSON.stringify(change), 10000),
          got = await r.json();
      if (got.info) figures = got.info;
      if (!r.ok) {
        problem = got.message || 'That did not work';
        break;
      }
    }
  } catch (e) { problem = 'Could not reach the PC'; }
  busyGroup = false;
  if (!problem) {
    ticked = new Map();
    typedName = '';
  }
  $('g-note').textContent = problem;
  drawStats();
  drawGroup();
}

function drawGroup() {
  const g = figures && figures.groups, box = $('g-body');
  if (!g) return;
  const scroll = box.parentElement.scrollTop;
  box.textContent = '';
  const names = g.names.filter(n => n !== 'Home folder' && n !== 'Other'),
      loose = g.home.filter(s => !s.project);
  const row = (key, title, note, item, parts) => {
    const line = el('div', '', 'g-row'),
        label = el('label', ''),
        tick = el('input', ''),
        text = el('span', '');
    tick.type = 'checkbox';
    tick.checked = ticked.has(key);
    tick.onchange = () => {
      if (tick.checked)
        ticked.set(key, item);
      else ticked.delete (key);
      drawGroup();
    };
    text.append(el('b', title), el('small', note));
    label.append(tick, text);
    line.append(label);
    if (parts && parts.length) {
      const b = el('button', 'Split');
      b.type = 'button';
      b.onclick = () => regroup(parts);
      line.append(b);
    }
    box.append(line);
  };
  const many = (n, word) => n + ' ' + word + (n > 1 ? 's' : '');
  for (const n of names) {
    const inside = Object.keys(g.as).filter(k => g.as[k] === n),
        filed = g.home.filter(s => s.project === n);
    row(
      'p:' + n,
      n,
      [
        amount(g.totals[n] || 0),
        inside.length && many(inside.length, 'folder'),
        filed.length && many(filed.length, 'session')
      ].filter(Boolean)
        .join(' \u00b7 '),
      { move: n },
      [...inside.map(k => ({ separate: k })), ...filed.map(s => ({ session: s.id, to: '' }))]
    );
  }
  if (loose.length) box.append(el('p', 'From your home folder', 'g-label'));
  for (const s of loose)
    row(
      's:' + s.id,
      s.title,
      new Date(s.day + 'T12:00').toLocaleDateString([], { month: 'short', day: 'numeric' }) + ' \u00b7 ' + amount(s.tokens),
      { session: s.id }
    );
  const picked = [...ticked.values()], form = el('form', '', 'g-form');
  if (!picked.length)
    box.append(el('p', 'Tick the ones that belong together.'));
  else {
    const first = picked.find(p => p.move),
        name = el('input', ''),
        go = el('button', picked.length > 1 ? 'Combine ' + picked.length : 'Save', 'wide');
    name.value = typedName || (first ? first.move : '');
    name.maxLength = 48;
    name.placeholder = 'Project name';
    name.autocomplete = 'off';
    name.oninput = () => typedName = name.value;
    form.append(name, go);
    box.append(form);
    form.onsubmit = e => {
      e.preventDefault();
      const to = name.value.trim();
      if (!to) return name.focus();
      regroup(picked.map(p => p.move ? { move: p.move, to } : { session: p.session, to }));
    };
  }
  box.parentElement.scrollTop = scroll;
}

$('g-close').onclick = closeGroup;

$('gsheet').onclick = e => {
  if (e.target === $('gsheet')) closeGroup();
};

// On a wide window the Claude cards move into a column of their own.
const wide = matchMedia('(min-width:900px)'),
    side = el('div', '', 'controls side'),
    cards = [$('code'), $('usage'), $('projects')],
    home2 = cards[0].parentElement;

const arrange = () => {
  if (wide.matches) {
    side.append(...cards);
    document.querySelector('main').append(side);
  } else {
    home2.prepend(...cards);
    side.remove();
  }
};

wide.addEventListener('change', arrange);
arrange();

// The stats are a page of their own: the controls are not there to scroll to.
let home = 0;

const showStats = on => {
  if (!on) closeGroup();
  const m = document.querySelector('main');
  if (on) home = scrollY;
  m.hidden = on;
  $('stats').hidden = !on;
  scrollTo(0, on ? 0 : home);
};

addEventListener('popstate', () => {
  if (!$('stats').hidden) showStats(false);
});

// While a pop-up is open the page behind it is pinned, so it cannot be scrolled into view.
const popups = [...document.querySelectorAll('.sheet,#sheet')];
let pinned = null;

const pin = () => {
  const open = popups.some(p => !p.hidden), b = document.body.style;
  if (open && pinned === null) {
    pinned = scrollY;
    b.position = 'fixed';
    b.top = -pinned + 'px';
    b.width = '100%';
  } else if (!open && pinned !== null) {
    b.position = b.top = b.width = '';
    scrollTo(0, pinned);
    pinned = null;
  }
};

for (const p of popups)
  new MutationObserver(pin).observe(p, { attributes: true, attributeFilter: ['hidden'] });

$('chart').onclick = async () => {
  figures = null;
  history.pushState({ stats: 1 }, '');
  showStats(true);
  drawStats();
  try { figures = await ask('stats') || false; } catch (e) { figures = false; }
  drawStats();
};

$('st-done').onclick = () => history.back();
$('d-close').onclick = closeDetail;

$('dsheet').onclick = e => {
  if (e.target === $('dsheet')) closeDetail();
};

function drawDetail() {
  if (!detail) return;
  const s = (pc.sessions || []).find(x => x.pid === detail);
  if (!s) return closeDetail();
  const now = JSON.stringify([s.name, s.activity, s.doing, s.agents, s.shells, spent]);
  if (now === detailDrawn) return;
  detailDrawn = now;
  const body = $('d-body');
  body.textContent = '';
  $('d-title').textContent = s.name;
  if (spent) {
    const box = el('div', '', 'stat');
    for (const [label, value] of [['Running', span(spent.running)], ['Total tokens', amount(spent.tokens)]]) {
      const x = el('span', label);
      x.append(el('b', value));
      box.append(x);
    }
    body.append(box);
  }
  if (DOING[s.activity]) body.append(el('div', DOING[s.activity], 'doing ' + s.activity));
  if (s.doing) body.append(el('p', s.doing));
  const group = (title, rows) => {
    if (!rows.length) return;
    body.append(el('h3', title));
    for (const [main, sub, num] of rows) {
      const row = el('div', '', 'job');
      row.append(el('b', main));
      if (sub) row.append(el('span', sub));
      if (num) row.append(el('span', num, 'num'));
      body.append(row);
    }
  };
  const agents = (s.agents || []).map(a => {
    if (typeof a === 'string') return [a];
    const used = spent && spent.agents[a.id];
    return [a.name, a.doing, used ? span(used.running) + ' \u00b7 ' + amount(used.tokens) + ' tokens' : ''];
  });
  const cmds = Array.isArray(s.shells)
    ? s.shells.map((c, i) => [c, '', spent && spent.shells[i] !== undefined ? span(spent.shells[i]) : ''])
    : s.shells ? [[s.shells + ' running']] : [];
  group('Agents', agents);
  group('Shells', cmds);
  if (!agents.length && !cmds.length) body.append(el('p', 'No agents or shells running.'));
}

const FOLDERICON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" aria-hidden="true"><path d="M3 6a2 2 0 0 1 2-2h4l2 3h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/></svg>';

// The Add sheet. New folders are only made when Create or Clone is tapped.
let addMode = 'new', folders = null, chosen = '', naming = false, adding = 0;
const unfoldedDirs = new Set(['']), typed = { new: '', clone: '' };
const parentOf = f => f.includes('/') ? f.slice(0, f.lastIndexOf('/')) : '';
const nameFrom = url => url.replace(/\/+$/, '').split(/[\/:]/).pop().replace(/\.git$/, '') || 'project';

function drawAdd() {
  for (const b of $('a-mode').children)
    b.setAttribute('aria-pressed', b.dataset.mode === addMode);
  $('a-label').textContent = addMode === 'new' ? 'Project name' : 'Repository address';
  $('a-value').placeholder = addMode === 'new' ? 'my-project' : 'https://github.com/name/project';
  $('a-go').textContent = addMode === 'new' ? 'Create' : 'Clone';
  const value = $('a-value').value.trim(),
      name = addMode === 'new' ? value || 'my-project' : value ? nameFrom(value) : 'project';
  $('a-path').textContent = '';
  $('a-path').append('Will create ', el('b', 'Documents/' + (chosen ? chosen + '/' : '') + name));
  $('a-go').disabled = !value || folders === null;
}

function node(depth, mark, text, cls) {
  const b = el('button', '', 'node' + (cls ? ' ' + cls : ''));
  b.type = 'button';
  b.style.paddingLeft = (.6 + depth * 1.35) + 'rem';
  b.append(el('i', mark));
  b.insertAdjacentHTML('beforeend', FOLDERICON);
  b.append(el('span', text));
  return b;
}

function drawTree() {
  const box = $('a-tree');
  box.textContent = '';
  if (folders === null) return box.append(el('div', 'Loading…', 'node'));
  const walk = (path, depth) => {
    const kids = folders.filter(f => f && parentOf(f) === path).sort((a, b) => a.toLowerCase().localeCompare(b.toLowerCase())),
        open = unfoldedDirs.has(path);
    const row = node(depth, kids.length ? open ? '▾' : '▸' : '', path ? path.split('/').pop() : 'Documents', path === chosen ? 'on' : '');
    row.onclick = () => {
      if (chosen === path && open)
        unfoldedDirs.delete (path);
      else unfoldedDirs.add(path);
      chosen = path;
      naming = false;
      drawTree();
      drawAdd();
    };
    box.append(row);
    if (open) for (const k of kids) walk(k, depth + 1);
    // up to three folders deep
    if (path !== chosen || (path ? path.split('/').length : 0) >= 3) return;
    const indent = (1.95 + (depth + 1) * 1.35) + 'rem';
    if (!naming) {
      const b = el('button', '+ New folder in ' + (path ? path.split('/').pop() : 'Documents'), 'node new');
      b.type = 'button';
      b.style.paddingLeft = indent;
      b.onclick = () => {
        naming = true;
        drawTree();
        box.querySelector('input').focus();
      };
      return box.append(b);
    }
    const line = el('div', '', 'node'), input = el('input'), ok = el('button', 'Add', 'ok');
    ok.type = 'button';
    line.style.paddingLeft = indent;
    input.placeholder = 'Folder name';
    input.autocapitalize = 'off';
    line.insertAdjacentHTML('beforeend', FOLDERICON);
    line.append(input, ok);
    const done = () => {
      const n = input.value.trim();
      if (!n) return;
      if (n.includes('/') || n[0] === '.' || n[0] === '-' || n.length > 100) {
        $('a-error').textContent = 'That folder name cannot be used';
        return;
      }
      const made = path ? path + '/' + n : n;
      if (!folders.includes(made)) folders.push(made);
      unfoldedDirs.add(path);
      chosen = made;
      naming = false;
      $('a-error').textContent = '';
      drawTree();
      drawAdd();
    };
    ok.onclick = done;
    input.onkeydown = e => {
      if (e.key === 'Enter') done();
    };
    box.append(line);
  };
  walk('', 0);
}

async function loadTree() {
  const mine = ++adding;
  folders = null;
  drawTree();
  drawAdd();
  try {
    const r = await post('project-tree', undefined, 12000),
        found = (await r.json()).info.folders;
    if (mine !== adding) return;
    folders = found;
  } catch (e) {
    if (mine === adding)
      $('a-error').textContent = 'Could not read your folders. Close this and try again.';
    return;
  }
  if (!folders.includes(chosen)) chosen = '';
  for (let f = chosen; f; f = parentOf(f)) unfoldedDirs.add(parentOf(f));
  drawTree();
  drawAdd();
}

const closeAdd = () => {
  adding++;
  $('asheet').hidden = true;
};

$('add').onclick = () => {
  naming = false;
  $('a-error').textContent = '';
  $('asheet').hidden = false;
  loadTree();
};

for (const b of $('a-mode').children)
  b.onclick = () => {
    typed[addMode] = $('a-value').value;
    addMode = b.dataset.mode;
    $('a-value').value = typed[addMode];
    $('a-error').textContent = '';
    drawAdd();
  };

$('a-value').oninput = () => {
  $('a-error').textContent = '';
  drawAdd();
};

$('a-cancel').onclick = closeAdd;

$('asheet').onclick = e => {
  if (e.target === $('asheet')) closeAdd();
};

$('a-go').onclick = async () => {
  const value = $('a-value').value.trim(), what = addMode, go = $('a-go');
  const request = what === 'new' ? { mode: what, parent: chosen, name: value } : { mode: what, parent: chosen, url: value };
  go.disabled = true;
  $('a-error').textContent = '';
  epoch++;
  try {
    const r = await post('project-add', JSON.stringify(request), 20000);
    const body = await r.json();
    epoch++;
    if (body.state) apply(body.state);
    if (!r.ok) {
      $('a-error').textContent = body.message;
      go.disabled = false;
      return;
    }
    closeAdd();
    $('a-value').value = typed[what] = '';
    say(what === 'new' ? 'Project created' : 'Cloning started');
  } catch (e) {
    $('a-error').textContent = 'No answer from the PC. Check the list.';
    go.disabled = false;
  }
};

// Settings are remembered on this phone only.
function showRuns() {
  let hide = '';
  try { hide = localStorage.getItem('hide-runs') || ''; } catch (e) {}
  document.body.classList.toggle('no-runs', !!hide);
  for (const b of $('s-runs').children) b.setAttribute('aria-pressed', b.dataset.hide === hide);
}

for (const b of $('s-runs').children)
  b.onclick = () => {
    try { localStorage.setItem('hide-runs', b.dataset.hide); } catch (e) {}
    showRuns();
  };
// This version and its release notes, from VERSION and CHANGELOG.md when the page was built.
const VERSION = {{version}}, NOTES = {{notes}};

// `marks` in the notes become code.
function marked(into, text) {
  text.split('`').forEach((part, i) => into.append(i % 2 ? el('code', part) : part));
  return into;
}

function openNotes() {
  const body = $('n-body');
  body.textContent = '';
  for (const n of NOTES) {
    const rel = el('section', '', 'rel' + (n.v === VERSION ? ' now' : '')), head = el('header', '');
    head.append(el('h3', n.v), el('small', n.when));
    rel.append(head);
    if (n.update.length) {
      const how = el('div', '', 'how');
      how.append(el('b', 'How to update'));
      for (const line of n.update) how.append(marked(el('p', ''), line));
      rel.append(how);
    }
    for (const [title, items] of n.groups) {
      const list = el('ul', '');
      for (const item of items) list.append(marked(el('li', ''), item));
      rel.append(el('h4', title), list);
    }
    body.append(rel);
  }
  $('usheet').hidden = true;
  $('nsheet').hidden = false;
  $('nsheet').firstChild.scrollTop = 0;
}

// Which version each part has. The PC says its own; older PC software says nothing.
function drawVersions() {
  $('s-notes-v').textContent = VERSION + ' \u203a';
  const box = $('s-version'), theirs = pc.version;
  box.textContent = '';
  if (!pc.session && !theirs)
    box.append('This page ' + VERSION + '. The PC says its version once it is on.');
  else if (theirs === VERSION)
    box.append('PC Control ' + VERSION + ' on the PC and this page.');
  else {
    box.append('This page ' + VERSION + ', the PC ' + (theirs || 'an older version') + '. Run ');
    box.append(el('code', './update.sh'), ' on the ' + (newer(theirs, VERSION) ? 'main PC to update this page.' : 'PC.'));
  }
}

// Is version a newer than b? v1.2 > v1.1.1 > v1.1 > v1.
function newer(a, b) {
  const p = v => String(v || 'v0').slice(1).split('.').map(Number);
  const x = p(a), y = p(b);
  for (let i = 0; i < 3; i++) if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) > (y[i] || 0);
  return false;
}

// Once after this page is updated: the few things worth knowing, and a way to the rest. Someone who
// had the page before versions were kept had an older one; someone new gets no note.
let seen = null;
try {
  seen = localStorage.getItem('seen-version');
  if (!seen && ['claude-options', 'rustdesk-number', 'hide-runs', 'rustdesk-id'].some(k => localStorage.getItem(k) !== null))
    seen = 'older';
  localStorage.setItem('seen-version', VERSION);
} catch (e) {}
let noteDue = !!seen && seen !== VERSION;

function showUpdated() {
  if (!noteDue || popups.some(p => !p.hidden)) return;
  noteDue = false;
  const n = NOTES[0];
  $('u-title').textContent = 'PC Control ' + n.v;
  $('u-from').textContent = seen === 'older' ? 'You had an older version.' : 'You had ' + seen + '.';
  const picks = $('u-picks');
  picks.textContent = '';
  for (const item of n.groups.flatMap(g => g[1]).slice(0, 4)) picks.append(marked(el('li', ''), item));
  $('usheet').hidden = false;
}

$('s-notes').onclick = openNotes;
$('n-close').onclick = () => { $('nsheet').hidden = true; };
$('u-all').onclick = openNotes;
$('u-done').onclick = () => { $('usheet').hidden = true; };
for (const id of ['nsheet', 'usheet'])
  $(id).onclick = e => {
    if (e.target === $(id)) $(id).hidden = true;
  };
$('gear').onclick = () => {
  drawVersions();
  $('ssheet').hidden = false;
};
$('s-close').onclick = () => { $('ssheet').hidden = true; };

$('ssheet').onclick = e => {
  if (e.target === $('ssheet')) $('ssheet').hidden = true;
};

showRuns();
let listDrawn = '';

function drawSessions() {
  drawUsage();
  drawProjects();
  drawDetail();
  $('chart').hidden = !(pc.session && pc.stats);
  const list = $('sessions'),
      all = (pc.sessions || []).filter(s => !(gone.get(s.pid) > Date.now()));
  // Rebuilt only when something changed: less work every poll, and a tap is never lost to a redraw.
  const now = JSON.stringify([
    pc.session,
    closing,
    all.map(s => [
      s.pid,
      s.name,
      s.activity,
      (s.agents || []).length,
      Array.isArray(s.shells) ? s.shells.length : s.shells,
      s.project,
      s.model,
      s.model_key,
      s.ultracode,
      s.effort_key,
      s.advisor,
      s.advisor_key,
      s.remote,
      s.phone,
      s.live,
      s.advisor_locked
    ])
  ]);
  if (now === listDrawn) return;
  listDrawn = now;
  list.textContent = '';
  $('code').classList.toggle('active', all.length > 0);
  $('count').textContent = !pc.session ? 'Log in first' : all.length ? all.length + ' open' : 'None open';
  for (const s of all) {
    const li = document.createElement('li'),
        info = document.createElement('div'),
        name = document.createElement('span');
    info.className = 'info';
    name.className = 'title';
    name.textContent = s.name;
    info.append(name);
    li.append(info);
    const pills = document.createElement('div');
    pills.className = 'pills';
    info.append(pills);
    const pill = (text, cls) => {
      const t = document.createElement('span');
      t.className = 'pill ' + cls;
      t.textContent = text;
      pills.append(t);
      return t;
    };
    const now = DOING[s.activity];
    if (now) {
      const d = document.createElement('span');
      d.className = 'doing ' + s.activity;
      d.textContent = now;
      info.insertBefore(d, pills);
    }
    const agents = s.agents || [],
        cmds = Array.isArray(s.shells) ? s.shells.length : s.shells || 0,
        running = [];
    if (agents.length) running.push(agents.length + (agents.length > 1 ? ' agents' : ' agent'));
    if (cmds) running.push(cmds + (cmds > 1 ? ' shells' : ' shell'));
    if (running.length) {
      const box = el('div', '', 'running');
      box.append(el('b', running.join(' \u00b7 ') + ' running'));
      info.insertBefore(box, pills);
    }
    // Tap anywhere on the row for the details; its buttons keep their own job.
    li.classList.add('tap');
    info.tabIndex = 0;
    info.setAttribute('role', 'button');
    li.onclick = e => {
      if (!e.target.closest('button')) openDetail(s.pid);
    };
    info.onkeydown = e => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        openDetail(s.pid);
      }
    };
    if (s.project) {
      const t = pill('', 'proj');
      t.innerHTML = FOLDERICON;
      t.append(el('span', s.project));
      t.title = 'Project';
      t.setAttribute('aria-label', 'Project ' + s.project);
    }
    if (s.model) {
      const level = s.ultracode ? 'Ultracode' : EFFORT[s.effort_key];
      pill(s.model + (level ? ' \u00b7 ' + level : ''), 'model ' + family(s.model));
    }
    if (s.advisor) {
      const a = pill('', 'advisor ' + family(s.advisor));
      a.innerHTML = BULB;
      a.append(s.advisor);
      a.title = 'Advisor';
      a.setAttribute('aria-label', 'Advisor ' + s.advisor);
    }
    ;
    if (s.remote) pill('Remote', 'remote');
    if (!s.phone) pill('', '').innerHTML = KEYBOARD + 'From PC';
    const m = document.createElement('button');
    m.className = 'more';
    m.textContent = '\u22ef';
    m.setAttribute('aria-label', 'Options');
    m.onclick = () => openSheet(s);
    li.append(m);
    const x = document.createElement('button'), sure = closing === s.pid;
    x.textContent = sure ? 'Tap again' : 'Close';
    x.className = sure ? 'armed' : '';
    x.onclick = () => closeSession(s.pid);
    li.append(x);
    list.append(li);
  }
}

function say(text) {
  clearTimeout(msgTimer);
  $('msg').textContent = text;
  if (text) msgTimer = setTimeout(() => $('msg').textContent = '', 3000);
}

function apply(s) {
  if (wakingUntil) {
    stopWaking();
    say('');
  }
  if (Date.now() - leftAt > 60000) leaving = '';
  // Answering after being away, or still here a minute on: there is no restart to wait for.
  if (restart && (restart.away || Date.now() - restart.at > 60000)) endRestart();
  if (/^\d{6,12}$/.test(s.rustdesk_id) && s.rustdesk_id !== rdId) {
    rdId = s.rustdesk_id;
    drawId();
    try { localStorage.setItem('rustdesk-number', rdId); } catch (e) {}
  }
  heardSsh(s.ssh);
  pc = s;
  askCatalogue();
  showUpdated();
  show(s.screen_off ? 'dark' : s.session ? 'session' : 'on');
  drawSessions();
}

// Send one action and draw the state that comes back with the answer.
async function send(path, data) {
  epoch++;  // answers to older status checks are now out of date
  try {
    const r = await post(path, data && JSON.stringify(data));
    const body = await r.json();
    epoch++;
    if (body.state) apply(body.state);
    say(body.message);
    return r.ok;
  } catch (e) { return null; }
}

// Apps take a moment to start or quit: look often until it shows.
async function follow(done) {
  for (let i = 0; i < 20 && !done(); i++) {
    await new Promise(f => setTimeout(f, 300));
    await refresh();
  }
}

async function closeSession(pid) {
  if (closing !== pid) {
    closing = pid;
    drawSessions();
    setTimeout(() => {
      if (closing === pid) {
        closing = 0;
        drawSessions();
      }
    }, 3000);
    return;
  }
  closing = 0;
  gone.set(pid, Date.now() + 6000);
  drawSessions();
  if (!await send('claude-code-close/' + pid)) {
    gone.delete (pid);
    drawSessions();
    say('Could not close it');
  }
}

// One request to the PC. `body` is text.
function post(path, body, limit) {
  return timed(PC + '/api/' + path, { ...POST, body }, limit);
}

// A fetch that gives up after `limit` milliseconds.
function timed(url, opts, limit) {
  const c = new AbortController();
  setTimeout(() => c.abort(), limit || patience(url));
  return fetch(url, Object.assign({ cache: 'no-store', signal: c.signal }, opts));
}

// How long an action may take before it counts as unanswered.
function patience(url) {
  if (/\/api\/claude-code-update/.test(url)) return 90000;
  if (/\/api\/claude-code-set/.test(url)) return 16000;
  if (/\/api\/(screen|lock|unlock)/.test(url)) return 8000;
  return 4000;
}

// For two minutes after Turn on. Kept across reloads so a reloaded page carries on.
let upSince = 0, reloads = 0;
try {
  const w = JSON.parse(sessionStorage.getItem('waking'));
  if (w && w.until > Date.now()) {
    wakingUntil = w.until;
    reloads = w.reloads;
  }
} catch (e) {}

const waking = () => Date.now() < wakingUntil;

function keepWaking() {
  try {
    sessionStorage.setItem('waking', JSON.stringify({ until: wakingUntil, reloads }));
  } catch (e) {}
}

function stopWaking() {
  wakingUntil = 0;
  upSince = 0;
  reloads = 0;
  try { sessionStorage.removeItem('waking'); } catch (e) {}
}

// While the PC restarts, Turn on is hidden: there is nothing to press it for. Not for ever, though,
// in case it does not come back. Kept across reloads, like the above.
const RESTART_LIMIT = 180000;
let restart = null;  // { at: when it began, away: the PC has stopped answering since }
try { restart = JSON.parse(sessionStorage.getItem('restarting')); } catch (e) {}

const restarting = () => !!restart && Date.now() - restart.at < RESTART_LIMIT;

function keepRestart() {
  try { sessionStorage.setItem('restarting', JSON.stringify(restart)); } catch (e) {}
}

function startRestart() {
  restart = { at: Date.now(), away: false };
  keepRestart();
}

function endRestart() {
  restart = null;
  try { sessionStorage.removeItem('restarting'); } catch (e) {}
}

let reloadPage = () => location.reload();

// The router can see the PC but this page cannot: a fresh load clears a stuck connection.
function connecting() {
  if (!upSince) upSince = Date.now();
  $('detail').textContent = 'Connecting\u2026';
  if (Date.now() - upSince >= 4000 && reloads < 3) {
    reloads++;
    upSince = 0;
    keepWaking();
    reloadPage();
  }
}

// Turned on at the PC itself: the router sees it come back, so treat that like Turn on.
let wasDown = false;

function cameBack(seen) {
  if (seen === 'down' || goneWhy)
    wasDown = true;
  else if (seen === 'up' && wasDown) {
    wasDown = false;
    if (!waking()) {
      wakingUntil = Date.now() + 120000;
      upSince = 0;
      reloads = 0;
      keepWaking();
    }
  }
}

function refresh() {
  if (!inflight) inflight = check().finally (() => inflight = null);
  return inflight;
}

// Ask the router if it can see the PC: "up", "down" or "unknown", and why it went if it said.
async function askRouter(limit) {
  const r = await timed('/status', undefined, limit);
  if (!r.ok) throw 0;
  const [seen, why] = (await r.text()).split(' ');
  goneWhy = why || '';
  // Pressed on another phone, or done at the PC itself. Only noted once, so the limit still counts.
  if (goneWhy === 'restart') {
    if (!restart) startRestart();
  } else if (goneWhy || !restarting()) endRestart();  // since put to sleep or shut down, or too long ago
  return seen;
}

async function askPC(limit) {
  const r = await timed(PC + '/api/status', undefined, limit);
  if (!r.ok) throw 0;
  return r.json();
}

let missed = 0;  // status checks in a row the PC did not answer, while the router could see it

async function check() {
  const mine = epoch, wasUp = pc.session, limit = waking() ? 2500 : 0;
  const pcAnswer = askPC(limit);
  // If the PC was not up a moment ago, ask the router too and show "Off" without waiting.
  let early = null, answered = false;
  if (!wasUp) {
    early = askRouter(limit);
    early.then(seen => {
      if (answered || mine !== epoch) return;
      if (seen === 'down')
        show(waking() ? 'waking' : 'off');
      else if (seen === 'up' && waking()) {
        show('waking');
        connecting();
      }
    }, () => {});
  }
  try {
    const state = await pcAnswer;
    answered = true;
    missed = 0;
    if (mine === epoch) apply(state);
    return;
  } catch (e) { answered = true; }

  let seen = null;  // null: the router did not answer either
  try { seen = await (early || askRouter(limit)); } catch (e) {}
  if (mine !== epoch) return;
  // One late answer does not mean it was turned off: the router still sees it.
  if (wasUp && seen === 'up' && !leaving && ++missed < 3) return;
  missed = 0;
  pc = {};
  leaving = '';
  if (restart && !restart.away) {
    restart.away = true;
    keepRestart();
  }
  drawSessions();
  if (seen === null) return show('offline');
  cameBack(seen);
  show(waking() ? 'waking' : 'off');
  if (waking() && seen === 'up') connecting();
  else upSince = 0;
}

$('wake').onclick = async () => {
  try {
    const r = await timed('/wake', POST);
    if (!r.ok) throw 0;
    goneWhy = leaving = '';
    endRestart();
    wakingUntil = Date.now() + 120000;
    upSince = 0;
    reloads = 0;
    keepWaking();
    $('msg').textContent = '';
    show('waking');
  } catch (e) { $('msg').textContent = 'Could not send the wake signal'; }
};

// The models, from the same list the PC uses. Put in when the page is built; a PC with a newer list
// sends it once it answers, so a new lineup shows without the router being updated.
let CATALOGUE = {{models}};
let MAIN, OLDER, NO_XHIGH, NO_ULTRA, PAID;
const CHOICES = {
  model: [],
  advisor: [],
  remote: [['on', 'On'], ['off', 'Off']],
  effort: [
    ['low', 'Low'],
    ['medium', 'Medium'],
    ['high', 'High'],
    ['xhigh', 'Extra'],
    ['max', 'Max'],
    ['ultracode', 'Ultracode']
  ]
};

function useCatalogue(c) {
  const live = c.models.filter(m => !m.retired);
  CATALOGUE = c;
  MAIN = live.filter(m => m.main).map(m => m.key);  // the rest sit under More models
  NO_XHIGH = c.models.filter(m => m.efforts === 'no-xhigh').map(m => m.key);
  NO_ULTRA = c.models.filter(m => m.ultracode === false || m.efforts === 'none').map(m => m.key);
  PAID = c.models.filter(m => m.paid).map(m => m.key);
  CHOICES.model = live.map(m => [m.key, m.label]);
  CHOICES.advisor = c.advisors.map(k => [k, k === 'off' ? 'Off' : (c.models.find(m => m.key === k) || { label: k }).label]);
  // grouped by family, in the list's own order
  const groups = new Map();
  for (const m of live.filter(m => !m.main)) {
    const name = m.label.split(' ')[0];
    if (!groups.has(name)) groups.set(name, []);
    groups.get(name).push(m.key);
  }
  OLDER = [...groups];
}

useCatalogue(CATALOGUE);
let catalogueAsked = false;

// Once per page: the PC's own list, if it is newer than the one built in.
async function askCatalogue() {
  if (catalogueAsked || !pc.catalogue) return;
  catalogueAsked = true;
  try {
    const got = await ask('models');
    if (got && Array.isArray(got.models) && got.models.every(m => m && typeof m.key === 'string' && typeof m.label === 'string')
      && Array.isArray(got.advisors)) {
      useCatalogue(got);
      listDrawn = '';
      drawSessions();
    }
  } catch (e) { catalogueAsked = false; }
}

const defaults = { model: 'sonnet', advisor: 'opus', remote: 'on', effort: 'default' };  // 'default': send no level
const EFFORT = Object.fromEntries(CHOICES.effort);
try {
  const saved = JSON.parse(localStorage.getItem('claude-options'));
  for (const k in defaults)
    if (CHOICES[k].some(c => c[0] === saved[k]) || saved[k] === 'default' && k === 'effort')
      defaults[k] = saved[k];
} catch (e) {}

let picked = {}, target = null;

// Marks Fable, which is paid for with usage credits. Drawn, so it sits exactly in the middle.
const COIN = '<svg class="coin" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" role="img" aria-label="uses usage credits"><circle cx="12" cy="12" r="10"/><path d="M15 9.2c-.5-1-1.600-1.600-3-1.600-1.700 0-3 .9-3 2.200 0 3 6 1.400 6 4.400 0 1.300-1.300 2.200-3 2.200-1.400 0-2.500-.6-3-1.600M12 5.800v1.800M12 16.400v1.800"/></svg>';

function creditNote(id) {
  const note = $(id);
  note.className = 'paid';
  note.innerHTML = COIN;
  note.append('Uses usage credits');
}

// Update where the running session can take the change, Reopen where it cannot. Never both.
const needsReopen = () => !target.live || (target.advisor_locked && picked.advisor !== 'off')
  || (target.remote && picked.remote === 'off');

function drawAction() {
  if (!target) {
    $('opts-note').textContent = 'Used by New from now on.';
    $('opts-go').textContent = 'Open';
    return;
  }
  const again = needsReopen(),
      costs = picked.model !== target.model_key
        || picked.effort !== (target.ultracode ? 'ultracode' : target.effort_key || 'default');
  $('opts-go').textContent = again ? 'Reopen' : 'Update';
  $('opts-note').textContent = !target.live
    ? 'This one can only be reopened. It has to be idle.'
    : again
    ? (target.advisor_locked && picked.advisor !== 'off'
      ? 'It started with the advisor off, so turning it on reopens it.'
      : 'Turning Remote Control off reopens it.')
    : costs ? 'Applied while it runs. The next reply uses more tokens.' : 'Applied while it runs.';
}

function drawSheet() {
  drawAction();
  // Hidden until the PC's own software knows about effort.
  $('effort-set').hidden = !pc.efforts || (pc.no_effort || []).includes(picked.model);
  // The model's own level is marked, and choosing it sends no override.
  const usual = (pc.effort_defaults || {})[picked.model];
  for (const k in CHOICES) {
    const row = $('opt-' + k);
    row.textContent = '';
    for (const [level, name] of CHOICES[k]) {
      if (k === 'model' && !MAIN.includes(level)) continue;
      if (k === 'effort' && NO_XHIGH.includes(picked.model) && level === 'xhigh') continue;
      if (level === 'ultracode' && (!pc.ultracode || NO_ULTRA.includes(picked.model))) continue;
      const b = document.createElement('button');
      b.type = 'button';
      const own = k === 'effort' && level === usual, value = own ? 'default' : level;
      b.textContent = name;
      if (paid(level)) {
        b.className = 'paid';
        b.insertAdjacentHTML('beforeend', COIN);
      }
      if (own) {
        const tag = document.createElement('small');
        tag.textContent = '(default)';
        b.append(tag);
      }
      b.setAttribute('aria-pressed', picked[k] === value || (own && picked[k] === level));
      b.onclick = () => {
        picked[k] = value;
        drawSheet();
      };
      row.append(b);
    }
  }
  drawMore();
  $('effort-note').textContent = picked.effort === 'ultracode' ? 'Many agents, uses more of your limits' : '';
  for (const k of ['model', 'advisor']) {
    const note = $('opt-' + k + '-now');
    if (paid(picked[k]))
      creditNote(note.id);
    else {
      note.className = '';
      note.textContent = k === 'model'
        ? ''
        : picked.advisor === 'off' ? 'off' : CHOICES.advisor.find(c => c[0] === picked.advisor)[1];
    }
  }
}

const paid = key => PAID.includes(key);
const labelOf = key => (CHOICES.model.find(c => c[0] === key) || [, key])[1];
let moreOpen = false;

// Older models and Opus Plan, in a drop-down so the four main ones stay clean.
function drawMore() {
  const t = $('more-models'),
      list = $('model-list'),
      other = !MAIN.includes(picked.model);
  t.hidden = !pc.models;
  t.classList.toggle('on', other);
  t.setAttribute('aria-expanded', moreOpen);
  t.firstChild.textContent = other ? labelOf(picked.model) : 'More models';
  t.lastChild.textContent = moreOpen ? '\u25b4' : '\u25be';
  list.hidden = !pc.models || !moreOpen;
  list.textContent = '';
  for (const [family, keys] of OLDER) {
    if (family === 'Haiku' && !pc.no_effort) continue;  // needs newer PC software
    const row = el('div', '');
    for (const key of keys) {
      const b = el('button', labelOf(key), picked.model === key ? 'on' : '');
      b.type = 'button';
      if (paid(key)) b.insertAdjacentHTML('beforeend', COIN);
      b.onclick = () => {
        picked.model = key;
        moreOpen = false;
        drawSheet();
      };
      row.append(b);
    }
    list.append(el('p', family), row);
  }
}

$('more-models').onclick = () => {
  moreOpen = !moreOpen;
  drawMore();
};

function openSheet(session) {
  target = session;
  picked = session
    ? {
      model: session.model_key || defaults.model,
      advisor: session.advisor_key || 'off',
      remote: session.remote ? 'on' : 'off',
      effort: session.ultracode ? 'ultracode' : session.effort_key || 'default'
    }
    : { ...defaults };
  $('opts-title').textContent = session ? session.name : 'New sessions';
  moreOpen = false;
  $('o-name-row').hidden = !(session && pc.names);
  $('o-name').value = session ? session.name : '';
  drawSheet();
  $('sheet').hidden = false;
}

const closeSheet = () => $('sheet').hidden = true;
$('opts-cancel').onclick = closeSheet;

$('sheet').onclick = e => {
  if (e.target === $('sheet')) closeSheet();
};

$('newmore').onclick = () => openSheet(null);

const optionPath = o => o.model + '/' + o.advisor + '/' + o.remote
  + (!pc.efforts
    ? ''
    : o.effort !== 'ultracode' ? '/' + o.effort : pc.ultracode ? '/xhigh/ultracode' : '/xhigh');

$('opts').onsubmit = async e => {
  e.preventDefault();
  closeSheet();
  if (!target) {
    Object.assign(defaults, picked);
    try {
      localStorage.setItem('claude-options', JSON.stringify(defaults));
    } catch (e) {}
    return openNew();
  }
  const again = needsReopen(), had = new Set((pc.sessions || []).map(s => s.pid));
  say(again ? 'Reopening\u2026' : 'Updating\u2026');
  // Sent only if you changed it, so an automatic title is not turned into a chosen name.
  const name = $('o-name').value.trim(),
      renamed = !$('o-name-row').hidden && name && name !== target.name;
  const ok = await send('claude-code-' + (again ? 'set/' : 'update/') + target.pid + '/' + optionPath(picked), renamed ? { name } : undefined);
  if (ok === null)
    say('Request failed');
  else if (ok && again) await follow(() => (pc.sessions || []).some(s => !had.has(s.pid)));
};

$('new').onclick = openNew;

async function openNew() {
  const had = new Set((pc.sessions || []).map(s => s.pid));
  $('new').disabled = true;
  say('Opening\u2026');
  if (!await send('claude-code/' + optionPath(defaults)))
    say('Request failed');
  else await follow(() => (pc.sessions || []).some(s => !had.has(s.pid)));
  $('new').disabled = false;
}

const rd = $('rd');

// The PC says what its ID is; remembered so it still shows while the PC is off.
let rdId = rd.dataset.id;
try {
  const kept = localStorage.getItem('rustdesk-number');
  if (/^\d{6,12}$/.test(kept)) rdId = kept;
} catch (e) {}

// Hidden unless you ask for it; Copy works either way.
let rdShown = false;
try { rdShown = localStorage.getItem('rustdesk-id') === 'shown'; } catch (e) {}

function drawId() {
  const rdText = rdId.replace(/\B(?=(\d{3})+$)/g, ' ');
  rd.querySelector('b').textContent = rdShown ? rdText : rdText.replace(/\d/g, '*');
  $('rd-show').textContent = rdShown ? 'Hide' : 'Show';
  $('rd-show').setAttribute('aria-pressed', rdShown);
}

drawId();

$('rd-show').onclick = () => {
  rdShown = !rdShown;
  drawId();
  try {
    localStorage.setItem('rustdesk-id', rdShown ? 'shown' : 'hidden');
  } catch (e) {}
};

async function copy(button, text) {
  try {
    await navigator.clipboard.writeText(text);
    button.textContent = 'Copied';
  } catch (e) { button.textContent = 'Failed'; }
  setTimeout(() => button.textContent = 'Copy', 2000);
}

$('rd-copy').onclick = () => copy($('rd-copy'), rdId);

// How to SSH in. The PC says it once it has an SSH server; remembered and hidden like the RustDesk ID.
// Only a plain name and address are taken: it is pasted into a terminal.
const SSH_LOGIN = /^[A-Za-z_][\w.-]{0,31}@(\d{1,3}\.){3}\d{1,3}$/;
let sshLogin = '', sshShown = false;
try {
  const kept = localStorage.getItem('ssh-login');
  if (SSH_LOGIN.test(kept)) sshLogin = kept;
  sshShown = localStorage.getItem('ssh-command') === 'shown';
} catch (e) {}

function drawSsh() {
  $('ssh').hidden = !sshLogin;
  $('ssh-cmd').textContent = 'ssh ' + (sshShown ? sshLogin : sshLogin.replace(/[^@.]/g, '*'));
  $('ssh-show').textContent = sshShown ? 'Hide' : 'Show';
  $('ssh-show').setAttribute('aria-pressed', sshShown);
}

// '' means the PC no longer has an SSH server. Older PC software says nothing.
function heardSsh(said) {
  if (said === sshLogin || !(said === '' || SSH_LOGIN.test(said))) return;
  sshLogin = said;
  drawSsh();
  try { localStorage.setItem('ssh-login', said); } catch (e) {}
}

drawSsh();

$('ssh-show').onclick = () => {
  sshShown = !sshShown;
  drawSsh();
  try {
    localStorage.setItem('ssh-command', sshShown ? 'shown' : 'hidden');
  } catch (e) {}
};

// Each Copy takes the command in its own row; the first takes the real one, shown or not.
$('ssh').onclick = e => {
  const b = e.target.closest('.copy');
  if (b) copy(b, b.id === 'ssh-copy' ? 'ssh ' + sshLogin : b.parentElement.querySelector('b').textContent);
};

$('ways-open').onclick = () => {
  const open = $('ways').hidden;
  $('ways').hidden = !open;
  $('ways-open').setAttribute('aria-expanded', open);
};

function disarm() {
  clearTimeout(armTimer);
  if (armed) armed.classList.remove('armed');
  armed = null;
}

for (const b of tiles)
  b.onclick = async () => {
    if (b.dataset.confirm && armed !== b) {
      disarm();
      show(document.body.dataset.state);  // give another button its own words back
      armed = b;
      b.classList.add('armed');
      const dark = document.body.dataset.state === 'dark';
      label(b, b.dataset.confirm, dark && b.dataset.action === 'sleep' ? 'Training will pause' : original.get(b)[0]);
      armTimer = setTimeout(() => {
        disarm();
        refresh();
      }, 3000);
      return;
    }
    disarm();
    const action = b.dataset.action;
    say('Sending\u2026');
    const ok = await send(action);
    if (ok === null) say(b.dataset.needs === 'on' ? 'Sent' : 'Request failed');
    if (ok !== false && (['sleep', 'shutdown', 'restart'].includes(action))) left(action);
    if (ok && action.startsWith('claude-desktop')) {
      const open = action === 'claude-desktop';
      await follow(() => !!pc.claude_desktop === open);
    } else if (b.dataset.needs === 'on') setTimeout(refresh, 1000);
  };

// Every second while it is off, every 2 s once it is on, and at once when the page is brought back.
let tick = 0;
setInterval(() => {
  if (!document.hidden && (waking() || !pc.session || ++tick % 2 === 0)) refresh();
}, 1000);

document.addEventListener('visibilitychange', () => {
  if (!document.hidden) refresh();
});

addEventListener('pageshow', refresh);
refresh();
