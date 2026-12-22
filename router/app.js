const PC = 'https://' + '{{PC_HOST}}';
const POST = { method: 'POST', headers: { 'X-PC-Control': '1' } };  // what both servers ask of an action
const $ = id => document.getElementById(id);
const q = (sel, root = document) => root.querySelector(sel);
// An element with its attributes and children. Never a style attribute: the router's CSP drops it. Use el.style.x.
const h = (tag, attrs = {}, ...kids) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'class') e.className = v;
    else if (k.startsWith('on')) e[k] = v;
    else if (k !== 'style' && v !== false && v !== null && v !== undefined) e.setAttribute(k, v === true ? '' : v);
  }
  e.append(...kids.filter(k => k !== null && k !== false && k !== undefined));
  return e;
};
const icon = d => {
  const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  s.setAttribute('viewBox', '0 0 24 24');
  s.setAttribute('aria-hidden', 'true');
  s.innerHTML = d;  // only ever the constant strings below
  return s;
};
const I = {
  power: '<path d="M12 3v8"/><path d="M6.8 6.8a7.5 7.5 0 1 0 10.4 0"/>',
  restart: '<path d="M20 12a8 8 0 1 1-2.4-5.7"/><path d="M20 4v5h-5"/>',
  moon: '<path d="M20 14.5A8.5 8.5 0 0 1 9.5 4a8.5 8.5 0 1 0 10.5 10.5z"/>',
  lock: '<rect x="5" y="10.5" width="14" height="10" rx="2.5"/><path d="M8 10.5V7.5a4 4 0 0 1 8 0v3"/>',
  screen: '<rect x="3" y="4.5" width="18" height="12" rx="2"/><path d="M9 20h6M12 16.5V20"/>',
  desk: '<rect x="3" y="4.5" width="18" height="15" rx="2.5"/><path d="M3 9h18M6.5 7h.01M9 7h.01"/>',
  code: '<rect x="3" y="4.5" width="18" height="15" rx="2.5"/><path d="m7 10 3 2.5L7 15M12.5 15H17"/>',
  home: '<path d="M4 11 12 4l8 7"/><path d="M6 10v9h12v-9"/>',
  folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2.5h8a2 2 0 0 1 2 2V17a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  chart: '<path d="M5 20V12M12 20V4M19 20v-6"/>',
  coin: '<circle cx="12" cy="12" r="10"/><path d="M15 9.2c-.5-1-1.6-1.6-3-1.6-1.7 0-3 .9-3 2.2 0 3 6 1.4 6 4.4 0 1.3-1.3 2.2-3 2.2-1.4 0-2.5-.6-3-1.6M12 5.8v1.8M12 16.4v1.8"/>',  // the mark for what is paid for with usage credits
  bulb: '<path d="M9 18h6M10 21.5h4M8 13a6 6 0 1 1 8 0c-.8.7-1 1.4-1 2H9c0-.6-.2-1.3-1-2Z"/>',  // the advisor
  keyboard: '<rect x="2" y="6" width="20" height="12" rx="3"/><path d="M6 10h.01M10 10h.01M14 10h.01M18 10h.01M8 14h8"/>',  // From PC
  gear: '<path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/><circle cx="12" cy="12" r="3"/>'
};
const buzz = ms => { try { navigator.vibrate && navigator.vibrate(ms); } catch (e) {} };
const GONE = { sleep: ['Sleeping', 'Turn on to wake it'], shutdown: ['Shut down', 'Turn on to start it'], restart: ['Restarting', 'This can take a minute'] };
const LEAVING = { sleep: 'Going to sleep', shutdown: 'Shutting down', restart: 'Restarting' };
let goneWhy = '', leaving = '', leftAt = 0;

const TEXT = {
  off: ['Off', 'Asleep or shut down'],
  waking: ['Waking', 'This can take a minute'],
  on: ['On', 'Desktop not ready'],
  session: ['On', 'Ready'],
  dark: ['Screen off', 'PC is still working'],
  offline: ['Offline', 'Router not reachable'],
  checking: ['…', 'Checking']
};

let wakingUntil = 0,
    closing = 0,
    pc = {},
    epoch = 0,
    inflight = null;
const gone = new Map();  // sessions just closed: hidden until the PC confirms

/* ---------- controls you can drag ---------- */
// One row of choices with a thumb: tap one, drag across, or use the arrow keys.
function segmented(items, value, onPick, label) {
  const bar = h('div', { class: 'seg', role: 'radiogroup', 'aria-label': label });
  const thumb = h('span', { class: 'thumb', 'aria-hidden': 'true' });
  bar.append(thumb);
  bar.style.setProperty('--n', items.length);
  let index = items.findIndex(i => i.value === value);  // -1: nothing picked
  const buttons = items.map((it, n) => {
    const b = h('button', { type: 'button', role: 'radio', onclick: () => choose(n) }, ...[].concat(it.label));
    if (it.aria) b.setAttribute('aria-label', it.aria);
    bar.append(b);
    return b;
  });
  const paint = at => buttons.forEach((b, n) => {
    b.classList.toggle('on', n === at);
    b.setAttribute('aria-checked', n === index);
    b.tabIndex = n === Math.max(0, index) ? 0 : -1;
  });
  const place = () => { bar.classList.toggle('empty', index < 0); bar.style.setProperty('--i', Math.max(0, index)); paint(index); };
  function choose(n) {
    const changed = n !== index;
    index = n;
    place();
    if (changed) { buzz(8); onPick(items[n].value); }
    else if (bar.onSame) bar.onSame(items[n].value);
  }
  let start = null, dragged = false;
  const position = x => {
    const r = bar.getBoundingClientRect(), pad = parseFloat(getComputedStyle(bar).paddingLeft) || 0;
    const w = (r.width - 2 * pad) / items.length;
    return Math.min(items.length - 1, Math.max(0, (x - r.left - pad) / w - 0.5));
  };
  bar.onpointerdown = e => { if (e.button) return; start = { x: e.clientX, y: e.clientY, id: e.pointerId }; dragged = false; };
  bar.onpointermove = e => {
    if (!start || e.pointerId !== start.id) return;
    if (!dragged) {
      const dx = Math.abs(e.clientX - start.x);
      if (dx < 7 || dx < Math.abs(e.clientY - start.y)) return;
      dragged = true;
      bar.classList.add('drag');
      try { bar.setPointerCapture(e.pointerId); } catch (x) {}
    }
    const at = position(e.clientX);
    bar.style.setProperty('--i', at);
    paint(Math.round(at));
  };
  const end = e => {
    if (!start || e.pointerId !== start.id) return;
    start = null;
    if (!dragged) return;
    bar.classList.remove('drag');
    if (e.type === 'pointercancel') place();
    else choose(Math.round(position(e.clientX)));
    place();
  };
  bar.onpointerup = bar.onpointercancel = end;
  // The click that follows a drag is not a tap.
  bar.addEventListener('click', e => { if (dragged) { e.stopPropagation(); e.preventDefault(); dragged = false; } }, true);
  bar.onkeydown = e => {
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
    if (!step) return;
    e.preventDefault();
    choose((Math.max(0, index) + step + items.length) % items.length);
    buttons[index].focus();
  };
  bar.set = v => { index = items.findIndex(i => i.value === v); place(); };
  place();
  return bar;
}

// An on/off switch: tap it, or drag its knob.
function switcher(el, get, set) {
  let x = null, dragged = false;
  el.setAttribute('role', 'switch');
  el.sync = () => el.setAttribute('aria-checked', !!get());
  el.onpointerdown = e => { x = e.clientX; dragged = false; };
  el.onpointerup = e => {
    if (x !== null && Math.abs(e.clientX - x) > 12) {
      dragged = true;
      const want = e.clientX > x;
      if (want !== !!get()) { buzz(10); set(want); el.sync(); }
    }
    x = null;
  };
  el.onclick = () => {
    if (dragged) { dragged = false; return; }
    buzz(10);
    set(!get());
    el.sync();
  };
  el.sync();
  return el;
}

// For things that are hard to take back. Slide (or press Enter twice) so a stray tap does nothing.
function slideToConfirm({ title, note, glyph, red, run }) {
  const el = h('div', { class: 'slide' + (red ? ' red' : ''), role: 'button', tabindex: '0', 'aria-label': 'Slide to ' + title.toLowerCase() + '. Or press Enter twice.' });
  const text = h('b', {}, title), sub = h('small', {}, note || 'Slide to confirm');
  el.append(h('span', { class: 'fill' }), h('span', { class: 'label' }, text, sub), h('span', { class: 'knob' }, icon(glyph)));
  let from = null, max = 0, x = 0, armed = false;
  const finish = () => {
    if (el.classList.contains('done')) return;
    armed = false;
    el.style.setProperty('--x', max + 'px');
    el.classList.add('done');
    buzz([15, 40, 25]);
    setTimeout(run, 260);
  };
  const measure = () => { const k = q('.knob', el); max = el.clientWidth - k.offsetWidth - 2 * k.offsetLeft; };
  el.onpointerdown = e => {
    measure();
    if (e.clientX - el.getBoundingClientRect().left > el.clientHeight * 1.4) {  // not on the knob: show the way
      el.style.setProperty('--x', '22px');
      setTimeout(() => el.style.setProperty('--x', '0px'), 180);
      return;
    }
    from = e.clientX; x = 0;
    el.classList.add('drag');
    try { el.setPointerCapture(e.pointerId); } catch (x) {}
  };
  el.onpointermove = e => {
    if (from === null) return;
    x = Math.min(max, Math.max(0, e.clientX - from));
    el.style.setProperty('--x', x + 'px');
  };
  el.onpointerup = el.onpointercancel = e => {
    if (from === null) return;
    from = null;
    el.classList.remove('drag');
    if (e.type === 'pointerup' && x > max * 0.85) finish();
    else el.style.setProperty('--x', '0px');
  };
  el.onkeydown = e => {
    if (e.key !== 'Enter' && e.key !== ' ') return;
    e.preventDefault();
    if (e.repeat) return;
    if (armed) { measure(); finish(); return; }
    armed = true;
    sub.textContent = 'Press Enter again';
    setTimeout(() => { armed = false; sub.textContent = note || 'Slide to confirm'; }, 3000);
  };
  return el;
}

// Hold to confirm, for the steps that cannot be taken back (used by the project sheets).
function holdButton(title, note, glyph, red, run, ms) {
  const b = h('button', { type: 'button', class: 'btn wide hold press ' + (red ? 'danger' : '') });
  b.style.setProperty('--hold', ms + 'ms');
  b.append(h('span', { class: 'fill' }), h('span', {}, (ms > 1000 ? 'Hold ' + ms / 1000 + ' seconds to ' : 'Hold to ') + title.toLowerCase() + (note ? ' · ' + note : '')));
  let t = null;
  const stop = () => { clearTimeout(t); t = null; b.classList.remove('holding'); };
  const go = () => {
    if (b.disabled || t) return;
    b.classList.add('holding');
    t = setTimeout(() => { stop(); buzz([15, 40, 25]); run(); }, ms);
  };
  b.onpointerdown = go;
  b.onpointerup = b.onpointerleave = b.onpointercancel = stop;
  b.onkeydown = e => { if ((e.key === 'Enter' || e.key === ' ') && !e.repeat) { e.preventDefault(); go(); } };
  b.onkeyup = stop;
  b.oncontextmenu = e => e.preventDefault();
  return b;
}

/* ---------- sheets and the toast ---------- */
let sheetOpen = null;
function closeSheet(now) {
  const s = sheetOpen;
  if (!s) return;
  sheetOpen = null;
  s.veil.classList.remove('show');
  removeEventListener('keydown', s.key);
  if (now) s.veil.remove();
  else setTimeout(() => s.veil.remove(), 320);
  if (s.from && s.from.isConnected) s.from.focus({ preventScroll: true });
}
function openSheet(label, body, { actions, cls = '', anchor } = {}) {
  closeSheet(true);
  $('toast').classList.remove('show');
  const from = document.activeElement;
  const panel = h('div', { class: 'panel ' + cls, role: 'dialog', 'aria-modal': 'true', 'aria-label': label, tabindex: '-1' });
  const grab = h('div', { class: 'grab' });
  // A quick flick must not count as a scroll, or the next tap is swallowed.
  grab.addEventListener('touchmove', e => e.preventDefault(), { passive: false });
  panel.append(grab, h('div', { class: 'body' }, ...body));
  if (actions) panel.append(h('div', { class: 'actions' }, ...actions));
  const veil = h('div', { id: 'veil', onclick: e => { if (e.target === veil) closeSheet(); } }, panel);
  document.body.append(veil);
  if (anchor && layout !== 'phone') {  // a small menu under its button, not a dialog
    veil.classList.add('pop');
    panel.classList.add('popover');
    const r = anchor.getBoundingClientRect();
    panel.style.top = r.bottom + 8 + 'px';
    panel.style.right = Math.max(8, innerWidth - r.right) + 'px';
  }
  let y = null, dy = 0, t0 = 0;
  grab.onpointerdown = e => { if (layout !== 'phone') return; y = e.clientY; dy = 0; t0 = e.timeStamp; panel.classList.add('drag'); try { grab.setPointerCapture(e.pointerId); } catch (x) {} };
  grab.onpointermove = e => { if (y === null) return; dy = Math.max(0, e.clientY - y); panel.style.transform = 'translateY(' + dy + 'px)'; };
  grab.onpointerup = grab.onpointercancel = e => {
    if (y === null) return;
    y = null;
    panel.classList.remove('drag');
    panel.style.transform = '';
    if (dy > panel.offsetHeight * 0.28 || (dy > 40 && dy / (e.timeStamp - t0) > 0.6)) closeSheet();
  };
  const key = e => {
    if (e.key === 'Escape') closeSheet();
    if (e.key === 'Tab') {
      const f = [...panel.querySelectorAll('button:not(:disabled),input,[tabindex="0"]')].filter(x => x.offsetParent);
      if (!f.length) return;
      const first = f[0], last = f[f.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && (document.activeElement === last || !panel.contains(document.activeElement))) { e.preventDefault(); first.focus(); }
    }
  };
  addEventListener('keydown', key);
  sheetOpen = { veil, panel, key, from };
  veil.offsetWidth;  // start from the closed position
  veil.classList.add('show');
  panel.focus({ preventScroll: true });
  return panel;
}
const cancel = (text = 'Cancel') => h('button', { type: 'button', class: 'btn press', onclick: () => closeSheet() }, text);

let toastTimer = 0;
// A short message at the bottom: what the PC said, or what the page is doing.
function toast(text) {
  const t = $('toast');
  clearTimeout(toastTimer);
  t.textContent = text;
  t.classList.add('show');
  toastTimer = setTimeout(() => t.classList.remove('show'), 3000);
}

// The big word says what the PC is doing right now.
function headline(state) {
  if ((state === 'off' || state === 'waking') && restarting()) return GONE.restart;
  // A restart's own words are only used above: past the limit it is just off.
  if (state === 'off') return (goneWhy !== 'restart' && GONE[goneWhy]) || TEXT.off;
  if (state !== 'on' && state !== 'session' && state !== 'dark') return TEXT[state];
  if (leaving && Date.now() - leftAt < 60000) return [LEAVING[leaving], 'Just a moment'];
  if (state === 'on')
    return pc.login ? ['Ready to log in', ''] : TEXT.on;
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

/* ---------- what is shown ---------- */
// What the page is open on, so the offline screen says "this phone", "this tablet" or "this computer".
// A browser cannot tell a laptop from a desktop, so both are a computer.
const DEVICES = {
  phone: '<rect x="7" y="2.5" width="10" height="19" rx="2.5"/><path d="M11 18.5h2"/>',
  tablet: '<rect x="3.5" y="3" width="17" height="18" rx="2.5"/><path d="M11 18h2"/>',
  computer: '<rect x="4" y="4.5" width="16" height="11" rx="1.5"/><path d="M2 19h20"/>'
};

function detectDevice() {
  const ua = navigator.userAgent, data = navigator.userAgentData;
  if (/iPad|Tablet|PlayBook|Silk|Kindle/i.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1) || (/Android/i.test(ua) && !/Mobile/i.test(ua))) return 'tablet';
  if ((data && data.mobile) || /iPhone|iPod|Android.*Mobile|Mobile Safari|Windows Phone/i.test(ua)) return 'phone';
  return 'computer';
}

const device = detectDevice();
const NETWORDS = { offline: ['Can’t reach home', ''], checking: ['Connecting', 'Reaching your PC through the router at home'] };
let lastCheck = Date.now(), triedAgain = false, tryingUntil = 0, shown = '', appShown = false;

// "last try" is the last check that finished, so it does not claim a try that is still going.
function drawAuto() {
  const s = Math.round((Date.now() - lastCheck) / 1000);
  $('auto').textContent = (triedAgain ? 'Still no answer. ' : '') + 'It keeps trying by itself · last try '
    + (s < 5 ? 'just now' : s < 60 ? s + ' seconds ago' : Math.round(s / 60) + ' min ago');
}

setInterval(() => {
  if (document.body.dataset.state === 'offline') drawAuto();
}, 1000);

function show(state) {
  // Right after Try again, "Trying" stays up long enough to be seen.
  if (state === 'offline' && Date.now() < tryingUntil) {
    setTimeout(() => {
      if (document.body.dataset.state === 'checking') show('offline');
    }, tryingUntil - Date.now() + 20);
    return;
  }
  const body = document.body, session = state === 'session' || state === 'dark';
  body.dataset.state = state;
  const up = state === 'on' || session, net = state === 'offline' || state === 'checking',
      login = state === 'on' && !!pc.login;
  // Only offered when the PC says nobody is logged in.
  body.toggleAttribute('data-login', login);
  body.toggleAttribute('data-restarting', restarting());
  const [title, sub] = headline(state);
  $('app').dataset.up = up;
  const key = state + title;
  if (key !== shown) {
    shown = key;
    for (const e of [$('status'), $('offwords'), $('logwords')]) {
      e.classList.remove('swap');
      void e.offsetWidth;
      e.classList.add('swap');
    }
  }
  $('title').textContent = $('offtitle').textContent = title;
  $('detail').textContent = $('offdetail').textContent = sub;
  const busy = state === 'waking' || state === 'checking' || ((state === 'off') && restarting());
  for (const d of document.querySelectorAll('.dot')) d.classList.toggle('busy', busy);
  // No answer from the router, or not asked yet: a screen of its own, with what to check and a way to try again.
  $('offstage').hidden = !net;
  $('offstage').dataset.mode = state;
  if (net) {
    const [t, d] = NETWORDS[state];
    q('#me svg').innerHTML = DEVICES[device];
    q('#me small').textContent = 'This ' + device;
    $('check1').textContent = 'Turn on Tailscale on this ' + device;
    $('check2').textContent = 'Check this ' + device + ' has internet';
    if ($('nettitle').textContent !== t) {
      const w = $('networds');
      w.classList.remove('swap');
      void w.offsetWidth;
      w.classList.add('swap');
    }
    $('nettitle').textContent = t;
    $('netdetail').textContent = d || 'This ' + device + ' can’t reach the router at home.';
    $('checks').hidden = $('auto').hidden = state !== 'offline';
    $('retry').disabled = state === 'checking';
    q('#retry span').textContent = state === 'checking' ? 'Trying…' : 'Try again';
    drawAuto();
  }
  $('sleeping').hidden = up || net;
  // Logged out is a screen of its own: the words, Log in, and RustDesk and SSH, which work at the login screen.
  $('loginstage').hidden = !login;
  drawOr();
  if (login && $('connect').parentElement !== $('loginslot')) $('loginslot').append($('connect'));
  else if (!login && $('connect').parentElement === $('loginslot')) arrange(true);
  q('.hero').hidden = (!up || login) && layout === 'phone';
  $('panes').hidden = $('nav').hidden = !up || login;
  $('power').hidden = !up;
  $('quick').hidden = q('.sep').hidden = $('status').hidden = !up || login;
  $('wake').hidden = !(state === 'off' || state === 'waking') || restarting();
  $('wake').classList.toggle('waking', state === 'waking');
  $('wake').disabled = state === 'waking';
  q('#wake b').textContent = state === 'waking' ? 'Waking…' : 'Turn on';
  for (const b of document.querySelectorAll('.newsession')) b.disabled = !session;
  for (const b of quickSwitches) b.sync();
  const app = up && !login;
  if (app && !appShown) {
    document.querySelectorAll('.pane>*,#quick>*').forEach((e, i) => {
      e.style.setProperty('--d', i % 6);
      e.classList.remove('enter');
      void e.offsetWidth;
      e.classList.add('enter');
      e.addEventListener('animationend', () => e.classList.remove('enter'), { once: true });
    });
  }
  appShown = app;
}

/* ---------- Power, Screen, Lock and Claude Desktop ---------- */
// Sleep, Restart and Shut down: slide to confirm. What follows is what the buttons always did.
async function power(action) {
  say('Sending…');
  const ok = await send(action);
  if (ok === null) say('Sent');
  if (ok !== false) left(action);
  setTimeout(refresh, 1000);
}

function openPower() {
  const act = kind => () => { closeSheet(); power(kind); };
  openSheet('Power', [
    h('h2', {}, 'Power'),
    slideToConfirm({ title: 'Sleep', note: pc.screen_off ? 'Training will pause' : 'Wakes locked', glyph: I.moon, run: act('sleep') }),
    slideToConfirm({ title: 'Restart', note: 'Starts locked', glyph: I.restart, run: act('restart') }),
    slideToConfirm({ title: 'Shut down', note: 'Starts locked', glyph: I.power, red: true, run: act('shutdown') })
  ], { actions: [h('span', { class: 'spacer' }), cancel()], anchor: $('power') });
}

// One tap on a switch: send it and watch for what the PC reports.
async function act(action) {
  say('Sending…');
  const ok = await send(action);
  if (ok === null) say('Request failed');
  if (ok && action.startsWith('claude-desktop')) {
    const open = action === 'claude-desktop';
    await follow(() => !!pc.claude_desktop === open);
  }
}

// Each button says what state the thing is in, and under that what a tap does. Its width never changes.
const quickSwitches = [];
function stateButton(key, glyph, read, tap) {
  const b = h('button', { type: 'button', class: 'quick press', 'data-k': key });
  const bold = h('b', {}), hint = h('small', {});
  b.append(icon(glyph), h('span', { class: 't' }, bold, hint));
  b.sync = () => {
    const [text, sub, lit, off] = read();
    if (bold.textContent && bold.textContent !== text) { bold.classList.remove('swap'); void bold.offsetWidth; bold.classList.add('swap'); }
    bold.textContent = text;
    hint.textContent = sub;
    b.classList.toggle('lit', !!lit);
    b.disabled = !!off;
  };
  b.onclick = () => { buzz(10); tap(b); };
  b.sync();
  quickSwitches.push(b);
  return b;
}

function askUnlock() {
  openSheet('Unlock', [
    h('h2', {}, 'Unlock the PC?'),
    h('p', {}, 'Anyone at the screen will be able to use it.'),
    slideToConfirm({ title: 'Unlock', glyph: I.lock, run: () => { closeSheet(); act('unlock'); } })
  ], { actions: [h('span', { class: 'spacer' }), cancel()], anchor: q('.quick[data-k=lock]') });
}

// Closing Claude Desktop needs a second tap within three seconds.
let desktopSure = false, desktopTimer = 0;
const inSession = () => document.body.dataset.state === 'session' || document.body.dataset.state === 'dark';
const syncQuick = () => { for (const b of quickSwitches) b.sync(); };

function addQuick() {
  // Without a login there is nothing for these to work on.
  const need = sub => inSession() ? sub : 'Log in first', off = () => !inSession();
  $('quick').append(
    stateButton('screen', I.screen,
      () => pc.screen_off ? ['Screen off', need('Tap to turn on'), true, off()] : ['Screen on', need('Tap to turn off'), false, off()],
      () => act(pc.screen_off ? 'screen-on' : 'screen-off')),
    stateButton('lock', I.lock,
      () => pc.locked ? ['Locked', need('Tap to unlock'), true, off()] : ['Unlocked', need('Tap to lock'), false, off()],
      () => pc.locked ? askUnlock() : act('lock')),
    stateButton('desktop', I.desk,
      () => pc.claude_desktop
        ? desktopSure ? ['Sure?', need('Tap again to close'), true, off()] : ['Claude Desktop', need('Open · tap to close'), true, off()]
        : ['Claude Desktop', need('Closed · tap to open'), false, off()],
      () => {
        if (!pc.claude_desktop) return act('claude-desktop');
        clearTimeout(desktopTimer);
        if (desktopSure) {
          desktopSure = false;
          syncQuick();
          return act('claude-desktop-close');
        }
        desktopSure = true;
        desktopTimer = setTimeout(() => {
          desktopSure = false;
          syncQuick();
          refresh();
        }, 3000);
        syncQuick();
      }));
}

/* ---------- layout: tabs on a phone, columns on a tablet and a computer ---------- */
let layout = '', tab = 'home', tabBar = null, tabKey = '';
// Each tab is there only when the PC can show it.
const TABS = [
  ['home', 'PC', I.home, () => true],
  ['claude', 'Claude', I.code, () => true],
  ['projects', 'Projects', I.folder, () => !!pc.projects],
  ['stats', 'Stats', I.chart, () => !!(pc.session && pc.stats)]
];
const tabsNow = () => TABS.filter(t => t[3]());
const phoneQuery = matchMedia('(max-width:699px), (max-height:499px)'), deskQuery = matchMedia('(min-width:1200px)');

function showTab(name) {
  if (!tabsNow().some(t => t[0] === name)) name = 'home';
  tab = name;
  if (layout !== 'phone') return;
  const i = TABS.findIndex(t => t[0] === name);
  $('panes').style.transform = 'translateX(' + -100 * i + '%)';
  if (tabBar) tabBar.set(name);
  [...$('panes').children].forEach((p, n) => { p.inert = n !== i; });
  if (name === 'stats') loadStats();
}

// The bottom bar follows what the PC offers.
function drawTabs() {
  const now = tabsNow(), key = now.map(t => t[0]).join();
  if (key === tabKey) return;
  tabKey = key;
  tabBar = segmented(now.map(([value, label, g]) => ({ value, label: [icon(g), label] })), tab, v => showTab(v), 'Sections');
  $('nav').replaceChildren(tabBar);
  if (!now.some(t => t[0] === tab)) showTab('home');
}

// `keepSheet`: only the Connect card is being put back, nothing about the layout changed.
function arrange(keepSheet) {
  layout = phoneQuery.matches ? 'phone' : deskQuery.matches ? 'desktop' : 'tablet';
  $('app').dataset.layout = layout;
  document.body.dataset.layout = layout;
  if (!keepSheet) closeSheet(true);
  const panes = $('panes'), [p1, p2, p3, p4] = panes.children;
  panes.style.transform = '';
  [...panes.children].forEach(p => { p.inert = false; });
  const [quick, claude, connect, usage, projects, stats, updcard] = ['quick', 'claude', 'connect', 'usage', 'projects', 'stats', 'updcard'].map($);
  stats.classList.remove('grow');
  if (layout === 'phone') {
    p1.append(updcard, quick, usage, connect);
    p2.append(claude);
    p3.append(projects);
    p4.append(stats);
  } else {
    q('.top').insertBefore(quick, q('.sep'));
    p1.append(claude, stats);
    p2.append(updcard, connect, usage, projects);
    stats.classList.add('grow');
  }
  showTab(tab);
}

function swipeTabs() {
  const panes = $('panes');
  let s = null;
  panes.addEventListener('pointerdown', e => {
    // A swipe starting on something that is itself dragged belongs to that thing.
    if (layout !== 'phone' || e.pointerType === 'mouse' || e.target.closest('.seg,.slide,[role=switch],input,.chart')) return;
    s = { x: e.clientX, y: e.clientY, id: e.pointerId, on: false, t: e.timeStamp };
  });
  panes.addEventListener('pointermove', e => {
    if (!s || e.pointerId !== s.id) return;
    const dx = e.clientX - s.x;
    if (!s.on) {
      if (Math.abs(e.clientY - s.y) > 10) { s = null; return; }
      if (Math.abs(dx) < 12) return;
      s.on = true;
      panes.classList.add('drag');
      try { panes.setPointerCapture(e.pointerId); } catch (x) {}
    }
    const order = tabsNow().map(t => t[0]), at = order.indexOf(tab), i = TABS.findIndex(t => t[0] === tab);
    const give = (at === 0 && dx > 0) || (at === order.length - 1 && dx < 0) ? 0.25 : 1;
    panes.style.transform = 'translateX(calc(' + -100 * i + '% + ' + dx * give + 'px))';
  });
  const end = e => {
    if (!s || e.pointerId !== s.id) return;
    const was = s;
    s = null;
    if (!was.on) return;
    panes.classList.remove('drag');
    const order = tabsNow().map(t => t[0]);
    let i = order.indexOf(tab);
    const dx = e.clientX - was.x, fast = Math.abs(dx) / (e.timeStamp - was.t) > 0.45;
    if (e.type === 'pointerup' && (Math.abs(dx) > panes.clientWidth * 0.3 || (fast && Math.abs(dx) > 30))) i += dx < 0 ? 1 : -1;
    showTab(order[Math.min(order.length - 1, Math.max(0, i))]);
    // The tap that ends a swipe must not press what is under the finger.
    const stop = ev => { ev.stopPropagation(); ev.preventDefault(); };
    panes.addEventListener('click', stop, { capture: true, once: true });
    setTimeout(() => panes.removeEventListener('click', stop, true), 50);
  };
  panes.addEventListener('pointerup', end);
  panes.addEventListener('pointercancel', end);
}

// Usage: one meter for each limit, then the credits. Changed in place, so the bars do not grow again every time the PC answers.
function drawUsage() {
  const u = pc.usage, box = $('usage'), bars = $('bars');
  box.hidden = !u;
  if (!u) {
    bars.textContent = '';
    delete bars.dataset.limits;
    return;
  }
  const clock = { hour: '2-digit', minute: '2-digit' }, limits = u.limits || [], key = limits.map(l => l.name).join('\n');
  if (bars.dataset.limits !== key || bars.children.length !== limits.length) {
    bars.dataset.limits = key;
    bars.replaceChildren(...limits.map(() => h('div', { class: 'meter' },
      h('div', { class: 'row' }, h('b'), h('small')),
      h('div', { class: 'track', role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100' }, h('i')))));
  }
  limits.forEach((l, n) => {
    const row = bars.children[n], track = row.lastChild, fill = track.firstChild,
        percent = Math.max(0, Math.min(100, Number(l.percent) || 0)), when = new Date(l.resets);
    row.firstChild.firstChild.textContent = l.name;
    row.firstChild.lastChild.textContent = l.percent + '% · resets '
      + (isNaN(when) ? 'later' : when - Date.now() < 864e5
        ? when.toLocaleTimeString([], clock)
        : when.toLocaleDateString([], { month: 'short', day: 'numeric' }));
    fill.style.width = percent + '%';
    fill.classList.toggle('high', !!l.high);
    track.setAttribute('aria-valuenow', percent);
    track.setAttribute('aria-label', l.name);
  });
  const c = u.credits, parts = [], cash = v => v.endsWith(' USD') ? '$' + v.slice(0, -4) : v;
  $('money').hidden = !c;
  if (c) {
    $('left').textContent = c.left ? cash(c.left) : 'Not reported';
    parts.push(c.on ? 'Credits on' : 'Credits off');
    if (c.used) parts.push(cash(c.used) + ' used');
  }
  parts.push(new Date(u.at).toLocaleTimeString([], clock));
  $('credits').textContent = parts.join(' · ');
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
  const rows = [];
  for (const x of p.list) {
    const info = h('div', {}, h('span', {}, x.name)), r = x.review;
    if (r) {
      let text = REVIEW[r.state];
      if (r.state === 'running' && r.at)
        text += ' ' + Math.max(0, Math.floor((Date.now() / 1000 - r.at) / 60)) + ' min';
      else if (r.at) text += ' ' + clockTime(r.at);
      info.append(h('div', { class: 'doing ' + (r.state === 'running' ? 'working' : r.state === 'failed' ? 'waiting' : 'idle') }, text));
    } else if (x.trusted === false)
      info.append(h('small', {}, 'Not trusted yet'));
    else if (!x.git) info.append(h('small', {}, 'Not a git project'));
    // A folder Claude Code has not been told to trust is opened on the PC first: its sheet says why.
    rows.push(h('li', {}, info,
      p.open || x.trusted === false ? h('button', { type: 'button', class: 'btn press', 'aria-label': 'Open Claude Code in ' + x.name, onclick: () => x.trusted === false ? openProject(x) : openHere(x) }, 'Open') : null,
      h('button', { type: 'button', class: 'small-btn press', 'aria-label': 'Options for ' + x.name, onclick: () => openProject(x) }, '⋯')));
  }
  for (const j of p.jobs || [])
    rows.unshift(h('li', {}, h('div', {}, h('span', {}, j.name), h('div', { class: 'doing ' + (j.state === 'cloning' ? 'working' : 'waiting') },
      j.state === 'cloning' ? 'Cloning…' + (j.percent === null ? '' : ' ' + j.percent + '%') : 'Clone failed: ' + j.error))));
  if (!p.list.length && !(p.jobs || []).length) rows.push(h('li', {}, 'No project folders'));
  $('plist').replaceChildren(...rows);
}

// Is this sheet still the one on screen? An answer that comes after it was closed is ignored.
const sheetIs = panel => !!panel && !!sheetOpen && sheetOpen.panel === panel;
const stack = (...kids) => h('div', { class: 'stack' }, ...kids);
const line = (text, cls) => h('p', cls ? { class: cls } : {}, text);

function openProject(x) {
  const kids = [h('h2', {}, x.name)];
  if (x.trusted === false) {
    kids.push(line('Claude Code has to ask you if you trust this folder. Open it, then connect with RustDesk and answer on the PC.'),
      h('button', { type: 'button', class: 'btn wide press', onclick: async () => {
        closeSheet();
        say('Opening…');
        const ok = await send('project-open/' + x.id + '/' + optionPath(defaults));
        say(ok ? 'Now answer the prompt with RustDesk' : 'Request failed');
      } }, 'Open on the PC'));
    return openSheet(x.name, kids, { actions: [cancel()] });
  }
  const button = (text, run, cls = '') => kids.push(h('button', { type: 'button', class: 'btn wide press ' + cls, onclick: run }, text));
  if (pc.projects.open) button('Open Claude Code here', () => openHere(x));
  if (pc.projects.open && pc.continue) button('Continue last session', () => openHere(x, 'continue'));
  if (x.git) button('Ultrareview…', () => askReview(x));
  if (pc.names) button('Short name: ' + x.short, () => askShort(x));
  if (x.online) button('Delete from PC…', () => askDelete(x), 'danger');
  else kids.push(line('It has no online copy, so it cannot be deleted from here.'));
  openSheet(x.name, kids, { actions: [cancel()] });
}

// Sessions started in a project are named after this, plus a number.
function askShort(x) {
  const input = h('input', { 'aria-label': 'Short name', maxlength: '24', autocomplete: 'off', autocapitalize: 'off', spellcheck: 'false' }),
      error = h('p', { class: 'warn', role: 'status' }),
      save = h('button', { type: 'button', class: 'btn solid grow press' }, 'Save');
  input.value = x.short;
  error.hidden = true;
  const fail = text => { error.textContent = text; error.hidden = !text; };
  const panel = openSheet('Short name', [h('h2', {}, 'Short name'), line('New sessions here are named like ' + x.short + '-01.'), input, error],
    { actions: [cancel(), save] });
  const keep = async () => {
    save.disabled = true;
    fail('');
    epoch++;
    try {
      const r = await post('project-short/' + x.id, JSON.stringify({ name: input.value.trim() }), 8000);
      const body = await r.json();
      epoch++;
      if (body.state) apply(body.state);
      if (r.ok) {
        if (sheetIs(panel)) closeSheet();
        say('Saved');
      } else if (sheetIs(panel)) {
        fail(body.message);
        save.disabled = false;
      }
    } catch (e) {
      if (sheetIs(panel)) {
        fail('No answer from the PC.');
        save.disabled = false;
      }
    }
  };
  save.onclick = keep;
  input.onkeydown = e => {
    if (e.key === 'Enter') {
      e.preventDefault();
      if (!save.disabled) keep();
    }
  };
}

// Same options as New, for a new session or the last one (`what`).
let opening = false;
async function openHere(x, what = 'open') {
  if (opening) return;
  opening = true;
  closeSheet();
  const had = new Set((pc.sessions || []).map(s => s.pid));
  say('Opening…');
  const ok = await send('project-' + what + '/' + x.id + '/' + optionPath(defaults));
  if (ok === null)
    say('Request failed');
  else if (ok) {
    showTab('claude');
    await follow(() => (pc.sessions || []).some(s => !had.has(s.pid)));
  }
  opening = false;
}

// What cannot be taken back: type the folder's name, then hold for three seconds.
function confirmPart(x, what, verb, still) {
  const input = h('input', { 'aria-label': 'Type ' + x.name + ' to continue', autocomplete: 'off', autocapitalize: 'off', autocorrect: 'off', spellcheck: 'false' });
  const hold = holdButton(verb, '', I.power, true, () => {
    if (!still()) return;  // the sheet was closed while holding
    const name = input.value;
    closeSheet();
    confirmed(x, what, name);
  }, 3000);
  hold.disabled = true;
  input.oninput = () => { hold.disabled = input.value !== x.name; };
  return [field('Type ' + x.name + ' to continue', null, input), hold];
}

function askReview(x) {
  const left = pc.projects.left, c = pc.usage && pc.usage.credits, payable = c && c.on && !c.empty, box = stack();
  let panel = null, ready = true;
  box.append(line('Uploads this project to Anthropic and reviews the current branch.'));
  if (left) {
    box.append(line('Should use 1 of your ' + left + ' free runs.', 'warn'), line('After those, each run costs real money.'));
  } else {
    // The balance Claude Code reports, in dollars.
    const have = c && c.left ? (c.left.endsWith(' USD') ? '$' + c.left.slice(0, -4) : c.left) : 'not reported';
    if (payable) box.append(line('Uses usage credits.', 'warn'));
    box.append(line('Credits left: ' + have));
    if (!payable) {
      box.append(line('Credits are off. Cannot run.', 'warn'));
      ready = false;
    }
  }
  if (ready) box.append(...confirmPart(x, 'review', 'start', () => sheetIs(panel)));
  panel = openSheet('Ultrareview ' + x.name, [h('h2', {}, 'Ultrareview ' + x.name), box], { actions: [cancel()] });
}

async function askDelete(x) {
  const box = stack(line('Checking…'));
  const panel = openSheet('Delete ' + x.name, [h('h2', {}, 'Delete ' + x.name), box], { actions: [cancel()] });
  let found = null;
  try {
    const r = await post('project-info/' + x.id, undefined, 40000);
    found = (await r.json()).info;
  } catch (e) {}
  if (!sheetIs(panel)) return;
  box.replaceChildren();
  if (!found) return box.append(line('Could not check it. Try again.', 'warn'));
  if (found.blockers.length) {
    box.append(...found.blockers.map(b => line(b, 'warn')), line('Deleting is blocked, because this folder could not be brought back.'),
      h('button', { type: 'button', class: 'btn wide danger press', onclick: () => showDelete(box, panel, x, found, 'delete-force') }, 'Force delete…'));
    return;
  }
  if (!found.lost.length) return showDelete(box, panel, x, found, 'delete');
  box.append(...found.lost.map(b => line(b, 'warn')),
    line('This work is only on this PC. git clone cannot bring it back. Push it first if you want to keep it.'),
    h('button', { type: 'button', class: 'btn wide danger press', onclick: () => showDelete(box, panel, x, found, 'delete-anyway') }, 'Delete anyway…'));
}

function showDelete(box, panel, x, found, what) {
  box.replaceChildren(line('Deletes the folder for good. It does not go to the Trash.', 'warn'));
  if (what === 'delete-anyway') box.append(line('Lost forever: ' + found.lost.join(' '), 'warn'));
  if (what === 'delete-force')
    box.append(line('Skips every check.', 'warn'), line('Lost forever: ' + found.blockers.concat(found.lost).join(' '), 'warn'), line('Nothing can bring it back.'));
  if (found.clone) {
    const copyIt = h('button', { type: 'button', class: 'btn wide press' }, 'Copy');
    copyIt.onclick = () => copy(copyIt, found.clone);
    box.append(line('To bring it back, run this:'), h('code', {}, found.clone), copyIt);
  }
  if (found.ignored.length)
    box.append(line('git clone will not bring back: ' + found.ignored.join(', '), 'warn'));
  if (found.inside.length)
    box.append(line('Also deletes the folder inside it: ' + found.inside.join(', ')));
  box.append(...confirmPart(x, what, 'delete', () => sheetIs(panel)));
}

async function confirmed(x, what, name) {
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

for (const [id, step] of [['less', -1], ['more-runs', 1]])
  $(id).onclick = () => {
    if (pc.projects) send('reviews-left/' + Math.max(0, Math.min(9, pc.projects.left + step)));
  };
let detail = 0, detailDrawn = '', detailBox = null, detailPanel = null, detailTitle = null;  // the session whose details are open
const sessionOf = pid => (pc.sessions || []).find(x => x.pid === pid);

// Open while its sheet is the one on screen. Another sheet (Options, from its button) takes its place.
function detailOpen() {
  if (detail && sheetOpen && sheetOpen.panel === detailPanel) return true;
  detail = 0;
  return false;
}

function openDetail(pid) {
  const s = sessionOf(pid);
  if (!s) return;
  detail = pid;
  detailDrawn = '';
  spent = null;
  detailTitle = h('h2', {}, s.name);
  detailBox = h('div', { class: 'detail' });
  detailPanel = openSheet(s.name, [detailTitle, detailBox], { actions: [cancel('Close'),
    h('button', { type: 'button', class: 'btn solid grow press', onclick: () => { const x = sessionOf(pid); if (x) openOptions(x); } }, 'Options')] });
  askSpent();
  drawDetail();
}

// Asked for only while a session's pop-up or the stats page is open, so the status stays quick.
let spent = null;

// The largest unit that fits, with up to three figures: 950, 12K, 3.4M, 3B, 1.2T. A value that rounds up to 1,000 moves to the next unit.
function million(v) {
  const units = ['', 'K', 'M', 'B', 'T'];
  let i = 0, n = Math.abs(v);
  while (i < units.length - 1 && n >= 1000) {
    n /= 1000;
    i++;
  }
  let shown = n < 10 && i ? Math.round(n * 10) / 10 : Math.round(n);
  if (shown >= 1000 && i < units.length - 1) {
    shown = 1;
    i++;
  }
  return (v < 0 ? '\u2212' : '') + String(shown) + units[i];
}

const span = s => s == null
  ? '\u2013'
  : s < 60
  ? s + 's'
  : s < 3600
  ? Math.floor(s / 60) + 'm ' + String(s % 60).padStart(2, '0') + 's'
  : s < 86400
  ? Math.floor(s / 3600) + 'h ' + String(Math.floor(s / 60) % 60).padStart(2, '0') + 'm'
  : Math.floor(s / 86400) + 'd ' + Math.floor(s / 3600) % 24 + 'h';

// `strict`: an error answer, or one without the figures, counts as a failure (it throws).
async function ask(path, strict) {
  const r = await post(path, undefined, 12000);
  if (strict && !r.ok) throw new Error('HTTP ' + r.status);
  const info = (await r.json()).info;
  if (strict && !info) throw new Error('no answer');
  return info;
}

async function askSpent() {
  const pid = detail;
  if (!pid || !pc.stats || !detailOpen()) return;
  try {
    const got = await ask('session-stats/' + pid);
    if (detail === pid && got && detailOpen()) {
      spent = got;
      drawDetail();
    }
  } catch (e) {}
}

setInterval(() => {
  if (!document.hidden) askSpent();
}, 5000);

let figures = null, range = 'Week', periodsKey = '', periodBar = null;

// Hold a bar to read it, slide to move along; a mouse only has to point at a bar. The figures go in the
// heading, clear of the finger.
function holdBars(head, big, chart, values, names) {
  const was = [head.textContent, big.textContent];
  let held = false;
  const cols = () => [...chart.querySelectorAll('i')];
  const show = e => {
    // short rows of bars do not fill the width evenly, so take the nearest one
    let best = 0, far = 1e9;
    cols().forEach((c, k) => {
      const r = c.getBoundingClientRect(), d = Math.abs(r.left + r.width / 2 - e.clientX);
      if (d < far) { far = d; best = k; }
    });
    head.textContent = names[best];
    big.textContent = million(values[best]);
    chart.classList.add('held');
    cols().forEach((c, k) => c.classList.toggle('on', k === best));
  };
  const stop = () => {
    held = false;
    chart.classList.remove('held');
    cols().forEach(c => c.classList.remove('on'));
    [head.textContent, big.textContent] = was;
  };
  // A mouse only has to point at a bar; a finger holds it, and can slide along.
  chart.onpointerdown = e => {
    if (e.pointerType === 'mouse') return;
    held = true;
    try { chart.setPointerCapture(e.pointerId); } catch (x) {}
    show(e);
  };
  chart.onpointermove = e => { if (held || e.pointerType === 'mouse') show(e); };
  chart.onpointerup = chart.onpointercancel = chart.onlostpointercapture = e => { if (e.pointerType !== 'mouse') stop(); };
  chart.onpointerleave = e => { if (e.pointerType === 'mouse') stop(); };
  chart.oncontextmenu = e => e.preventDefault();
}

function drawStats() {
  const periods = $('periods'), body = $('statsbody');
  $('group').hidden = !(figures && figures.groups);
  const names = ['Day', 'Week', 'Month', 'Year', 'YTD', 'All'].filter(n => !figures || figures.periods[n]);
  if (!names.includes(range)) range = names.includes('Week') ? 'Week' : names[0];
  // The bar stays while only the figures change, so its thumb slides instead of jumping.
  if (names.join() !== periodsKey) {
    periodsKey = names.join();
    periodBar = segmented(names.map(n => ({ value: n, label: n, aria: n === 'All' ? 'All time' : undefined })), range, v => {
      range = v;
      drawStats();
    }, 'Period');
    periods.replaceChildren(periodBar);
  } else periodBar.set(range);
  if (!figures)
    return body.replaceChildren(h('p', { class: 'quiet' }, figures === false ? 'Could not read the stats.' : 'Counting…'));
  const x = figures.periods[range], total = x.total || 1, peak = Math.max(1, ...x.bars.map(b => b[1]));
  const chart = h('div', { class: 'chart' + (range === 'Week' ? '' : ' ends'), role: 'img', 'aria-label': 'Tokens, ' + x.caption },
    ...x.bars.map(([label, v], i) => {
      const bar = h('i');
      bar.style.height = v ? Math.max(3, v / peak * 100) + '%' : '0';
      bar.style.setProperty('--d', i);
      return h('div', {}, h('p', {}, bar), h('small', {}, label));
    }));
  const head = h('small', {}, 'Total tokens · ' + x.caption), big = h('div', { class: 'big' }, million(x.total));
  holdBars(head, big, chart, x.bars.map(b => b[1]), x.bars.map(b => b[2] || 'Tokens'));
  const list = (title, rows) => h('div', {}, h('h3', {}, title), ...rows.map(([name, v]) => {
    const fill = h('i');
    fill.style.width = (v ? Math.max(1, v / total * 100) : 0) + '%';
    return h('div', { class: 'meter tight' },
      h('div', { class: 'row' }, h('span', {}, name), h('small', {}, million(v) + ' · ' + Math.round(v / total * 100) + '%')),
      h('div', { class: 'track' }, fill));
  }));
  body.replaceChildren(head, big, chart,
    h('div', { class: 'nums' }, ...[['Sessions', x.sessions], ['Replies', x.replies.toLocaleString()], ['Active days', x.days]]
      .map(([name, v]) => h('span', {}, h('small', {}, name), h('b', {}, String(v))))),
    h('div', { class: 'split' }, ...[x.models.length && list('By model', x.models), x.projects && x.projects.length && list('By project', x.projects)].filter(Boolean)));
}

// Grouping the By project rows: tick what belongs together, name it, done. The PC checks and keeps it.
let ticked = new Map(), typedName = '', busyGroup = false, groupView = null;
const groupOpen = () => !!groupView && sheetIs(groupView.panel);

$('group').onclick = () => {
  if (!figures || !figures.groups) return;
  ticked = new Map();
  typedName = '';
  const note = h('p', { class: 'warn', role: 'status' }), rows = stack(), form = h('div');
  note.hidden = true;
  const panel = openSheet('Group projects', [h('h2', {}, 'Group projects'), note, rows, form],
    { actions: [h('button', { type: 'button', class: 'btn solid grow press', onclick: () => closeSheet() }, 'Done')] });
  groupView = { panel, note, rows, form };
  drawGroupRows();
  drawGroupForm();
};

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
  drawStats();
  if (!groupOpen()) return;
  const { panel, note } = groupView, scroll = panel.scrollTop;
  note.textContent = problem;
  note.hidden = !problem;
  drawGroupRows();
  drawGroupForm();
  panel.scrollTop = scroll;
}

function drawGroupRows() {
  const g = figures && figures.groups, box = groupView.rows;
  if (!g) return;
  const names = g.names.filter(n => n !== 'Home folder' && n !== 'Other'),
      loose = g.home.filter(s => !s.project), kids = [];
  const many = (n, word) => n + ' ' + word + (n > 1 ? 's' : '');
  const row = (key, title, note, item, parts) => {
    const tick = h('button', { type: 'button', class: 'switchrow press' },
      h('span', {}, h('b', {}, title), h('small', {}, note)), h('span', { class: 'knobtrack' }));
    switcher(tick, () => ticked.has(key), on => {
      if (on) ticked.set(key, item);
      else ticked.delete(key);
      drawGroupForm();
    });
    kids.push(h('div', { class: 'g-row' }, tick,
      parts && parts.length ? h('button', { type: 'button', class: 'btn press', onclick: () => regroup(parts) }, 'Split') : null));
  };
  for (const n of names) {
    const inside = Object.keys(g.as).filter(k => g.as[k] === n),
        filed = g.home.filter(s => s.project === n);
    row('p:' + n, n,
      [million(g.totals[n] || 0), inside.length && many(inside.length, 'folder'), filed.length && many(filed.length, 'session')].filter(Boolean).join(' · '),
      { move: n },
      [...inside.map(k => ({ separate: k })), ...filed.map(s => ({ session: s.id, to: '' }))]);
  }
  if (loose.length) kids.push(h('p', { class: 'g-label' }, 'From your home folder'));
  for (const s of loose)
    row('s:' + s.id, s.title,
      new Date(s.day + 'T12:00').toLocaleDateString([], { month: 'short', day: 'numeric' }) + ' · ' + million(s.tokens),
      { session: s.id });
  box.replaceChildren(...kids);
}

function drawGroupForm() {
  const picked = [...ticked.values()], box = groupView.form;
  if (!picked.length) return box.replaceChildren(line('Tick the ones that belong together.'));
  const first = picked.find(p => p.move),
      name = h('input', { maxlength: '48', placeholder: 'Project name', autocomplete: 'off', 'aria-label': 'Project name' }),
      go = h('button', { type: 'submit', class: 'btn solid wide press' }, picked.length > 1 ? 'Combine ' + picked.length : 'Save'),
      form = h('form', { class: 'g-form' }, name, go);
  name.value = typedName || (first ? first.move : '');
  name.oninput = () => { typedName = name.value; };
  form.onsubmit = e => {
    e.preventDefault();
    const to = name.value.trim();
    if (!to) return name.focus();
    regroup(picked.map(p => p.move ? { move: p.move, to } : { session: p.session, to }));
  };
  box.replaceChildren(form);
}

const anySheet = () => !!sheetOpen;

// The stats are asked for when they first come on screen, and again when shown after a minute.
let statsAt = 0, statsFailAt = 0, statsBusy = false, statsSeen = false;
const statsShown = () => !!(pc.session && pc.stats) && !document.hidden && (layout !== 'phone' || tab === 'stats');

async function loadStats() {
  if (!statsShown() || statsBusy || (figures && Date.now() - statsAt < 60000)) return;
  statsBusy = true;
  const had = figures;
  if (had === null) drawStats();  // 'Counting…' the first time only; a retry leaves the words as they were
  try {
    figures = await ask('stats', true);
    statsAt = Date.now();
  } catch (e) {
    figures = had || false;
    statsFailAt = Date.now();
  }
  statsBusy = false;
  if (figures !== had && groupOpen()) closeSheet();  // its rows are the old figures
  drawStats();
}

function drawDetail() {
  if (!detailOpen()) return;
  const s = sessionOf(detail);
  if (!s) return closeSheet();
  const now = JSON.stringify([s.name, s.activity, s.doing, s.agents, s.shells, spent]);
  if (now === detailDrawn) return;
  detailDrawn = now;
  detailTitle.textContent = s.name;
  const kids = [];
  if (spent)
    kids.push(h('div', { class: 'nums' }, ...[['Running', span(spent.running)], ['Total tokens', million(spent.tokens)]]
      .map(([name, value]) => h('span', {}, h('small', {}, name), h('b', {}, value)))));
  if (DOING[s.activity]) kids.push(h('div', { class: 'doing ' + s.activity }, DOING[s.activity]));
  if (s.doing) kids.push(h('p', {}, s.doing));
  const rows = (title, list) => list.length && kids.push(field(title, null, ...list.map(([main, sub]) =>
    h('div', { class: 'job' }, h('b', {}, main), sub ? h('p', {}, sub) : null))));
  const agents = (s.agents || []).map(a => {
    if (typeof a === 'string') return [a];
    const used = spent && spent.agents[a.id];
    return [a.name, [a.doing, used ? span(used.running) + ' · ' + million(used.tokens) + ' tokens' : ''].filter(Boolean).join(' · ')];
  });
  const cmds = Array.isArray(s.shells)
    ? s.shells.map((c, i) => [c, spent && spent.shells[i] !== undefined ? span(spent.shells[i]) : ''])
    : s.shells ? [[s.shells + ' running']] : [];
  rows('Agents', agents);
  rows('Shells', cmds);
  if (!agents.length && !cmds.length) kids.push(h('p', {}, 'No agents or shells running.'));
  detailBox.replaceChildren(...kids);
}

// The Add sheet. New folders are only made when Create or Clone is tapped.
let addMode = 'new', chosen = '', naming = false;
const unfoldedDirs = new Set(['']), typed = { new: '', clone: '' };
const parentOf = f => f.includes('/') ? f.slice(0, f.lastIndexOf('/')) : '';
const nameFrom = url => url.replace(/\/+$/, '').split(/[\/:]/).pop().replace(/\.git$/, '') || 'project';

function openAdd() {
  naming = false;
  let folders = null;  // null while the PC is asked
  const label = h('span'), input = h('input', { autocomplete: 'off', autocapitalize: 'off', autocorrect: 'off', spellcheck: 'false' }),
      tree = h('div', { class: 'tree' }), path = h('p'), error = h('p', { class: 'warn', role: 'status' }),
      go = h('button', { type: 'button', class: 'btn solid wide press' });
  const fail = text => { error.textContent = text; error.hidden = !text; };
  fail('');
  input.value = typed[addMode];
  const mode = segmented([{ value: 'new', label: 'New project' }, { value: 'clone', label: 'Clone existing' }], addMode, v => {
    typed[addMode] = input.value;
    addMode = v;
    input.value = typed[addMode];
    fail('');
    drawAdd();
  }, 'Kind');
  const panel = openSheet('Add a project', [h('h2', {}, 'Add a project'), mode, h('div', { class: 'field' }, label, input),
    field('Save in', null, tree), path, error, go], { actions: [cancel()] });
  const still = () => sheetIs(panel);

  function drawAdd() {
    label.textContent = addMode === 'new' ? 'Project name' : 'Repository address';
    input.placeholder = addMode === 'new' ? 'my-project' : 'https://github.com/name/project';
    input.setAttribute('aria-label', label.textContent);
    go.textContent = addMode === 'new' ? 'Create' : 'Clone';
    const value = input.value.trim(), name = addMode === 'new' ? value || 'my-project' : value ? nameFrom(value) : 'project';
    path.replaceChildren('Will create ', h('b', {}, 'Documents/' + (chosen ? chosen + '/' : '') + name));
    go.disabled = !value || folders === null;
  }

  function node(depth, mark, text, cls) {
    const b = h('button', { type: 'button', class: 'folder' + (cls ? ' ' + cls : '') }, h('i', {}, mark), icon(I.folder), h('span', {}, text));
    b.style.paddingLeft = (.7 + depth * 1.35) + 'rem';
    return b;
  }

  function drawTree() {
    if (folders === null) return tree.replaceChildren(h('div', { class: 'folder quiet' }, 'Loading…'));
    const kidsOut = [];
    const walk = (at, depth) => {
      const kids = folders.filter(f => f && parentOf(f) === at).sort((a, b) => a.toLowerCase().localeCompare(b.toLowerCase())),
          open = unfoldedDirs.has(at);
      const row = node(depth, kids.length ? open ? '▾' : '▸' : '', at ? at.split('/').pop() : 'Documents', at === chosen ? 'on' : '');
      row.onclick = () => {
        if (chosen === at && open) unfoldedDirs.delete(at);
        else unfoldedDirs.add(at);
        chosen = at;
        naming = false;
        drawTree();
        drawAdd();
      };
      kidsOut.push(row);
      if (open) for (const k of kids) walk(k, depth + 1);
      // up to three folders deep
      if (at !== chosen || (at ? at.split('/').length : 0) >= 3) return;
      const indent = (1.95 + (depth + 1) * 1.35) + 'rem';
      if (!naming) {
        const b = h('button', { type: 'button', class: 'folder new', onclick: () => {
          naming = true;
          drawTree();
          tree.querySelector('input').focus();
        } }, '+ New folder in ' + (at ? at.split('/').pop() : 'Documents'));
        b.style.paddingLeft = indent;
        return kidsOut.push(b);
      }
      const name = h('input', { placeholder: 'Folder name', autocapitalize: 'off', 'aria-label': 'Folder name' }), ok = h('button', { type: 'button', class: 'ok press' }, 'Add'),
          entry = h('div', { class: 'folder naming' }, icon(I.folder), name, ok);
      entry.style.paddingLeft = indent;
      const done = () => {
        const n = name.value.trim();
        if (!n) return;
        if (n.includes('/') || n[0] === '.' || n[0] === '-' || n.length > 100) {
          fail('That folder name cannot be used');
          return;
        }
        const made = at ? at + '/' + n : n;
        if (!folders.includes(made)) folders.push(made);
        unfoldedDirs.add(at);
        chosen = made;
        naming = false;
        fail('');
        drawTree();
        drawAdd();
      };
      ok.onclick = done;
      name.onkeydown = e => {
        if (e.key === 'Enter') done();
      };
      kidsOut.push(entry);
    };
    walk('', 0);
    tree.replaceChildren(...kidsOut);
  }

  input.oninput = () => {
    typed[addMode] = input.value;
    fail('');
    drawAdd();
  };

  go.onclick = async () => {
    const value = input.value.trim(), what = addMode;
    const request = what === 'new' ? { mode: what, parent: chosen, name: value } : { mode: what, parent: chosen, url: value };
    go.disabled = true;
    fail('');
    epoch++;
    try {
      const r = await post('project-add', JSON.stringify(request), 20000);
      const body = await r.json();
      epoch++;
      if (body.state) apply(body.state);
      if (!r.ok) {
        if (still()) {
          fail(body.message);
          go.disabled = false;
        }
        return;
      }
      if (still()) closeSheet();
      typed[what] = '';
      say(what === 'new' ? 'Project created' : 'Cloning started');
    } catch (e) {
      if (still()) {
        fail('No answer from the PC. Check the list.');
        go.disabled = false;
      }
    }
  };

  drawTree();
  drawAdd();
  (async () => {
    let found;
    try {
      const r = await post('project-tree', undefined, 12000);
      found = (await r.json()).info.folders;
    } catch (e) {
      if (still()) fail('Could not read your folders. Close this and try again.');
      return;
    }
    if (!still()) return;
    folders = found;
    if (!folders.includes(chosen)) chosen = '';
    for (let f = chosen; f; f = parentOf(f)) unfoldedDirs.add(parentOf(f));
    drawTree();
    drawAdd();
  })();
}

$('add').onclick = openAdd;

// Settings are remembered on this phone only.
const hideRuns = () => {
  try { return localStorage.getItem('hide-runs') || ''; } catch (e) { return ''; }
};

function showRuns() {
  document.body.classList.toggle('no-runs', !!hideRuns());
}

// This version and its release notes, from VERSION and CHANGELOG.md when the page was built.
const VERSION = {{version}}, NOTES = {{notes}};

// `marks` in the notes become code.
function marked(into, text) {
  text.split('`').forEach((part, i) => into.append(i % 2 ? el('code', part) : part));
  return into;
}

// `next`: the notes of a version the PC has found but not installed yet, shown first.
function openNotes(next) {
  const body = [h('h2', {}, 'What’s new')];
  const list = next && next.v && !NOTES.some(n => n.v === next.v) ? [next, ...NOTES] : NOTES;
  for (const n of list) {
    const rel = el('section', '', 'rel' + (n.v === VERSION ? ' now' : '')), head = el('header', '');
    head.append(el('h3', n.v), el('small', n === next ? 'Ready to install' : n.when));
    rel.append(head);
    if (n.update.length) {
      const how = el('div', '', 'upd');
      how.append(el('b', 'How to update'));
      for (const line of n.update) how.append(marked(el('p', ''), line));
      rel.append(how);
    }
    for (const [title, items] of n.groups) {
      const list = el('ul', '');
      for (const item of items) list.append(marked(el('li', ''), item));
      const group = el('div', '', 'grp');
      group.append(el('h4', title), list);
      rel.append(group);
    }
    body.push(rel);
  }
  body.push(el('p', 'Older versions and their downloads are on the project’s GitHub releases page.', 'small-print'));
  openSheet('What’s new', body, { cls: 'notes', actions: [cancel('Close')] });
}

// Which version each part has. The PC says its own; older PC software says nothing. A PC with the updater
// brings the page along by itself, so only an older one is told to run ./update.sh.
function versionLine() {
  const box = el('p', '', 'small-print'), theirs = pc.version;
  if (!pc.session && !theirs)
    box.append('This page ' + VERSION + '. The PC says its version once it is on.');
  else if (theirs === VERSION)
    box.append('PC Control ' + VERSION + ' on the PC and this page.');
  else if (pc.updates)
    box.append('This page ' + VERSION + ', the PC ' + (theirs || 'an older version') + '. '
      + (newer(theirs, VERSION) ? 'The page catches up by itself in a few minutes.' : 'They match after the next update.'));
  else {
    box.append('This page ' + VERSION + ', the PC ' + (theirs || 'an older version') + '. Run ');
    box.append(el('code', './update.sh'), ' on the ' + (newer(theirs, VERSION) ? 'main PC to update this page.' : 'PC.'));
  }
  return box;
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
let seen = null, askedFor = '';
try {
  seen = localStorage.getItem('seen-version');
  if (!seen && ['claude-options', 'rustdesk-number', 'hide-runs', 'rustdesk-id'].some(k => localStorage.getItem(k) !== null))
    seen = 'older';
  localStorage.setItem('seen-version', VERSION);
  askedFor = localStorage.getItem('asked-update') || '';  // the version Update now was last tapped for on this phone
} catch (e) {}
let noteDue = !!seen && seen !== VERSION;

function showUpdated() {
  if (!noteDue || anySheet()) return;
  noteDue = false;
  const n = NOTES[0], picks = el('ul', '', 'picks');
  for (const item of n.groups.flatMap(g => g[1]).slice(0, 4)) picks.append(marked(el('li', ''), item));
  // v1.2.1 is the last one put in place by hand (./update.sh); from then on the PC brings the update itself.
  const how = seen === 'older' || newer('v1.2.1', seen) ? '' : askedFor === VERSION ? ' · installed from GitHub' : ' · installed by itself';
  const others = h('div', { hidden: true });
  openSheet('Updated', [
    h('div', { class: 'upd-head' },
      h('span', { class: 'badge' }, 'Updated'),
      h('h2', {}, 'PC Control ' + n.v),
      h('small', {}, (seen === 'older' ? 'You had an older version' : 'You had ' + seen) + how + '.')),
    picks, others
  ], { cls: 'updated', actions: [h('button', { type: 'button', class: 'btn grow press', onclick: () => openNotes() }, 'Release notes'), h('button', { type: 'button', class: 'btn solid grow press', onclick: () => closeSheet() }, 'Done')] });
  // Only someone with other computers is told about them.
  if (pc.updates) askDevices().then(() => {
    if (!computers || !computers.length || !others.isConnected) return;
    others.replaceChildren(h('div', { class: 'upd' }, h('b', {}, 'Your other computers'),
      h('p', {}, 'They update themselves the next time they’re online. Settings › Updates shows each one.')));
    others.hidden = false;
  });
}

function openSettings() {
  const runs = h('div', { class: 'field' }, h('span', {}, 'Ultrareview − / + buttons'),
    segmented([{ value: '', label: 'Show' }, { value: '1', label: 'Hide' }], hideRuns(), v => {
      try { localStorage.setItem('hide-runs', v); } catch (e) {}
      showRuns();
    }, 'Ultrareview buttons'));
  const rows = [h('h2', {}, 'Settings')];
  if (upd)
    rows.push(h('button', { type: 'button', class: 'btn wide press rowlink', onclick: openUpdates }, h('span', {}, 'Updates'),
      h('small', {}, (updWhich() === 'available' ? upd.latest + ' ready' : upd.mode === 'auto' ? 'Automatic' : 'When I tap') + ' ›')));
  rows.push(h('button', { type: 'button', class: 'btn wide press rowlink', onclick: () => openNotes() }, h('span', {}, 'What’s new'), h('small', {}, VERSION + ' ›')),
    runs, versionLine());
  openSheet('Settings', rows, { actions: [cancel('Close')] });
}

// ---- Updates, from the project's GitHub releases ----
// The PC's updater says what it knows (GET /api/update) and the PC keeps the list of other computers (GET /api/devices).
// The buttons only ask the PC to look, to install or to change the mode: the updater decides everything else.
// An older PC says nothing about updates (pc.updates is not set), and then none of this shows.
const UPD_BUSY = ['checking', 'downloading', 'verifying', 'installing', 'router', 'starting'];
const UPD_STEPS = [['downloading', 'Downloading from GitHub'], ['verifying', 'Checking the signature'], ['installing', 'Installing on the PC'],
  ['router', 'Updating the router page'], ['starting', 'Starting again']];
let upd = null, updAt = 0, updAsking = false, updPanel = null, updPaint = null, computers = null, routerSays = null, routerAt = 0;
let updDismissed = '';
try { updDismissed = localStorage.getItem('update-dismissed') || ''; } catch (e) {}

// "available", "updating", "failed" (an install that did not finish, until Not now) or "" (nothing to show on the card).
// A version that failed is not installed by itself again, so it is not offered as ready: only Updates offers it again.
function updWhich() {
  if (!upd) return '';
  if (UPD_BUSY.includes(upd.status) && upd.status !== 'checking') return 'updating';
  if (upd.status === 'failed' && (upd.failed_version || upd.interrupted) && String(upd.failed_at) !== updDismissed) return 'failed';
  if (upd.available && upd.latest && newer(upd.latest, upd.current || pc.version || VERSION) && upd.failed_version !== upd.latest)
    return 'available';
  return '';
}
const updRetry = () => !!upd && !!upd.available && !!upd.latest && upd.failed_version === upd.latest && updWhich() !== 'updating';

// How long ago a time in seconds since 1970 was, in words.
function since(t) {
  const s = Math.max(0, Date.now() / 1000 - t), ago = (n, one) => n + ' ' + one + (n === 1 ? '' : 's') + ' ago';
  if (s < 90) return 'just now';
  if (s < 3300) return ago(Math.round(s / 60), 'minute');
  if (s < 129600) return ago(Math.max(1, Math.round(s / 3600)), 'hour');
  return ago(Math.round(s / 86400), 'day');
}

async function askUpdate() {
  if (updAsking) return;
  updAsking = true;
  try {
    const r = await timed(PC + '/api/update', undefined, 8000);
    if (r.ok) {
      const got = await r.json();
      upd = got && got.supported ? got : null;
      updAt = Date.now();
    }
  } catch (e) {} finally { updAsking = false; }
  drawUpdate();
}

async function askDevices() {
  try {
    const r = await timed(PC + '/api/devices', undefined, 8000);
    computers = r.ok ? (await r.json()).filter(c => c && typeof c.name === 'string') : null;
  } catch (e) {}
  if (updPaint) updPaint();
}

// The router says its own version and what its updater last did.
async function askRouterUpdate() {
  routerAt = Date.now();
  try {
    const r = await timed('/update-status', undefined, 6000);
    if (r.ok) routerSays = await r.json();
  } catch (e) {}
  // The router has a newer page than this one: load it, once, when nothing is open.
  if (routerSays && newer(routerSays.version, VERSION) && !anySheet()) {
    try {
      if (sessionStorage.getItem('reloaded-for') === routerSays.version) return;
      sessionStorage.setItem('reloaded-for', routerSays.version);
    } catch (e) { return; }
    reloadPage();
  }
}

// Ask the PC to do one update thing, and draw what it says now.
async function updAction(path, done) {
  try {
    const r = await post(path, undefined, 20000);
    const body = await r.json().catch(() => ({}));
    if (body.update && body.update.supported) {
      upd = body.update;
      updAt = Date.now();
    }
    if (!r.ok) toast(body.message || 'The PC could not do that');
    else if (done) toast(done);
    drawUpdate();
    return r.ok;
  } catch (e) {
    toast('The PC did not answer');
    return false;
  }
}

function installUpdate() {
  if (!upd) return;
  try { localStorage.setItem('asked-update', upd.latest || ''); } catch (e) {}
  askedFor = upd.latest || '';
  if (updPanel && sheetIs(updPanel)) closeSheet();
  updAction('update-install');
}

function drawUpdate() {
  const box = $('updcard'), which = updWhich();
  box.hidden = !which;
  if (updPaint) updPaint();
  if (!which) return box.replaceChildren();
  const button = (text, run, solid) => h('button', { type: 'button', class: 'btn press' + (solid ? ' solid' : ''), onclick: run }, text);
  if (which === 'available')
    box.replaceChildren(
      h('div', { class: 'updtext' }, h('b', {}, 'PC Control ' + upd.latest + ' is ready'),
        h('small', {}, upd.mode === 'auto' ? 'Installs by itself overnight, when no Claude session is busy' : 'Takes about a minute')),
      button('What’s new', () => openNotes(upd.notes)),
      button(upd.mode === 'auto' ? 'Update now' : 'Update', installUpdate, true));
  else if (which === 'updating') {
    const at = UPD_STEPS.findIndex(x => x[0] === upd.status), bar = h('i', {});
    bar.style.width = (at + 1) / UPD_STEPS.length * 100 + '%';
    box.replaceChildren(
      h('div', { class: 'updtext' }, h('b', {}, 'Updating to ' + (upd.latest || 'the new version') + '…'),
        h('small', {}, upd.step || (UPD_STEPS[at] || [])[1] || 'Working')),
      h('div', { class: 'updbar', role: 'progressbar', 'aria-label': 'Update', 'aria-valuemin': 0, 'aria-valuemax': UPD_STEPS.length, 'aria-valuenow': at + 1 }, bar));
  } else {
    const kids = [h('div', { class: 'updtext' }, h('b', {}, 'The update didn’t finish'),
        h('small', {}, upd.error || (upd.current || pc.version || 'The version before') + ' is still in use. Nothing was lost.')),
      button('Not now', () => {
        updDismissed = String(upd.failed_at);
        try { localStorage.setItem('update-dismissed', updDismissed); } catch (e) {}
        drawUpdate();
      })];
    if (upd.available || upd.resume) kids.push(button('Try again', installUpdate, true));
    box.replaceChildren(...kids);
  }
}

function removeComputer(name) {
  openSheet('Remove ' + name, [h('h2', {}, 'Remove ' + name + '?'),
    h('p', {}, 'It stops sending its Claude stats. Its past stats stay. To add it again, set it up again.')],
  { actions: [h('button', { type: 'button', class: 'btn press', onclick: openUpdates }, 'Cancel'),
    h('button', { type: 'button', class: 'btn danger grow press', onclick: async () => {
      try {
        const r = await post('device-remove/' + encodeURIComponent(name), undefined, 12000);
        const body = await r.json().catch(() => ({}));
        if (r.ok && Array.isArray(body.devices)) computers = body.devices;
        toast(r.ok ? name + ' removed' : body.message || 'The PC could not do that');
      } catch (e) { toast('The PC did not answer'); }
      openUpdates();
    } }, 'Remove')] });
}

function openUpdates() {
  if (!upd) return closeSheet();
  const status = h('p', { class: 'updstatus' }), list = h('ul', { class: 'comps' }), router = h('p', { class: 'hint' });
  const check = h('button', { type: 'button', class: 'btn press' }, 'Check now');
  check.onclick = async () => {
    check.disabled = true;
    await updAction('update-check');
    check.disabled = false;
  };
  const go = h('button', { type: 'button', class: 'btn solid press', onclick: installUpdate }, 'Update now');
  const mode = segmented([{ value: 'auto', label: 'Automatically' }, { value: 'tap', label: 'When I tap' }], upd.mode, async v => {
    if (!await updAction('update-mode/' + v) && upd) mode.set(upd.mode);
  }, 'Install updates');
  const ver = (text, note, behind) => h('span', { class: 'ver' + (behind ? ' behind' : '') }, text, h('small', {}, note));
  updPaint = () => {
    if (!upd || !status.isConnected) return;
    const which = updWhich(), auto = upd.mode === 'auto';
    if (upd.status === 'checking') status.replaceChildren(h('b', {}, 'Looking on GitHub…'));
    else if (which === 'updating') status.replaceChildren(h('b', {}, 'Updating to ' + (upd.latest || 'the new version') + '. '), upd.step || '');
    else if (which === 'available') status.replaceChildren(h('b', {}, upd.latest + ' is ready. '),
      auto ? 'It installs by itself overnight, when no Claude session is busy.' : 'Tap Update now to install it.');
    else if (updRetry()) status.replaceChildren(h('b', {}, upd.latest + ' didn’t install. '), upd.error ? upd.error + ' ' : '', 'It is not tried again by itself.');
    else if (upd.status === 'failed' && upd.error) status.replaceChildren(h('b', {}, 'The last try didn’t work. '), upd.error);
    else status.replaceChildren(h('b', {}, 'Up to date. '), upd.checked_at ? 'Checked ' + since(upd.checked_at) + '.' : 'Not checked yet.',
      upd.try_later ? ' ' + upd.try_later : '');
    check.hidden = which === 'updating';
    check.textContent = upd.status === 'checking' ? 'Checking…' : 'Check now';
    check.disabled = UPD_BUSY.includes(upd.status);
    go.hidden = which !== 'available' && !updRetry();
    go.textContent = updRetry() ? 'Try again' : 'Update now';
    const mine = upd.current || pc.version || '';
    const rows = [h('li', {}, h('span', {}, h('b', {}, 'This PC'), h('small', {}, '{{PC_HOST}}'.split('.')[0] + ' · and the router page')),
      ver(mine || '—', which === 'available' ? upd.latest + ' ready' : 'Up to date'))];
    for (const c of computers || []) {
      const behind = !!c.version && newer(mine, c.version);
      rows.push(h('li', {}, h('span', {}, h('b', {}, c.name), h('small', {}, c.last_seen ? 'Last heard from ' + since(c.last_seen) : 'Not heard from yet')),
        ver(c.version || '—', !c.version ? '' : behind ? 'Updates when it’s next online' : 'Up to date', behind),
        h('button', { type: 'button', class: 'small-btn press', 'aria-label': 'Remove ' + c.name, onclick: () => removeComputer(c.name) }, '⋯')));
    }
    list.replaceChildren(...rows);
    // The router updates itself after the PC: say so only while it is behind, or if its last try failed.
    const r = routerSays && routerSays.update;
    router.hidden = !(routerSays && (newer(mine, routerSays.version) || (r && r.state === 'failed')));
    if (!router.hidden)
      router.textContent = 'The router page has ' + routerSays.version + '. ' + (r && r.state === 'failed' && r.message ? r.message : 'It catches up by itself.');
  };
  updPanel = openSheet('Updates', [h('h2', {}, 'Updates'),
    h('div', { class: 'field' }, h('span', {}, 'Install updates'), mode),
    h('p', { class: 'hint' }, 'Automatic updates wait until no Claude session is working, usually overnight.'),
    status, h('div', { class: 'updbtns' }, check, go),
    h('div', { class: 'field' }, h('span', {}, 'Computers'), list), router,
    h('p', { class: 'small-print' }, 'Updates come only from the project’s GitHub releases, and each one is checked against the project’s signing key before it is installed. Looking tells GitHub your IP address, nothing else.')
  ], { actions: [cancel('Close')] });
  updPaint();
  askDevices();
  askRouterUpdate().then(() => updPaint && updPaint());
}

// Look again now and then: every few seconds while an update is under way or Updates is open, else once a minute.
// While the PC has a newer version than this page, ask the router too, so the page reloads once it has caught up.
setInterval(() => {
  if (document.hidden) return;
  if (!pc.updates) {
    if (upd) {
      upd = null;
      drawUpdate();
    }
    return;
  }
  const quick = (upd && UPD_BUSY.includes(upd.status)) || (!!updPanel && sheetIs(updPanel));
  if (Date.now() - updAt > (quick ? 3000 : 60000)) askUpdate();
  if (pc.version && newer(pc.version, VERSION) && Date.now() - routerAt > 15000) askRouterUpdate();
}, 1000);

let listDrawn = '';
const cards = new Map();  // pid -> the card on screen, kept so its buttons are not rebuilt under a finger

function sessionCard(first) {
  const pid = first.pid, now = () => sessionOf(pid) || first;
  const info = h('div', { class: 'info' }), below = h('div', { class: 'below' });
  const more = h('button', { type: 'button', class: 'small-btn press', onclick: e => { e.stopPropagation(); openOptions(now()); } }, '⋯');
  const x = h('button', { type: 'button', class: 'close-btn press', onclick: e => { e.stopPropagation(); closeSession(pid); } }, 'Close');
  const card = h('div', { class: 'session', role: 'button', tabindex: '0', onclick: () => openDetail(pid),
    onkeydown: e => {
      if ((e.key === 'Enter' || e.key === ' ') && e.target === card) { e.preventDefault(); openDetail(pid); }
    } },
    h('div', { class: 'head' }, info, h('div', { class: 'side' }, more, x)), below);
  // Close asks again within three seconds.
  card.arm = on => {
    x.classList.toggle('armed', on);
    x.textContent = on ? 'Sure?' : 'Close';
  };
  // Everything shown is in here, so what the list's signature holds is what is drawn.
  card.fill = s => {
    const pills = h('div', { class: 'pills' });
    // The same marks as before: a folder for the project, a bulb for the advisor, a keyboard for From PC.
    const pill = (text, cls = '', glyph, what) => pills.append(h('span', { class: 'pill ' + cls, title: what, 'aria-label': what && what + ' ' + text },
      ...(glyph ? [icon(glyph)] : []), h('span', {}, text)));
    if (s.project) pill(s.project, 'proj', I.folder, 'Project');
    if (s.model) pill(s.model + (EFFORT.has(s.effort_key) && !noEffort(s.model_key) ? ' · ' + EFFORT.get(s.effort_key) : ''), family(s.model));
    if (s.ultracode) pill('Ultracode', 'ultra');
    if (s.advisor) pill(s.advisor, family(s.advisor), I.bulb, 'Advisor');
    if (s.remote) pill('Remote', 'remote');
    if (!s.phone) pill('From PC', '', I.keyboard);
    const agents = (s.agents || []).length, shells = Array.isArray(s.shells) ? s.shells.length : s.shells || 0;
    const running = [agents && agents + (agents > 1 ? ' agents' : ' agent'), shells && shells + (shells > 1 ? ' shells' : ' shell')].filter(Boolean).join(' · ');
    info.replaceChildren(h('div', { class: 'title' }, s.name), ...(DOING[s.activity] ? [h('div', { class: 'doing ' + s.activity }, DOING[s.activity])] : []));
    more.setAttribute('aria-label', 'Options for ' + s.name);
    below.replaceChildren(...[s.doing && h('div', { class: 'extra' }, s.doing), running && h('div', { class: 'extra' }, h('b', {}, running + ' running')), pills].filter(Boolean));
  };
  card.fill(first);
  return card;
}

function drawSessions() {
  drawUsage();
  drawProjects();
  drawDetail();
  // Stats only when the PC can say them. They are asked for the first time they are on screen.
  $('stats').hidden = !(pc.session && pc.stats);
  $('resume').hidden = !(pc.session && pc.continue);  // an older PC cannot
  drawTabs();
  const seeing = statsShown();
  // Asked when first on screen, and again every 10 s while the last try failed (a column that is always shown
  // has no tab to open again).
  if (seeing && (!statsSeen || (figures === false && Date.now() - statsFailAt > 10000))) loadStats();
  statsSeen = seeing;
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
      s.doing,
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
  const animate = listDrawn !== '' && !matchMedia('(prefers-reduced-motion:reduce)').matches;
  listDrawn = now;
  const before = new Map([...cards].map(([pid, el]) => [pid, el.isConnected ? el.getBoundingClientRect() : null]));
  for (const [pid, el] of cards) if (!all.some(s => s.pid === pid)) { el.remove(); cards.delete(pid); }
  all.forEach((s, i) => {
    let el = cards.get(s.pid);
    if (!el) {
      el = sessionCard(s);
      cards.set(s.pid, el);
      if (animate) { el.classList.add('enter'); el.addEventListener('animationend', () => el.classList.remove('enter'), { once: true }); }
    } else el.fill(s);
    el.arm(closing === s.pid);
    if (list.children[i] !== el) list.insertBefore(el, list.children[i] || null);
  });
  // The cards that stay glide to their new places.
  if (animate)
    for (const [pid, el] of cards) {
      const was = before.get(pid);
      if (!was || !el.animate) continue;
      const here = el.getBoundingClientRect(), dx = was.left - here.left, dy = was.top - here.top;
      if (dx || dy) el.animate([{ transform: 'translate(' + dx + 'px,' + dy + 'px)' }, { transform: 'none' }], { duration: 320, easing: 'cubic-bezier(.2,.8,.2,1)' });
    }
  $('count').textContent = !pc.session ? 'Log in first' : all.length ? all.length + ' open' : 'None open';
  $('nosessions').hidden = !pc.session || all.length > 0;
}

// What the PC said, or what the page is doing, as a short message at the bottom.
function say(text) {
  if (text) toast(text);
  else $('toast').classList.remove('show');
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

let closeTimer = 0;
const armCards = () => { for (const [pid, card] of cards) card.arm(closing === pid); };

// Close asks again within three seconds, then the row goes at once; the PC confirms a moment later.
async function closeSession(pid) {
  if (closing !== pid) {
    closing = pid;
    armCards();
    clearTimeout(closeTimer);
    closeTimer = setTimeout(() => {
      if (closing === pid) {
        closing = 0;
        armCards();
      }
    }, 3000);
    return;
  }
  closing = 0;
  clearTimeout(closeTimer);
  gone.set(pid, Date.now() + 6000);
  const card = cards.get(pid);
  if (card) card.classList.add('gone');
  armCards();
  if (!await send('claude-code-close/' + pid)) {
    gone.delete(pid);
    const back = cards.get(pid);
    if (back) back.classList.remove('gone');
    listDrawn = '';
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
  $('detail').textContent = $('offdetail').textContent = 'Connecting\u2026';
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
  if (!inflight)
    inflight = check().finally (() => {
      inflight = null;
      lastCheck = Date.now();  // the offline screen says when the last check finished
    });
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

async function wakeUp() {
  try {
    const r = await timed('/wake', POST);
    if (!r.ok) throw 0;
    goneWhy = leaving = '';
    endRestart();
    wakingUntil = Date.now() + 120000;
    upSince = 0;
    reloads = 0;
    keepWaking();
    say('');
    show('waking');
  } catch (e) { say('Could not send the wake signal'); }
}

// ---- The models and the options ----
// What a session is opened or changed with. From here to "End of the options logic." there is no page in
// the code, only the list of models and the rules, so the tests can run it.
// The list is the one the PC uses. It is put in when the page is built; a PC with a newer list sends it
// once it answers, so a new lineup shows without the router being updated.
let CATALOGUE = {{models}};
let MODELS, RETIRED, MAIN, NO_XHIGH, NO_EFFORT, NO_ULTRA, PAID, USUAL, ADVISORS;
const EFFORTS = [['low', 'Low'], ['medium', 'Medium'], ['high', 'High'], ['xhigh', 'Extra'], ['max', 'Max']];
const EFFORT = new Map(EFFORTS);
// A model newer than the list can be named by its full ID: lower-case letters, digits and dashes, no [1m].
const MODEL_ID = /^claude-[a-z0-9]+(-[a-z0-9]+){1,4}$/;
const ID_HELP = 'A model ID looks like claude-opus-6 or claude-sonnet-6-1.';

// 'claude-opus-6' -> 'Opus 6', the way the PC names them.
const pretty = id => {
  const m = /^claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?/.exec(id);
  return m ? m[1][0].toUpperCase() + m[1].slice(1) + ' ' + m[2] + (m[3] ? '.' + m[3] : '') : String(id);
};
const nameOf = m => MODELS[m] || RETIRED[m] || pretty(m);
const familyOf = m => nameOf(m).split(' ')[0];

function useCatalogue(c) {
  CATALOGUE = c;
  MODELS = Object.create(null);  // key -> label, the ones that can be started
  RETIRED = Object.create(null);  // key -> label, still named on sessions that run on them
  for (const m of c.models) (m.retired ? RETIRED : MODELS)[m.key] = m.label;
  const live = c.models.filter(m => !m.retired);
  MAIN = live.filter(m => m.main).map(m => m.key);
  NO_XHIGH = c.models.filter(m => m.efforts === 'no-xhigh').map(m => m.key);
  NO_EFFORT = c.models.filter(m => m.efforts === 'none').map(m => m.key);
  NO_ULTRA = c.models.filter(m => m.ultracode === false || m.efforts === 'none').map(m => m.key);
  PAID = c.models.filter(m => m.paid).map(m => m.key);
  USUAL = Object.fromEntries(c.models.filter(m => m.default_effort).map(m => [m.key, m.default_effort]));
  ADVISORS = c.advisors.map(k => [k, k === 'off' ? 'Off' : nameOf(k)]);
}

useCatalogue(CATALOGUE);

// What the page calls a model the list has, from its full ID: 'claude-opus-4-8' reads as 'Opus 4.8'.
// The page's list has no IDs, only labels.
function keyForId(id) {
  const m = /^claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?$/.exec(id);
  if (!m) return '';
  const label = m[1][0].toUpperCase() + m[1].slice(1) + ' ' + m[2] + (m[3] ? '.' + m[3] : '');
  const found = CATALOGUE.models.find(x => x.label === label);
  return found ? found.key : '';
}

// What typing an ID comes to: { key } for one the list has, { id } for one it does not, or { error }.
function typedModel(text) {
  const id = String(text).trim().toLowerCase();
  if (!MODEL_ID.test(id)) return { error: ID_HELP };
  const key = keyForId(id);
  if (key in RETIRED) return { error: RETIRED[key] + ' has been retired and cannot be started.' };
  return key ? { key } : { id };
}

// 'Opus 6.1' -> 'claude-opus-6-1': what a session's model most likely is, when the PC only says its name.
function idFromName(name) {
  const m = /^([A-Za-z]+) (\d+)(?:\.(\d{1,2}))?$/.exec(String(name));
  const id = m ? 'claude-' + m[1].toLowerCase() + '-' + m[2] + (m[3] ? '-' + m[3] : '') : String(name);
  return MODEL_ID.test(id) ? id : '';
}

const fallbackModel = () => 'sonnet' in MODELS ? 'sonnet' : MAIN[0];
// A retired model moves to the main one of its family.
const mainLike = m => MAIN.find(k => familyOf(k) === familyOf(m)) || fallbackModel();
const usual = m => (pc.effort_defaults || {})[m] || USUAL[m];  // the level the model has when nothing is said
const noEffort = m => NO_EFFORT.includes(m) || (pc.no_effort || []).includes(m);
const canUltra = m => !!(pc.efforts && pc.ultracode) && !NO_ULTRA.includes(m) && !noEffort(m);

// What was saved on this phone for New, made right for today's list. Before Ultracode was a switch of its
// own it was a sixth effort; that is Extra with Ultracode on. A retired model becomes the main one of its
// family (`from` says which, so the sheet can tell you). Anything else that is not a choice is not kept.
function savedOptions(saved) {
  const o = { model: fallbackModel(), advisor: ADVISORS.some(a => a[0] === 'opus') ? 'opus' : 'off', remote: 'on', effort: 'default', ultra: false, from: '' };
  if (!saved || typeof saved !== 'object') return o;
  const m = typeof saved.model === 'string' ? saved.model : '';
  const key = m in MODELS || m in RETIRED ? m : keyForId(m);
  if (key in MODELS) o.model = key;
  else if (key in RETIRED) {
    o.from = RETIRED[key];
    o.model = mainLike(key);
  } else if (MODEL_ID.test(m)) o.model = m;
  if (ADVISORS.some(a => a[0] === saved.advisor)) o.advisor = saved.advisor;
  if (saved.remote === 'on' || saved.remote === 'off') o.remote = saved.remote;
  if (saved.effort === 'ultracode') {
    o.effort = 'xhigh';
    o.ultra = true;
  } else if (saved.effort === 'default' || EFFORT.has(saved.effort)) o.effort = saved.effort;
  if (saved.ultra === true) o.ultra = true;
  return o;
}

// What goes in the path for a model: one the PC starts by its page name, or a typed ID if it takes those.
// Never a retired one, which the PC would turn away.
function sendable(model) {
  if (model in MODELS) return model;
  const key = model in RETIRED ? model : keyForId(model);  // a typed ID can be one of the list's
  if (key in RETIRED) return mainLike(key);
  if (key in MODELS) return key;
  if (pc.catalogue && MODEL_ID.test(model)) return model;
  return fallbackModel();
}

// model/advisor/remote, then the effort and Ultracode where the PC knows them. Ultracode comes after an
// effort and only on a model that has it; a PC that is older than Ultracode at any level runs it at Extra.
function optionPath(o) {
  const model = sendable(o.model), path = model + '/' + o.advisor + '/' + o.remote;
  if (!pc.efforts) return path;
  let effort = o.effort === 'default' || EFFORT.has(o.effort) ? o.effort : 'default';
  if (effort === 'xhigh' && NO_XHIGH.includes(model)) effort = 'high';
  if (!o.ultra || !canUltra(model)) return path + '/' + effort;
  return path + '/' + (pc.ultracode_any_effort ? effort : 'xhigh') + '/ultracode';
}

// The options of a session, to start from in its sheet. A session on a model the list does not have is
// given the ID its name suggests, so a change to something else does not also change its model.
function optionsOf(s) {
  if (!s) {
    const { model, advisor, remote, effort, ultra } = defaults;
    return { model, advisor, remote, effort, ultra };
  }
  let model = s.model_key;
  if (!model && s.model) model = pc.catalogue ? idFromName(s.model) : '';  // '': pick one first
  if (!model && !s.model) model = defaults.model;
  return {
    model,
    advisor: s.advisor_key || 'off',
    remote: s.remote ? 'on' : 'off',
    effort: EFFORT.has(s.effort_key) ? s.effort_key : 'default',
    ultra: !!s.ultracode
  };
}

// Update where the running session can take the change, Reopen where it cannot. Never both.
const needsReopen = (s, o) => !s.live || (s.advisor_locked && o.advisor !== 'off') || (s.remote && o.remote === 'off');

// What the session cannot be sent until something is picked: a model that is retired is never sent, and
// one the page cannot name is not guessed at.
const missing = o => !o.model ? 'Pick a model first.' : o.model in RETIRED ? 'Pick another model first. This one has been retired.' : '';

// The button and the line above it. `was` is what the sheet opened with.
function actionFor(s, was, o) {
  if (!s) return ['Open', 'Used by New from now on.'];
  const again = needsReopen(s, o), level = x => x.effort === 'default' ? usual(x.model) || '' : x.effort;
  const costs = o.model !== was.model || level(o) !== level(was) || o.ultra !== was.ultra;
  return [again ? 'Reopen' : 'Update', missing(o) || (!s.live
    ? 'This one can only be reopened. It has to be idle.'
    : again
    ? (s.advisor_locked && o.advisor !== 'off'
      ? 'It started with the advisor off, so turning it on reopens it.'
      : 'Turning Remote Control off reopens it.')
    : costs ? 'Applied while it runs. The next reply uses more tokens.' : 'Applied while it runs.')];
}

// End of the options logic.

let catalogueAsked = false;

// Once per page: the PC's own list, if it is newer than the one built in.
async function askCatalogue() {
  if (catalogueAsked || !pc.catalogue) return;
  catalogueAsked = true;
  try {
    const got = await ask('models');
    if (got && Array.isArray(got.models) && got.models.every(m => m && typeof m.key === 'string' && typeof m.label === 'string')
      && got.models.some(m => m.main && !m.retired) && Array.isArray(got.advisors)) {
      useCatalogue(got);
      restoreDefaults();
      listDrawn = '';
      drawSessions();
    }
  } catch (e) { catalogueAsked = false; }
}

function savedFromPhone() {
  try { return JSON.parse(localStorage.getItem('claude-options')); } catch (e) { return null; }
}

const defaults = savedOptions(savedFromPhone());
// A model that is only in the PC's newer list is in the saved options too: asked again once that list is in.
const restoreDefaults = () => Object.assign(defaults, savedOptions(savedFromPhone()));

const field = (label, note, ...kids) => h('div', { class: 'field' }, h('span', {}, label, note || null), ...kids);
const versionOf = m => nameOf(m).split(' ').slice(1).join(' ') || nameOf(m);
// Fable is paid for with usage credits; the page marks it with a drawn coin, never a typed $. The coin
// hangs just right of the words, outside their width, so the words stay centred like their neighbours'.
const coin = () => {
  const c = icon(I.coin);
  c.classList.add('coin');
  c.setAttribute('role', 'img');
  c.setAttribute('aria-label', 'uses usage credits');
  c.removeAttribute('aria-hidden');
  return c;
};
const credited = (text, m) => PAID.includes(m) ? [h('span', { class: 'cr' }, text, coin())] : [text];
const creditNote = el => el.replaceChildren(coin(), 'Uses usage credits');

function openOptions(s) {
  const picked = optionsOf(s), was = { ...picked };
  let notice = '';
  if (!s && defaults.from) notice = defaults.from + ' has been retired, so New uses ' + nameOf(picked.model) + ' now.';
  else if (s && s.model_key in RETIRED) notice = 'This one runs on ' + nameOf(s.model_key) + ', which has been retired. It keeps running; pick another model to switch.';
  else if (s && !s.model_key && s.model)
    notice = 'Started at the PC with ' + s.model + ', which this version of PC Control does not list. '
      + (pc.catalogue ? 'Update PC Control to pick it here, or type its ID under Other versions.' : 'Update PC Control to pick it here.');
  const effortBox = h('div'), ultraBox = h('div', { class: 'ultra-box' }), note = h('p', { class: 'full' }),
      go = h('button', { type: 'button', class: 'btn solid grow press' }), modelNote = h('small'), advisorNote = h('small'),
      unsure = h('small'), tag = h('span', { class: 'tag' });
  const subs = {}, listed = m => m in MODELS || m in RETIRED;

  // Model: the main ones in one bar. Another version moves the thumb to its family and shows its number there.
  const modelBar = segmented(MAIN.map(f => { subs[f] = h('small'); return { value: f, label: [familyOf(f), subs[f]] }; }),
    MAIN.find(f => familyOf(f) === familyOf(picked.model)), f => setModel(f), 'Model');
  modelBar.onSame = f => { if (picked.model !== f) setModel(f); };
  const idInput = h('input', { placeholder: 'claude-…', 'aria-label': 'Model ID', autocomplete: 'off', autocapitalize: 'off', spellcheck: 'false', maxlength: 60 });
  const idError = h('p', { class: 'iderr', 'aria-live': 'polite' });
  const useId = () => {
    const got = typedModel(idInput.value);
    idError.textContent = got.error || '';
    if (!got.error) setModel(got.key || got.id);
  };
  // Haiku 4.5 needs newer PC software to be started.
  const offered = m => !(familyOf(m) === 'Haiku' && !MAIN.includes(m) && !pc.no_effort);
  const families = [...new Set([...MAIN, ...Object.keys(MODELS)].map(familyOf))];
  const versions = h('div', { class: 'versions' },
    ...families.map(f => {
      const keys = Object.keys(MODELS).filter(m => familyOf(m) === f && offered(m));
      return keys.length ? h('div', { class: 'vrow' }, h('span', {}, f), h('div', { class: 'chips' },
        ...keys.map(m => h('button', { type: 'button', 'data-m': m, 'aria-label': nameOf(m), onclick: () => setModel(m) }, ...credited(versionOf(m), m))))) : null;
    }),
    // A model newer than this version of PC Control can still be used, by its full ID.
    pc.catalogue && h('form', { class: 'vrow idrow', onsubmit: e => { e.preventDefault(); useId(); } }, h('span', {}, 'Model ID'),
      idInput, h('button', { type: 'submit', class: 'press' }, 'Use')),
    pc.catalogue && idError);
  const fold = h('div', { class: 'fold' }, h('div', {}, versions));
  const drop = h('button', { type: 'button', class: 'versions-open', 'aria-expanded': 'false',
    onclick: () => { const open = fold.classList.toggle('open'); drop.setAttribute('aria-expanded', open); } },
    h('span', {}, 'Other versions'), tag, h('i', {}, '▾'));

  const redraw = () => {
    const [button, line] = actionFor(s, was, picked);
    go.textContent = button;
    go.disabled = !!s && !!missing(picked);
    note.textContent = line;
    const fam = MAIN.find(f => familyOf(f) === familyOf(picked.model));
    for (const k of MAIN) subs[k].replaceChildren(...credited(versionOf(k === fam ? picked.model : k), k));
    modelBar.set(fam);
    tag.textContent = !picked.model || MAIN.includes(picked.model) ? '' : nameOf(picked.model) + (picked.model in RETIRED ? ' · retired' : '');
    if (picked.model && !listed(picked.model)) idInput.value = picked.model;
    unsure.replaceChildren(...(!picked.model || listed(picked.model) ? [] : ['PC Control can’t check what ' + nameOf(picked.model) + ' supports, so every level is offered.']));
    for (const b of versions.querySelectorAll('button[data-m]')) b.classList.toggle('on', b.dataset.m === picked.model);
    if (PAID.includes(picked.model)) creditNote(modelNote); else modelNote.replaceChildren();
    if (PAID.includes(picked.advisor)) creditNote(advisorNote); else advisorNote.replaceChildren();
  };

  let effortBar = null, ultraSwitch = null, shape = '';
  const level = () => picked.effort === 'default' ? usual(picked.model) : picked.effort;
  // The effort levels and Ultracode, redrawn only when the model changes what is on offer.
  const drawEffort = () => {
    effortBox.replaceChildren();
    ultraBox.replaceChildren();
    effortBar = ultraSwitch = null;
    if (!pc.efforts) return;
    if (noEffort(picked.model)) effortBox.append(field('Effort', h('small', {}, nameOf(picked.model) + ' has no effort levels')));
    else {
      if (picked.effort === 'xhigh' && NO_XHIGH.includes(picked.model)) picked.effort = 'default';
      const levels = EFFORTS.filter(([v]) => !(v === 'xhigh' && NO_XHIGH.includes(picked.model)));
      effortBar = segmented(levels.map(([v, n]) => ({ value: v, label: v === usual(picked.model) ? [n, h('small', {}, 'default')] : n })), level(),
        v => {
          picked.effort = v === usual(picked.model) ? 'default' : v;
          // A PC older than Ultracode at any level has it only at Extra.
          if (picked.ultra && !pc.ultracode_any_effort && v !== 'xhigh') { picked.ultra = false; ultraSwitch.sync(); }
          redraw();
        }, 'Effort');
      effortBox.append(field('Effort', unsure, effortBar));
    }
    if (!canUltra(picked.model)) { picked.ultra = false; return; }
    ultraSwitch = h('button', { type: 'button', class: 'switchrow press' },
      h('span', {}, h('b', {}, 'Ultracode'), h('small', {}, 'A team of agents on each task.' + (pc.ultracode_any_effort ? ' Any effort level.' : ' Runs at Extra.'))),
      h('span', { class: 'knobtrack' }));
    switcher(ultraSwitch, () => picked.ultra, v => {
      picked.ultra = v;
      if (v && !pc.ultracode_any_effort) {
        picked.effort = 'xhigh';
        if (effortBar) effortBar.set('xhigh');
      }
      redraw();
    });
    ultraBox.append(ultraSwitch);
  };
  const setModel = m => {
    picked.model = m;
    // Redraw Effort only when what it offers changes, so its thumb does not jump for nothing.
    const now = [noEffort(m), NO_XHIGH.includes(m), canUltra(m), usual(m), listed(m)].join();
    if (now !== shape) { shape = now; drawEffort(); }
    redraw();
  };
  shape = [noEffort(picked.model), NO_XHIGH.includes(picked.model), canUltra(picked.model), usual(picked.model), listed(picked.model)].join();
  drawEffort();
  redraw();
  if (!picked.model || (!MAIN.includes(picked.model) && !(picked.model in MODELS)) || (!s && notice)) {
    fold.classList.add('open');
    drop.setAttribute('aria-expanded', 'true');
  }

  const rename = s && pc.names ? h('input', { value: s.name, maxlength: 60, 'aria-label': 'Name', autocomplete: 'off', autocapitalize: 'off', spellcheck: 'false' }) : null;
  go.onclick = async () => {
    if (!s) {
      Object.assign(defaults, picked, { from: '' });
      try {
        const { model, advisor, remote, effort, ultra } = defaults;
        localStorage.setItem('claude-options', JSON.stringify({ model, advisor, remote, effort, ultra }));
      } catch (e) {}
      closeSheet();
      return openNew();
    }
    const again = needsReopen(s, picked), had = new Set((pc.sessions || []).map(x => x.pid));
    closeSheet();
    say(again ? 'Reopening…' : 'Updating…');
    // Sent only if you changed it, so an automatic title is not turned into a chosen name.
    const name = rename ? rename.value.trim() : '';
    const ok = await send('claude-code-' + (again ? 'set/' : 'update/') + s.pid + '/' + optionPath(picked), name && name !== s.name ? { name } : undefined);
    if (ok === null) say('Request failed');
    else if (ok && again) await follow(() => (pc.sessions || []).some(x => !had.has(x.pid)));
  };

  const modelField = h('div', { class: 'field o1' }, h('span', {}, 'Model', modelNote), ...(notice ? [h('p', { class: 'notice' }, notice)] : []),
    modelBar, ...(pc.models ? [drop, fold] : []));
  const advisorField = field('Advisor', advisorNote, segmented(ADVISORS.map(([value, name]) => ({ value, label: credited(name, value) })),
    picked.advisor, v => { picked.advisor = v; redraw(); }, 'Advisor'));
  advisorField.classList.add('o3');
  const remoteField = field('Remote Control', null, segmented([{ value: 'on', label: 'On' }, { value: 'off', label: 'Off' }],
    picked.remote, v => { picked.remote = v; redraw(); }, 'Remote Control'));
  remoteField.classList.add('o4');
  const o2 = h('div', { class: 'o2' }, effortBox, ultraBox);
  // Two columns that grow on their own on a wide screen, so opening Other versions leaves no gap beside Effort.
  openSheet(s ? s.name : 'New sessions', [
    h('div', { class: 'full' }, h('h2', {}, s ? s.name : 'New sessions')), note,
    ...(rename ? [h('div', { class: 'full' }, field('Name', null, rename))] : []),
    h('div', { class: 'col' }, modelField, advisorField),
    h('div', { class: 'col' }, o2, remoteField)
  ], { cls: 'options', actions: [cancel(), go] });
}

for (const b of [$('new'), $('newfab')]) b.onclick = openNew;
$('newmore').onclick = () => openOptions(null);

// The last session that was not in a project, with the same options as New.
$('resume').onclick = async () => {
  const had = new Set((pc.sessions || []).map(s => s.pid));
  $('resume').disabled = true;
  say('Opening…');
  const ok = await send('claude-code-continue/' + optionPath(defaults));
  if (ok === null) say('Request failed');
  else if (ok) await follow(() => (pc.sessions || []).some(s => !had.has(s.pid)));
  $('resume').disabled = !inSession();
};

async function openNew() {
  const had = new Set((pc.sessions || []).map(s => s.pid));
  for (const b of [$('new'), $('newfab')]) b.disabled = true;
  say('Opening…');
  if (!await send('claude-code/' + optionPath(defaults)))
    say('Request failed');
  else await follow(() => (pc.sessions || []).some(s => !had.has(s.pid)));
  for (const b of [$('new'), $('newfab')]) b.disabled = !inSession();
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
  const open = $('waysfold').classList.toggle('open');
  $('ways-open').setAttribute('aria-expanded', open);
};

// End of the SSH card.

// The login screen's line about RustDesk and SSH goes with the card under it: with no ID and no SSH server there is nothing to offer.
function drawOr() { q('#loginstage .or').hidden = !rd.dataset.id && $('ssh').hidden; }

// Start: the gear, the Power button, the quick switches and the tabs, then the first look at the PC.
for (const [id, glyph] of [['power', I.power], ['gear', I.gear], ['wake', I.power]]) $(id).prepend(icon(glyph));
q('#claude .chip').append(icon(I.code));
$('power').onclick = openPower;
$('gear').onclick = openSettings;
$('wake').onclick = wakeUp;
$('retry').onclick = () => {
  buzz(10);
  triedAgain = true;
  tryingUntil = Date.now() + 1200;
  show('checking');
  refresh();
};
addQuick();
swipeTabs();
showRuns();
drawStats();
phoneQuery.addEventListener('change', () => {
  arrange();
  show(document.body.dataset.state);
});
deskQuery.addEventListener('change', () => {
  arrange();
  show(document.body.dataset.state);
});
arrange();
show('checking');

// Every second while it is off, every 2 s once it is on, and at once when the page is brought back.
let tick = 0;
setInterval(() => {
  if (!document.hidden && (waking() || !pc.session || ++tick % 2 === 0)) refresh();
}, 1000);

document.addEventListener('visibilitychange', () => {
  if (document.hidden) return;
  refresh();
  loadStats();
});

addEventListener('pageshow', refresh);
refresh();
