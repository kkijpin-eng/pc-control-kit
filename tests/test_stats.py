"""Run:  python3 -B -u tests/test_stats.py
Uses a throwaway home folder; your transcripts are never read or changed."""
import json, os, sys, tempfile
from datetime import datetime, timedelta, timezone

home = tempfile.mkdtemp(prefix="pc-stats-test-")
os.environ["HOME"] = home
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "files"))
import stats as s

fails = 0
def check(name, ok):
    global fails; fails += not ok; print("ok  " if ok else "FAIL", name)

SID = "11111111-2222-3333-4444-555555555555"
folder = os.path.join(home, ".claude", "projects", "x")
os.makedirs(os.path.join(folder, SID, "subagents"))
now = datetime.now().astimezone().replace(hour=12, minute=0, second=0, microsecond=0)

def reply(ident, tokens, when, model="claude-opus-5-5"):
    return json.dumps({"type": "assistant", "uuid": "u" + ident, "requestId": "r" + ident, "sessionId": SID,
                       "timestamp": when.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
                       "message": {"id": "m" + ident, "model": model,
                                   "usage": {"input_tokens": 1, "output_tokens": tokens - 1, "cache_read_input_tokens": 0}}}) + "\n"

main = os.path.join(folder, SID + ".jsonl")
agent = os.path.join(folder, SID, "subagents", "agent-a1.jsonl")
old = now - timedelta(days=10)
open(main, "w").write(reply("1", 5, old) + reply("2", 10, now) + reply("2", 40, now) + "not json\n" + reply("9", 7, now, "<synthetic>"))
open(agent, "w").write(reply("3", 100, now) + reply("2", 40, now))
one = s.session(SID)
check("a reply written twice counts once, agents included", one["tokens"] == 145)
check("start is the first line", abs(one["started"] - old.timestamp()) < 1)
check("each agent has its own count", one["agents"]["agent-a1"]["tokens"] == 140)
check("a bad session id reads nothing", s.session("../x")["tokens"] == 0)
r = s.report()["periods"]
check("day, week and month totals", [r[k]["total"] for k in ("Day", "Week", "Month")] == [140, 140, 145])
check("sessions and replies", r["Month"]["sessions"] == 1 and r["Month"]["replies"] == 3 and r["Month"]["days"] == 2)
check("bar counts", [len(r[k]["bars"]) for k in ("Week", "Month", "Year")] == [7, 30, 12] and r["YTD"]["total"] <= r["Year"]["total"])
check("all time totals every day, one bar a day while short", r["All"]["total"] == 145 and len(r["All"]["bars"]) == 11)
long = {(now.date() - timedelta(i)).isoformat(): {"t": 1, "r": 1, "m": {}, "s": []} for i in range(800)}
check("long history is grouped into months", len(s.everything(long, now.date())["bars"]) < 40)
years = {(now.date() - timedelta(i)).isoformat(): {"t": 1, "r": 1, "m": {}, "s": []} for i in range(2000)}
by_year = s.everything(years, now.date())
check("past three years it is one bar a year", by_year["caption"].endswith("by year") and 6 <= len(by_year["bars"]) <= 7
      and sum(b[1] for b in by_year["bars"]) == 2000)
# per project: named by the folder each reply ran in, the rest counted as Other
s.by_project = True
at = lambda *p: os.path.join(home, *p)
check("subfolders belong to their project, home is its own", s.project_names({home, at("a"), at("a", "web"), at("Documents", "x", "b")})
      == {home: "Home folder", at("a"): "a", at("a", "web"): "a", at("Documents", "x", "b"): "b"})
os.makedirs(at("repo", ".git"))
check("a git repository names its folders", s.project_names({at("repo", "src")}) == {at("repo", "src"): "repo"})
extra = json.loads(reply("7", 30, now)); extra["cwd"] = at("Documents", "Auction")
open(os.path.join(folder, "p.jsonl"), "w").write(json.dumps(extra) + "\n")
month = s.report()["periods"]["Month"]
check("tokens per project, the rest as Other", month["projects"] == [["Auction", 30], ["Other", 145]])
os.remove(os.path.join(folder, "p.jsonl"))
check("a project keeps its tokens afterwards", s.report()["periods"]["Month"]["projects"][0] == ["Auction", 30])
# reading in pieces must give what one full read gives
grow = os.path.join(home, "grow.jsonl")
open(grow, "w").write(reply("g1", 5, now) + reply("g2", 6, now)[:40])
first = len(s.parse(grow))
open(grow, "w").write(reply("g1", 5, now) + reply("g2", 6, now) + reply("g1", 9, now))
pieces = s.parse(grow); s.cache.clear()
check("a growing file read in pieces equals one full read", first == 1 and pieces == s.parse(grow) and len(pieces) == 2)
open(grow, "w").write(reply("g3", 7, now))
check("a shortened file is read afresh", len(s.parse(grow)) == 1)
open(grow, "w").write(reply("g4", 7, now) + reply("g5", 8, now))
check("a rewritten file is read afresh", sorted(r[2] for r in s.parse(grow).values()) == [7, 8])
os.remove(grow)
check("a removed file counts for nothing", s.parse(grow) == {})
os.remove(main); os.remove(agent)
check("totals survive deleted transcripts", s.report()["periods"]["Month"]["total"] == 175)
saved = open(os.path.join(s.STATE, "usage.json")).read()
check("only numbers, models and short ids are saved", SID not in saved and "timestamp" not in saved)
# the advisor is a model of its own
advised = {"type": "assistant", "timestamp": "2026-01-05T10:00:00Z", "sessionId": "abcdabcd", "requestId": "q",
           "message": {"id": "adv", "model": "claude-sonnet-5-5", "usage": {"input_tokens": 10, "iterations": [
               {"type": "message", "input_tokens": 10}, {"type": "advisor_message", "model": "claude-opus-5-5", "input_tokens": 7, "output_tokens": 1}]}}}
found_ = {}; s.add_reply(found_, __import__("json").dumps(advised).encode())
one_ = list(s.by_day(found_).values())[0]
check("advisor tokens are counted, under the advisor's model, as part of one reply",
      one_["t"] == 18 and one_["r"] == 1 and one_["m"] == {"claude-sonnet-5-5": 10, "claude-opus-5-5": 8})
many_ = {"x": {"t": 36, "r": 1, "s": [], "m": {**{"claude-m%d" % i: i for i in range(9)}}}}
check("every model with tokens is listed, none with zero", len(s.total(many_, ["x"])["models"]) == 8)

# your own grouping
import json as j2
state = tempfile.mkdtemp(); s.STATE = state; s.by_project = True; s.fresh_from[:] = [None, None]
day = {"t": 100, "r": 1, "m": {}, "h": {}, "s": ["aaaaaaaa", "bbbbbbbb"],
       "p": {"old": 40, "new": 10, "Home folder": 50}, "hs": {"aaaaaaaa": 30, "bbbbbbbb": 20}}
usage = os.path.join(state, "usage.json"); open(usage, "w").write(j2.dumps({"2026-01-02": day}))
before = open(usage, "rb").read()
real_transcripts = s.transcripts; s.transcripts = lambda *a: []
laptop = [("laptop", {"2026-01-02": {"t": 5, "r": 1, "m": {}, "h": {}, "s": [], "p": {"old": 5}}})]
def rows():
    s.fresh_from[:] = [None, None]
    return dict(map(tuple, s.report(others=laptop)["periods"]["All"]["projects"]))
names, homes = {"old", "new", "Home folder"}, {"aaaaaaaa", "bbbbbbbb"}
plain = rows()
check("merging two names adds them up, the laptop's too", s.regroup({"move": "old", "to": "new"}, names, homes) is True and rows() == {"new": 55, "Home folder": 50})
check("a merged row can be renamed", s.regroup({"move": "new", "to": "Kit"}, names, homes) is True and rows() == {"Kit": 55, "Home folder": 50})
check("a session's home tokens move, and only its own", s.regroup({"session": "aaaaaaaa", "to": "Kit"}, names, homes) is True and rows() == {"Kit": 85, "Home folder": 20})
check("and follow a later rename", s.regroup({"move": "Kit", "to": "PC"}, names, homes) is True and rows() == {"PC": 85, "Home folder": 20})
s.regroup({"session": "bbbbbbbb", "to": "Solo"}, names, homes)
check("a name only sessions use can be renamed, with no leftover rule", s.regroup({"move": "Solo", "to": "Duo"}, names, homes) is True
      and s.groups()["sessions"]["bbbbbbbb"] == "Duo" and "Solo" not in s.groups()["as"])
s.regroup({"session": "bbbbbbbb", "to": ""}, names, homes)
for bad in ({"move": "Home folder", "to": "x"}, {"move": "nope", "to": "x"}, {"move": "PC", "to": "Other"}, {"move": "PC", "to": "a\nb"},
            {"move": "PC", "to": "x" * 49}, {"session": "cccccccc", "to": "PC"}, {"separate": "nope"}, {"x": 1}):
    check("refused: " + ascii(bad)[:40], s.regroup(bad, names, homes) is not True)
for undo in ({"separate": "old"}, {"separate": "new"}, {"session": "aaaaaaaa", "to": ""}):
    s.regroup(undo, names, homes)
check("undoing every rule gives the rows back", rows() == plain)
check("grouping never touches the saved totals", open(usage, "rb").read() == before)
s.by_project = False; s.transcripts = real_transcripts
s.fresh_from[:] = [None, None]
open(usage, "w").write(j2.dumps({d: dict(v, t=0, p={"keepme": 1}) for d, v in s.update().items()})); s.fresh_from[:] = [None, None]
check("a reader without projects erases none", all(v.get("p") == {"keepme": 1} for v in s.update().values()))

print("failures:", fails)
sys.exit(bool(fails))
