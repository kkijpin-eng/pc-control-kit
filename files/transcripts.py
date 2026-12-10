"""What Claude Code has written down about a session: its title, its replies, and what it is doing.

A transcript is one JSON entry a line and only grows, so what was read before is not read again."""
import glob
import json
import os
import re
import time
from datetime import datetime

from masking import mask

HOME = os.path.expanduser("~")
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
TITLE_KEYS = {"custom-title": "customTitle", "ai-title": "aiTitle"}  # best first
TAIL = 262144  # how much of the end of a transcript is looked at


# ---- where it is ---------------------------------------------------------

LOOK_AGAIN = 60  # seconds: a conversation resumed in another folder moves to a new file
paths = {}  # session id -> (transcript path, when it was looked up)


def is_session_id(value):
    return isinstance(value, str) and bool(UUID.fullmatch(value))


def transcript_path(session_id):
    """A session's transcript, the newest if there are several, or None."""
    if not is_session_id(session_id):
        return None
    path, looked = paths.get(session_id, (None, 0))
    if path and time.monotonic() - looked < LOOK_AGAIN and os.path.exists(path):
        return path
    found = glob.glob(os.path.join(HOME, ".claude", "projects", "*", session_id + ".jsonl"))
    if not found:
        paths.pop(session_id, None)
        return None
    path = max(found, key=lambda p: os.path.getmtime(p) if os.path.exists(p) else 0)
    paths[session_id] = (path, time.monotonic())
    return path


def agent_files(session_id, ending):
    """Files Claude Code keeps about this session's agents, by how their names end."""
    if not is_session_id(session_id):
        return []
    path = transcript_path(session_id)
    if path:
        folders = [os.path.join(os.path.dirname(path), session_id, "subagents")]
    else:
        folders = glob.glob(os.path.join(HOME, ".claude", "projects", "*", session_id, "subagents"))
    return [os.path.join(where, name) for folder in folders
            for where, _, names in os.walk(folder) for name in names if name.endswith(ending)]


# ---- titles and the newest reply -----------------------------------------

titles = {}  # transcript path -> (bytes already read, {entry type: title, "reply": ...})


def parse_reply(line):
    """(model, advisor, when, effort) of one reply, or None."""
    try:
        entry = json.loads(line)
        if entry["type"] != "assistant":
            return None
        when = datetime.fromisoformat(entry["timestamp"].replace("Z", "+00:00")).timestamp()
        return str(entry["message"]["model"]), entry.get("advisorModel"), when, entry.get("effort")
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


def read_titles(path, start):
    """(newest titles and reply from byte `start` on, offset after the last whole line)."""
    found, end, reply = {}, start, None
    with open(path, "rb") as f:
        f.seek(start)
        for line in f:
            if not line.endswith(b"\n"):
                break  # still being written; read it next time
            end += len(line)
            if (b'"type":"assistant"' in line and b'"isSidechain":true' not in line
                    and b'"model":"<synthetic>"' not in line):
                reply = line
            if b'-title"' not in line:
                continue
            try:
                entry = json.loads(line)
                kind = entry["type"]
                value = entry[TITLE_KEYS[kind]]
            except (ValueError, KeyError, TypeError):
                continue
            if isinstance(value, str) and value.strip():
                found[kind] = value.strip()
    reply = parse_reply(reply or b"null")
    if reply:
        found["reply"] = reply
    return found, end


def transcript(session_id):
    """{titles..., reply} from a session's transcript, reading only what is new."""
    path = transcript_path(session_id)
    if not path:
        return {}
    try:
        size = os.stat(path).st_size
        end, known = titles.get(path, (None, {}))
        if end is None:
            # First look: the end of the file is usually enough.
            known, end = read_titles(path, max(0, size - TAIL))
            if "reply" not in known or not any(kind in known for kind in TITLE_KEYS):
                known, end = read_titles(path, 0)
        elif size != end:
            new, end = read_titles(path, end if size > end else 0)
            known = {**known, **new}
    except OSError:
        paths.pop(session_id, None)
        return {}
    titles[path] = (end, known)
    return known


def title(session_id):
    """The session's title as Claude Code shows it, or None if it has none yet."""
    found = transcript(session_id)
    return next((found[kind] for kind in TITLE_KEYS if kind in found), None)


# ---- what it is doing ----------------------------------------------------

def recent(path, size=TAIL):
    """The last entries of a transcript, newest first."""
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.fstat(f.fileno()).st_size - size))
            lines = f.read().split(b"\n")
    except OSError:
        return
    for line in reversed(lines):
        entry = as_entry(line)
        if entry:
            yield entry


def as_entry(line):
    try:
        entry = json.loads(line)
    except ValueError:
        return None
    return entry if isinstance(entry, dict) and entry.get("type") in ("assistant", "user") else None


def blocks(entry):
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def phrase(tool, given):
    """One tool call in a few words."""
    if given.get("description"):
        return mask(given["description"])
    if tool in ("Read", "Edit", "Write", "NotebookEdit"):
        verb = "Reading " if tool == "Read" else "Editing "
        return verb + mask(os.path.basename(str(given.get("file_path") or "a file")))
    if tool in ("Grep", "Glob"):
        return "Searching files"
    if tool == "WebSearch":
        return "Searching the web: " + mask(given.get("query", ""))
    if tool == "WebFetch":
        return "Reading a web page"
    return "Using " + str(tool).split("__")[-1][:40]


def doing(path):
    """One line on what the writer of this transcript is up to."""
    for entry in recent(path):
        try:
            if entry["type"] == "user":
                return "Thinking"
            last = blocks(entry)[-1]
            if last["type"] == "tool_use":
                return phrase(last["name"], last.get("input") or {})
            return "Writing" if last["type"] == "text" else "Thinking"
        except (KeyError, IndexError, TypeError, AttributeError):
            continue
    return "Starting"


def now_doing(session_id):
    path = transcript_path(session_id)
    return doing(path) if path else None


# ---- what its commands are for -------------------------------------------

MOST_LOGS, MOST_COMMANDS = 500, 500  # kept in memory
described = {}  # log -> (bytes already read, {command: Claude's description of it})


def descriptions(path):
    """{command: what Claude said it is for} from one log, reading only what is new."""
    try:
        size = os.stat(path).st_size
        end, known = described.get(path, (None, {}))
        if size == end:
            return known
        if end is None or size < end:
            end, known = max(0, size - 4 * TAIL), {}
        known = dict(known)
        with open(path, "rb") as f:
            f.seek(end)
            for line in f:
                if not line.endswith(b"\n"):
                    break
                end += len(line)
                for block in blocks(as_entry(line) or {}) if b'"tool_use"' in line else ():
                    given = block.get("input")
                    if block.get("type") == "tool_use" and isinstance(given, dict) and given.get("description"):
                        known[str(given.get("command")).strip()] = given["description"]
    except OSError:
        return {}
    for command in list(known)[:-MOST_COMMANDS]:
        del known[command]
    for oldest in list(described)[:max(0, len(described) - MOST_LOGS)]:
        described.pop(oldest, None)
    described[path] = (end, known)
    return known
