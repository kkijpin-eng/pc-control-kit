"""Token counts from Claude Code's transcripts on this PC.

Claude Code deletes old transcripts after about 30 days, so a total for each day is kept in
~/.local/state/pc-control/usage.json. Only numbers, model names, project folder names
and shortened session ids are stored."""
import glob
import json
import os
import re
import threading
import time
from datetime import datetime, timedelta

HOME = os.path.expanduser("~")
STATE = os.path.join(HOME, ".local", "state", "pc-control")
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
KINDS = ("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
lock = threading.RLock()
cache = {}  # transcript path -> (stamp, {reply: (time, model, tokens, session, folder)}, bytes read, last bytes)
by_project = False  # turned on by the programs that report or send projects


def when(stamp):
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()


def add_reply(found, line):
    if b'"usage"' not in line:
        return
    try:
        entry = json.loads(line)
        message = entry["message"]
        model, used = message["model"], message["usage"]
        if not model.startswith("claude-"):
            return
        # one reply is written several times as it arrives: the last one wins
        reply = (message.get("id") or entry.get("uuid"), entry.get("requestId"))
        count = lambda part: sum(int(part.get(k) or 0) for k in KINDS)
        # Asking the advisor is a second model at work. It is listed inside the reply, and its
        # tokens are not part of the reply's own figures.
        advice = {}
        for part in used.get("iterations") or []:
            other = str(part.get("model") or "")
            if part.get("type") == "advisor_message" and other.startswith("claude-"):
                advice[other] = advice.get(other, 0) + count(part)
        found[reply] = (when(entry["timestamp"]), model, count(used) + sum(advice.values()),
                        str(entry.get("sessionId"))[:8], str(entry.get("cwd") or ""), advice)
    except (ValueError, KeyError, TypeError, AttributeError):
        pass


def parse(path):
    """Every reply in one transcript. Transcripts only grow, so only what was added is read."""
    try:
        info = os.stat(path)
        stamp = (info.st_ino, info.st_mtime_ns, info.st_size)
        old = cache.get(path)
        if old and old[0] == stamp:
            return old[1]
        with open(path, "rb") as f:
            found, done, tail = {}, 0, b""
            if old and old[0][0] == info.st_ino and info.st_size >= old[2]:
                f.seek(old[2] - len(old[3]))
                if f.read(len(old[3])) == old[3]:  # still the same file up to there, not a rewrite
                    found, done, tail = dict(old[1]), old[2], old[3]
                else:
                    f.seek(0)
            for line in f:
                add_reply(found, line)
                if line.endswith(b"\n"):  # a half written last line is read again next time
                    done += len(line)
                    tail = line[-64:]
    except OSError:
        cache.pop(path, None)
        return {}
    cache[path] = (stamp, found, done, tail)
    return found


def collect(paths):
    """Replies from several files; a resumed conversation can repeat one, so each counts once."""
    merged = {}
    for path in paths:
        merged.update(parse(path))
    return merged


def transcripts(pattern="**/*.jsonl"):
    return glob.glob(os.path.join(HOME, ".claude", "projects", pattern), recursive=True)


def project_names(folders):
    """{folder: project name}. A project is the git repository a folder is in; for folders since
    moved or deleted, a folder joins the one directly above it if you worked there too."""
    skip = {HOME, os.path.join(HOME, "Documents")}
    at_home = {HOME: "Home folder"} if HOME in folders else {}
    used = {f for f in folders if f.startswith(HOME + os.sep) and f not in skip}
    names = at_home
    for folder in used:
        above = [folder]
        while os.path.dirname(above[-1]) != HOME:  # every folder here is under home
            above.append(os.path.dirname(above[-1]))
        repo = next((p for p in above if os.path.exists(os.path.join(p, ".git"))), None)
        root = repo
        if root is None:  # climb only while the folder directly above was also worked in
            root = folder
            while os.path.dirname(root) in used:
                root = os.path.dirname(root)
        names[folder] = os.path.basename(root)[:48]
    return names


def by_day(replies):
    days, names = {}, project_names({r[4] for r in replies.values()}) if by_project else {}
    for moment, model, tokens, session, folder, advice in replies.values():
        local = datetime.fromtimestamp(moment)
        day = days.setdefault(local.date().isoformat(), {"t": 0, "r": 0, "m": {}, "h": {}, "s": {}})
        day["t"] += tokens
        day["r"] += 1
        for used, n in [(model, tokens - sum(advice.values())), *advice.items()]:
            day["m"][used] = day["m"].get(used, 0) + n
        named = names.get(folder)
        if named:
            day.setdefault("p", {})[named] = day.get("p", {}).get(named, 0) + tokens
        if named and folder == HOME and re.fullmatch(r"[0-9a-f]{8}", session):
            # which sessions the home folder's tokens belong to, so you can file them under a project
            day.setdefault("hs", {})[session] = day.get("hs", {}).get(session, 0) + tokens
        hour = str(local.hour)
        day["h"][hour] = day["h"].get(hour, 0) + tokens
        if re.fullmatch(r"[0-9a-f]{8}", session):
            day["s"][session] = None  # a set that keeps its order
    for day in days.values():
        day["s"] = list(day["s"])
    return days


fresh_from = [None, None]  # [what the transcripts looked like, the totals made from them]


def stamps(paths):
    out = []
    for path in sorted(paths):
        try:
            info = os.stat(path)
            out.append((path, info.st_mtime_ns, info.st_size))
        except OSError:
            pass
    return out


def update():
    """The saved daily totals, brought up to date. A day never goes down when transcripts are deleted."""
    with lock:
        path = os.path.join(STATE, "usage.json")
        files = transcripts()
        seen = (by_project, stamps(files), stamps([path]))
        if seen == fresh_from[0]:  # nothing was written since: no need to add anything up again
            return fresh_from[1]
        try:
            with open(path) as f:
                saved = json.load(f)
            if not isinstance(saved, dict):
                saved = {}
        except (OSError, ValueError):
            saved = {}
        changed = False
        for gone in set(cache) - set(files):  # deleted transcripts do not stay in memory
            cache.pop(gone, None)
        for day, fresh in by_day(collect(files)).items():
            for kept in ("p", "hs"):  # a reader that does not ask for projects must not erase them
                if not by_project and kept in saved.get(day, {}):
                    fresh[kept] = saved[day][kept]
            if day not in saved or (fresh["t"] >= saved[day].get("t", 0) and fresh != saved[day]):
                saved[day], changed = fresh, True
        if changed:
            os.makedirs(STATE, mode=0o700, exist_ok=True)
            with open(path + ".new", "w") as f:
                json.dump(saved, f)
            os.replace(path + ".new", path)
        fresh_from[:] = [(by_project, seen[1], stamps([path])), saved]
        return saved


# ---- your own grouping ---------------------------------------------------
# Kept apart from the saved totals and applied only when they are shown, so it can always be undone.

FIXED = ("Home folder", "Other")  # names that stand for themselves


def groups():
    """{"as": {project: shown under}, "sessions": {session: project for its home folder tokens}}"""
    try:
        with open(os.path.join(STATE, "stats-groups.json"), encoding="utf-8") as f:
            saved = json.load(f)
        return {k: {str(a): str(b) for a, b in saved.get(k, {}).items()} for k in ("as", "sessions")}
    except (OSError, ValueError, AttributeError):
        return {"as": {}, "sessions": {}}


def keep(rules):
    if any(len(v) > 500 for v in rules.values()):
        return "That is too many rules"
    os.makedirs(STATE, mode=0o700, exist_ok=True)
    path = os.path.join(STATE, "stats-groups.json")
    handle = os.open(path + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(handle, "w", encoding="utf-8") as f:
        json.dump(rules, f, ensure_ascii=False)
    os.replace(path + ".new", path)
    return True


def good_project(name):
    return (isinstance(name, str) and 0 < len(name) <= 48 and name == name.strip()
            and name.isprintable() and name not in FIXED)


def regroup(request, names, sessions):
    """One change to the grouping. `names` are the projects there are, as stored, and `sessions`
    the ones with home folder tokens. Returns True or what is wrong."""
    with lock:
        rules = groups()
        shown = lambda name: rules["as"].get(name, name)
        to = request.get("to")
        if set(request) == {"move", "to"} and good_project(to):
            moved = [n for n in names if shown(n) == request["move"] and n not in FIXED]
            if not moved and request["move"] not in rules["sessions"].values():
                return "That project is gone"
            for name in moved:
                rules["as"].pop(name, None)
                if name != to:
                    rules["as"][name] = to
            rules["sessions"] = {s: to if p == request["move"] else p for s, p in rules["sessions"].items()}
        elif set(request) == {"separate"} and request["separate"] in rules["as"]:
            del rules["as"][request["separate"]]
        elif set(request) == {"session", "to"} and request["session"] in sessions and (to == "" or good_project(to)):
            rules["sessions"].pop(request["session"], None)
            if to:
                rules["sessions"][request["session"]] = to
        else:
            return "That cannot be done"
        return keep(rules)


def filed(days, sessions):
    """These days with the chosen sessions' home folder tokens under their projects."""
    out = {}
    for date, day in days.items():
        used = dict(day.get("p", {}))
        for session, n in day.get("hs", {}).items():
            to = sessions.get(session)
            if to and used.get("Home folder", 0) >= n:
                used["Home folder"] -= n
                used[to] = used.get(to, 0) + n
        out[date] = {**day, "p": {k: v for k, v in used.items() if v}}
    return out


def renamed(days, shown_as):
    for day in days.values():
        used = {}
        for name, n in day.get("p", {}).items():
            used[shown_as.get(name, name)] = used.get(shown_as.get(name, name), 0) + n
        day["p"] = used
    return days


def stored_names(mine, others):
    """Every project name there is, before any grouping."""
    every = [day for days in [mine] + [days for _, days in others] for day in days.values()]
    return {name for day in every for name in day.get("p", {})}


def total(days, names):
    models, used, sessions, tokens, replies, active = {}, {}, set(), 0, 0, 0
    for name in names:
        day = days.get(name)
        if not day:
            continue
        tokens, replies, active = tokens + day["t"], replies + day["r"], active + 1
        sessions.update(day["s"])
        for model, n in day["m"].items():
            models[model] = models.get(model, 0) + n
        for name, n in day.get("p", {}).items():
            used[name] = used.get(name, 0) + n
    shown = [list(p) for p in sorted(used.items(), key=lambda p: -p[1])[:8]]
    if shown and tokens > sum(n for _, n in shown):  # other folders, and other computers
        shown.append(["Other", tokens - sum(n for _, n in shown)])
    return {"total": tokens, "replies": replies, "days": active, "sessions": len(sessions), "projects": shown,
            "models": sorted((m for m in models.items() if m[1] > 0), key=lambda m: -m[1])}


def everything(days, today):
    """All saved days, in bars of a day, a week, a month or a year depending on how far back they go."""
    first = datetime.fromisoformat(min(days)).date() if days else today
    dates = [first + timedelta(i) for i in range((today - first).days + 1)]
    step = "day" if len(dates) <= 45 else "week" if len(dates) <= 200 else "month" if len(dates) <= 1095 else "year"
    groups = {}
    for i, d in enumerate(dates):
        key = d.isoformat()[:7 if step == "month" else 4] if step in ("month", "year") else i // (7 if step == "week" else 1)
        start, so_far = groups.get(key, (d, 0))
        groups[key] = (start, so_far + days.get(d.isoformat(), {}).get("t", 0))
    shown = {0, len(groups) // 2, len(groups) - 1}
    full = {"day": "%a, %b %-d, %Y", "week": "Week of %b %-d, %Y", "month": "%B %Y", "year": "%Y"}[step]
    short = {"month": "%b %y", "year": "%Y"}.get(step, "%b %-d")
    bars = [[start.strftime(short) if i in shown else "", n, start.strftime(full)]
            for i, (start, n) in enumerate(groups.values())]
    return {**total(days, [d.isoformat() for d in dates]), "bars": bars,
            "caption": "Since {}, by {}".format(first.strftime("%b %-d, %Y"), step)}


def combine(mine, others):
    """One set of days out of this computer's and the others'."""
    both = {d: {**v, "m": dict(v["m"]), "h": dict(v.get("h", {})), "p": dict(v.get("p", {})), "s": list(v["s"])}
            for d, v in mine.items()}
    for _, theirs in others:
        for date, day in theirs.items():
            into = both.setdefault(date, {"t": 0, "r": 0, "m": {}, "h": {}, "p": {}, "s": []})
            into["t"] += day["t"]
            into["r"] += day["r"]
            for key in ("m", "h", "p"):
                for k, n in day.get(key, {}).items():
                    into[key][k] = into[key].get(k, 0) + n
            have = set(into["s"])
            into["s"] += [s for s in day["s"] if s not in have]
    return both


def report(now=None, others=()):
    mine = update()
    others = list(others)
    rules = groups()
    days = renamed(combine(filed(mine, rules["sessions"]), others), rules["as"])
    now = now or datetime.now()
    today = now.date()
    periods = {}

    hours = days.get(today.isoformat(), {}).get("h", {})
    periods["Day"] = {**total(days, [today.isoformat()]), "caption": "Today, by hour",
                      "bars": [[str(h) if h % 6 == 0 else "", hours.get(str(h), 0), "Today, {:02d}:00".format(h)]
                               for h in range(now.hour + 1)]}

    def spread(start):
        return [start + timedelta(i) for i in range((today - start).days + 1)]

    for name, length in (("Week", 7), ("Month", 30)):
        dates = spread(today - timedelta(length - 1))
        labels = [d.strftime("%a") if length == 7 else (d.strftime("%b %-d") if i in (0, 14, 29) else "")
                  for i, d in enumerate(dates)]
        periods[name] = {**total(days, [d.isoformat() for d in dates]), "caption": "Last {} days".format(length),
                         "bars": [[label, days.get(d.isoformat(), {}).get("t", 0), d.strftime("%a, %b %-d")]
                                  for label, d in zip(labels, dates)]}

    for name, start, caption in (("Year", today - timedelta(364), "Last 365 days"),
                                 ("YTD", today.replace(month=1, day=1), "Since January 1")):
        dates = [d.isoformat() for d in spread(start)]
        months = [today.replace(day=1)]
        while len(months) < (12 if name == "Year" else today.month):
            months.insert(0, (months[0] - timedelta(1)).replace(day=1))
        bars = [[m.strftime("%b")[0], sum(days[d]["t"] for d in dates if d in days and d[:7] == m.isoformat()[:7]),
                 m.strftime("%B %Y")]
                for m in months]
        periods[name] = {**total(days, dates), "caption": caption, "bars": bars}
    periods["All"] = everything(days, today)

    totals, home = {}, {}
    for day in days.values():
        for name, n in day.get("p", {}).items():
            totals[name] = totals.get(name, 0) + n
    for date, day in sorted(mine.items()):
        for session, n in day.get("hs", {}).items():
            home[session] = (home.get(session, (0, ""))[0] + n, date)
    return {"since": min(days) if days else None, "periods": periods,
            "groups": {"names": sorted(totals, key=lambda n: -totals[n]), "totals": totals, "as": rules["as"],
                       "home": [{"id": s, "tokens": n, "day": date, "project": rules["sessions"].get(s, "")}
                                for s, (n, date) in sorted(home.items(), key=lambda h: -h[1][0])]}}


def session(session_id):
    """Tokens and start time of one conversation, its agents included."""
    if not isinstance(session_id, str) or not UUID.fullmatch(session_id):
        return {"tokens": 0, "started": None, "agents": {}}
    main = transcripts("*/" + session_id + ".jsonl")
    agents = transcripts("*/" + session_id + "/subagents/**/agent-*.jsonl")
    each = {os.path.basename(p)[:-6]: {"tokens": sum(r[2] for r in parse(p).values()), "started": first_time(p)}
            for p in agents}
    return {"tokens": sum(r[2] for r in collect(main + agents).values()),
            "started": first_time(main[0]) if main else None, "agents": each}


def first_time(path):
    try:
        with open(path, "rb") as f:
            for _, line in zip(range(50), f):
                try:
                    return when(json.loads(line)["timestamp"])
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue
    except OSError:
        pass
    return None


def watch(seconds=3600):
    while True:
        try:
            update()
        except (OSError, ValueError, KeyError, TypeError) as e:
            print("launcher: usage:", e)
        time.sleep(seconds)
