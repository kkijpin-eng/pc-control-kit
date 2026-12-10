#!/usr/bin/env python3
"""Runs on a laptop or other extra computer: sends its daily Claude Code token counts to the main PC.

    report.py pair    asks for the code shown on the main PC
    report.py         counts and sends (a timer runs this)

Sends dates, counts, model names, project folder names and shortened session ids. No prompts, code or file names."""
import json
import os
import socket
import sys
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stats

stats.by_project = True

CONFIG = os.path.join(os.path.expanduser("~"), ".config", "pc-control", "aux.json")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # the token must never follow a redirect
        return None


def send(url, body, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    request = urllib.request.Request(url, json.dumps(body).encode(), headers, method="POST")
    with urllib.request.build_opener(NoRedirect).open(request, timeout=20) as answer:
        return json.load(answer)


def address(text):
    """https://machine.tailnet.ts.net, and nothing else: the connection stays inside Tailscale."""
    host = text.strip().lower().split("//")[-1].strip("/.")
    parts = host.split(".")
    if not host.isascii() or len(parts) < 3 or not host.endswith(".ts.net") or not all(p.replace("-", "").isalnum() for p in parts):
        raise ValueError("The address must be your main PC's Tailscale name, ending in .ts.net")
    return "https://" + host


def pair(main_pc):
    url = address(main_pc)
    name = socket.gethostname()[:24]
    code = input("Code shown on the main PC: ").strip()
    token = send(url + "/api/device/pair", {"code": code, "name": name})["token"]
    os.makedirs(os.path.dirname(CONFIG), mode=0o700, exist_ok=True)
    with os.fdopen(os.open(CONFIG, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump({"url": url, "token": token}, f)
    os.chmod(CONFIG, 0o600)
    print("Paired as", name)


def fit(days):
    """Stay inside what the main PC accepts, even after a very heavy day."""
    out = {}
    for when, day in days.items():
        day = dict(day, s=day["s"][:300])
        day.pop("hs", None)  # only used on the PC that has the sessions
        if "p" in day:
            day["p"] = dict(sorted(day["p"].items(), key=lambda p: -p[1])[:50])
        out[when] = day
    return out


def report():
    with open(CONFIG) as f:
        config = json.load(f)
    days = dict(sorted(stats.update().items())[-40:])  # the main PC keeps older days itself
    send(config["url"] + "/api/device/usage", {"days": fit(days)}, config["token"])
    print("Sent {} days".format(len(days)))


if __name__ == "__main__":
    try:
        if sys.argv[1:2] == ["pair"] and len(sys.argv) == 3:
            pair(sys.argv[2])
        elif len(sys.argv) == 1:
            report()
        else:
            sys.exit(__doc__)
    except urllib.error.HTTPError as e:
        sys.exit("The main PC refused ({}). A code works once and for ten minutes.".format(e.code))
    except (OSError, ValueError, KeyError) as e:
        sys.exit("Not sent: {}".format(e))
