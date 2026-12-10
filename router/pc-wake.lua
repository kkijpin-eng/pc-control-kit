#!/usr/bin/lua
-- Wake-on-LAN page for an OpenWrt router. Runs as 'nobody', listens on localhost only,
-- and is published to the tailnet with `tailscale serve`, which sets the
-- Tailscale-User-Login header. Nothing in a request influences what is sent.
local nixio = require "nixio"

local PORT = 8765
-- Account and addresses are kept out of the code: see site.example.lua.
local SITE = dofile("/etc/pc-wake/site.lua") -- read at start, while still root
local LOGIN = assert(SITE.login, "site.lua: login missing")
local ORIGINS = { [assert(SITE.page_origin, "site.lua: page_origin missing")] = true }
local PC_HOST = assert(SITE.pc_host, "site.lua: pc_host missing")
-- these end up in the page, a header and a command line
assert(PC_HOST:match("^[%w%.%-]+$"), "site.lua: pc_host is not a host name")
local RUSTDESK_ID = tostring(SITE.rustdesk_id or ""):gsub("%D", "")
local PC_IP = assert(SITE.pc_ip, "site.lua: pc_ip missing")
local BROADCAST = assert(SITE.broadcast, "site.lua: broadcast missing")
for _, ip in ipairs({ PC_IP, BROADCAST }) do assert(ip:match("^%d+%.%d+%.%d+%.%d+$"), "site.lua: bad address") end
local NAME = tostring(SITE.name or "my-pc"):gsub("[^%w%-]", "")
local MAC = {}
for h in tostring(SITE.mac):gmatch("%x%x") do MAC[#MAC + 1] = string.char(tonumber(h, 16)) end
MAC = table.concat(MAC)
assert(#MAC == 6, "site.lua: mac missing")

local PAGE = [==[<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>]==] .. NAME .. [==[</title><link rel="preconnect" href="https://]==] .. PC_HOST .. [==[" crossorigin><link rel="stylesheet" href="/app.css"></head><body data-state="checking"><main>
<header><p class="name"><i></i>]==] .. NAME .. [==[<button type="button" id="chart" aria-label="Claude stats" hidden><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><path d="M5 20V12M12 20V4M19 20v-6"/></svg></button><button type="button" id="gear" aria-label="Settings"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/><circle cx="12" cy="12" r="3"/></svg></button></p><h1 id="title">&hellip;</h1><p id="detail">Checking</p></header>
<div id="rd" data-id="]==] .. RUSTDESK_ID .. [==["><span><small>RustDesk ID</small><b></b></span><button id="rd-show" aria-pressed="false">Show</button><button id="rd-copy">Copy</button></div>
<p id="msg" role="status"></p>
<button id="wake"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3v8"/><path d="M7 6.3a8 8 0 1 0 10 0"/></svg><span>Turn on</span><small>Starts locked</small></button>
<a id="login" href="https://]==] .. PC_HOST .. [==[/login">Log in</a>
<div class="controls">
<section id="code">
<div class="head"><span class="chip"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="4.5" width="18" height="15" rx="2.5"/><path d="m7 10 3 2.5L7 15"/><path d="M12.5 15H17"/></svg></span><span class="t"><b>Claude Code</b><small id="count">None open</small></span><button class="more" id="newmore" aria-label="Options for new sessions">&#8943;</button><button id="new">New</button></div>
<ul id="sessions"></ul>
</section>
<section id="usage" hidden><div id="bars"></div><div id="money"><b>Usage credits left</b><span id="left"></span></div><p id="credits"></p></section>
<section id="projects" hidden><div class="phead"><div><b>Projects</b><small id="runs"></small></div><button id="add" hidden>Add</button><button id="less" aria-label="One fewer free run">&minus;</button><button id="more-runs" aria-label="One more free run">+</button></div><ul id="plist"></ul></section>
<button class="tile" data-action="claude-desktop" data-needs="session" id="desktop"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="4.5" width="18" height="15" rx="2.5"/><path d="M3 9.5h18"/><path d="M6.5 7h.01M9 7h.01"/></svg><span class="t"><b>Claude Desktop</b><small>Closed</small></span></button>
<button class="tile" data-action="screen-off" data-needs="session" id="screen"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="4.5" width="18" height="12.5" rx="2"/><path d="M9 21h6M12 17v4"/><path d="m8 14 8-7"/></svg><span class="t"><b>Screen off</b><small>Off</small></span></button>
<button class="tile" data-action="lock" data-needs="session" id="lock"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="5" y="10.5" width="14" height="10" rx="2"/><path d="M8 10.5V7.5a4 4 0 0 1 8 0v3"/></svg><span class="t"><b>Lock</b><small>Unlocked</small></span></button>
<button class="tile " data-action="sleep" data-needs="on" data-confirm="Tap again"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 14.5A8.5 8.5 0 0 1 9.5 4 8.5 8.5 0 1 0 20 14.5Z"/></svg><span class="t"><b>Sleep</b><small>Wakes locked</small></span></button>
<button class="tile danger wide" data-action="shutdown" data-needs="on" data-confirm="Tap again"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3v8"/><path d="M7 6.3a8 8 0 1 0 10 0"/></svg><span class="t"><b>Shut down</b><small>Starts locked</small></span></button>
</div></main>
<div id="dsheet" class="sheet" hidden><div class="panel"><h2 id="d-title"></h2><div id="d-body"></div><div class="actions"><button type="button" id="d-close">Close</button></div></div></div>
<div id="stats" hidden><button type="button" class="back" id="st-done">Done</button><h2>Claude stats</h2><div class="tabs" id="st-tabs"></div><div id="st-body"></div></div>
<div id="gsheet" class="sheet" hidden><div class="panel"><h2 id="g-title"></h2><p id="g-note"></p><div id="g-body"></div><div class="actions"><button type="button" id="g-close">Done</button></div></div></div>
<div id="ssheet" class="sheet" hidden><div class="panel">
<h2>Settings</h2><fieldset><legend>Ultrareview &minus; / + buttons</legend><div class="seg" id="s-runs"><button type="button" data-hide="">Show</button><button type="button" data-hide="1">Hide</button></div></fieldset>
<div class="actions"><button type="button" id="s-close">Close</button></div>
</div></div>
<div id="asheet" class="sheet" hidden><div class="panel">
<h2>Add a project</h2><div class="seg" id="a-mode"><button type="button" data-mode="new">New project</button><button type="button" data-mode="clone">Clone existing</button></div>
<label id="a-label" for="a-value"></label><input id="a-value" autocomplete="off" autocapitalize="off" autocorrect="off" spellcheck="false">
<p>Save in</p><div class="tree" id="a-tree"></div><p id="a-path"></p><p id="a-error" class="warn"></p>
<button type="button" id="a-go" class="wide"></button><div class="actions"><button type="button" id="a-cancel">Cancel</button></div>
</div></div>
<div id="psheet" class="sheet" hidden><div class="panel">
<h2 id="p-title"></h2><div id="p-body"></div>
<label id="p-confirm" hidden><span id="p-ask"></span><input id="p-name" autocomplete="off" autocapitalize="off" autocorrect="off" spellcheck="false"></label>
<div class="actions"><button type="button" id="p-cancel">Cancel</button><button type="button" id="p-hold" hidden disabled></button></div>
</div></div>
<div id="sheet" hidden><form id="opts">
<h2 id="opts-title"></h2><p id="opts-note"></p>
<label id="o-name-row" hidden>Name<input id="o-name" maxlength="60" autocomplete="off" autocapitalize="off" spellcheck="false"></label>
<fieldset><legend>Model <small id="opt-model-now"></small></legend><div class="seg" id="opt-model"></div><button type="button" class="dd" id="more-models" aria-expanded="false" hidden><span></span><i></i></button><div class="list" id="model-list" hidden></div></fieldset>
<fieldset id="effort-set" hidden><legend>Effort <small id="effort-note"></small></legend><div class="seg" id="opt-effort"></div></fieldset>
<fieldset><legend>Advisor <small id="opt-advisor-now"></small></legend><div class="seg" id="opt-advisor"></div></fieldset>
<fieldset><legend>Remote Control</legend><div class="seg" id="opt-remote"></div></fieldset>
<div class="actions"><button type="button" id="opts-cancel">Cancel</button><button id="opts-go"></button></div>
</form></div><script src="/app.js"></script></body></html>]==]

local CSS = [==[:root{--bg:#f3f1ec;--card:#fff;--ink:#1a1815;--dim:#6f6a61;--accent:#e8a33d;--on-accent:#201400;
--red:#bb362b;--red-bg:#f6e1de;--line:#e6e2da;--tag:#5c574f;--tag-bg:#e9e6df}
@media (prefers-color-scheme:dark){:root{--bg:#121110;--card:#232120;--ink:#f5f2ec;--dim:#a39e95;--accent:#f0ae49;
--red:#ff8275;--red-bg:#33201e;--line:#38352f;--tag:#c4beb3;--tag-bg:#3a3732}}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
/* Everything scales with the screen. The percentage part keeps your own text size and zoom working. */
html{font-size:clamp(87.5%,50% + 2.1vw,112.5%)}
@media (min-width:600px){html{font-size:112.5%}}
@media (min-width:900px){html{font-size:clamp(87.5%,min(50% + .6vw,1.9vh),175%)}}
body{margin:0;background:var(--bg);color:var(--ink);font:1.0625rem/1.35 system-ui,-apple-system,Roboto,sans-serif}
main{max-width:26rem;min-height:100vh;min-height:100dvh;margin:0 auto;padding:2rem 1rem 1.25rem;display:flex;flex-direction:column}
header{margin:0 .35rem;flex:1}
.name{display:flex;align-items:center;gap:.55rem;margin:0;color:var(--dim);font-weight:600}
.name i{width:.65rem;height:.65rem;border-radius:50%;background:var(--dim)}
[data-state=on] .name i,[data-state=session] .name i,[data-state=dark] .name i{background:var(--accent)}
h1{margin:1.25rem 0 0;font-size:3.75rem;line-height:1.02;letter-spacing:-.045em;font-weight:700}
#detail{margin:.6rem 0 1rem;color:var(--dim);font-size:1.15rem}
#code{grid-column:1/-1;border-radius:1.5rem;background:var(--card);overflow:hidden}
.head{display:flex;align-items:center;gap:.9rem;padding:1rem}
.head .t{flex:1}
.chip{display:grid;place-items:center;width:3rem;height:3rem;border-radius:1rem;background:var(--bg)}
.chip svg{width:1.75rem;height:1.75rem}
#code.active .chip{background:var(--accent);color:var(--on-accent)}
#new{min-height:2.75rem;padding:0 1.3rem;border-radius:999px;background:var(--ink);color:var(--card);font-weight:600}
#sessions{list-style:none;margin:0;padding:0}
#sessions:empty{display:none}
#sessions li{display:flex;align-items:center;gap:.6rem;margin:0 1rem;padding:.55rem 0;border-top:1px solid var(--line)}
.info{flex:1;min-width:0;display:flex;flex-direction:column;align-items:flex-start;gap:.25rem}
#sessions .title{max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:.95rem}
.pill{display:inline-flex;align-items:center;gap:.3rem;padding:.15rem .6rem .15rem .5rem;border-radius:999px;
background:var(--tag-bg);color:var(--tag);font-size:.72rem;font-weight:600;line-height:1.3}
.pill svg{width:.95rem;height:.95rem}
#sessions button{flex:none;min-height:2.5rem;padding:0 .85rem;border-radius:999px;background:var(--red-bg);color:var(--red);font-size:.9rem;font-weight:600}
#rd{display:flex;align-items:center;justify-content:space-between;gap:.5rem;padding:.8rem 1.15rem;border-radius:1.5rem;background:var(--card);color:var(--ink);text-align:left}
#rd[data-id=""]{display:none}
#rd span{display:flex;flex-direction:column}
#rd b{font-size:1.35rem;letter-spacing:.03em;font-variant-numeric:tabular-nums;user-select:all}
#rd span{flex:1;min-width:0}
#rd b{white-space:nowrap}
@media (max-width:379px){#rd{padding-inline:.9rem}#rd button{min-width:3.5rem;padding:0 .6rem}}
@media (max-width:359px){#rd b{font-size:1.1rem}#rd button{min-width:3rem;padding:0 .5rem}.head{gap:.6rem;padding:.8rem}}
#rd button{flex:none;min-height:2.5rem;min-width:4.25rem;padding:0 .9rem;border-radius:999px;background:var(--bg);color:var(--ink);font-size:.9rem;font-weight:600}
#login{display:none;align-items:center;justify-content:center;min-height:5.25rem;margin-bottom:.75rem;border-radius:1.5rem;background:var(--accent);color:var(--on-accent);font-size:1.35rem;font-weight:700;text-decoration:none}
[data-login] #login{display:flex}
.more{flex:none;width:2.75rem;min-height:2.75rem;border-radius:999px;background:var(--bg);color:var(--ink);font-size:1.25rem;line-height:1}
.head .t{min-width:0}
.pills{display:flex;flex-wrap:wrap;gap:.3rem}
.pill.model,.pill.remote{padding-left:.6rem}
.pill.model,.pill.advisor{background:var(--bg);color:var(--dim)}
.pill.sonnet{background:#e0ecfb;color:#1d5296}
.pill.opus{background:#ffe3d1;color:#a8430a}
.pill.haiku{background:#d9f0f2;color:#12626b}
.pill.fable{background:#fbe3ef;color:#9b2a64}
.pill.remote{background:#def2e4;color:#1c6b3c}
@media (prefers-color-scheme:dark){.pill.sonnet{background:#1d2c42;color:#93bdf5}
.pill.opus{background:#452716;color:#ffab73}.pill.haiku{background:#14363a;color:#7fd3dc}
.pill.fable{background:#3f2031;color:#f2a0c8}.pill.remote{background:#1c3526;color:#86d6a2}}
#sessions .more{width:2.5rem;min-height:2.5rem;padding:0;background:var(--bg);color:var(--ink);font-size:1.2rem}
#sheet{position:fixed;inset:0;display:flex;align-items:flex-end;justify-content:center;background:rgba(0,0,0,.55);z-index:1}
#sheet[hidden]{display:none}
#opts{width:100%;max-width:26rem;max-height:100%;overflow:auto;overscroll-behavior:contain;box-shadow:0 40vh 0 var(--card);padding:1.25rem 1rem 1.5rem;border-radius:2rem 2rem 0 0;background:var(--card)}
#opts h2{margin:0 .35rem;font-size:1.35rem;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#opts p{margin:.3rem .35rem 1rem;color:var(--dim);font-size:.9rem}
fieldset{border:0;margin:0 0 1rem;padding:0}
legend{padding:0 .35rem .4rem;font-weight:600}
legend small{margin-left:.35rem;font-weight:500}
.coin{width:1rem;height:1rem;flex:none;opacity:.75}
.seg button.paid{display:flex;align-items:center;justify-content:center;gap:.35rem}
legend small.paid{display:inline-flex;align-items:center;gap:.3rem;vertical-align:middle;margin-top:-.15rem}
.seg{display:flex;gap:.25rem;padding:.25rem;border-radius:1.25rem;background:var(--bg)}
.seg button{flex:1;min-height:2.75rem;border-radius:1rem;background:none;color:var(--ink);font-size:.95rem}
.seg#opt-effort{display:grid;grid-template-columns:repeat(3,1fr)}
#opt-effort button{position:relative;min-height:3.25rem;min-width:0;padding:0;white-space:nowrap;font-size:.9rem}
#opt-effort small{position:absolute;left:0;right:0;bottom:.2rem;font-size:.68rem;font-weight:400;opacity:.75}
.seg button[aria-pressed=true]{background:var(--accent);color:var(--on-accent);font-weight:600}
.actions{display:flex;gap:.5rem}
.actions button{min-height:3.25rem;border-radius:1.25rem;background:var(--bg);color:var(--ink);font-weight:600;padding:0 1.25rem}
.actions #opts-go{flex:1;background:var(--ink);color:var(--card)}
#usage{grid-column:1/-1;padding:1rem 1.15rem;border-radius:1.5rem;background:var(--card)}
#usage[hidden]{display:none}
.bar{margin-bottom:.7rem}
.bar div{display:flex;justify-content:space-between;gap:.5rem;font-size:.9rem}
.bar b{font-size:.9rem}
progress{display:block;width:100%;height:.45rem;margin-top:.35rem;border:0;border-radius:999px;overflow:hidden;appearance:none;-webkit-appearance:none;background:var(--bg)}
progress::-webkit-progress-bar{background:var(--bg)}
progress::-webkit-progress-value{background:var(--accent)}
progress::-moz-progress-bar{background:var(--accent)}
progress.high::-webkit-progress-value{background:var(--red)}
progress.high::-moz-progress-bar{background:var(--red)}
#money{display:flex;justify-content:space-between;align-items:baseline;margin:.2rem 0 .15rem}
#money[hidden]{display:none}
#money b{font-size:.9rem}
#left{font-size:1.35rem;font-weight:700;font-variant-numeric:tabular-nums}
#credits{margin:0;color:var(--dim);font-size:.85rem}
h1#title.long{font-size:2.7rem}
.doing{display:flex;align-items:center;gap:.4rem;margin:.1rem 0 .3rem;font-size:.85rem;color:var(--dim)}
.doing::before{content:'';width:.5rem;height:.5rem;border-radius:50%;background:currentColor;opacity:.5}
.doing.working{color:var(--accent-ink);font-weight:600}.doing.waiting{color:var(--red);font-weight:600}
.doing.working::before{opacity:1;animation:beat 1s ease-in-out infinite alternate}
@keyframes beat{to{opacity:.25}}
@media (prefers-reduced-motion:reduce){.doing.working::before{animation:none}}
:root{--accent-ink:#8a5a00}@media (prefers-color-scheme:dark){:root{--accent-ink:#f0ae49}}
#projects{grid-column:1/-1;padding:1rem 1.15rem;border-radius:1.5rem;background:var(--card)}
#projects[hidden]{display:none}
#projects .phead{display:flex;align-items:center;gap:.35rem}#projects .phead div{flex:1}#projects .phead b{display:block;font-size:1.05rem}
#projects small{color:var(--dim);font-size:.85rem}
#projects button{flex:none;min-width:2.5rem;min-height:2.5rem;border-radius:999px;background:var(--bg);color:var(--ink);font-weight:700;padding:0 .8rem}
#plist{list-style:none;margin:.6rem 0 0;padding:0}
#plist li{display:flex;align-items:center;justify-content:space-between;gap:.75rem;padding:.55rem 0;border-top:1px solid var(--bg)}
#plist li div{min-width:0;overflow-wrap:anywhere}
#plist .doing{margin:.1rem 0 0}
#plist li small{display:block}
.sheet{position:fixed;inset:0;z-index:10;display:flex;align-items:flex-end;justify-content:center;background:rgba(0,0,0,.45)}
.sheet[hidden]{display:none}
.panel{width:100%;max-width:30rem;max-height:92vh;max-height:92dvh;overflow:auto;overscroll-behavior:contain;box-shadow:0 40vh 0 var(--card);box-sizing:border-box;padding:1.4rem 1.35rem 1.6rem;border-radius:1.75rem 1.75rem 0 0;background:var(--card)}
.panel h2{margin:0 0 .4rem;font-size:1.3rem;overflow-wrap:anywhere}
.panel p{margin:.45rem 0;color:var(--dim);overflow-wrap:anywhere}
.panel p.warn{color:var(--red);font-weight:600}
.panel code{display:block;margin:.35rem 0;padding:.75rem .9rem;border-radius:1rem;background:var(--bg);color:var(--ink);font-size:.82rem;overflow-wrap:anywhere}
.panel input{display:block;width:100%;box-sizing:border-box;margin:.35rem 0 .9rem;padding:.85rem 1rem;border:0;border-radius:1rem;background:var(--bg);color:var(--ink);font-size:1rem}
.panel label{display:block;margin-top:.6rem;color:var(--dim)}.panel label[hidden]{display:none}
.actions{display:flex;gap:.6rem;margin-top:.5rem}
.panel button{min-height:3.25rem;border-radius:999px;background:var(--bg);color:var(--ink);font-weight:700;padding:0 1.3rem}
.panel button.wide{display:block;width:100%;margin-top:.6rem}
.panel button.danger{color:var(--red)}
#p-hold{flex:1;touch-action:none;user-select:none;-webkit-user-select:none;color:var(--card);background:linear-gradient(var(--red),var(--red)) 0 0/0 100% no-repeat var(--ink)}
#p-hold[hidden]{display:none}#p-hold:disabled{opacity:.4}
#p-hold.holding{background-size:100% 100%;transition:background-size 3s linear}
.running{align-self:stretch;min-width:0;margin:0 0 .4rem;font-size:.8rem;color:var(--dim)}
.running b{display:block;font-weight:600;color:var(--ink)}
#sessions li.tap{cursor:pointer}
#d-body h3{margin:1rem 0 .1rem;font-size:.8rem;text-transform:uppercase;letter-spacing:.06em;color:var(--dim)}
.job{padding:.55rem 0;border-top:1px solid var(--line);overflow-wrap:anywhere}
.job b{display:block;font-size:.95rem}.job span{display:block;color:var(--dim);font-size:.85rem}
.panel #a-mode button,.panel #a-go{margin-top:0}
.panel #a-mode button{flex:1;background:none;min-height:2.75rem;font-size:.9rem}
.panel #a-mode button[aria-pressed=true]{background:var(--accent);color:var(--on-accent)}
.panel #a-go{background:var(--ink);color:var(--card)}.panel #a-go:disabled{opacity:.4}
#a-label{display:block;margin-top:.8rem;color:var(--dim)}#a-error:empty{display:none}
.tree{overscroll-behavior:contain;margin:.35rem 0 .6rem;padding:.3rem;border-radius:1rem;background:var(--bg);max-height:15rem;overflow:auto}
.panel .node{display:flex;align-items:center;justify-content:flex-start;gap:.55rem;width:100%;min-height:2.6rem;margin:0;padding:0 .6rem;border:0;border-radius:.8rem;background:none;color:var(--ink);font-size:.95rem;font-weight:400;text-align:left}
.panel .node i{width:.8rem;flex:none;font-style:normal;color:var(--dim);text-align:center}
.node svg{width:1.15rem;height:1.15rem;flex:none}.node span{min-width:0;overflow-wrap:anywhere}
.panel .node.on{background:var(--accent);color:var(--on-accent);font-weight:600}.panel .node.on i{color:var(--on-accent)}
.panel .node.new{color:var(--dim)}
.panel .node input{margin:0;padding:.45rem .7rem;background:var(--card);flex:1;min-width:0}
.panel .node .ok{flex:none;width:auto;min-height:2.2rem;margin:0;padding:0 .8rem;border-radius:.7rem;background:var(--accent);color:var(--on-accent);font-size:.85rem}
header .name{position:relative}
#gear{position:absolute;right:0;top:50%;transform:translateY(-50%);width:2.75rem;height:2.75rem;min-height:0;margin:0;padding:0;border:0;background:none;display:flex;align-items:center;justify-content:flex-end;color:var(--dim)}
#gear svg{width:1.35rem;height:1.35rem}
body.no-runs #less,body.no-runs #more-runs{display:none}
.panel #s-runs button{flex:1;margin:0;background:none;min-height:2.75rem;font-size:.9rem}
.panel #s-runs button[aria-pressed=true]{background:var(--accent);color:var(--on-accent)}
.pill.proj{background:#ece4fb;color:#5b34a8;padding-left:.55rem;max-width:100%}
.pill.proj svg{width:.9rem;height:.9rem;flex:none}.pill.proj span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:11rem}
@media (prefers-color-scheme:dark){.pill.proj{background:#2f2645;color:#bfa6ff}}
#o-name-row{display:block;margin:.8rem .35rem .2rem;font-weight:600}
#o-name,#p-short{display:block;width:100%;box-sizing:border-box;margin:.35rem 0;padding:.8rem 1rem;border:0;border-radius:1rem;background:var(--bg);color:var(--ink);font:inherit;font-weight:400}
#o-name-row[hidden]{display:none}
#opts #opt-model button,#opts #opt-advisor button{white-space:nowrap;font-size:.8rem;padding-left:.15rem;padding-right:.15rem;gap:.2rem}
#opt-model .coin,#opt-advisor .coin{width:.8rem;height:.8rem}
#opts .dd{display:flex;align-items:center;justify-content:space-between;width:100%;margin:.4rem 0 0;padding:.75rem 1rem;min-height:0;border:0;border-radius:1rem;background:var(--bg);color:var(--ink);font-size:.9rem;font-weight:400}
#opts .dd i{font-style:normal;color:var(--dim)}
#opts .dd.on{background:var(--accent);color:var(--on-accent);font-weight:600}#opts .dd.on i{color:inherit}
#opts .dd[hidden],#opts .list[hidden]{display:none}
.list{margin-top:.35rem;padding:.3rem;border-radius:1rem;background:var(--bg)}
.list p{margin:.45rem .6rem .15rem;font-size:.7rem;font-weight:700;letter-spacing:.05em;text-transform:uppercase;color:var(--dim)}
.list div{display:flex;flex-wrap:wrap;gap:.3rem;padding:.1rem .3rem .3rem}
#opts .list button{display:flex;align-items:center;gap:.3rem;width:auto;flex:none;margin:0;min-height:2.4rem;padding:0 .8rem;border:0;border-radius:.8rem;background:var(--card);color:var(--ink);font-size:.85rem;font-weight:400}
#opts .list button.on{background:var(--accent);color:var(--on-accent);font-weight:600}
#chart{position:absolute;right:2.75rem;top:50%;transform:translateY(-50%);width:2.75rem;height:2.75rem;min-height:0;margin:0;padding:0;border:0;background:none;display:flex;align-items:center;justify-content:center;color:var(--dim)}
#chart[hidden],#stats[hidden]{display:none}#chart svg{width:1.35rem;height:1.35rem}
#stats{box-sizing:border-box;max-width:26rem;min-height:100vh;min-height:100dvh;margin:0 auto;padding:1.2rem 1rem}main[hidden]{display:none}
#stats h2{margin:.2rem .35rem .9rem;font-size:1.6rem}
#stats .back{float:right;width:auto;min-height:0;margin:0;border:0;border-radius:999px;background:var(--card);color:var(--ink);padding:.6rem 1.1rem;font-weight:600}
#stats .tabs{display:flex;gap:.2rem;padding:.3rem;border-radius:1rem;background:var(--card)}
#stats .tabs button{flex:1 0 auto;white-space:nowrap;min-height:0;margin:0;padding:.6rem 0;border:0;border-radius:.8rem;background:none;color:var(--ink);font-size:.9rem;font-weight:500}
#stats .tabs button[aria-pressed=true]{background:var(--accent);color:var(--on-accent);font-weight:700}
#stats .card{margin-top:.7rem;padding:1rem 1.1rem;border-radius:1.4rem;background:var(--card)}
#stats small{display:block;color:var(--dim);font-size:.8rem}#stats .hero{font-size:2.6rem;font-weight:700;line-height:1.15}
#stats .bars{position:relative;display:flex;align-items:flex-end;gap:2px;height:7.5rem;margin-top:1.4rem;border-bottom:1px solid color-mix(in srgb,var(--dim) 35%,transparent)}
#stats .bars i{flex:1;max-width:2.2rem;margin:0 auto;background:var(--accent);border-radius:4px 4px 0 0}
.bars{touch-action:pan-y;user-select:none;-webkit-user-select:none;-webkit-touch-callout:none}#stats .bars.held i{opacity:.35}#stats .bars.held i.on{opacity:1}
#stats .peak{position:absolute;right:0;top:-1.2rem;font-size:.75rem;color:var(--dim)}
#stats .axis{display:flex;gap:2px;margin-top:.3rem}#stats .axis span{display:flex;justify-content:center;flex:1;min-width:0;white-space:nowrap;font-size:.7rem;color:var(--dim)}
#stats .axis.ends span:first-child{justify-content:flex-start}#stats .axis.ends span:last-child{justify-content:flex-end}
#st-body,#stats .col{min-width:0}#st-body{display:flex;flex-direction:column}#stats .col{display:contents}
#stats .total{order:1}#stats .three{order:2}#stats .models{order:3}#stats .projects{order:4}
#stats .three{display:flex;gap:.5rem}#stats .three .card{flex:1;padding:.8rem}#stats .three b{font-size:1.4rem}
#stats .m{display:flex;justify-content:space-between;margin:.7rem 0 .25rem;font-size:.9rem}#stats .m span:last-child{color:var(--dim)}
#stats .m.go,#stats .m.go+.track{cursor:pointer}
#gsheet .panel p{margin:.2rem .35rem .8rem;color:var(--dim);font-size:.9rem}#gsheet .panel .g-label{margin:1rem .35rem .35rem;color:var(--ink);font-weight:700}
#gsheet .chips{display:flex;flex-wrap:wrap;gap:.4rem}#gsheet button{width:auto;min-height:2.5rem;margin:0;padding:0 .9rem;border:0;border-radius:999px;background:var(--bg);color:var(--ink);font-weight:600}
#gsheet .wide{margin-top:.5rem;width:100%}#gsheet .g-form{display:flex;gap:.4rem;margin-top:.4rem}
#gsheet .g-form input{flex:1;min-width:0;padding:.65rem .8rem;border:1px solid var(--line);border-radius:.9rem;background:var(--bg);color:var(--ink);font:inherit;font-size:1rem}
#gsheet .g-row{display:flex;align-items:center;gap:.6rem;margin:.55rem .2rem}#gsheet .g-row span{flex:1;min-width:0}
#gsheet .g-row b,#gsheet .g-row small{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}#gsheet .g-row small{color:var(--dim)}#gsheet .g-row button{flex:none}
#stats .track{height:.45rem;border-radius:4px;background:var(--bg)}#stats .track i{display:block;height:100%;border-radius:4px;background:var(--accent)}
.stat{display:flex;gap:.5rem;margin:.5rem 0 .2rem}.stat span{flex:1;padding:.6rem .8rem;border-radius:.9rem;background:var(--bg);color:var(--dim);font-size:.75rem}
.stat b{display:block;color:var(--ink);font-size:1.15rem}.job .num{display:block;margin-top:.15rem;color:var(--dim);font-size:.8rem;font-variant-numeric:tabular-nums}
#msg{min-height:1.4em;margin:0 .35rem .6rem;color:var(--dim);font-size:.95rem}
.controls{display:grid;grid-template-columns:1fr 1fr;gap:.75rem}
button{font:inherit;border:0;cursor:pointer}
button:active:enabled{transform:scale(.97)}
button:focus-visible{outline:3px solid var(--accent);outline-offset:2px}
button:disabled{opacity:.5;cursor:default}
.tile{display:flex;flex-direction:column;justify-content:space-between;align-items:flex-start;gap:.9rem;
min-height:6.75rem;padding:1.15rem;border-radius:1.5rem;background:var(--card);color:var(--ink);text-align:left}
.wide{grid-column:1/-1;flex-direction:row;justify-content:flex-start;align-items:center;min-height:5.25rem}
svg{width:2rem;height:2rem;flex:none}
.t{display:flex;flex-direction:column}
b{font-weight:600}
small{opacity:.65;font-size:.85rem;line-height:1.25}
small:empty{display:none}
.danger{background:var(--red-bg);color:var(--red)}
.armed{outline:3px solid currentColor;outline-offset:-3px}
.tile.active{background:var(--accent);color:var(--on-accent)}
#wake{display:none;flex-direction:column;align-items:center;justify-content:center;gap:1rem;min-height:16rem;
border-radius:2rem;background:var(--accent);color:var(--on-accent);font-size:1.5rem;font-weight:700}
#wake svg{width:4rem;height:4rem}
#wake small{font-size:.95rem;font-weight:500;opacity:.75}
[data-state=off] #wake,[data-state=waking] #wake{display:flex}
[data-state=off] .controls,[data-state=waking] .controls,[data-state=checking] .controls,[data-state=offline] .controls{display:none}
/* A wide window, as on a PC: two columns, and pop-ups in the middle. */
@media (min-width:900px){
main{max-width:68rem;display:grid;grid-template-columns:24rem 1fr;grid-template-rows:auto auto auto 1fr;column-gap:1rem;align-content:start;align-items:start;padding:2.5rem 2rem}
main>*{grid-column:1}
main>.controls.side{grid-column:2;grid-row:1/span 5;grid-template-columns:1fr;align-content:start}
header{flex:none}
#rd{margin:1rem 0 .75rem}
#stats{max-width:68rem;padding:2.5rem 2rem;display:grid;grid-template-columns:1.6fr 1fr;column-gap:1rem;align-content:start;align-items:start}
#stats[hidden]{display:none}
#stats .back{grid-column:2;grid-row:1;justify-self:end;float:none}
#stats h2{grid-column:1;grid-row:1}
#stats .tabs{grid-column:1/-1}
#st-body{grid-column:1/-1;display:grid;grid-template-columns:1.6fr 1fr;column-gap:1rem;align-items:start}
#stats .col{display:block}
#stats .total .bars{height:17rem}
.sheet,#sheet{align-items:center}
.panel,#opts{border-radius:1.75rem;max-height:90dvh;box-shadow:0 1rem 3rem rgba(0,0,0,.45)}
[data-state=off] main,[data-state=waking] main,[data-state=checking] main,[data-state=offline] main{max-width:28rem;grid-template-columns:1fr}
[data-state=off] main>.side,[data-state=waking] main>.side,[data-state=checking] main>.side,[data-state=offline] main>.side{display:none}
}
]==]

local JS = [==[const PC='https://' + ']==] .. PC_HOST .. [==[';
const $=id=>document.getElementById(id);
const BULB='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 18h6M10 21.5h4M8 13a6 6 0 1 1 8 0c-.8.7-1 1.4-1 2H9c0-.6-.2-1.3-1-2Z"/></svg>';
const KEYBOARD='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2" y="6" width="20" height="12" rx="3"/><path d="M6 10h.01M10 10h.01M14 10h.01M18 10h.01M8 14h8"/></svg>';
const tiles=[...document.querySelectorAll('[data-action]')];
const GONE={sleep:['Sleeping','Turn on to wake it'],shutdown:['Shut down','Turn on to start it']};
const LEAVING={sleep:'Going to sleep',shutdown:'Shutting down'};
let goneWhy='',leaving='',leftAt=0;
const TEXT={off:['Off','Asleep or shut down'],waking:['Waking','This can take a minute'],
 on:['On','Log in to open apps'],session:['On','Ready'],dark:['Screen off','PC is still working'],
 offline:['Offline','Router not reachable']};
let wakingUntil=0,armed=null,armTimer=0,closing=0,pc={},epoch=0,inflight=null,msgTimer=0;
const gone=new Map();  // sessions just closed: hidden until the PC confirms
const label=(b,main,sub)=>{b.querySelector('b').textContent=main;b.querySelector('small').textContent=sub};
const original=new Map(tiles.map(b=>[b,[b.querySelector('b').textContent,b.querySelector('small').textContent]]));
// The big word says what the PC is doing right now.
function headline(state){
 if(state==='off')return GONE[goneWhy]||TEXT.off;
 if(state!=='on'&&state!=='session'&&state!=='dark')return TEXT[state];
 if(leaving&&Date.now()-leftAt<60000)return [LEAVING[leaving],'Just a moment'];
 if(state==='on')return pc.login?['Login screen','Log in to open apps']:['On','Desktop not ready'];
 if(pc.locked)return ['Locked',pc.screen_off?'Screen is off':'Ready'];
 if(pc.screen_off)return ['Screen off','PC is still working'];
 return ['On','Ready']}
// Remember a Sleep or Shut down pressed here, and let the router know.
function left(kind){
 leaving=goneWhy=kind;leftAt=Date.now();show(document.body.dataset.state);
 timed('/power/'+kind,{method:'POST',headers:{'X-PC-Control':'1'}}).catch(()=>{})}
function show(state){
 document.body.dataset.state=state;
 // Only offered when the PC says nobody is logged in.
 document.body.toggleAttribute('data-login',state==='on'&&!!pc.login);
 const [title,detail]=headline(state);
 $('title').textContent=title;$('detail').textContent=detail;$('title').classList.toggle('long',title.length>11);
 $('wake').disabled=state==='waking';
 const session=state==='session'||state==='dark';
 for(const b of tiles){
  const ok=b.dataset.needs==='on'||session;
  b.disabled=!ok;
  if(b===armed)continue;
  let [main,sub]=original.get(b);
  if(b===$('screen')){
   b.dataset.action=pc.screen_off?'screen-on':'screen-off';
   b.classList.toggle('active',!!pc.screen_off);
   if(pc.screen_off)sub='On'}
  if(b===$('lock')){
   b.classList.toggle('active',!!pc.locked);
   b.dataset.action=pc.locked?'unlock':'lock';
   if(pc.locked){b.dataset.confirm='Tap again to unlock';sub='Locked'}
   else delete b.dataset.confirm}
  if(b===$('desktop')){
   const open=!!pc.claude_desktop;
   b.classList.toggle('active',open);
   b.dataset.action=open?'claude-desktop-close':'claude-desktop';
   if(open){b.dataset.confirm='Tap again to close';sub='Open'}
   else delete b.dataset.confirm}
  label(b,main,ok?sub:'Log in first')}
 $('new').disabled=!session;$('newmore').disabled=!session}
function drawUsage(){
 const u=pc.usage,box=$('usage'),bars=$('bars');box.hidden=!u;bars.textContent='';
 if(!u)return;
 const clock={hour:'2-digit',minute:'2-digit'};
 for(const l of u.limits){
  const row=document.createElement('div'),top=document.createElement('div'),name=document.createElement('b'),value=document.createElement('span'),bar=document.createElement('progress');
  const when=new Date(l.resets),soon=when-Date.now()<864e5;
  row.className='bar';name.textContent=l.name;
  value.textContent=l.percent+'% \u00b7 resets '+(soon?when.toLocaleTimeString([],clock):when.toLocaleDateString([],{month:'short',day:'numeric'}));
  bar.max=100;bar.value=l.percent;if(l.high)bar.className='high';
  top.append(name,value);row.append(top,bar);bars.append(row)}
 const c=u.credits,parts=[],cash=v=>v.endsWith(' USD')?'$'+v.slice(0,-4):v;
 $('money').hidden=!c;
 if(c){$('left').textContent=c.left?cash(c.left):'Not reported';
  parts.push(c.on?'Credits on':'Credits off');if(c.used)parts.push(cash(c.used)+' used')}
 parts.push(new Date(u.at).toLocaleTimeString([],clock));
 $('credits').textContent=parts.join(' \u00b7 ')}
// 'Opus 5.5' -> 'opus', so each model has its own colour.
const family=name=>(String(name).toLowerCase().match(/sonnet|opus|haiku|fable/)||['other'])[0];
const DOING={working:'Working\u2026',waiting:'Waiting for you',idle:'Idle'};
const REVIEW={running:'Reviewing…',finished:'Review finished',failed:'Review failed',stopped:'Review stopped'};
const clockTime=s=>new Date(s*1000).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'});
const el=(tag,text,cls)=>{const e=document.createElement(tag);if(text)e.textContent=text;if(cls)e.className=cls;return e};
function copyButton(text){const b=el('button','Copy');b.type='button';
 b.onclick=async()=>{try{await navigator.clipboard.writeText(text);b.textContent='Copied'}catch(e){b.textContent='Failed'}};return b}
let drawn='';
function drawProjects(){
 const p=pc.projects,box=$('projects');box.hidden=!p;
 // Only rebuild when something changed, so a tap is never lost mid-redraw.
 const now=JSON.stringify([p,p&&p.list.map(x=>x.review&&x.review.state==='running'&&Math.floor(Date.now()/60000))]);
 if(!p||now===drawn)return;drawn=now;
 $('add').hidden=!p.add;
 $('runs').textContent=p.left?p.left+' free Ultrareview'+(p.left>1?'s':'')+' left':'Uses usage credits';
 const list=$('plist');list.textContent='';
 for(const x of p.list){
  const li=el('li'),info=el('div');info.append(el('span',x.name));
  const r=x.review;
  if(r){let text=REVIEW[r.state];
   if(r.state==='running'&&r.at)text+=' '+Math.max(0,Math.floor((Date.now()/1000-r.at)/60))+' min';
   else if(r.at)text+=' '+clockTime(r.at);
   info.append(el('div',text,'doing '+(r.state==='running'?'working':r.state==='failed'?'waiting':'idle')))}
  else if(x.trusted===false)info.append(el('small','Not trusted yet'));
  else if(!x.git)info.append(el('small','Not a git project'));
  const more=el('button','⋯');more.setAttribute('aria-label','Options for '+x.name);more.onclick=()=>openProject(x);
  li.append(info,more);list.append(li)}
 for(const j of p.jobs||[]){
  const li=el('li'),info=el('div');info.append(el('span',j.name));
  info.append(el('div',j.state==='cloning'?'Cloning\u2026'+(j.percent===null?'':' '+j.percent+'%'):'Clone failed: '+j.error,'doing '+(j.state==='cloning'?'working':'waiting')));
  li.append(info);list.prepend(li)}
 if(!p.list.length&&!(p.jobs||[]).length)list.append(el('li','No project folders'));}
let project=null,mode='',holdTimer=0;
const closeProject=()=>{$('psheet').hidden=true;clearTimeout(holdTimer);project=null};
function say2(text,cls){$('p-body').append(el('p',text,cls))}
function openProject(x){
 project=x;mode='';$('p-title').textContent=x.name;$('p-body').textContent='';
 $('p-confirm').hidden=true;$('p-hold').hidden=true;$('p-name').value='';
 if(x.trusted===false){
  say2('Claude Code has to ask you if you trust this folder. Open it, then connect with RustDesk and answer on the PC.');
  const b=el('button','Open on the PC','wide');b.type='button';
  b.onclick=async()=>{closeProject();say('Opening\u2026');
   const ok=await send('project-open/'+x.id+'/'+optionPath(defaults));say(ok?'Now answer the prompt with RustDesk':'Request failed')};
  $('p-body').append(b);$('psheet').hidden=false;return}
 if(pc.projects.open){const b=el('button','Open Claude Code here','wide');b.type='button';b.onclick=()=>openHere(x);$('p-body').append(b)}
 if(x.git){const b=el('button','Ultrareview…','wide');b.type='button';b.onclick=()=>askReview(x);$('p-body').append(b)}
 if(pc.names){const b=el('button','Short name: '+x.short,'wide');b.type='button';b.onclick=()=>askShort(x);$('p-body').append(b)}
 if(x.online){const b=el('button','Delete from PC…','wide danger');b.type='button';b.onclick=()=>askDelete(x);$('p-body').append(b)}
 else say2('It has no online copy, so it cannot be deleted from here.');
 $('psheet').hidden=false}
// Sessions started in a project are named after this, plus a number.
function askShort(x){
 mode='';$('p-title').textContent='Short name';$('p-body').textContent='';
 say2('New sessions here are named like '+x.short+'-01.');
 const input=el('input'),save=el('button','Save','wide'),error=el('p','','warn');
 input.id='p-short';input.value=x.short;input.maxLength=24;input.autocomplete='off';input.autocapitalize='off';input.spellcheck=false;
 input.setAttribute('aria-label','Short name');save.type='button';
 const keep=async()=>{save.disabled=true;error.textContent='';epoch++;
  try{const r=await timed(PC+'/api/project-short/'+x.id,{method:'POST',headers:{'X-PC-Control':'1'},body:JSON.stringify({name:input.value.trim()})},8000);
   const body=await r.json();epoch++;if(body.state)apply(body.state);
   if(r.ok){closeProject();say('Saved')}else{error.textContent=body.message;save.disabled=false}}
  catch(e){error.textContent='No answer from the PC.';save.disabled=false}};
 save.onclick=keep;input.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();keep()}};
 $('p-body').append(input,save,error)}
// Same options as New.
async function openHere(x){
 closeProject();const had=new Set((pc.sessions||[]).map(s=>s.pid));say('Opening\u2026');
 if(!await send('project-open/'+x.id+'/'+optionPath(defaults)))say('Request failed');
 else await follow(()=>(pc.sessions||[]).some(s=>!had.has(s.pid)))}
function confirmWith(x,what,label){
 mode=what;$('p-confirm').hidden=false;$('p-ask').textContent='Type '+x.name+' to continue';
 const b=$('p-hold');b.hidden=false;b.disabled=true;b.textContent=label}
function askReview(x){
 $('p-title').textContent='Ultrareview '+x.name;$('p-body').textContent='';
 const left=pc.projects.left,c=pc.usage&&pc.usage.credits,payable=c&&c.on&&!c.empty;
 say2('Uploads this project to Anthropic and reviews the current branch.');
 if(left){say2('Should use 1 of your '+left+' free runs.','warn');say2('After those, each run costs real money.')}
 else{
  // The balance Claude Code reports, in dollars.
  const have=c&&c.left?(c.left.endsWith(' USD')?'$'+c.left.slice(0,-4):c.left):'not reported';
  if(payable)say2('Uses usage credits.','warn');
  say2('Credits left: '+have);
  if(!payable)return say2('Credits are off. Cannot run.','warn')}
 confirmWith(x,'review','Hold 3 seconds to start')}
async function askDelete(x){
 $('p-title').textContent='Delete '+x.name;$('p-body').textContent='';say2('Checking…');
 let found=null;
 try{const r=await timed(PC+'/api/project-info/'+x.id,{method:'POST',headers:{'X-PC-Control':'1'}},12000);found=(await r.json()).info}catch(e){}
 if(project!==x)return;
 $('p-body').textContent='';
 if(!found)return say2('Could not check it. Try again.','warn');
 if(found.blockers.length){for(const b of found.blockers)say2(b,'warn');
  return say2('Deleting is blocked.')}
 if(!found.lost.length)return showDelete(x,found,'delete');
 for(const b of found.lost)say2(b,'warn');
 say2('This work is only on this PC. git clone cannot bring it back. Push it first if you want to keep it.');
 const anyway=el('button','Delete anyway\u2026','wide danger');anyway.type='button';
 anyway.onclick=()=>showDelete(x,found,'delete-anyway');$('p-body').append(anyway)}
function showDelete(x,found,what){
 $('p-body').textContent='';
 say2('Deletes the folder for good. It does not go to the Trash.','warn');
 if(what==='delete-anyway')say2('Lost forever: '+found.lost.join(' '),'warn');
 say2('To bring it back, run this:');
 const code=el('code',found.clone),copy=copyButton(found.clone);copy.className='wide';$('p-body').append(code,copy);
 if(found.ignored.length)say2('git clone will not bring back: '+found.ignored.join(', '),'warn');
 if(found.inside.length)say2('Also deletes the folder inside it: '+found.inside.join(', '));
 confirmWith(x,what,'Hold 3 seconds to delete')}
$('p-name').oninput=()=>{$('p-hold').disabled=!project||$('p-name').value!==project.name};
async function confirmed(){
 const x=project,what=mode,name=$('p-name').value;closeProject();say(what!=='review'?'Deleting…':'Starting the review…');
 epoch++;
 try{const r=await timed(PC+'/api/project-'+what+'/'+x.id,{method:'POST',headers:{'X-PC-Control':'1'},body:name},20000);
  const body=await r.json();epoch++;if(body.state)apply(body.state);
  say(!r.ok?body.message:what!=='review'?x.name+' was deleted':'Review started')}
 catch(e){say('No answer from the PC. Check the list.')}}
const hold=$('p-hold');
const letGo=()=>{clearTimeout(holdTimer);hold.classList.remove('holding')};
hold.onpointerdown=()=>{if(hold.disabled)return;hold.classList.add('holding');
 holdTimer=setTimeout(()=>{letGo();confirmed()},3000)};
hold.onpointerup=hold.onpointerleave=hold.onpointercancel=letGo;
hold.oncontextmenu=e=>e.preventDefault();
$('p-cancel').onclick=closeProject;
$('psheet').onclick=e=>{if(e.target===$('psheet'))closeProject()};
for(const [id,step] of [['less',-1],['more-runs',1]])$(id).onclick=()=>{
 if(pc.projects)send('reviews-left/'+Math.max(0,Math.min(9,pc.projects.left+step)))};
let detail=0,detailDrawn='';  // the session whose pop-up is open
function openDetail(pid){detail=pid;detailDrawn='';spent=null;askSpent();drawDetail();$('dsheet').hidden=!detail}
const closeDetail=()=>{detail=0;$('dsheet').hidden=true};
// Asked for only while a session's pop-up or the stats page is open, so the status stays quick.
let spent=null;
const amount=n=>n>=1e9?(n/1e9).toFixed(1)+'B':n>=1e6?(n/1e6).toFixed(1)+'M':n>=1e3?Math.round(n/1e3)+'k':String(n);
const span=s=>s==null?'\u2013':s<60?s+'s':s<3600?Math.floor(s/60)+'m '+String(s%60).padStart(2,'0')+'s':s<86400?Math.floor(s/3600)+'h '+String(Math.floor(s/60)%60).padStart(2,'0')+'m':Math.floor(s/86400)+'d '+Math.floor(s/3600)%24+'h';
async function ask(path){const r=await timed(PC+'/api/'+path,{method:'POST',headers:{'X-PC-Control':'1'}},12000);return (await r.json()).info}
async function askSpent(){
 const pid=detail;if(!pid||!pc.stats)return;
 try{const got=await ask('session-stats/'+pid);if(detail===pid&&got){spent=got;drawDetail()}}catch(e){}}
setInterval(()=>{if(!document.hidden)askSpent()},5000);
let figures=null,range='Week';
// Hold a bar to read it, slide to move along. The figures go in the card's heading, clear of the finger.
function holdBars(card,chart,data){
 const head=card.children[0],big=card.children[1],was=[head.textContent,big.textContent],cols=[...chart.querySelectorAll('i')];
 let held=false;
 const show=e=>{const box=chart.getBoundingClientRect(),n=Math.max(0,Math.min(cols.length-1,Math.floor((e.clientX-box.left)/box.width*cols.length)));
  // short rows of bars do not fill the width evenly, so take the nearest one
  let best=n,far=1e9;cols.forEach((c,k)=>{const r=c.getBoundingClientRect(),d=Math.abs(r.left+r.width/2-e.clientX);if(d<far){far=d;best=k}});
  const [,v,name]=data[best];head.textContent=name||'Tokens';big.textContent=amount(v);
  chart.classList.add('held');cols.forEach((c,k)=>c.classList.toggle('on',k===best))};
 const stop=()=>{held=false;chart.classList.remove('held');[head.textContent,big.textContent]=was};
 chart.onpointerdown=e=>{held=true;chart.setPointerCapture(e.pointerId);show(e)};
 chart.onpointermove=e=>{if(held)show(e)};
 chart.onpointerup=chart.onpointercancel=chart.onlostpointercapture=stop;
 chart.oncontextmenu=e=>e.preventDefault()}
function drawStats(){
 const tabs=$('st-tabs'),body=$('st-body');tabs.textContent='';body.textContent='';
 for(const name of ['Day','Week','Month','Year','YTD','All'].filter(n=>!figures||figures.periods[n])){const b=el('button',name==='All'?'All time':name);b.type='button';b.setAttribute('aria-pressed',name===range);b.onclick=()=>{range=name;drawStats()};tabs.append(b)}
 if(!figures)return body.append(el('p',figures===false?'Could not read the stats.':'Counting\u2026'));
 // Two columns on a wide window. On a phone: the total, the counts, then the models, then the longer list.
 const x=figures.periods[range],top=el('div','','card total'),left=el('div','','col'),right=el('div','','col');
 body.append(left,right);
 top.append(el('small','Total tokens \u00b7 '+x.caption),el('div',amount(x.total),'hero'));
 const peak=Math.max(1,...x.bars.map(b=>b[1])),bars=el('div','','bars'),axis=el('div','',range==='Week'?'axis':'axis ends');
 bars.append(el('span','Peak '+amount(peak===1?0:peak),'peak'));
 for(const [label,v] of x.bars){const i=el('i','');i.style.height=v?Math.max(2,v/peak*100)+'%':'0';bars.append(i);axis.append(el('span',label))}
 top.append(bars,axis);
 holdBars(top,bars,x.bars);
 left.append(top);
 const three=el('div','','three');
 for(const [label,v] of [['Sessions',x.sessions],['Replies',x.replies.toLocaleString()],['Active days',x.days]]){const c=el('div','','card');c.append(el('small',label),el('b',String(v)));three.append(c)}
 right.append(three);
 const split=(title,rows,into,kind)=>{const card=el('div','','card '+kind);card.append(el('small',title));
  for(const [name,v] of rows){const row=el('div','','m');row.append(el('span',name),el('span',amount(v)+' \u00b7 '+Math.round(v/(x.total||1)*100)+'%'));
   const track=el('div','','track'),fill=el('i','');fill.style.width=(v?Math.max(1,v/(x.total||1)*100):0)+'%';track.append(fill);card.append(row,track)}
  into.append(card);return card};
 if(x.models.length)split('By model',x.models,left,'models');
 if(x.projects&&x.projects.length){const card=split(figures.groups?'By project \u00b7 tap a row to rename or merge':'By project',x.projects,right,'projects');
  if(figures.groups)card.querySelectorAll('.m').forEach((row,i)=>{const name=x.projects[i][0];row.className='m go';row.tabIndex=0;row.setAttribute('role','button');
   row.lastChild.textContent+='  \u203a';row.onclick=row.nextSibling.onclick=()=>openGroup(name);
   row.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();openGroup(name)}}})}}
// Your own grouping of the By project rows. The PC checks and keeps it.
let grouped=null,moving='';
function openGroup(name){grouped=name;moving='';drawGroup();$('gsheet').hidden=false}
const closeGroup=()=>{grouped=null;$('gsheet').hidden=true};
async function regroup(change,then){
 try{const r=await timed(PC+'/api/stats-group',{method:'POST',headers:{'X-PC-Control':'1'},body:JSON.stringify(change)},10000),got=await r.json();
  if(got.info){figures=got.info;for(const k in figures.periods)figures.periods[k].bars=figures.periods[k].bars||[]}
  if(!r.ok){$('g-note').textContent=got.message||'That did not work';return}}
 catch(e){$('g-note').textContent='Could not reach the PC';return}
 if(then!==undefined)grouped=then;moving='';drawStats();if(grouped===null)closeGroup();else drawGroup()}
function drawGroup(){
 const g=figures&&figures.groups,box=$('g-body');if(!g||grouped===null)return;
 box.textContent='';$('g-title').textContent=grouped;
 const other=grouped==='Other',home=grouped==='Home folder',fixed=other||home;
 const names=g.names.filter(n=>n!=='Home folder'&&n!=='Other');
 $('g-note').textContent=home?'Sessions started from your home folder':other?'Projects below the top eight':amount(g.totals[grouped]||0)+' tokens';
 const label=t=>box.append(el('p',t,'g-label'));
 const chips=(list,pick)=>{const row=el('div','','chips');for(const n of list){const b=el('button',n);b.type='button';b.onclick=()=>pick(n);row.append(b)}box.append(row)};
 const typed=(value,words,done)=>{const f=el('form','','g-form'),i=el('input',''),b=el('button',words);i.value=value;i.maxLength=48;i.placeholder='New name';i.autocomplete='off';
  f.append(i,b);f.onsubmit=e=>{e.preventDefault();const n=i.value.trim();if(n&&n!==value)done(n)};box.append(f)};
 const line=(title,note,words,act)=>{const row=el('div','','g-row'),text=el('span',''),b=el('button',words);text.append(el('b',title),el('small',note));b.type='button';b.onclick=act;row.append(text,b);box.append(row)};
 if(other){for(const n of g.names.slice(8))line(n,amount(g.totals[n]),'Open',()=>openGroup(n));return}
 if(!fixed){label('Show as');typed(grouped,'Save',n=>regroup({move:grouped,to:n},n));
  const others=names.filter(n=>n!==grouped);if(others.length){label('Or merge into');chips(others,n=>regroup({move:grouped,to:n},n))}
  const inside=Object.keys(g.as).filter(k=>g.as[k]===grouped);
  if(inside.length){label('Includes');for(const k of inside)line(k,'merged in','Separate',()=>regroup({separate:k},g.names.includes(grouped)?grouped:null))}}
 const mine=g.home.filter(s=>home||s.project===grouped);
 if(mine.length&&!home)label('From your home folder');
 for(const s of mine){const note=new Date(s.day+'T12:00').toLocaleDateString([],{month:'short',day:'numeric'})+' \u00b7 '+amount(s.tokens)+(home&&s.project?' \u00b7 '+s.project:'');
  line(s.title,note,s.project?'Change':'Count under\u2026',()=>{moving=moving===s.id?'':s.id;drawGroup()});
  if(moving===s.id){const file=to=>regroup({session:s.id,to},grouped);
   chips(names.filter(n=>n!==s.project),file);typed('','Add',file);if(s.project){const b=el('button','Back to Home folder','wide');b.type='button';b.onclick=()=>file('');box.append(b)}}}}
$('g-close').onclick=closeGroup;
$('gsheet').onclick=e=>{if(e.target===$('gsheet'))closeGroup()};
// On a wide window the Claude cards move into a column of their own.
const wide=matchMedia('(min-width:900px)'),side=el('div','','controls side'),cards=[$('code'),$('usage'),$('projects')],home2=cards[0].parentElement;
const arrange=()=>{if(wide.matches){side.append(...cards);document.querySelector('main').append(side)}else{home2.prepend(...cards);side.remove()}};
wide.addEventListener('change',arrange);arrange();
// The stats are a page of their own: the controls are not there to scroll to.
let home=0;
const showStats=on=>{if(!on)closeGroup();const m=document.querySelector('main');if(on)home=scrollY;m.hidden=on;$('stats').hidden=!on;scrollTo(0,on?0:home)};
addEventListener('popstate',()=>{if(!$('stats').hidden)showStats(false)});
// While a pop-up is open the page behind it is pinned, so it cannot be scrolled into view.
const popups=[...document.querySelectorAll('.sheet,#sheet')];let pinned=null;
const pin=()=>{const open=popups.some(p=>!p.hidden),b=document.body.style;
 if(open&&pinned===null){pinned=scrollY;b.position='fixed';b.top=-pinned+'px';b.width='100%'}
 else if(!open&&pinned!==null){b.position=b.top=b.width='';scrollTo(0,pinned);pinned=null}};
for(const p of popups)new MutationObserver(pin).observe(p,{attributes:true,attributeFilter:['hidden']});
$('chart').onclick=async()=>{figures=null;history.pushState({stats:1},'');showStats(true);drawStats();
 try{figures=await ask('stats')||false}catch(e){figures=false}drawStats()};
$('st-done').onclick=()=>history.back();
$('d-close').onclick=closeDetail;
$('dsheet').onclick=e=>{if(e.target===$('dsheet'))closeDetail()};
function drawDetail(){
 if(!detail)return;
 const s=(pc.sessions||[]).find(x=>x.pid===detail);if(!s)return closeDetail();
 const now=JSON.stringify([s.name,s.activity,s.doing,s.agents,s.shells,spent]);if(now===detailDrawn)return;detailDrawn=now;
 const body=$('d-body');body.textContent='';$('d-title').textContent=s.name;
 if(spent){const box=el('div','','stat');
  for(const [label,value] of [['Running',span(spent.running)],['Total tokens',amount(spent.tokens)]]){const x=el('span',label);x.append(el('b',value));box.append(x)}body.append(box)}
 if(DOING[s.activity])body.append(el('div',DOING[s.activity],'doing '+s.activity));
 if(s.doing)body.append(el('p',s.doing));
 const group=(title,rows)=>{if(!rows.length)return;body.append(el('h3',title));
  for(const [main,sub,num] of rows){const row=el('div','','job');row.append(el('b',main));if(sub)row.append(el('span',sub));if(num)row.append(el('span',num,'num'));body.append(row)}};
 const agents=(s.agents||[]).map(a=>{if(typeof a==='string')return [a];const used=spent&&spent.agents[a.id];
  return [a.name,a.doing,used?span(used.running)+' \u00b7 '+amount(used.tokens)+' tokens':'']});
 const cmds=Array.isArray(s.shells)?s.shells.map((c,i)=>[c,'',spent&&spent.shells[i]!==undefined?span(spent.shells[i]):'']):s.shells?[[s.shells+' running']]:[];
 group('Agents',agents);group('Shells',cmds);
 if(!agents.length&&!cmds.length)body.append(el('p','No agents or shells running.'))}
const FOLDERICON='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" aria-hidden="true"><path d="M3 6a2 2 0 0 1 2-2h4l2 3h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/></svg>';
// The Add sheet. New folders are only made when Create or Clone is tapped.
let addMode='new',folders=null,chosen='',naming=false,adding=0;
const unfoldedDirs=new Set(['']),typed={new:'',clone:''};
const parentOf=f=>f.includes('/')?f.slice(0,f.lastIndexOf('/')):'';
const nameFrom=url=>url.replace(/\/+$/,'').split(/[\/:]/).pop().replace(/\.git$/,'')||'project';
function drawAdd(){
 for(const b of $('a-mode').children)b.setAttribute('aria-pressed',b.dataset.mode===addMode);
 $('a-label').textContent=addMode==='new'?'Project name':'Repository address';
 $('a-value').placeholder=addMode==='new'?'my-project':'https://github.com/name/project';
 $('a-go').textContent=addMode==='new'?'Create':'Clone';
 const value=$('a-value').value.trim(),name=addMode==='new'?value||'my-project':value?nameFrom(value):'project';
 $('a-path').textContent='';$('a-path').append('Will create ',el('b','Documents/'+(chosen?chosen+'/':'')+name));
 $('a-go').disabled=!value||folders===null}
function node(depth,mark,text,cls){const b=el('button','','node'+(cls?' '+cls:''));b.type='button';b.style.paddingLeft=(.6+depth*1.35)+'rem';
 b.append(el('i',mark));b.insertAdjacentHTML('beforeend',FOLDERICON);b.append(el('span',text));return b}
function drawTree(){
 const box=$('a-tree');box.textContent='';
 if(folders===null)return box.append(el('div','Loading…','node'));
 const walk=(path,depth)=>{
  const kids=folders.filter(f=>f&&parentOf(f)===path).sort((a,b)=>a.toLowerCase().localeCompare(b.toLowerCase())),open=unfoldedDirs.has(path);
  const row=node(depth,kids.length?open?'▾':'▸':'',path?path.split('/').pop():'Documents',path===chosen?'on':'');
  row.onclick=()=>{if(chosen===path&&open)unfoldedDirs.delete(path);else unfoldedDirs.add(path);chosen=path;naming=false;drawTree();drawAdd()};
  box.append(row);
  if(open)for(const k of kids)walk(k,depth+1);
  // up to three folders deep
  if(path!==chosen||(path?path.split('/').length:0)>=3)return;
  const indent=(1.95+(depth+1)*1.35)+'rem';
  if(!naming){const b=el('button','+ New folder in '+(path?path.split('/').pop():'Documents'),'node new');b.type='button';b.style.paddingLeft=indent;
   b.onclick=()=>{naming=true;drawTree();box.querySelector('input').focus()};return box.append(b)}
  const line=el('div','','node'),input=el('input'),ok=el('button','Add','ok');ok.type='button';line.style.paddingLeft=indent;
  input.placeholder='Folder name';input.autocapitalize='off';line.insertAdjacentHTML('beforeend',FOLDERICON);line.append(input,ok);
  const done=()=>{const n=input.value.trim();if(!n)return;
   if(n.includes('/')||n[0]==='.'||n[0]==='-'||n.length>100){$('a-error').textContent='That folder name cannot be used';return}
   const made=path?path+'/'+n:n;if(!folders.includes(made))folders.push(made);unfoldedDirs.add(path);chosen=made;naming=false;$('a-error').textContent='';drawTree();drawAdd()};
  ok.onclick=done;input.onkeydown=e=>{if(e.key==='Enter')done()};box.append(line)};
 walk('',0)}
async function loadTree(){
 const mine=++adding;folders=null;drawTree();drawAdd();
 try{const r=await timed(PC+'/api/project-tree',{method:'POST',headers:{'X-PC-Control':'1'}},12000),found=(await r.json()).info.folders;
  if(mine!==adding)return;folders=found}
 catch(e){if(mine===adding)$('a-error').textContent='Could not read your folders. Close this and try again.';return}
 if(!folders.includes(chosen))chosen='';
 for(let f=chosen;f;f=parentOf(f))unfoldedDirs.add(parentOf(f));
 drawTree();drawAdd()}
const closeAdd=()=>{adding++;$('asheet').hidden=true};
$('add').onclick=()=>{naming=false;$('a-error').textContent='';$('asheet').hidden=false;loadTree()};
for(const b of $('a-mode').children)b.onclick=()=>{typed[addMode]=$('a-value').value;addMode=b.dataset.mode;$('a-value').value=typed[addMode];$('a-error').textContent='';drawAdd()};
$('a-value').oninput=()=>{$('a-error').textContent='';drawAdd()};
$('a-cancel').onclick=closeAdd;
$('asheet').onclick=e=>{if(e.target===$('asheet'))closeAdd()};
$('a-go').onclick=async()=>{
 const value=$('a-value').value.trim(),what=addMode,go=$('a-go');
 const request=what==='new'?{mode:what,parent:chosen,name:value}:{mode:what,parent:chosen,url:value};
 go.disabled=true;$('a-error').textContent='';epoch++;
 try{const r=await timed(PC+'/api/project-add',{method:'POST',headers:{'X-PC-Control':'1'},body:JSON.stringify(request)},20000);
  const body=await r.json();epoch++;if(body.state)apply(body.state);
  if(!r.ok){$('a-error').textContent=body.message;go.disabled=false;return}
  closeAdd();$('a-value').value=typed[what]='';say(what==='new'?'Project created':'Cloning started')}
 catch(e){$('a-error').textContent='No answer from the PC. Check the list.';go.disabled=false}};
// Settings are remembered on this phone only.
function showRuns(){let hide='';try{hide=localStorage.getItem('hide-runs')||''}catch(e){}
 document.body.classList.toggle('no-runs',!!hide);
 for(const b of $('s-runs').children)b.setAttribute('aria-pressed',b.dataset.hide===hide)}
for(const b of $('s-runs').children)b.onclick=()=>{try{localStorage.setItem('hide-runs',b.dataset.hide)}catch(e){}showRuns()};
$('gear').onclick=()=>{$('ssheet').hidden=false};
$('s-close').onclick=()=>{$('ssheet').hidden=true};
$('ssheet').onclick=e=>{if(e.target===$('ssheet'))$('ssheet').hidden=true};
showRuns();
let listDrawn='';
function drawSessions(){
 drawUsage();drawProjects();drawDetail();$('chart').hidden=!(pc.session&&pc.stats);
 const list=$('sessions'),all=(pc.sessions||[]).filter(s=>!(gone.get(s.pid)>Date.now()));
 // Rebuilt only when something changed: less work every poll, and a tap is never lost to a redraw.
 const now=JSON.stringify([pc.session,closing,all.map(s=>[s.pid,s.name,s.activity,(s.agents||[]).length,Array.isArray(s.shells)?s.shells.length:s.shells,
  s.project,s.model,s.model_key,s.ultracode,s.effort_key,s.advisor,s.advisor_key,s.remote,s.phone,s.live,s.advisor_locked])]);if(now===listDrawn)return;listDrawn=now;list.textContent='';
 $('code').classList.toggle('active',all.length>0);
 $('count').textContent=!pc.session?'Log in first':all.length?all.length+' open':'None open';
 for(const s of all){
  const li=document.createElement('li'),info=document.createElement('div'),name=document.createElement('span');
  info.className='info';name.className='title';name.textContent=s.name;info.append(name);li.append(info);
  const pills=document.createElement('div');pills.className='pills';info.append(pills);
  const pill=(text,cls)=>{const t=document.createElement('span');t.className='pill '+cls;t.textContent=text;pills.append(t);return t};
  const now=DOING[s.activity];
  if(now){const d=document.createElement('span');d.className='doing '+s.activity;d.textContent=now;info.insertBefore(d,pills)}
  const agents=s.agents||[],cmds=Array.isArray(s.shells)?s.shells.length:s.shells||0,running=[];
  if(agents.length)running.push(agents.length+(agents.length>1?' agents':' agent'));
  if(cmds)running.push(cmds+(cmds>1?' shells':' shell'));
  if(running.length){const box=el('div','','running');box.append(el('b',running.join(' \u00b7 ')+' running'));info.insertBefore(box,pills)}
  // Tap anywhere on the row for the details; its buttons keep their own job.
  li.classList.add('tap');info.tabIndex=0;info.setAttribute('role','button');
  li.onclick=e=>{if(!e.target.closest('button'))openDetail(s.pid)};
  info.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();openDetail(s.pid)}}
  if(s.project){const t=pill('','proj');t.innerHTML=FOLDERICON;t.append(el('span',s.project));t.title='Project';t.setAttribute('aria-label','Project '+s.project)}
  if(s.model){const level=s.ultracode?'Ultracode':EFFORT[s.effort_key];pill(s.model+(level?' \u00b7 '+level:''),'model '+family(s.model))}
  if(s.advisor){const a=pill('','advisor '+family(s.advisor));a.innerHTML=BULB;a.append(s.advisor);a.title='Advisor';a.setAttribute('aria-label','Advisor '+s.advisor)};
  if(s.remote)pill('Remote','remote');
  if(!s.phone)pill('','').innerHTML=KEYBOARD+'From PC';
  const m=document.createElement('button');m.className='more';m.textContent='\u22ef';m.setAttribute('aria-label','Options');
  m.onclick=()=>openSheet(s);li.append(m);
  const x=document.createElement('button'),sure=closing===s.pid;
  x.textContent=sure?'Tap again':'Close';x.className=sure?'armed':'';
  x.onclick=()=>closeSession(s.pid);li.append(x);
  list.append(li)}}
function say(text){clearTimeout(msgTimer);$('msg').textContent=text;
 if(text)msgTimer=setTimeout(()=>$('msg').textContent='',3000)}
function apply(s){
 if(wakingUntil){stopWaking();say('')}
 if(Date.now()-leftAt>60000)leaving='';
 if(/^\d{6,12}$/.test(s.rustdesk_id)&&s.rustdesk_id!==rdId){rdId=s.rustdesk_id;drawId();try{localStorage.setItem('rustdesk-number',rdId)}catch(e){}}
 pc=s;show(s.screen_off?'dark':s.session?'session':'on');drawSessions()}
// Send one action and draw the state that comes back with the answer.
async function send(path,data){
 epoch++;  // answers to older status checks are now out of date
 try{const r=await timed(PC+'/api/'+path,{method:'POST',headers:{'X-PC-Control':'1'},body:data&&JSON.stringify(data)});
  const body=await r.json();epoch++;if(body.state)apply(body.state);say(body.message);return r.ok}
 catch(e){return null}}
// Apps take a moment to start or quit: look often until it shows.
async function follow(done){
 for(let i=0;i<20&&!done();i++){await new Promise(f=>setTimeout(f,300));await refresh()}}
async function closeSession(pid){
 if(closing!==pid){closing=pid;drawSessions();setTimeout(()=>{if(closing===pid){closing=0;drawSessions()}},3000);return}
 closing=0;gone.set(pid,Date.now()+6000);drawSessions();
 if(!await send('claude-code-close/'+pid)){gone.delete(pid);drawSessions();say('Could not close it')}}
function timed(url,opts,limit){
 const c=new AbortController();setTimeout(()=>c.abort(),limit||b4(url));
 return fetch(url,Object.assign({cache:'no-store',signal:c.signal},opts))}
function b4(url){return /\/api\/claude-code-update/.test(url)?90000:/\/api\/claude-code-set/.test(url)?16000:/\/api\/(screen|lock|unlock)/.test(url)?8000:4000}
// For two minutes after Turn on. Kept across reloads so a reloaded page carries on.
let upSince=0,reloads=0;
try{const w=JSON.parse(sessionStorage.getItem('waking'));if(w&&w.until>Date.now()){wakingUntil=w.until;reloads=w.reloads}}catch(e){}
const waking=()=>Date.now()<wakingUntil;
function keepWaking(){try{sessionStorage.setItem('waking',JSON.stringify({until:wakingUntil,reloads}))}catch(e){}}
function stopWaking(){wakingUntil=0;upSince=0;reloads=0;try{sessionStorage.removeItem('waking')}catch(e){}}
let reloadPage=()=>location.reload();
// The router can see the PC but this page cannot: a fresh load clears a stuck connection.
function connecting(){
 if(!upSince)upSince=Date.now();
 $('detail').textContent='Connecting\u2026';
 if(Date.now()-upSince>=4000&&reloads<3){reloads++;upSince=0;keepWaking();reloadPage()}}
// Turned on at the PC itself: the router sees it come back, so treat that like Turn on.
let wasDown=false;
function cameBack(seen){
 if(seen==='down'||goneWhy)wasDown=true;
 else if(seen==='up'&&wasDown){wasDown=false;
  if(!waking()){wakingUntil=Date.now()+120000;upSince=0;reloads=0;keepWaking()}}}
function refresh(){
 if(!inflight)inflight=check().finally(()=>inflight=null);
 return inflight}
async function check(){
 const mine=epoch,up=pc.session,limit=waking()?2500:0;
 const pcAnswer=timed(PC+'/api/status',undefined,limit).then(r=>{if(!r.ok)throw 0;return r.json()});
 const router=()=>timed('/status',undefined,limit).then(r=>{if(!r.ok)throw 0;return r.text()}).then(t=>{const [seen,why]=t.split(' ');goneWhy=why||'';return seen});
 // If the PC was not up a moment ago, ask the router too and show "Off" without waiting.
 let early=null,answered=false;
 if(!up){early=router();early.then(t=>{if(answered||mine!==epoch)return;
  if(t==='down')show(waking()?'waking':'off');
  else if(t==='up'&&waking()){show('waking');connecting()}},()=>{})}
 try{const s=await pcAnswer;answered=true;if(mine===epoch)apply(s);return}catch(e){answered=true}
 if(mine!==epoch)return;
 pc={};leaving='';drawSessions();
 try{const seen=await(early||router());cameBack(seen);show(waking()?'waking':'off');
  if(waking()&&seen==='up')connecting();else upSince=0}
 catch(e){show('offline')}}
$('wake').onclick=async()=>{
 try{const r=await timed('/wake',{method:'POST',headers:{'X-PC-Control':'1'}});
  if(!r.ok)throw 0;goneWhy=leaving='';wakingUntil=Date.now()+120000;upSince=0;reloads=0;keepWaking();$('msg').textContent='';show('waking')}
 catch(e){$('msg').textContent='Could not send the wake signal'}};
const MAIN=['haiku','sonnet','opus','fable'];  // the rest sit under More models
const OLDER=[['Opus',['opus-5','opus-4-8','opus-4-7','opus-4-6','opusplan']],['Sonnet',['sonnet-5','sonnet-4-6']],['Haiku',['haiku-4-5']],['Fable',['fable-5-1','fable-5']]];
const NO_XHIGH=['opus-4-6','sonnet-4-6'];
const CHOICES={model:[['haiku','Haiku 5.5'],['sonnet','Sonnet 5.5'],['opus','Opus 5.5'],['fable','Fable 5.2'],
  ['opus-5','Opus 5'],['opus-4-8','Opus 4.8'],['opus-4-7','Opus 4.7'],['opus-4-6','Opus 4.6'],['opusplan','Opus Plan'],
  ['sonnet-5','Sonnet 5'],['sonnet-4-6','Sonnet 4.6'],['haiku-4-5','Haiku 4.5'],['fable-5-1','Fable 5.1'],['fable-5','Fable 5']],
 advisor:[['off','Off'],['sonnet','Sonnet 5.5'],['opus','Opus 5.5'],['fable','Fable 5.2']],remote:[['on','On'],['off','Off']],
 effort:[['low','Low'],['medium','Medium'],['high','High'],['xhigh','Extra'],['max','Max'],['ultracode','Ultracode']]};
const defaults={model:'sonnet',advisor:'opus',remote:'on',effort:'default'};  // 'default': send no level
const EFFORT=Object.fromEntries(CHOICES.effort);
try{const saved=JSON.parse(localStorage.getItem('claude-options'));
 for(const k in defaults)if(CHOICES[k].some(c=>c[0]===saved[k])||saved[k]==='default'&&k==='effort')defaults[k]=saved[k]}catch(e){}
let picked={},target=null;
// Marks Fable, which is paid for with usage credits. Drawn, so it sits exactly in the middle.
const COIN='<svg class="coin" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" role="img" aria-label="uses usage credits"><circle cx="12" cy="12" r="10"/><path d="M15 9.2c-.5-1-1.600-1.600-3-1.600-1.700 0-3 .9-3 2.200 0 3 6 1.400 6 4.400 0 1.300-1.300 2.200-3 2.200-1.400 0-2.500-.6-3-1.600M12 5.800v1.800M12 16.400v1.800"/></svg>';
function creditNote(id){const note=$(id);note.className='paid';note.innerHTML=COIN;note.append('Uses usage credits')}
// Update where the running session can take the change, Reopen where it cannot. Never both.
const needsReopen=()=>!target.live||(target.advisor_locked&&picked.advisor!=='off')||(target.remote&&picked.remote==='off');
function drawAction(){
 if(!target){$('opts-note').textContent='Used by New from now on.';$('opts-go').textContent='Open';return}
 const again=needsReopen(),costs=picked.model!==target.model_key||picked.effort!==(target.ultracode?'ultracode':target.effort_key||'default');
 $('opts-go').textContent=again?'Reopen':'Update';
 $('opts-note').textContent=!target.live?'This one can only be reopened. It has to be idle.'
  :again?(target.advisor_locked&&picked.advisor!=='off'?'It started with the advisor off, so turning it on reopens it.':'Turning Remote Control off reopens it.')
  :costs?'Applied while it runs. The next reply uses more tokens.':'Applied while it runs.'}
function drawSheet(){
 drawAction();
 // Hidden until the PC's own software knows about effort.
 $('effort-set').hidden=!pc.efforts||(pc.no_effort||[]).includes(picked.model);
 // The model's own level is marked, and choosing it sends no override.
 const usual=(pc.effort_defaults||{})[picked.model];
 for(const k in CHOICES){const row=$('opt-'+k);row.textContent='';
  for(const [level,name] of CHOICES[k]){
   if(k==='model'&&!MAIN.includes(level))continue;
   if(k==='effort'&&NO_XHIGH.includes(picked.model)&&(level==='xhigh'||level==='ultracode'))continue;
   if(level==='ultracode'&&!pc.ultracode)continue;const b=document.createElement('button');b.type='button';
   const own=k==='effort'&&level===usual,value=own?'default':level;
   b.textContent=name;
   if(paid(level)){b.className='paid';b.insertAdjacentHTML('beforeend',COIN)}
   if(own){const tag=document.createElement('small');tag.textContent='(default)';b.append(tag)}
   b.setAttribute('aria-pressed',picked[k]===value||(own&&picked[k]===level));
   b.onclick=()=>{picked[k]=value;drawSheet()};row.append(b)}}
 drawMore();
 $('effort-note').textContent=picked.effort==='ultracode'?'Many agents, uses more of your limits':'';
 for(const k of ['model','advisor']){const note=$('opt-'+k+'-now');
  if(paid(picked[k]))creditNote(note.id);
  else{note.className='';note.textContent=k==='model'?'':picked.advisor==='off'?'off':CHOICES.advisor.find(c=>c[0]===picked.advisor)[1]}}}
const paid=level=>String(level).startsWith('fable');
const labelOf=key=>(CHOICES.model.find(c=>c[0]===key)||[,key])[1];
let moreOpen=false;
// Older models and Opus Plan, in a drop-down so the four main ones stay clean.
function drawMore(){
 const t=$('more-models'),list=$('model-list'),other=!MAIN.includes(picked.model);
 t.hidden=!pc.models;t.classList.toggle('on',other);t.setAttribute('aria-expanded',moreOpen);
 t.firstChild.textContent=other?labelOf(picked.model):'More models';t.lastChild.textContent=moreOpen?'\u25b4':'\u25be';
 list.hidden=!pc.models||!moreOpen;list.textContent='';
 for(const [family,keys] of OLDER){if(family==='Haiku'&&!pc.no_effort)continue;  // needs newer PC software
  const row=el('div','');
  for(const key of keys){const b=el('button',labelOf(key),picked.model===key?'on':'');b.type='button';
   if(paid(key))b.insertAdjacentHTML('beforeend',COIN);
   b.onclick=()=>{picked.model=key;moreOpen=false;drawSheet()};row.append(b)}
  list.append(el('p',family),row)}}
$('more-models').onclick=()=>{moreOpen=!moreOpen;drawMore()};
function openSheet(session){
 target=session;
 picked=session?{model:session.model_key||defaults.model,advisor:session.advisor_key||'off',remote:session.remote?'on':'off',effort:session.ultracode?'ultracode':session.effort_key||'default'}:{...defaults};
 $('opts-title').textContent=session?session.name:'New sessions';
 moreOpen=false;
 $('o-name-row').hidden=!(session&&pc.names);$('o-name').value=session?session.name:'';
 drawSheet();$('sheet').hidden=false}
const closeSheet=()=>$('sheet').hidden=true;
$('opts-cancel').onclick=closeSheet;
$('sheet').onclick=e=>{if(e.target===$('sheet'))closeSheet()};
$('newmore').onclick=()=>openSheet(null);
const optionPath=o=>o.model+'/'+o.advisor+'/'+o.remote+(!pc.efforts?'':o.effort!=='ultracode'?'/'+o.effort:pc.ultracode?'/xhigh/ultracode':'/xhigh');
$('opts').onsubmit=async e=>{
 e.preventDefault();closeSheet();
 if(!target){Object.assign(defaults,picked);try{localStorage.setItem('claude-options',JSON.stringify(defaults))}catch(e){}return openNew()}
 const again=needsReopen(),had=new Set((pc.sessions||[]).map(s=>s.pid));say(again?'Reopening\u2026':'Updating\u2026');
 // Sent only if you changed it, so an automatic title is not turned into a chosen name.
 const name=$('o-name').value.trim(),renamed=!$('o-name-row').hidden&&name&&name!==target.name;
 const ok=await send('claude-code-'+(again?'set/':'update/')+target.pid+'/'+optionPath(picked),renamed?{name}:undefined);
 if(ok===null)say('Request failed');
 else if(ok&&again)await follow(()=>(pc.sessions||[]).some(s=>!had.has(s.pid)))};
$('new').onclick=openNew;
async function openNew(){
 const had=new Set((pc.sessions||[]).map(s=>s.pid));
 $('new').disabled=true;say('Opening\u2026');
 if(!await send('claude-code/'+optionPath(defaults)))say('Request failed');
 else await follow(()=>(pc.sessions||[]).some(s=>!had.has(s.pid)));
 $('new').disabled=false}
const rd=$('rd');
// The PC says what its ID is; remembered so it still shows while the PC is off.
let rdId=rd.dataset.id;
try{const kept=localStorage.getItem('rustdesk-number');if(/^\d{6,12}$/.test(kept))rdId=kept}catch(e){}
// Hidden unless you ask for it; Copy works either way.
let rdShown=false;
try{rdShown=localStorage.getItem('rustdesk-id')==='shown'}catch(e){}
function drawId(){
 const rdText=rdId.replace(/\B(?=(\d{3})+$)/g,' ');
 rd.querySelector('b').textContent=rdShown?rdText:rdText.replace(/\d/g,'*');
 $('rd-show').textContent=rdShown?'Hide':'Show';$('rd-show').setAttribute('aria-pressed',rdShown)}
drawId();
$('rd-show').onclick=()=>{rdShown=!rdShown;drawId();try{localStorage.setItem('rustdesk-id',rdShown?'shown':'hidden')}catch(e){}};
$('rd-copy').onclick=async()=>{const note=$('rd-copy');
 try{await navigator.clipboard.writeText(rdId);note.textContent='Copied'}catch(e){note.textContent='Failed'}
 setTimeout(()=>note.textContent='Copy',2000)};
function disarm(){clearTimeout(armTimer);armed=null}
for(const b of tiles)b.onclick=async()=>{
 if(b.dataset.confirm&&armed!==b){
  disarm();armed=b;b.classList.add('armed');
  const dark=document.body.dataset.state==='dark';
  label(b,b.dataset.confirm,dark&&b.dataset.action==='sleep'?'Training will pause':original.get(b)[0]);
  armTimer=setTimeout(()=>{disarm();b.classList.remove('armed');refresh()},3000);return}
 disarm();tiles.forEach(t=>t.classList.remove('armed'));
 const action=b.dataset.action;
 say('Sending\u2026');
 const ok=await send(action);
 if(ok===null)say(b.dataset.needs==='on'?'Sent':'Request failed');
 if(ok!==false&&(action==='sleep'||action==='shutdown'))left(action);
 if(ok&&action.startsWith('claude-desktop')){
  const open=action==='claude-desktop';await follow(()=>!!pc.claude_desktop===open)}
 else if(b.dataset.needs==='on')setTimeout(refresh,1000)};
// Every second while it is off, every 2 s once it is on, and at once when the page is brought back.
let tick=0;
setInterval(()=>{if(!document.hidden&&(waking()||!pc.session||++tick%2===0))refresh()},1000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh()});
addEventListener('pageshow',refresh);
refresh();]==]

local function log(s)
	nixio.syslog("notice", "pc-wake: " .. s:gsub("[^%w%p ]", "?"):sub(1, 200))
end

local function wake()
	local s = nixio.socket("inet", "dgram")
	if not s then return false end
	s:setopt("socket", "broadcast", 1)
	local packet = string.rep("\255", 6) .. string.rep(MAC, 16)
	local ok = true
	for _ = 1, 3 do
		ok = s:sendto(packet, BROADCAST, 9) == #packet and ok
	end
	s:close()
	return ok
end

-- 'nobody' cannot ping, so poke the PC with a datagram (which makes the kernel
-- re-check it) and read the neighbour table.
local last_state = "unknown"
-- What the PC (or this page) last said before it went away: "sleep" or "shutdown".
local gone, gone_at = nil, 0

local checked_at = nil

local function pc_state()
	-- however many pages are asking, the network is looked at once a second
	if checked_at == os.time() then return last_state end
	checked_at = os.time()
	local s = nixio.socket("inet", "dgram")
	if s then
		s:sendto("x", PC_IP, 9)
		s:close()
	end
	local before = last_state
	local p = io.popen("ip -4 neigh show " .. PC_IP .. " dev br-lan 2>/dev/null")
	local out = p:read("*a")
	p:close()
	if out:find("REACHABLE") then
		last_state = "up"
	elseif out == "" or out:find("FAILED") or out:find("INCOMPLETE") then
		last_state = "down"
	end
	-- Back after being away, or still here well after the notice: the notice is old.
	if last_state == "up" and gone and (before == "down" or os.time() - gone_at > 45) then gone = nil end
	return last_state
end

local function send_all(c, data)
	local deadline = os.time() + 10  -- a client reading a trickle must not hold the only thread
	while #data > 0 and os.time() <= deadline do
		local n = c:send(data)
		if not n or n == 0 then return end
		data = data:sub(n + 1)
	end
end

local function reply(c, code, ctype, body)
	send_all(c, "HTTP/1.1 " .. code .. "\r\nContent-Type: " .. ctype .. "; charset=utf-8\r\n" ..
		"Content-Length: " .. #body .. "\r\nConnection: close\r\nCache-Control: no-store\r\n" ..
		"Content-Security-Policy: default-src 'self'; connect-src 'self' https://" .. PC_HOST .. "; frame-ancestors 'none'; base-uri 'none'; form-action 'none'\r\n" ..
		"X-Content-Type-Options: nosniff\r\nReferrer-Policy: no-referrer\r\nCross-Origin-Resource-Policy: same-origin\r\n\r\n" .. body)
end

local function read_request(c)
	local buf, deadline = "", os.time() + 5
	while not buf:find("\r\n\r\n", 1, true) do
		if #buf > 8192 or os.time() > deadline then return nil end
		local chunk = c:recv(2048)
		if not chunk or #chunk == 0 then return nil end
		buf = buf .. chunk
	end
	local head = buf:sub(1, buf:find("\r\n\r\n", 1, true) + 1)
	local method, path = head:match("^(%u+) (%S+) HTTP/1%.[01]\r\n")
	if not method then return nil end
	local headers = {}
	for name, value in head:gmatch("\n([^:\r\n]+):[ \t]*([^\r\n]*)") do
		name = name:lower()
		headers[name] = headers[name] or {}
		table.insert(headers[name], value)
	end
	return method, path, headers
end

local function one(headers, name)
	local v = headers[name]
	if v and #v == 1 then return v[1] end
end

local function handle(c)
	local method, path, h = read_request(c)
	if not method then return end
	local login = one(h, "tailscale-user-login")
	if login ~= LOGIN then
		log("DENIED " .. path .. " login=" .. tostring(login))
		return reply(c, "403 Forbidden", "text/plain", "Forbidden")
	end
	if path == "/wake" then
		if method ~= "POST" then
			return reply(c, "405 Method Not Allowed", "text/plain", "Use POST")
		end
		if not ORIGINS[one(h, "origin") or ""] or one(h, "x-pc-control") ~= "1" then
			log("DENIED /wake bad origin")
			return reply(c, "403 Forbidden", "text/plain", "Forbidden")
		end
		log("WAKE by " .. login)
		gone = nil
		if wake() then
			return reply(c, "200 OK", "text/plain", "Wake signal sent")
		end
		return reply(c, "500 Internal Server Error", "text/plain", "Could not send wake signal")
	end
	local told = path:match("^/power/(%a+)$")
	if told == "sleep" or told == "shutdown" or told == "on" then
		local origin = one(h, "origin")
		if method ~= "POST" or one(h, "x-pc-control") ~= "1" or (origin and not ORIGINS[origin]) then
			log("DENIED " .. path)
			return reply(c, "403 Forbidden", "text/plain", "Forbidden")
		end
		gone, gone_at = told ~= "on" and told or nil, os.time()
		return reply(c, "200 OK", "text/plain", "Noted")
	end
	if method ~= "GET" then
		return reply(c, "405 Method Not Allowed", "text/plain", "Method not allowed")
	end
	if path == "/" then return reply(c, "200 OK", "text/html", PAGE) end
	if path == "/app.css" then return reply(c, "200 OK", "text/css", CSS) end
	if path == "/app.js" then return reply(c, "200 OK", "text/javascript", JS) end
	if path == "/status" then
		local state = pc_state()
		return reply(c, "200 OK", "text/plain", gone and state .. " " .. gone or state)
	end
	return reply(c, "404 Not Found", "text/plain", "Not found")
end

local server = assert(nixio.socket("inet", "stream"))
server:setopt("socket", "reuseaddr", 1)
assert(server:bind("127.0.0.1", PORT))
assert(server:listen(8))
if nixio.getuid() == 0 then
	assert(nixio.setgid("nogroup"))
	assert(nixio.setuid("nobody"))
end

while true do
	local c = server:accept()
	if c then
		if c:setopt("socket", "rcvtimeo", 5) and c:setopt("socket", "sndtimeo", 5) then
			local ok, err = pcall(handle, c)
			if not ok then log("error " .. tostring(err)) end
		else
			log("no socket timeout")  -- without one a silent client would block everyone
		end
		c:close()
	end
end
