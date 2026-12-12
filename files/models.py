"""The Claude models the page offers, and how hard each can think. Used by the panel and the launcher.

Everything about each model is in models.json, next to this file, so a new lineup is one change there."""
import json
import os
import re

with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "models.json"), encoding="utf-8") as _f:
    CATALOGUE = json.load(_f)

_all = CATALOGUE["models"]
# The page's name for each -> what Claude Code calls it. Nothing else can reach a command line.
MODELS = {m["key"]: m["id"] for m in _all if not m.get("retired")}
RETIRED = {m["key"]: m["id"] for m in _all if m.get("retired")}  # still named, never started
LABELS = {m["key"]: m["label"] for m in _all}
MAIN = tuple(m["key"] for m in _all if m.get("main") and not m.get("retired"))
PAID = frozenset(m["key"] for m in _all if m.get("paid"))
ADVISORS = tuple(CATALOGUE["advisors"])
EFFORTS = ("low", "medium", "high", "xhigh", "max")
NO_XHIGH = tuple(m["key"] for m in _all if m.get("efforts") == "no-xhigh")  # these stop at High, then Max
NO_EFFORT = tuple(m["key"] for m in _all if m.get("efforts") == "none")  # no effort levels at all
NO_ULTRA = tuple(m["key"] for m in _all if m.get("ultracode") is False)
# Claude Code's own default for each (its model configuration docs). Where they do not say, nothing is passed.
BUILTIN_EFFORT = {m["key"]: m["default_effort"] for m in _all if m.get("default_effort")}

# A model newer than this list, typed in by its full ID. Only lower-case letters, digits and dashes.
MODEL_ID = r"claude-[a-z0-9]+(?:-[a-z0-9]+){1,4}"
_MODEL_ID = re.compile(MODEL_ID)


def model_id(key):
    """What Claude Code is told for a page name or a typed ID. KeyError for anything else."""
    if key in MODELS:
        return MODELS[key]
    if isinstance(key, str) and _MODEL_ID.fullmatch(key) and key not in RETIRED.values():
        return key
    raise KeyError(key)


def options_pattern(between):
    """Matches model, advisor, remote, effort and ultracode, with `between` separating them.
    The last two are optional; without effort Claude Code uses your own settings."""
    one_of = "|".join
    # a typed ID, unless it is one this list has retired
    typed = "(?!(?:{}){})".format(one_of(map(re.escape, RETIRED.values())), re.escape(between)) + MODEL_ID if RETIRED else MODEL_ID
    return "{0}({1}|{4}){0}({2}){0}(on|off)(?:{0}(default|{3})(?:{0}(ultracode))?)?".format(
        between, one_of(MODELS), one_of(ADVISORS), one_of(EFFORTS), typed)


def effort_for(model, effort):
    """The level to ask for, or None where there is nothing to say. "default" is said outright,
    so that what the page marks as "(default)" is true whatever your saved settings are."""
    if model in NO_EFFORT:
        return None
    level = BUILTIN_EFFORT.get(model) if effort == "default" else effort
    if level == "xhigh" and model in NO_XHIGH:
        return "high"
    return level if level in EFFORTS else None


def has_ultracode(model, effort=None):
    """Ultracode works at any effort level, on every model but the few Claude Code leaves it off.
    A model typed in by ID gets it: Claude Code itself says if it cannot."""
    return model not in NO_ULTRA and model not in NO_EFFORT


def pretty(model):
    """claude-sonnet-5-5 -> Sonnet 5.5; anything unexpected is shown as it is."""
    key = short(model)
    if key:
        return LABELS[key]
    m = re.fullmatch(r"claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?:-\d{8})?(?:\[1m\])?", str(model))
    if m:
        return m[1].title() + " " + m[2] + ("." + m[3] if m[3] else "")
    return str(model)[:24]


def short(model):
    """The page's name for a model id or alias, retired ones too, or None."""
    if not isinstance(model, str):
        return None
    bare = re.sub(r"(-\d{8})?(\[1m\])?$", "", model)
    return next((key for key, full in {**MODELS, **RETIRED}.items() if bare in (key, full)), None)


def for_page():
    """The list as the page needs it: names, what each can do, nothing about how it is started."""
    return {"models": [{k: m[k] for k in ("key", "label", "main", "paid", "efforts", "ultracode", "default_effort", "retired") if k in m}
                       for m in _all],
            "advisors": list(ADVISORS)}
