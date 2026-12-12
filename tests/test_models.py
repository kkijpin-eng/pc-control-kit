"""Run:  python3 -B -u tests/test_models.py
The one list of models, as the PC reads it, and what happens when the lineup changes."""
import copy, importlib, json, os, re, sys

files = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "files")
sys.path.insert(0, files)
import models as m

fails = 0
def check(name, ok):
    global fails
    print(("ok  " if ok else "FAIL") + " " + name)
    fails += not ok

raw = json.load(open(os.path.join(files, "models.json")))
keys = [x["key"] for x in raw["models"]]
check("every model has a key, an ID and a name", all({"key", "id", "label"} <= set(x) for x in raw["models"]))
check("no key or ID twice", len(set(keys)) == len(keys) and len({x["id"] for x in raw["models"]}) == len(keys))
check("keys stay short and plain: they go into a path", all(re.fullmatch("[a-z0-9-]{1,20}", k) for k in keys))
check("only the listed fields", all(set(x) <= {"key", "id", "label", "main", "paid", "efforts", "ultracode", "default_effort", "retired"} for x in raw["models"]))
check("effort kinds are known", all(x.get("efforts", "all") in ("all", "no-xhigh", "none") for x in raw["models"]))
check("defaults are real levels", all(x["default_effort"] in m.EFFORTS for x in raw["models"] if "default_effort" in x))
check("four main models", m.MAIN == ("haiku", "sonnet", "opus", "fable"))
check("Fable is the paid one", m.PAID == {"fable", "fable-5-1", "fable-5"})
check("every advisor but off is a model", all(a == "off" or a in m.MODELS for a in m.ADVISORS))
check("the same as before: names to IDs", m.MODELS["sonnet"] == "claude-sonnet-5-5" and m.MODELS["opusplan"] == "opusplan")
check("the same as before: no Extra on 4.6", set(m.NO_XHIGH) == {"opus-4-6", "sonnet-4-6"} and m.NO_EFFORT == ("haiku-4-5",))
check("the same as before: Claude Code's own levels", m.BUILTIN_EFFORT["opus-4-7"] == "xhigh" and m.BUILTIN_EFFORT["opusplan"] == "medium"
      and "fable-5" not in m.BUILTIN_EFFORT)

# Ultracode is a switch beside the level, on all but the models Claude Code leaves it off
check("ultracode at any level", all(m.has_ultracode("opus", e) for e in m.EFFORTS + ("default",)))
check("not on 4.6 or Haiku 4.5", not any(m.has_ultracode(k) for k in ("opus-4-6", "sonnet-4-6", "haiku-4-5")))

# a model newer than this list, typed in by ID
pat = re.compile(m.options_pattern("/"))
check("a typed ID is taken", pat.fullmatch("/claude-opus-6/off/on/high/ultracode") is not None and m.model_id("claude-opus-6") == "claude-opus-6")
check("its name is worked out", m.pretty("claude-opus-6-1") == "Opus 6.1" and m.pretty("claude-opus-12") == "Opus 12")
for bad in ("claude-", "claude-opus", "opus-6", "claude-Opus-6", "claude-opus-6;ls", "claude-opus-6 x", "claude-a-b-c-d-e-f",
            "claude-opus-6[1m]", "--model", "claude-opus-6\n"):
    check("refused: " + repr(bad), pat.fullmatch("/" + bad + "/off/on") is None)
    try:
        m.model_id(bad); check("no ID for " + repr(bad), False)
    except KeyError:
        pass
check("known names and IDs are named", m.short("claude-sonnet-5-5-20261001") == "sonnet" and m.pretty("claude-sonnet-5-5[1m]") == "Sonnet 5.5")
check("a model never heard of is shown as it is", m.short("gpt-9") is None and m.pretty("gpt-9") == "gpt-9")

def refused(f, k):
    try:
        f(k)
    except KeyError:
        return True
    return False


# a retired model: still named on a session that runs on it, never started
saved = open(os.path.join(files, "models.json")).read()
newer = copy.deepcopy(raw)
for x in newer["models"]:
    if x["key"] == "opus-4-6":
        x["retired"] = True
try:
    open(os.path.join(files, "models.json"), "w").write(json.dumps(newer))
    r = importlib.reload(m)
    check("retired: not offered", "opus-4-6" not in r.MODELS and "opus-4-6" in r.RETIRED)
    check("retired: still named", r.short("claude-opus-4-6") == "opus-4-6" and r.pretty("claude-opus-4-6") == "Opus 4.6")
    pat_ = re.compile(r.options_pattern("/"))
    check("retired: cannot be started by key or by ID", pat_.fullmatch("/opus-4-6/off/on") is None
          and pat_.fullmatch("/claude-opus-4-6/off/on") is None and pat_.fullmatch("/claude-opus-4-61/off/on") is not None
          and refused(r.model_id, "opus-4-6") and refused(r.model_id, "claude-opus-4-6"))
finally:
    open(os.path.join(files, "models.json"), "w").write(saved)
    importlib.reload(m)

print("failures:", fails)
sys.exit(1 if fails else 0)
