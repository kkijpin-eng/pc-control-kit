"""The Claude models the page offers, and how hard each can think. Used by the panel and the launcher."""
import re

# The page's name for each -> what Claude Code calls it. Nothing else can reach a command line.
MODELS = {"sonnet": "claude-sonnet-5-5", "opus": "claude-opus-5-5",
          "haiku": "claude-haiku-5-5", "fable": "claude-fable-5-2",
          # under "More models" on the page
          "opus-5": "claude-opus-5", "opus-4-8": "claude-opus-4-8", "opus-4-7": "claude-opus-4-7",
          "opus-4-6": "claude-opus-4-6", "opusplan": "opusplan", "sonnet-5": "claude-sonnet-5",
          "sonnet-4-6": "claude-sonnet-4-6", "haiku-4-5": "claude-haiku-4-5",
          "fable-5-1": "claude-fable-5-1", "fable-5": "claude-fable-5"}
ADVISORS = ("off", "opus", "fable", "sonnet")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
NO_XHIGH = ("opus-4-6", "sonnet-4-6")  # these stop at High, then Max
NO_EFFORT = ("haiku-4-5",)  # has no effort levels at all

# Claude Code's own default for each of these models (its model configuration docs).
# Where the docs do not say (older Fable), nothing is marked and nothing is passed.
BUILTIN_EFFORT = {**dict.fromkeys(("haiku", "sonnet", "opus", "fable", "opusplan"), "medium"),
                  **dict.fromkeys(("opus-5", "sonnet-5", "opus-4-8", "opus-4-6", "sonnet-4-6"), "high"),
                  "opus-4-7": "xhigh"}


def options_pattern(between):
    """Matches model, advisor, remote, effort and ultracode, with `between` separating them.
    The last two are optional; without effort Claude Code uses your own settings."""
    one_of = "|".join
    return "{0}({1}){0}({2}){0}(on|off)(?:{0}(default|{3})(?:{0}(ultracode))?)?".format(
        between, one_of(MODELS), one_of(ADVISORS), one_of(EFFORTS))


def effort_for(model, effort):
    """The level to ask for, or None where there is nothing to say. "default" is said outright,
    so that what the page marks as "(default)" is true whatever your saved settings are."""
    if model in NO_EFFORT:
        return None
    level = BUILTIN_EFFORT.get(model) if effort == "default" else effort
    if level == "xhigh" and model in NO_XHIGH:
        return "high"
    return level if level in EFFORTS else None


def has_ultracode(model, effort):
    """Ultracode needs Extra effort, so a model that stops at High cannot have it."""
    return model not in NO_EFFORT and not (effort == "xhigh" and model in NO_XHIGH)


def pretty(model):
    """claude-sonnet-5-5 -> Sonnet 5.5; anything unexpected is shown as it is."""
    m = re.fullmatch(r"claude-([a-z]+)-(\d)(?:-(\d{1,2}))?(?:-\d{8})?(?:\[1m\])?", model)
    if m:
        return m[1].title() + " " + m[2] + ("." + m[3] if m[3] else "")
    if model == "opusplan":
        return "Opus Plan"
    return model.title() if model in MODELS else model[:24]


def short(model):
    """The page's name for a model id or alias, or None."""
    if not isinstance(model, str):
        return None
    bare = re.sub(r"(-\d{8})?(\[1m\])?$", "", model)
    return next((key for key, full in MODELS.items() if bare in (key, full)), None)
