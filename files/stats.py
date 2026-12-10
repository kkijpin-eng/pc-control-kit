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


FIRST_DAY = datetime(2024, 1, 1).timestamp()  # Claude Code is no older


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
        moment = when(entry["timestamp"])
        if not FIRST_DAY <= moment <= time.time() + 2 * 86400:
            return  # a date like that would be in the way of every later day
        found[reply] = (moment, model, count(used) + sum(advice.values()),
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


def by_day(replies, folders=None):
    """{date: what these replies add up to}. `folders` is every folder worked in, which tells
    projects apart."""
    days, names = {}, {}
    if by_project:
        names = project_names(folders or {r[4] for r in replies.values()})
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


counted = {"files": {}, "replies": {}, "dates": {}, "folders": set(), "by_project": None, "at": 0.0}
RECOUNT = 3600  # seconds: folders get renamed or become git projects, which changes their names


def date_of(reply):
    return datetime.fromtimestamp(reply[0]).date().isoformat()


def changed_days(files):
    """by_day() of the days that have changed since this was last asked. Adding up everything again
    would take longer with every transcript, and usually only today has changed."""
    now = {path: parse(path) for path in files}
    before, dates = counted["files"], set()
    new = [replies for path, replies in now.items() if before.get(path) is not replies]
    folders = {reply[4] for replies in new for reply in replies.values()}
    if counted["by_project"] != by_project or time.monotonic() - counted["at"] > RECOUNT or set(before) - set(now) or folders - counted["folders"]:
        # a project's name depends on every folder there is, so start over
        replies = {key: reply for found in now.values() for key, reply in found.items()}
        by_date = {}
        for key, reply in replies.items():
            by_date.setdefault(date_of(reply), {})[key] = reply
        counted.update(at=time.monotonic(), replies=replies, dates=by_date, folders={reply[4] for reply in replies.values()})
        dates = set(by_date)
    else:
        for replies in new:
            for key, reply in replies.items():
                old = counted["replies"].get(key)
                if reply == old:
                    continue
                if old:
                    counted["dates"][date_of(old)].pop(key, None)
                    dates.add(date_of(old))
                counted["replies"][key] = reply
                counted["dates"].setdefault(date_of(reply), {})[key] = reply
                dates.add(date_of(reply))
    counted.update(files=now, by_project=by_project)
    return {day: what for date in dates for day, what in by_day(counted["dates"][date], counted["folders"]).items()}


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


def saved_days(path):
    """The days kept so far. A file that cannot be understood is put aside, never written over:
    it may be the only record of days whose transcripts are gone."""
    try:
        with open(path) as f:
            saved = json.load(f)
        if isinstance(saved, dict):
            return saved
    except FileNotFoundError:
        return {}
    except ValueError:
        pass
    aside = "{}.unreadable-{}".format(path, int(time.time()))
    os.replace(path, aside)
    print("stats: could not read the saved totals, so they were put aside as", aside)
    return {}


def update():
    """The saved daily totals, brought up to date. A day never goes down when transcripts are deleted."""
    with lock:
        path = os.path.join(STATE, "usage.json")
        files = transcripts()
        seen = (by_project, stamps(files), stamps([path]))
        if seen == fresh_from[0]:  # nothing was written since: no need to add anything up again
            return fresh_from[1]
        if fresh_from[0] is None or seen[2] != fresh_from[0][2]:  # not the totals we wrote
            counted["by_project"] = None  # so count every day again
        fresh_from[:] = [None, None]  # until these are safely written
        saved = saved_days(path)
        changed = False
        for gone in set(cache) - set(files):  # deleted transcripts do not stay in memory
            cache.pop(gone, None)
        for day, fresh in changed_days(files).items():
            for kept in ("p", "hs"):  # a reader that does not ask for projects must not erase them
                if not by_project and kept in saved.get(day, {}):
                    fresh[kept] = saved[day][kept]
            if day not in saved or (fresh["t"] >= saved[day].get("t", 0) and fresh != saved[day]):
                saved[day], changed = fresh, True
        if changed:
            os.makedirs(STATE, mode=0o700, exist_ok=True)
            with open(path + ".new", "w") as f:
                json.dump(saved, f)
                f.flush()
                os.fsync(f.fileno())  # whole on the disk before it takes the old one's place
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


def bar_size(days):
    return "day" if days <= 45 else "week" if days <= 200 else "month" if days <= 1095 else "year"


def everything(days, today):
    """All saved days, in bars of a day, a week, a month or a year depending on how far back they go."""
    first = datetime.fromisoformat(min(days)).date() if days else today
    dates = [first + timedelta(i) for i in range((today - first).days + 1)]
    size = bar_size(len(dates))
    which_bar = {"day": lambda i, d: i, "week": lambda i, d: i // 7,
                 "month": lambda i, d: (d.year, d.month), "year": lambda i, d: d.year}[size]
    bars = {}
    for i, d in enumerate(dates):
        start, so_far = bars.get(which_bar(i, d), (d, 0))
        bars[which_bar(i, d)] = (start, so_far + tokens_on(days, d))
    labelled = {0, len(bars) // 2, len(bars) - 1}
    full = {"day": "%a, %b %-d, %Y", "week": "Week of %b %-d, %Y", "month": "%B %Y", "year": "%Y"}[size]
    short = {"month": "%b %y", "year": "%Y"}.get(size, "%b %-d")
    return period(days, dates, "Since {}, by {}".format(first.strftime("%b %-d, %Y"), size),
                  [[start.strftime(short) if i in labelled else "", n, start.strftime(full)]
                   for i, (start, n) in enumerate(bars.values())])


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


def tokens_on(days, date):
    return days.get(date.isoformat(), {}).get("t", 0)


def period(days, dates, caption, bars):
    return {**total(days, [d.isoformat() for d in dates]), "caption": caption, "bars": bars}


def hour_bars(days, now):
    hours = days.get(now.date().isoformat(), {}).get("h", {})
    return [[str(h) if h % 6 == 0 else "", hours.get(str(h), 0), "Today, {:02d}:00".format(h)]
            for h in range(now.hour + 1)]


def day_bars(days, dates):
    labelled = {0, len(dates) // 2 - 1, len(dates) - 1}
    return [[d.strftime("%a") if len(dates) == 7 else d.strftime("%b %-d") if i in labelled else "",
             tokens_on(days, d), d.strftime("%a, %b %-d")] for i, d in enumerate(dates)]


def month_bars(days, dates):
    months = {}
    for d in dates:
        first = d.replace(day=1)
        months[first] = months.get(first, 0) + tokens_on(days, d)
    return [[first.strftime("%b")[0], n, first.strftime("%B %Y")] for first, n in months.items()]


def grouping(mine, days, rules):
    """What the Group projects sheet shows: every project, and the home folder's sessions."""
    totals, home = {}, {}
    for day in days.values():
        for name, n in day.get("p", {}).items():
            totals[name] = totals.get(name, 0) + n
    for date, day in sorted(mine.items()):
        for session_id, n in day.get("hs", {}).items():
            home[session_id] = (home.get(session_id, (0, ""))[0] + n, date)
    names = sorted(totals, key=lambda n: -totals[n])[:MOST_PROJECTS]
    return {"names": names, "totals": {name: totals[name] for name in names}, "as": rules["as"],
            "home": [{"id": s, "tokens": n, "day": date, "project": rules["sessions"].get(s, "")}
                     for s, (n, date) in sorted(home.items(), key=lambda h: -h[1][0])]}


MOST_PROJECTS = 200  # more than these is nothing to pick from on a phone


def report(now=None, others=()):
    mine, others, rules = update(), list(others), groups()
    days = renamed(combine(filed(mine, rules["sessions"]), others), rules["as"])
    now = now or datetime.now()
    today = now.date()

    def since(start):
        return [start + timedelta(i) for i in range((today - start).days + 1)]

    week, month, year = (since(today - timedelta(n - 1)) for n in (7, 30, 365))
    ytd = since(today.replace(month=1, day=1))
    return {"since": min(days) if days else None,
            "periods": {"Day": period(days, [today], "Today, by hour", hour_bars(days, now)),
                        "Week": period(days, week, "Last 7 days", day_bars(days, week)),
                        "Month": period(days, month, "Last 30 days", day_bars(days, month)),
                        "Year": period(days, year, "Last 365 days", month_bars(days, year)),
                        "YTD": period(days, ytd, "Since January 1", month_bars(days, ytd)),
                        "All": everything(days, today)},
            "groups": grouping(mine, days, rules)}


def session(session_id):
    """Tokens and start time of one conversation, its agents included."""
    if not isinstance(session_id, str) or not UUID.fullmatch(session_id):
        return {"tokens": 0, "started": None, "agents": {}}
    with lock:
        main = transcripts("*/" + session_id + ".jsonl")
        agents = transcripts("*/" + session_id + "/subagents/**/agent-*.jsonl")
        each = {os.path.basename(p)[:-len(".jsonl")]: {"tokens": sum(r[2] for r in parse(p).values()),
                                                       "started": first_time(p)}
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
        except Exception as e:  # tried again in an hour
            print("launcher: usage:", type(e).__name__, e)
        time.sleep(seconds)
