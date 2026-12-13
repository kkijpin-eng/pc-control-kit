#!/usr/bin/env python3
"""Build every file of a release, and the manifest that lists them. The manifest is signed in a separate step (sign.py).

    python3 tools/build_release.py OUTDIR       OUTDIR must not hold anything yet

CHANGELOG.md must say when this version came out (a date such as 2026-12-12): the notes in the release carry that line and
the page shows it. A line like "Not released yet" stops the build. The tests build with --allow-undated; nothing else does.

The files are the ones files/release.py lists as ASSETS, plus `manifest`. Building again from the same commit gives the
same bytes, so CI builds twice and compares. The release date in the manifest is the day of SOURCE_DATE_EPOCH (the
commit's time), not today's."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
sys.path.insert(0, os.path.join(ROOT, "files"))
sys.path.insert(0, HERE)
import build_deb  # noqa: E402
import changelog  # noqa: E402
import release  # noqa: E402

# release asset name -> where it comes from in the repository
COPIES = {
    "pc-wake.init": "router/pc-wake.init",
    "pc-wake-update": "router/pc-wake-update",
    "report.py": "files/report.py",
    "stats.py": "files/stats.py",
    "release.py": "files/release.py",
    "release.json": "files/release.json",
    "release-keys.pub": "files/release-keys.pub",
}


def build(outdir, allow_undated=False):
    root = os.path.abspath(ROOT)
    if os.path.exists(outdir) and os.listdir(outdir):
        sys.exit(outdir + " is not empty")
    for source in COPIES.values():
        if not os.path.isfile(os.path.join(root, source)):
            sys.exit(source + " is missing, so there is no release to build yet")
    epoch = build_deb.source_date_epoch(root)
    version = changelog.version()
    entry = changelog.notes()[0]
    if entry["v"] != version:
        sys.exit("The top version in CHANGELOG.md is %s, but VERSION says %s" % (entry["v"], version))
    if not allow_undated and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", entry["when"]):
        sys.exit("CHANGELOG.md says %r under %s. Change it to the date of the release, such as %s, before it is built."
                 % (entry["when"], version, time.strftime("%Y-%m-%d", time.gmtime(epoch))))
    os.makedirs(outdir, exist_ok=True)
    assets = {}

    def add(name, data):
        if len(data) > release.ASSETS[name]:
            sys.exit("%s is %d bytes, more than the %d that an install will download" % (name, len(data), release.ASSETS[name]))
        with open(os.path.join(outdir, name), "wb") as f:
            f.write(data)
        os.chmod(os.path.join(outdir, name), 0o644)
        os.utime(os.path.join(outdir, name), (epoch, epoch))
        assets[name] = hashlib.sha256(data).hexdigest()

    for name, source in COPIES.items():
        with open(os.path.join(root, source), "rb") as f:
            add(name, f.read())
    release.parse_keys(open(os.path.join(outdir, "release-keys.pub"), "rb").read())
    release.load_config(os.path.join(outdir, "release.json"))
    program = subprocess.run([sys.executable, "-I", "-B", os.path.join(root, "router", "build.py")], check=True,
                             capture_output=True, env={"LC_ALL": "C", "TZ": "UTC", "PATH": os.environ.get("PATH", "")})
    add("pc-wake.lua", program.stdout)
    add("notes.json", (json.dumps(entry, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii"))
    deb_folder = os.path.join(outdir, ".deb")
    with open(build_deb.build(deb_folder, root), "rb") as f:
        add("pc-control.deb", f.read())
    shutil.rmtree(deb_folder)

    lines = ["pc-control " + version, "released " + time.strftime("%Y-%m-%d", time.gmtime(epoch))]
    lines += ["%s  %s" % (assets[name], name) for name in sorted(assets)]
    manifest = ("\n".join(lines) + "\n").encode("ascii")
    release.parse_manifest(manifest)  # what is built is what a verifier accepts
    add_manifest = os.path.join(outdir, "manifest")
    with open(add_manifest, "wb") as f:
        f.write(manifest)
    os.chmod(add_manifest, 0o644)
    os.utime(add_manifest, (epoch, epoch))
    return manifest.decode()


if __name__ == "__main__":
    given = sys.argv[1:]
    flag = given.count("--allow-undated")
    args = [a for a in given if a != "--allow-undated"]
    if len(args) != 1 or flag > 1:
        sys.exit(__doc__)
    print(build(args[0], allow_undated=bool(flag)), end="")
