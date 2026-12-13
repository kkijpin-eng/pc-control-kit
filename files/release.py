#!/usr/bin/env python3
"""What every part of pc-control that installs a release uses to decide whether to trust it.

A release is a `manifest` (the version, a date, and the sha256 of every file in it) and `manifest.sig`, a signature of
the manifest's exact bytes made with a key in release-keys.pub. Nothing is unpacked or run before the signature checks
out and the file's sha256 matches the signed manifest.

    python3 release.py verify MANIFEST SIG KEYS     check the signature and print the version
    python3 release.py check DIR KEYS               check a built release folder: signature, and every file in it

The code is the same on the PC, on the extra computers and in CI: only python3 is needed, plus python3-cryptography or,
failing that, OpenSSL 3. If neither can check a signature, nothing is ever accepted."""
import base64
import hashlib
import http.client
import json
import os
import re
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import namedtuple

# The files of a release, and the most that may be downloaded for each. Nothing else is accepted in a manifest.
ASSETS = {
    "notes.json": 64 * 1024,
    "pc-control.deb": 8 * 1024 * 1024,
    "pc-wake-update": 256 * 1024,
    "pc-wake.init": 16 * 1024,
    "pc-wake.lua": 1024 * 1024,
    "release-keys.pub": 4 * 1024,
    "release.json": 4 * 1024,
    "release.py": 256 * 1024,
    "report.py": 256 * 1024,
    "stats.py": 512 * 1024,
}
MANIFEST_MAX, SIG_MAX, KEYS_MAX = 16 * 1024, 1024, 4 * 1024
MANIFEST_LINES = 20
MOST_KEYS = 3
VERSION = re.compile(r"v[0-9]{1,6}(\.[0-9]{1,6}){0,2}", re.ASCII)
DATE = re.compile(r"[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])", re.ASCII)
HEADER = re.compile(r"pc-control (v[0-9]{1,6}(\.[0-9]{1,6}){0,2})", re.ASCII)
HASHED = re.compile(r"([0-9a-f]{64})  ([A-Za-z0-9._-]+)", re.ASCII)
COMMENT = "untrusted comment:"

Manifest = namedtuple("Manifest", "version date hashes")  # "v1.2", "2026-12-12", {name: sha256 hex}
Key = namedtuple("Key", "keynum pub")  # 8 bytes, 32 bytes


class ReleaseError(Exception):
    """A release or a download that is refused. `soft` means it may be fine later (the network, a release that is
    still being published): say "try again later", not "failed"."""

    def __init__(self, message, soft=False):
        super().__init__(message)
        self.soft = soft


# ---------------------------------------------------------------- versions

def parse_version(text):
    """(1, 2) for "v1.2". Only plain ASCII digits: v1, v1.2 or v1.2.3."""
    if not isinstance(text, str) or not VERSION.fullmatch(text):
        raise ReleaseError("Not a version: " + repr(text)[:40])
    return tuple(int(part) for part in text[1:].split("."))


def compare(a, b):
    """-1, 0 or 1. Part by part, so v1.2 < v1.2.1 < v1.3; a missing part counts as less than any part (v1.2 < v1.2.0)."""
    a, b = parse_version(a), parse_version(b)
    return (a > b) - (a < b)


def is_newer(candidate, installed):
    return compare(candidate, installed) > 0


# ---------------------------------------------------------------- the manifest

def parse_manifest(data):
    """A manifest, from its bytes. Strict: ASCII, one line per known file, nothing unknown or repeated."""
    if not isinstance(data, bytes) or len(data) > MANIFEST_MAX:
        raise ReleaseError("The manifest is the wrong size")
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        raise ReleaseError("The manifest has characters it should not have")
    if "\r" in text or "\0" in text or not text.endswith("\n"):
        raise ReleaseError("The manifest is not in the expected form")
    lines = text[:-1].split("\n")
    if len(lines) > MANIFEST_LINES or len(lines) < 2:
        raise ReleaseError("The manifest has the wrong number of lines")
    head = HEADER.fullmatch(lines[0])
    if not head:
        raise ReleaseError("The manifest does not start with a version")
    if not lines[1].startswith("released ") or not DATE.fullmatch(lines[1][9:]):
        raise ReleaseError("The manifest has no release date")
    hashes = {}
    for line in lines[2:]:
        found = HASHED.fullmatch(line)
        if not found:
            raise ReleaseError("The manifest has a line it should not have")
        digest, name = found.groups()
        if name not in ASSETS:
            raise ReleaseError("The manifest names a file this version does not know: " + name)
        if name in hashes:
            raise ReleaseError("The manifest names a file twice: " + name)
        hashes[name] = digest
    missing = sorted(set(ASSETS) - set(hashes))
    if missing:
        raise ReleaseError("The manifest is missing " + ", ".join(missing))
    return Manifest(head.group(1), lines[1][9:], hashes)


# ---------------------------------------------------------------- keys and signatures

def _ascii_lines(data, most):
    if not isinstance(data, bytes) or not 0 < len(data) <= most:
        raise ReleaseError("The file is the wrong size")
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError:
        raise ReleaseError("The file has characters it should not have")
    # only printable ASCII and newlines (as the router's `plain`): a tab, an escape or a DEL is refused wherever it is
    if not text.endswith("\n") or any(not (" " <= c <= "~" or c == "\n") for c in text):
        raise ReleaseError("The file is not in the expected form")
    return text[:-1].split("\n")


def _decode(line, size, what):
    try:
        raw = base64.b64decode(line, validate=True)
    except ValueError:
        raise ReleaseError("The " + what + " is not valid")
    # usign writes 'Ed'. The hashed variant ('ED') and anything longer or shorter are refused.
    if len(raw) != size or raw[:2] != b"Ed" or line != base64.b64encode(raw).decode():
        raise ReleaseError("The " + what + " is not valid")
    return raw


def parse_keys(data):
    """The trusted keys, from release-keys.pub: one to three usign public key files, one after another."""
    lines = _ascii_lines(data, KEYS_MAX)
    if len(lines) % 2 or not 2 <= len(lines) <= 2 * MOST_KEYS:
        raise ReleaseError("The key file should hold one to three keys")
    keys = []
    for comment, line in zip(lines[::2], lines[1::2]):
        if not comment.startswith(COMMENT) or len(comment) > 120:
            raise ReleaseError("The key file is not in the expected form")
        raw = _decode(line, 42, "key")
        keys.append(Key(raw[2:10], raw[10:]))
    if len({k.keynum for k in keys}) != len(keys) or len({k.pub for k in keys}) != len(keys):
        raise ReleaseError("The key file lists a key twice")
    return keys


def split_keys(data):
    """{keynum as hex: that key's own file}, for programs that read one key per file (usign -P DIR)."""
    parse_keys(data)
    lines = data.decode("ascii")[:-1].split("\n")
    out = {}
    for comment, line in zip(lines[::2], lines[1::2]):
        out[base64.b64decode(line)[2:10].hex()] = comment + "\n" + line + "\n"
    return out


def parse_signature(data):
    """(keynum, the 64 byte signature) from a usign or signify signature file."""
    lines = _ascii_lines(data, SIG_MAX)
    if len(lines) != 2 or not lines[0].startswith(COMMENT) or len(lines[0]) > 200:
        raise ReleaseError("The signature is not in the expected form")
    raw = _decode(lines[1], 74, "signature")
    return raw[2:10], raw[10:]


def _verify_cryptography(pub, message, sig):
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    try:
        Ed25519PublicKey.from_public_bytes(pub).verify(sig, message)
    except (InvalidSignature, ValueError):
        return False
    return True


OPENSSL = "/usr/bin/openssl"
SPKI = bytes.fromhex("302a300506032b6570032100")  # what wraps a raw Ed25519 key, so openssl can read it

# A signature made once with a throwaway key, to find out whether this openssl can check Ed25519 at all.
# Before OpenSSL 3, `pkeyutl -rawin` does not exist; a program that always says yes is caught by the changed copies.
SELFTEST_KEY = bytes.fromhex("03a107bff3ce10be1d70dd18e74bc09967e4d6309ba50d5f1ddc8664125531b8")
SELFTEST_MESSAGE = b"pc-control self-test\n"
SELFTEST_SIG = bytes.fromhex("42b7d016ce71b0d50fcb1ed338c430b80377416e6e2708970f9f3c88bbab63da"
                             "617cddee8cdb20dbc1f446d201099a190f4d2da4de6d97d951e65c92fd3bfe04")


def _verify_openssl(pub, message, sig):
    with tempfile.TemporaryDirectory(prefix="pc-verify-") as folder:  # private (0700): nobody else can swap a file
        paths = {}
        for name, content in (("key.der", SPKI + pub), ("message", message), ("sig", sig)):
            paths[name] = os.path.join(folder, name)
            with open(paths[name], "wb") as f:
                f.write(content)
        try:
            done = subprocess.run([OPENSSL, "pkeyutl", "-verify", "-pubin", "-inkey", paths["key.der"], "-keyform",
                                   "DER", "-rawin", "-in", paths["message"], "-sigfile", paths["sig"]],
                                  env={}, stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
        except (OSError, subprocess.SubprocessError):
            raise ReleaseError("openssl could not be run")
    return done.returncode == 0 and b"Signature Verified Successfully" in done.stdout


_openssl_ok = {}


def openssl_works():
    """Whether OPENSSL accepts the good sample and refuses both bad ones."""
    if OPENSSL not in _openssl_ok:
        try:
            _openssl_ok[OPENSSL] = (
                _verify_openssl(SELFTEST_KEY, SELFTEST_MESSAGE, SELFTEST_SIG)
                and not _verify_openssl(SELFTEST_KEY, SELFTEST_MESSAGE + b"x", SELFTEST_SIG)
                and not _verify_openssl(SELFTEST_KEY, SELFTEST_MESSAGE, SELFTEST_SIG[:-1] + bytes([SELFTEST_SIG[-1] ^ 1])))
        except ReleaseError:
            _openssl_ok[OPENSSL] = False
    return _openssl_ok[OPENSSL]


def checker(name=None):
    """The function that checks one Ed25519 signature: python3-cryptography if it is there, else OpenSSL 3.
    `name` ("cryptography" or "openssl") picks one, for tests. With neither, nothing can be verified."""
    if name in (None, "cryptography"):
        try:
            import cryptography.hazmat.primitives.asymmetric.ed25519  # noqa: F401
            return _verify_cryptography
        except Exception:
            if name:
                raise ReleaseError("python3-cryptography is not available")
    if name in (None, "openssl") and openssl_works():
        return _verify_openssl
    raise ReleaseError("This computer cannot check a release's signature: install python3-cryptography")


class BadSignature(ReleaseError):
    pass


def verify(message, signature, keys, backend=None):
    """The Key that signed these exact bytes. `signature` is the signature file's bytes, `keys` from parse_keys.
    Anything else is refused: another key, a changed byte, a signature of another kind."""
    keynum, sig = parse_signature(signature)
    key = next((k for k in keys if k.keynum == keynum), None)
    if key is None:
        raise BadSignature("The release was signed with a key this computer does not trust")
    if not checker(backend)(key.pub, message, sig):
        raise BadSignature("The release's signature does not match")
    return key


def key_change(current, new):
    """The new key file's bytes, if they hold a different, well formed set of keys than `current`; else None.
    Call it only for a release whose manifest has been verified."""
    parse_keys(new)
    return None if new == current else new


def install_file(path, data, mode=0o644):
    """Put `data` at `path` all at once: a power cut leaves the old file or the new, never half."""
    folder = os.path.dirname(os.path.abspath(path))
    handle, temp = tempfile.mkstemp(dir=folder, prefix=".new-")
    try:
        with os.fdopen(handle, "wb") as f:
            f.write(data)
            f.flush()
            os.fchmod(f.fileno(), mode)
            os.fsync(f.fileno())
        os.replace(temp, path)
        fd = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        if os.path.exists(temp):
            os.remove(temp)


# ---------------------------------------------------------------- where releases come from

Config = namedtuple("Config", "repo hosts")
REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,38}/[A-Za-z0-9._-]{1,100}", re.ASCII)
HOST = re.compile(r"\.?[a-z0-9][a-z0-9.-]{0,60}[a-z0-9]", re.ASCII)


def load_config(path):
    """The project's repository and the hosts a download may come from, from release.json."""
    try:
        with open(path, "rb") as f:
            data = f.read(4097)
        found = json.loads(data.decode("ascii")) if len(data) <= 4096 else None
    except (OSError, ValueError):
        found = None
    if (not isinstance(found, dict) or set(found) != {"repo", "hosts"} or not isinstance(found["repo"], str)
            or not REPO.fullmatch(found["repo"]) or not isinstance(found["hosts"], list)
            or not 1 <= len(found["hosts"]) <= 8
            or not all(isinstance(h, str) and HOST.fullmatch(h) for h in found["hosts"])):
        raise ReleaseError("release.json is not in the expected form")
    return Config(found["repo"], tuple(found["hosts"]))


def manifest_url(config, name):
    """Only the manifest and its signature come from "latest"; everything else is fixed by the signed version."""
    if name not in ("manifest", "manifest.sig"):
        raise ReleaseError("Not a file that is fetched from the latest release")
    return "https://github.com/%s/releases/latest/download/%s" % (config.repo, name)


def asset_url(config, version, name):
    if name not in ASSETS:
        raise ReleaseError("Not a file of a release: " + repr(name)[:40])
    parse_version(version)
    return "https://github.com/%s/releases/download/%s/%s" % (config.repo, version, name)


class _Redirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, net):
        self.net, self.hops = net, 0

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.hops += 1
        if self.hops > self.net.redirects:
            raise ReleaseError("The download was sent round too many times")
        self.net.check(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Net:
    """HTTPS downloads with limits: only the allowed hosts, at every step of a redirect; at most `redirects` of them;
    a size cap; a total time limit; and never through a proxy that the environment names.
    `hosts` are names ("github.com") or endings (".githubusercontent.com"). `ports` and `context` are for tests."""

    def __init__(self, hosts, ports=(443,), context=None, deadline=120.0, redirects=5, timeout=10.0):
        self.hosts, self.ports, self.context = tuple(hosts), tuple(ports), context
        self.deadline, self.redirects, self.timeout = deadline, redirects, timeout

    def check(self, url):
        if not isinstance(url, str) or not re.fullmatch(r"[\x21-\x7e]+", url) or "\\" in url:
            raise ReleaseError("The download address is not valid")
        parts = urllib.parse.urlsplit(url)
        try:
            host, port = parts.hostname, parts.port
        except ValueError:
            raise ReleaseError("The download address is not valid")
        if parts.scheme != "https" or not host or "@" in parts.netloc or (port or 443) not in self.ports:
            raise ReleaseError("The download is not from an allowed address")
        if not any(host == h or (h.startswith(".") and host.endswith(h)) for h in self.hosts):
            raise ReleaseError("The download is not from an allowed address")

    def get(self, url, cap):
        """The bytes at `url`, or a ReleaseError. A refusal (wrong host, too big) is not soft; the network is.
        The whole download, headers and redirects included, gets `deadline` seconds: it runs in a helper thread that is
        given up on if it is still going (it ends by itself, or with the program)."""
        started = time.monotonic()
        self.check(url)
        box = {}

        def work():
            try:
                box["data"] = self._get(url, cap, started)
            except BaseException as e:  # handed to the caller, which raises it
                box["error"] = e

        helper = threading.Thread(target=work, daemon=True)
        helper.start()
        helper.join(self.deadline)
        if helper.is_alive():
            raise ReleaseError("The download took too long", soft=True)
        if "error" in box:
            raise box["error"]
        return box["data"]

    def _get(self, url, cap, started):
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=self.context or ssl.create_default_context()),
            _Redirects(self))
        try:
            answer = opener.open(urllib.request.Request(url, headers={"User-Agent": "pc-control-updater"}), timeout=self.timeout)
        except urllib.error.HTTPError as e:
            e.close()
            raise ReleaseError("GitHub answered %d" % e.code, soft=True)
        except (OSError, http.client.HTTPException, ValueError):  # not reachable, a bad certificate, a wrong clock
            raise ReleaseError("Could not reach GitHub", soft=True)
        try:
            with answer:
                length = answer.headers.get("Content-Length", "")
                if length.isascii() and length.isdigit() and int(length) > cap:
                    raise ReleaseError("The download is larger than it should be")
                blocks, total = [], 0
                while True:
                    if time.monotonic() - started > self.deadline:
                        raise ReleaseError("The download took too long", soft=True)
                    block = answer.read1(65536)  # read1: returns what has arrived, so a trickle cannot hold the read
                    if not block:
                        break
                    total += len(block)
                    if total > cap:
                        raise ReleaseError("The download is larger than it should be")
                    blocks.append(block)
        except (OSError, http.client.HTTPException):
            raise ReleaseError("The download was cut short", soft=True)
        if length.isascii() and length.isdigit() and int(length) != total:
            raise ReleaseError("The download was cut short", soft=True)
        return b"".join(blocks)


def net_for(config, **limits):
    return Net(config.hosts, **limits)


def fetch_release(config, keys, get):
    """(Manifest, the manifest's bytes, the signature's bytes, the Key that signed it) of the latest release.
    `get(url, cap)` fetches, as Net(...).get does. A signature that does not check is "try later": a release being
    published can give one."""
    raw = get(manifest_url(config, "manifest"), MANIFEST_MAX)
    sig = get(manifest_url(config, "manifest.sig"), SIG_MAX)
    try:
        key = verify(raw, sig, keys)
    except BadSignature as e:
        raise ReleaseError(str(e), soft=True)
    return parse_manifest(raw), raw, sig, key


def fetch_manifest(config, keys, get):
    """(Manifest, the manifest's bytes, the Key that signed it): fetch_release without the signature's bytes."""
    manifest, raw, _, key = fetch_release(config, keys, get)
    return manifest, raw, key


def fetch_asset(config, manifest, name, get):
    """One file of the release `manifest` names, once its sha256 matches. Nothing is returned that does not."""
    if name not in manifest.hashes:
        raise ReleaseError("Not a file of this release")
    data = get(asset_url(config, manifest.version, name), ASSETS[name])
    if hashlib.sha256(data).hexdigest() != manifest.hashes[name]:
        raise ReleaseError("A downloaded file did not match the release", soft=True)
    return data


# ---------------------------------------------------------------- command line

def check_folder(folder, keys):
    """Verify a built release in `folder`: the signature, then every file against the manifest. Returns the Manifest."""
    with open(os.path.join(folder, "manifest"), "rb") as f:
        raw = f.read(MANIFEST_MAX + 1)
    with open(os.path.join(folder, "manifest.sig"), "rb") as f:
        sig = f.read(SIG_MAX + 1)
    verify(raw, sig, keys)
    manifest = parse_manifest(raw)
    for name, digest in manifest.hashes.items():
        with open(os.path.join(folder, name), "rb") as f:
            data = f.read(ASSETS[name] + 1)
        if len(data) > ASSETS[name] or hashlib.sha256(data).hexdigest() != digest:
            raise ReleaseError(name + " does not match the manifest")
    return manifest


def main(args):
    try:
        def keys_of(path):
            with open(path, "rb") as f:
                return parse_keys(f.read(KEYS_MAX + 1))

        if len(args) == 4 and args[0] == "verify":
            with open(args[1], "rb") as f:
                raw = f.read(MANIFEST_MAX + 1)
            with open(args[2], "rb") as f:
                sig = f.read(SIG_MAX + 1)
            key = verify(raw, sig, keys_of(args[3]))
            print("%s signed by %s" % (parse_manifest(raw).version, key.keynum.hex()))
        elif len(args) == 3 and args[0] == "check":
            print("%s: signature and %d files match" % (check_folder(args[1], keys_of(args[2])).version, len(ASSETS)))
        else:
            sys.exit(__doc__)
    except (ReleaseError, OSError) as e:
        sys.exit("Refused: %s" % e)


if __name__ == "__main__":
    main(sys.argv[1:])
