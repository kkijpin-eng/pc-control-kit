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
print("failures:", fails)
sys.exit(bool(fails))
