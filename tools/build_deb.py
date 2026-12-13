#!/usr/bin/env python3
"""Build the PC package, pc-control.deb.

    python3 tools/build_deb.py OUTDIR      writes OUTDIR/pc-control.deb

It is used by tools/build_release.py (for a release) and by setup.sh (for the checkout you are on). The package owns
every file it installs and has no conffiles, so an update always replaces them. Building twice from the same files gives
the same bytes: every file is given its mode and the time SOURCE_DATE_EPOCH names, in a fresh folder, in a fixed order.
SOURCE_DATE_EPOCH is taken from the environment, else from the commit being built (git), else a fixed day.

Why a package: the PC's root-owned files (the services, the permission rule, the login and sleep files) change from one
release to the next, and dpkg replaces each of them whole, removes the ones a release drops, and removes it all cleanly."""
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")

MAINTAINER = "kkijpin-eng <kkijpin-eng@users.noreply.github.com>"
DEPENDS = "python3, python3-dbus, python3-pam, python3-cryptography, ethtool, curl"
FALLBACK_EPOCH = 1735689600  # 2025-01-01, when there is no git and no SOURCE_DATE_EPOCH

PROGRAM = ("panel launcher blackout pc-login projects stats devices session_wrap claude_sessions display masking "
           "models plan procs transcripts release updater updatestate").split()
SCRIPTS = ("tell-router review session claude-code").split()
UNITS = ["pc-state.service", "pc-login.service", "pc-panel.service", "pc-control-update-check.service",
         "pc-control-update.service", "pc-control-update-auto.service", "pc-control-update-mode-auto.service",
         "pc-control-update-mode-tap.service", "pc-control-update.timer"]


def files_of(root):
    """[(path in the package, source file, mode)]: every file that is installed, and nothing else."""
    files = root + "/files"
    plan = []
    for name in PROGRAM:
        plan.append(("opt/pc-control/%s.py" % name, "%s/%s.py" % (files, name), 0o644))
    for name in ("login.html", "login.css", "login.js", "models.json", "release.json", "release-keys.pub"):
        plan.append(("opt/pc-control/" + name, "%s/%s" % (files, name), 0o644))
    plan.append(("opt/pc-control/VERSION", root + "/VERSION", 0o644))
    for name in SCRIPTS:
        plan.append(("opt/pc-control/%s.sh" % name, "%s/%s.sh" % (files, name), 0o755))
    plan.append(("opt/pc-control/package.sh", files + "/package.sh", 0o755))
    for name in UNITS:
        plan.append(("usr/lib/systemd/system/" + name, "%s/%s" % (files, name), 0o644))
    plan += [
        ("usr/lib/systemd/system-sleep/pc-control", files + "/sleep-hook.sh", 0o755),
        ("usr/lib/systemd/sleep.conf.d/50-pc-control.conf", files + "/50-pc-control-sleep.conf", 0o644),
        ("etc/polkit-1/rules.d/49-pc-control.rules", files + "/49-pc-control.rules", 0o644),
        ("etc/pam.d/pc-login", files + "/pc-login.pam", 0o644),
        ("etc/xdg/autostart/pc-control-launcher.desktop", files + "/pc-control-launcher.desktop", 0o644),
        ("etc/xdg/autostart/pc-control-blackout.desktop", files + "/pc-control-blackout.desktop", 0o644),
    ]
    return plan


def read_version(root):
    with open(root + "/VERSION", encoding="ascii") as f:
        version = f.read().strip()
    if not re.fullmatch(r"v[0-9]{1,6}(\.[0-9]{1,6}){0,2}", version, re.ASCII):
        sys.exit("VERSION should look like v1.2, not " + repr(version))
    return version


def source_date_epoch(root):
    if os.environ.get("SOURCE_DATE_EPOCH"):
        if not re.fullmatch(r"[0-9]{1,11}", os.environ["SOURCE_DATE_EPOCH"]):
            sys.exit("SOURCE_DATE_EPOCH is not a number of seconds")
        return int(os.environ["SOURCE_DATE_EPOCH"])
    try:
        done = subprocess.run(["git", "-C", root, "log", "-1", "--format=%ct"], capture_output=True, text=True,
                              timeout=20,
                              env={**os.environ, "GIT_CEILING_DIRECTORIES": os.path.dirname(os.path.abspath(root))})
        if done.returncode == 0 and re.fullmatch(r"[0-9]{1,11}", done.stdout.strip()):
            return int(done.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        pass
    return FALLBACK_EPOCH


def control(version, size):
    return "\n".join([
        "Package: pc-control",
        "Version: " + version[1:],
        "Architecture: all",
        "Maintainer: " + MAINTAINER,
        "Installed-Size: %d" % size,
        "Depends: " + DEPENDS,
        "Section: admin",
        "Priority: optional",
        "Homepage: https://github.com/kkijpin-eng/pc-control-kit",
        "Description: control a PC from a phone: wake, power, Claude Code and stats",
        " The PC's side of PC Control: the panel the phone talks to over Tailscale, the program that logs the",
        " desktop in, and the services and permissions they need.",
        ""])


def build(outdir, root=ROOT):
    """OUTDIR/pc-control.deb, built from the files under `root`. Returns its path."""
    root = os.path.abspath(root)
    version, epoch = read_version(root), source_date_epoch(root)
    os.umask(0o022)
    out = os.path.abspath(outdir)
    os.makedirs(out, exist_ok=True)
    stage = tempfile.mkdtemp(prefix="pc-control-deb-")
    try:
        folders, total = set(), 0
        for dest, source, mode in sorted(files_of(root)):
            target = os.path.join(stage, dest)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.copyfile(source, target)
            os.chmod(target, mode)
            total += -(-os.path.getsize(target) // 1024)
            folder = os.path.dirname(dest)
            while folder:
                folders.add(folder)
                folder = os.path.dirname(folder)
        debian = os.path.join(stage, "DEBIAN")
        os.makedirs(debian)
        for name in ("postinst", "prerm", "postrm"):
            shutil.copyfile("%s/files/debian/%s" % (root, name), os.path.join(debian, name))
            os.chmod(os.path.join(debian, name), 0o755)
        with open(os.path.join(debian, "control"), "w", encoding="ascii") as f:
            f.write(control(version, total))
        os.chmod(os.path.join(debian, "control"), 0o644)
        for folder in sorted(folders) + ["DEBIAN", "."]:
            os.chmod(os.path.join(stage, folder), 0o755)
        for base, dirs, names in os.walk(stage):
            for name in dirs + names:
                os.utime(os.path.join(base, name), (epoch, epoch), follow_symlinks=False)
        os.utime(stage, (epoch, epoch))
        deb = os.path.join(out, "pc-control.deb")
        if os.path.exists(deb):
            os.remove(deb)
        subprocess.run(["dpkg-deb", "--root-owner-group", "-Zxz", "--build", stage, deb], check=True,
                       stdout=subprocess.DEVNULL, env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                                                       "SOURCE_DATE_EPOCH": str(epoch), "LC_ALL": "C"})
        os.utime(deb, (epoch, epoch))
        return deb
    finally:
        shutil.rmtree(stage, ignore_errors=True)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    print(build(sys.argv[1]))
