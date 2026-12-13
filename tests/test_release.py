#!/usr/bin/env python3
"""Run:  python3 -B tests/test_release.py
Release signing and checking: files/release.py, tools/sign.py, tools/build_release.py. Every key is a throwaway made here;
nothing is fetched from the internet (downloads go to a local server) and nothing outside a temporary folder is written.
Needs python3-cryptography and openssl 3; and signify-openbsd for the interoperability checks (CI sets CI and requires it)."""
import base64
import contextlib
import datetime
import hashlib
import http.server
import json
import os
import shutil
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.join(ROOT, "files"))
sys.path.insert(0, os.path.join(ROOT, "tools"))
import release  # noqa: E402
import release_key  # noqa: E402
import sign  # noqa: E402

fails = 0
work = tempfile.mkdtemp(prefix="pc-release-")
PYTHON = sys.executable


def check(name, ok):
    global fails
    fails += not ok
    print("ok  " if ok else "FAIL", name)


def need(tool):
    """The path of a tool the checks use, or None (then the check is skipped; in CI it is a failure)."""
    found = shutil.which(tool)
    if not found:
        if os.environ.get("CI"):
            check(tool + " is installed", False)
        else:
            print("skip", tool, "is not installed")
    return found


def refused(call, *args, **kw):
    """The ReleaseError a call raises, or None if it did not."""
    try:
        call(*args, **kw)
    except release.ReleaseError as e:
        return e
    return None


def run(*cmd, env=None, cwd=None, input=None):
    return subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=cwd, input=input, timeout=120)


def throwaway():
    """(secret key file text, public key file text, keynum, private key) of a new key."""
    keynum = os.urandom(8)
    secret = release_key.secret_file(os.urandom(32), keynum)
    private, _ = release_key.load_secret(secret)
    return secret, release_key.public_file(private, keynum), keynum, private


def manifest_text(version="v1.2", date="2026-12-12", **changes):
    names = sorted(release.ASSETS)
    hashes = {n: hashlib.sha256(n.encode()).hexdigest() for n in names}
    hashes.update(changes)
    return ("pc-control %s\nreleased %s\n" % (version, date) + "".join("%s  %s\n" % (hashes[n], n) for n in names)).encode()


# ---------------------------------------------------------------- the shared table of cases
cases = json.load(open(os.path.join(ROOT, "tests", "release_cases.json")))

regenerated = os.path.join(work, "cases.json")
check("the table is what tests/make_release_cases.py makes (it also checks python gives every row's answer)",
      run(PYTHON, "-B", os.path.join(ROOT, "tests", "make_release_cases.py"), regenerated).returncode == 0
      and open(regenerated).read() == open(os.path.join(ROOT, "tests", "release_cases.json")).read())
for v in cases["versions"]["valid"]:
    release.parse_version(v)
check("every valid version in the table is accepted", True)
check("every invalid version in the table is refused",
      all(refused(release.parse_version, v) for v in cases["versions"]["invalid"]))
check("versions compare as the table says", all(release.compare(a, b) == r for a, b, r in cases["versions"]["compare"]))
check("only a strictly newer version counts as newer",
      release.is_newer("v1.3", "v1.2.1") and not release.is_newer("v1.2", "v1.2") and not release.is_newer("v1.1", "v1.2"))


def manifest_case(case):
    try:
        m = release.parse_manifest(case["text"].encode("utf-8"))
    except release.ReleaseError:
        return not case["ok"]
    return case["ok"] and (m.version, m.date) == (case["version"], case["date"])


check("all %d manifests in the table are accepted or refused as the table says" % len(cases["manifests"]),
      all(manifest_case(c) for c in cases["manifests"]))
disagree = [c["name"] for c in cases["manifests"] if not manifest_case(c)]
check("  (none disagree) " + ", ".join(disagree), not disagree)


def keyset_case(case):
    try:
        keys = release.parse_keys(case["text"].encode("utf-8"))
    except release.ReleaseError:
        return not case["ok"]
    return case["ok"] and [k.keynum.hex() for k in keys] == case["keynums"]


check("all %d key lists in the table are accepted or refused as the table says" % len(cases["keysets"]),
      all(keyset_case(c) for c in cases["keysets"]))
check("a key list is split into one file per key number, each a key file of its own",
      {n: release.parse_keys(t.encode())[0].keynum.hex() for n, t in
       release.split_keys(cases["keysets"][1]["text"].encode()).items()} ==
      {n: n for n in cases["keysets"][1]["keynums"]})
real_keys = release.parse_keys(open(os.path.join(ROOT, "files", "release-keys.pub"), "rb").read())
check("the project's own key list holds the primary and the backup key",
      sorted(k.keynum.hex() for k in real_keys) == ["265d9f4b425a594b", "9e6ada43284cd485"])
check("release.json is the project's repository", release.load_config(os.path.join(ROOT, "files", "release.json")).repo
      == "kkijpin-eng/pc-control-kit")

# ---------------------------------------------------------------- signing, and checking with each way there is
secret1, pub1, num1, private1 = throwaway()
secret2, pub2, num2, private2 = throwaway()
secret3, pub3, num3, _ = throwaway()  # a stranger's
trusted = release.parse_keys((pub1 + pub2).encode())
manifest = manifest_text()
trusted_file = os.path.join(work, "trusted.pub")
open(trusted_file, "w").write(pub1 + pub2)
manifest_file = os.path.join(work, "manifest")
open(manifest_file, "wb").write(manifest)
key_file = os.path.join(work, "primary.sec")
fd = os.open(key_file, os.O_WRONLY | os.O_CREAT, 0o600)
os.write(fd, secret1.encode())
os.close(fd)
one_line = secret1.splitlines()[1]


def sign_with(env_key=None, key_file_arg=None, out=None, file=manifest_file, trust=trusted_file):
    env = {"PATH": os.environ["PATH"]}
    if env_key is not None:
        env["RELEASE_KEY"] = env_key
    cmd = [PYTHON, "-B", os.path.join(ROOT, "tools", "sign.py"), file, "--trusted", trust]
    if key_file_arg:
        cmd += ["--key", key_file_arg]
    if out:
        cmd += ["-o", out]
    return run(*cmd, env=env)


done = sign_with(env_key=one_line, out=os.path.join(work, "a.sig"))
check("sign.py signs with the key line only (what CI keeps)", done.returncode == 0 and os.path.exists(os.path.join(work, "a.sig")))
check("it prints nothing secret",
      all(part not in done.stdout + done.stderr for part in (one_line, one_line[:20], one_line[-20:])))
sig_a = open(os.path.join(work, "a.sig"), "rb").read()
done = sign_with(env_key=secret1, out=os.path.join(work, "b.sig"))
check("or with the whole secret key file in the environment", done.returncode == 0)
done = sign_with(key_file_arg=key_file, out=os.path.join(work, "c.sig"))
check("or with a key file, to sign by hand", done.returncode == 0)
check("the same key gives the same signature however it is given (Ed25519 is deterministic)",
      sig_a == open(os.path.join(work, "b.sig"), "rb").read() == open(os.path.join(work, "c.sig"), "rb").read())
check("the signature file is a usign one: a comment, then base64 of Ed + key number + signature",
      sig_a.decode().startswith("untrusted comment: signature from pc-control release key " + num1.hex() + "\n")
      and len(base64.b64decode(sig_a.decode().splitlines()[1])) == 74)
check("it verifies with python3-cryptography", release.verify(manifest, sig_a, trusted).keynum == num1)
check("it verifies with openssl alone", release.verify(manifest, sig_a, trusted, backend="openssl").keynum == num1)
check("a signature by the other trusted key verifies too",
      release.verify(manifest, sign.sign(manifest, secret2, trusted).encode(), trusted).keynum == num2)

# the same characters are refused in a signature file as in a key file (the router's sh refuses them too: see release_cases.json)
for label, ch in (("a DEL", b"\x7f"), ("a tab", b"\t"), ("an escape", b"\x1b")):
    try:
        release.parse_signature(sig_a.replace(b"signature from", b"signature" + ch + b"from", 1))
        turned_away = False
    except release.ReleaseError:
        turned_away = True
    check("a signature file with " + label + " in its comment is refused", turned_away)

done = run(PYTHON, "-B", os.path.join(ROOT, "files", "release.py"), "verify", manifest_file, os.path.join(work, "a.sig"), trusted_file)
check("release.py verify prints the version and the key", done.returncode == 0 and "v1.2 signed by " + num1.hex() in done.stdout)

signify = need("signify-openbsd")
if signify:
    pub1_file, pub2_file = os.path.join(work, "k1.pub"), os.path.join(work, "k2.pub")
    open(pub1_file, "w").write(pub1)
    open(pub2_file, "w").write(pub2)
    done = run(signify, "-V", "-q", "-p", pub1_file, "-x", os.path.join(work, "a.sig"), "-m", manifest_file)
    check("a signature made by sign.py verifies with signify-openbsd -V", done.returncode == 0)
    done = run(signify, "-V", "-q", "-p", pub2_file, "-x", os.path.join(work, "a.sig"), "-m", manifest_file)
    check("and signify-openbsd refuses it under the other key", done.returncode != 0)
    # a key and a signature made by signify itself, with no passphrase
    sk, pk, sg = (os.path.join(work, n) for n in ("s.sec", "s.pub", "s.sig"))
    done = run(signify, "-G", "-n", "-p", pk, "-s", sk, "-c", "pc-control throwaway")
    check("signify-openbsd makes a throwaway key", done.returncode == 0)
    done = run(signify, "-S", "-s", sk, "-x", sg, "-m", manifest_file)
    check("and signs the manifest", done.returncode == 0)
    their_keys = release.parse_keys(open(pk, "rb").read())
    check("a signature made by signify-openbsd verifies with release.py",
          release.verify(manifest, open(sg, "rb").read(), their_keys).keynum == their_keys[0].keynum)
    check("and with its openssl way",
          release.verify(manifest, open(sg, "rb").read(), their_keys, backend="openssl").keynum == their_keys[0].keynum)
    their_secret = open(sk).read()
    check("sign.py can use signify's secret key file, and signify verifies the result",
          sign.sign(manifest, their_secret, their_keys) and run(signify, "-V", "-q", "-p", pk, "-x", sg, "-m", manifest_file).returncode == 0
          and release_key.load_secret(their_secret)[1] == their_keys[0].keynum)
    open(os.path.join(work, "t.sig"), "w").write(sign.sign(manifest, their_secret, their_keys))
    check("whatever signify made, signify -V accepts what sign.py made from it",
          run(signify, "-V", "-q", "-p", pk, "-x", os.path.join(work, "t.sig"), "-m", manifest_file).returncode == 0)
else:
    print("skip: the signify checks")

# ---------------------------------------------------------------- everything that must be refused
sig_lines = sig_a.decode().splitlines()
raw_sig = base64.b64decode(sig_lines[1])


def sig_file(raw, comment=sig_lines[0], tail="\n"):
    return (comment + "\n" + base64.b64encode(raw).decode() + tail).encode()


def flipped(data, at):
    return data[:at] + bytes([data[at] ^ 1]) + data[at + 1:]


for backend in ("cryptography", "openssl"):
    def bad(message, signature, keys=trusted):
        return isinstance(refused(release.verify, message, signature, keys, backend=backend), release.ReleaseError)

    check("[%s] a changed byte anywhere in the manifest is refused" % backend,
          all(bad(flipped(manifest, i), sig_a) for i in (0, 5, 40, len(manifest) // 2, len(manifest) - 1)))
    check("[%s] a manifest with a byte added or taken off is refused" % backend, bad(manifest + b"\n", sig_a) and bad(manifest[:-1], sig_a))
    check("[%s] a changed byte in the signature is refused" % backend,
          all(bad(manifest, sig_file(flipped(raw_sig, i))) for i in (10, 11, 40, 73)))
    check("[%s] a signature of another manifest is refused" % backend, bad(manifest_text("v1.3"), sig_a))
    check("[%s] a key nobody trusts is refused" % backend,
          bad(manifest, sign.signature_file(release_key.load_secret(secret3)[0], num3, manifest).encode()))
    check("[%s] a good signature is refused when its key is not in the list" % backend, bad(manifest, sig_a, release.parse_keys(pub2.encode())))
    check("[%s] a key number changed to another trusted key's is refused (it is not that key's signature)" % backend,
          bad(manifest, sig_file(b"Ed" + num2 + raw_sig[10:])))
    check("[%s] a key number changed to an unknown one is refused" % backend, bad(manifest, sig_file(b"Ed" + os.urandom(8) + raw_sig[10:])))
    check("[%s] a good signature under a wrong key number in the key list is refused" % backend,
          bad(manifest, sig_a, [release.Key(num1, release.parse_keys(pub2.encode())[0].pub)]))

check("the hashed kind of signature (ED) is refused", bad(manifest, sig_file(b"ED" + raw_sig[2:])))
check("a signature that is too short or too long is refused", bad(manifest, sig_file(raw_sig[:-1])) and bad(manifest, sig_file(raw_sig + b"x")))
check("data after the signature is refused",
      bad(manifest, sig_a + b"more\n") and bad(manifest, sig_a + sig_a) and bad(manifest, sig_a[:-1])
      and bad(manifest, sig_file(raw_sig, tail=" \n")) and bad(manifest, sig_file(raw_sig, tail="\r\n")))
check("a signature file without its comment line, or with a wrong one, is refused",
      bad(manifest, sig_lines[1].encode() + b"\n") and bad(manifest, sig_file(raw_sig, comment="signature")))
check("a signature that is not base64 is refused", bad(manifest, sig_file(raw_sig).replace(b"A", b"!", 1) if b"A" in sig_file(raw_sig) else b"x\ny\n"))
check("an empty or oversized signature file is refused", bad(manifest, b"") and bad(manifest, b"x" * 2000))
check("a manifest that is not bytes is refused", isinstance(refused(release.parse_manifest, manifest.decode()), release.ReleaseError))

# ---------------------------------------------------------------- the same without python3-cryptography
check("openssl 3 passes its own self-test (it has -rawin; it refuses changed copies)", release.openssl_works())
stub_dir = os.path.join(work, "stubs")
os.makedirs(stub_dir)
for name, body in (("always-yes", 'echo "Signature Verified Successfully"; exit 0'), ("old", "echo 'unknown option -rawin' >&2; exit 1"),
                   ("silent", "exit 0")):
    path = os.path.join(stub_dir, name)
    open(path, "w").write("#!/bin/sh\n" + body + "\n")
    os.chmod(path, 0o755)
real_openssl = release.OPENSSL
for name in ("always-yes", "old", "silent", "missing"):
    release.OPENSSL = os.path.join(stub_dir, name)
    check("an openssl that cannot really check (%s) is not used" % name,
          not release.openssl_works() and isinstance(refused(release.checker, "openssl"), release.ReleaseError))
release.OPENSSL = real_openssl

BLOCK = '''
import importlib.abc, sys
class Block(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name == "cryptography" or name.startswith("cryptography."):
            raise ImportError("blocked for the test")
sys.meta_path.insert(0, Block())
sys.path.insert(0, %r)
import release
manifest, sig, keys, openssl = sys.argv[1:5]
release.OPENSSL = openssl
keys = release.parse_keys(open(keys, "rb").read())
data, signature = open(manifest, "rb").read(), open(sig, "rb").read()
print(release.verify(data, signature, keys).keynum.hex())
try:
    release.verify(data + b"x", signature, keys)
    print("ACCEPTED A CHANGED MANIFEST")
except release.ReleaseError as e:
    print("refused changed:", e)
'''
done = run(PYTHON, "-I", "-B", "-c", BLOCK % os.path.join(ROOT, "files"), manifest_file, os.path.join(work, "a.sig"), trusted_file, real_openssl)
check("without python3-cryptography, openssl checks a good signature and refuses a changed manifest",
      done.returncode == 0 and done.stdout.split("\n")[0] == num1.hex() and "refused changed" in done.stdout)
done = run(PYTHON, "-I", "-B", "-c", BLOCK % os.path.join(ROOT, "files"), manifest_file, os.path.join(work, "a.sig"), trusted_file,
           os.path.join(stub_dir, "always-yes"))
check("and with neither, nothing is accepted", done.returncode != 0 and "cannot check a release's signature" in done.stderr)

# ---------------------------------------------------------------- what sign.py refuses
check("sign.py refuses a file that is not a manifest",
      isinstance(refused(sign.sign, b"hello\n", secret1, trusted), release.ReleaseError))
check("it refuses a key that is not in the trusted list",
      isinstance(refused(sign.sign, manifest, secret3, trusted), release.ReleaseError))
done = sign_with(env_key=secret3, out=os.path.join(work, "x.sig"))
check("and the command exits with it, writing no signature", done.returncode != 0 and not os.path.exists(os.path.join(work, "x.sig"))
      and "not one that releases are trusted with" in done.stderr)
done = sign_with(env_key="", out=os.path.join(work, "y.sig"))
check("with no key given it says so", done.returncode != 0 and "No key" in done.stderr and not os.path.exists(os.path.join(work, "y.sig")))
done = sign_with(env_key="not a key at all, with this text in it", out=os.path.join(work, "z.sig"))
check("a damaged key is refused without repeating it", done.returncode != 0 and "with this text" not in done.stderr + done.stdout
      and not os.path.exists(os.path.join(work, "z.sig")))
passphrase = secret1.replace(base64.b64encode(base64.b64decode(one_line)[:8]).decode()[:8], "AAAAAAAA")
done = sign_with(env_key=passphrase, out=os.path.join(work, "w.sig"))
check("a key file that is changed is refused", done.returncode != 0 and not os.path.exists(os.path.join(work, "w.sig")))
broken = os.path.join(work, "broken")
open(broken, "wb").write(flipped(manifest, 3))
done = sign_with(env_key=one_line, file=broken, out=os.path.join(work, "v.sig"))
check("a manifest that is not valid is not signed", done.returncode != 0 and not os.path.exists(os.path.join(work, "v.sig")))
done = sign_with(env_key=one_line, out=os.path.join(work, "a.sig"))
check("an existing signature is never overwritten", done.returncode != 0 and open(os.path.join(work, "a.sig"), "rb").read() == sig_a)

# ---------------------------------------------------------------- the key list changes only by a verified release
check("the same key list is no change", release.key_change(pub1.encode() + pub2.encode(), pub1.encode() + pub2.encode()) is None)
check("a different, well formed key list is the change", release.key_change(pub1.encode(), (pub2 + pub3).encode()) == (pub2 + pub3).encode())
check("a key list that is not well formed is refused, not installed",
      all(isinstance(refused(release.key_change, pub1.encode(), c["text"].encode()), release.ReleaseError)
          for c in cases["keysets"] if not c["ok"]))
target = os.path.join(work, "keys-here.pub")
open(target, "w").write("old")
os.chmod(target, 0o600)
release.install_file(target, pub1.encode())
check("a key list is put in place whole, with mode 644, and nothing is left beside it",
      open(target).read() == pub1 and stat.S_IMODE(os.stat(target).st_mode) == 0o644
      and sorted(os.listdir(work)).count(".new-") == 0 and not [f for f in os.listdir(work) if f.startswith(".new-")])

# ---------------------------------------------------------------- downloads, against a local HTTPS server
from cryptography import x509  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import ec  # noqa: E402
import ipaddress  # noqa: E402

tls_key = ec.generate_private_key(ec.SECP256R1())
name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "test")])
now = datetime.datetime.now(datetime.timezone.utc)
cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(tls_key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
        .sign(tls_key, hashes.SHA256()))
cert_pem = cert.public_bytes(serialization.Encoding.PEM)
cert_path, key_path = os.path.join(work, "tls.crt"), os.path.join(work, "tls.key")
open(cert_path, "wb").write(cert_pem)
open(key_path, "wb").write(tls_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
seen = []


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"  # the connection ends the body, so a length is only sent when the case wants one

    def log_message(self, *args):
        pass

    def do_GET(self):
        seen.append(self.path)
        port = self.server.server_address[1]
        path = self.path
        if path.startswith("/chain/"):
            n = int(path[7:])
            return self.redirect("/chain/%d" % (n - 1) if n else "/ok")
        route = {"/ok": lambda: self.body(b"hello"),
                 "/redirect": lambda: self.redirect("/ok"),
                 "/evil": lambda: self.redirect("https://evil.example/x"),
                 "/evil-suffix": lambda: self.redirect("https://githubusercontent.com.evil.example/x"),
                 "/plain": lambda: self.redirect("http://127.0.0.1:%d/ok" % port),
                 "/other-port": lambda: self.redirect("https://127.0.0.1:%d/ok" % (port + 1)),
                 "/loop": lambda: self.redirect("/loop"),
                 "/big": lambda: self.body(b"x" * 10000),
                 "/stream": self.stream, "/short": self.short, "/trickle": self.trickle, "/slow-head": self.slow_head,
                 "/404": lambda: self.send_error(404), "/500": lambda: self.send_error(500)}.get(path)
        route() if route else self.send_error(404)

    def body(self, data):
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def redirect(self, where):
        self.send_response(302)
        self.send_header("Location", where)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def stream(self):  # no length: it just goes on
        self.send_response(200)
        self.end_headers()
        for _ in range(100):
            self.wfile.write(b"y" * 1000)

    def short(self):  # promises 100 bytes, sends 50
        self.send_response(200)
        self.send_header("Content-Length", "100")
        self.end_headers()
        self.wfile.write(b"z" * 50)

    def slow_head(self):  # the headers never end: one byte at a time, each well inside the per-read timeout
        try:
            self.wfile.write(b"HTTP/1.0 200 OK\r\nX-Slow: ")
            for _ in range(60):
                self.wfile.write(b"a")
                self.wfile.flush()
                time.sleep(0.25)
        except OSError:
            pass

    def trickle(self):
        self.send_response(200)
        self.end_headers()
        try:
            for _ in range(60):
                self.wfile.write(b"t")
                self.wfile.flush()
                time.sleep(0.25)
        except OSError:
            pass


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
server.daemon_threads = True
server.handle_error = lambda *args: None  # a client that hangs up midway is part of the tests
context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
context.load_cert_chain(cert_path, key_path)
server.socket = context.wrap_socket(server.socket, server_side=True)
PORT = server.server_address[1]
threading.Thread(target=server.serve_forever, daemon=True).start()
client = ssl.create_default_context(cadata=cert_pem.decode())
net = release.Net(["127.0.0.1"], ports=[PORT], context=client, deadline=2.0)
URL = "https://127.0.0.1:%d" % PORT

check("a download from an allowed host comes back whole", net.get(URL + "/ok", 100) == b"hello")
check("a redirect to the same host is followed", net.get(URL + "/redirect", 100) == b"hello")
check("up to five redirects are followed", net.get(URL + "/chain/4", 100) == b"hello")
e = refused(net.get, URL + "/chain/5", 100)
check("a sixth is refused", e and not e.soft)
e = refused(net.get, URL + "/evil", 100)
check("a redirect to another host is refused, before anything is fetched from it", e and not e.soft and "allowed" in str(e))
e = refused(net.get, URL + "/evil-suffix", 100)
check("a host that only has the allowed name inside it is refused", e and not e.soft)
e = refused(net.get, URL + "/plain", 100)
check("a redirect to plain http is refused", e and not e.soft)
e = refused(net.get, URL + "/other-port", 100)
check("a redirect to another port is refused", e and not e.soft)
e = refused(net.get, URL + "/loop", 100)
check("a redirect loop ends", e is not None)
e = refused(net.get, URL + "/big", 100)
check("a download whose announced size is over the cap is refused, and not read", e and not e.soft and "larger" in str(e))
e = refused(net.get, URL + "/stream", 5000)
check("one that does not say its size and goes on past the cap is refused", e and not e.soft)
check("and under the cap it is fine", len(net.get(URL + "/stream", 200000)) == 100000)
e = refused(net.get, URL + "/short", 1000)
check("a download that stops short of what it announced is a try-later", e and e.soft)
t0 = time.monotonic()
e = refused(net.get, URL + "/trickle", 1000)
check("a download that trickles is stopped at the deadline (try later)", e and e.soft and time.monotonic() - t0 < 6)
t0 = time.monotonic()
e = refused(net.get, URL + "/slow-head", 1000)
check("headers that trickle are stopped at the same deadline (try later)", e and e.soft and time.monotonic() - t0 < 6)
e = refused(net.get, URL + "/404", 100)
check("a 404 is a try-later", e and e.soft)
e = refused(net.get, URL + "/500", 100)
check("so is a server error", e and e.soft)
e = refused(release.Net(["127.0.0.1"], ports=[PORT]).get, URL + "/ok", 100)
check("a certificate that is not trusted is a try-later, and nothing is read", e and e.soft)
e = refused(release.Net(["127.0.0.1"], ports=[1], context=client, timeout=2).get, "https://127.0.0.1:1/ok", 100)
check("a host that cannot be reached is a try-later", e and e.soft)
os.environ["https_proxy"] = os.environ["HTTPS_PROXY"] = "http://127.0.0.1:9"
check("a proxy named in the environment is not used", net.get(URL + "/ok", 100) == b"hello")
del os.environ["https_proxy"], os.environ["HTTPS_PROXY"]
before = len(seen)
e = refused(net.get, "http://127.0.0.1:%d/ok" % PORT, 100)
check("an http address is refused before anything is sent", e and len(seen) == before)
server.shutdown()

hosts = release.Net(["github.com", ".githubusercontent.com"])
for url, ok in (("https://github.com/a/b", True), ("https://objects.githubusercontent.com/x", True),
                ("https://release-assets.githubusercontent.com/x?y=1", True), ("https://GITHUB.com/x", True),
                ("https://githubusercontent.com/x", False), ("https://evilgithubusercontent.com/x", False),
                ("https://github.com.evil.example/x", False), ("https://evil.example/github.com", False),
                ("https://github.com@evil.example/x", False), ("https://user@github.com/x", False),
                ("https://github.com:444/x", False), ("https://github.com:443/x", True), ("http://github.com/x", False),
                ("ftp://github.com/x", False), ("file:///etc/passwd", False), ("//github.com/x", False),
                ("https://github.com\\@evil.example/", False), ("https://github.com/a b", False), ("https://gitĥub.com/", False),
                ("", False), ("https:///x", False)):
    check("the host rule on %r: %s" % (url, "allowed" if ok else "refused"), (refused(hosts.check, url) is None) == ok)

# ---------------------------------------------------------------- a whole fetch, with a stand-in for the network
config = release.Config("someone/project", ("github.com",))
v12 = manifest_text("v1.2")
v13 = manifest_text("v1.3")
sig13 = sign.sign(v13, secret1, trusted).encode()
sig12 = sign.sign(v12, secret1, trusted).encode()
asked = []
files = {}


def fake_get(url, cap):
    asked.append((url, cap))
    if url not in files:
        raise release.ReleaseError("GitHub answered 404", soft=True)
    return files[url]


base = "https://github.com/someone/project/releases/"
files.update({base + "latest/download/manifest": v13, base + "latest/download/manifest.sig": sig13})
m, raw, key = release.fetch_manifest(config, trusted, fake_get)
check("the manifest and its signature come from latest/download, with their caps",
      asked == [(base + "latest/download/manifest", 16384), (base + "latest/download/manifest.sig", 1024)])
check("and are checked and parsed", m.version == "v1.3" and raw == v13 and key.keynum == num1)
files[base + "latest/download/manifest.sig"] = sig12  # the next release arrived between the two fetches
e = refused(release.fetch_manifest, config, trusted, fake_get)
check("a manifest with another version's signature is a try-later", e and e.soft)
files[base + "latest/download/manifest.sig"] = sign.signature_file(release_key.load_secret(secret3)[0], num3, v13).encode()
e = refused(release.fetch_manifest, config, trusted, fake_get)
check("a signature by an untrusted key is never accepted", e is not None)
files[base + "latest/download/manifest.sig"] = sig13
files[base + "download/v1.3/stats.py"] = b"hello"
asked.clear()
mm = release.Manifest("v1.3", "2026-12-12", dict(m.hashes, **{"stats.py": hashlib.sha256(b"hello").hexdigest()}))
check("an asset comes from the tag in the signed manifest, not from latest", release.fetch_asset(config, mm, "stats.py", fake_get) == b"hello"
      and asked == [(base + "download/v1.3/stats.py", 512 * 1024)])
e = refused(release.fetch_asset, config, m, "stats.py", fake_get)
check("a file whose sha256 is not the manifest's is refused (try later)", e and e.soft)
check("a file the manifest does not list is refused", isinstance(refused(release.fetch_asset, config, m, "evil.sh", fake_get), release.ReleaseError)
      and isinstance(refused(release.fetch_asset, config, m, "../stats.py", fake_get), release.ReleaseError)
      and isinstance(refused(release.fetch_asset, config, m, "sub/stats.py", fake_get), release.ReleaseError))
check("a version that is not a version is not made into an address",
      isinstance(refused(release.asset_url, config, "v1/../../x", "stats.py"), release.ReleaseError)
      and isinstance(refused(release.manifest_url, config, "stats.py"), release.ReleaseError))
check("older and equal versions are not newer than what is installed", not release.is_newer(m.version, "v1.3") and not release.is_newer(m.version, "v2"))
for bad_config in ('{"repo": "a/b"}', '{"repo": "a/b", "hosts": []}', '{"repo": "../x", "hosts": ["github.com"]}',
                   '{"repo": "a/b", "hosts": ["github.com"], "more": 1}', '{"repo": "a/b", "hosts": ["gith ub.com"]}', "[]", "not json"):
    path = os.path.join(work, "bad.json")
    open(path, "w").write(bad_config)
    check("release.json %s is refused" % bad_config[:30], isinstance(refused(release.load_config, path), release.ReleaseError))

# ---------------------------------------------------------------- the router program is the same for every install
def router_program(cwd, **env_changes):
    env = {"PATH": os.environ["PATH"]}
    env.update(env_changes)
    done = run(PYTHON, "-I", "-B", os.path.join(ROOT, "router", "build.py"), env=env, cwd=cwd)
    return done.stdout.encode() if done.returncode == 0 else done.stderr.encode()


one_build = router_program(ROOT, LC_ALL="C", TZ="UTC", PYTHONHASHSEED="1")
check("the router program builds, with its version in and nothing left to fill in",
      b"{{" not in one_build and b"local VERSION = " in one_build
      and ('local VERSION = "%s"' % open(os.path.join(ROOT, "VERSION")).read().strip()).encode() in one_build)
check("and it is the same bytes from another folder, language, time zone and hash seed",
      one_build == router_program("/", LC_ALL="C.UTF-8", TZ="Asia/Tokyo", PYTHONHASHSEED="12345")
      == router_program(work, TZ="America/Los_Angeles", PYTHONHASHSEED="random"))
check("the values that differ between routers are not in it: they are read from site.lua when it runs",
      b"dofile(\"/etc/pc-wake/site.lua\")" in one_build and b"{{NAME}}" not in one_build)

# ---------------------------------------------------------------- building a release
tree = os.path.join(work, "tree")
shutil.copytree(ROOT, tree, ignore=shutil.ignore_patterns(".git", "__pycache__"))
with open(os.path.join(tree, "router", "pc-wake-update"), "w") as f:  # until the router's updater exists
    f.write("#!/bin/sh\nexit 0\n")
BUILD = os.path.join(tree, "tools", "build_release.py")
env = {"PATH": os.environ["PATH"], "SOURCE_DATE_EPOCH": "1700000000"}
# The copy's top version is made undated, so these hold whether or not the real CHANGELOG.md is dated yet (it is, in a release).
with open(os.path.join(tree, "CHANGELOG.md")) as f:
    log_lines = f.read().split("\n")
top = next(i for i, line in enumerate(log_lines) if line.startswith("## v"))
log_lines[top + 1] = "Not released yet"
with open(os.path.join(tree, "CHANGELOG.md"), "w") as f:
    f.write("\n".join(log_lines))
undated = run(PYTHON, "-B", BUILD, os.path.join(work, "undated"), env=env)
check("a release is not built while CHANGELOG.md says 'Not released yet' (nothing is made, and it says what to change)",
      undated.returncode != 0 and "Not released yet" in undated.stderr and not os.path.exists(os.path.join(work, "undated")))
allowed = run(PYTHON, "-B", BUILD, os.path.join(work, "allowed"), "--allow-undated", env=env)
check("the tests' own flag lets it through", allowed.returncode == 0)
log_path = os.path.join(tree, "CHANGELOG.md")
text = open(log_path).read()
for odd in ("2026-13-45x", "yesterday", "2026-1-5", ""):
    open(log_path, "w").write(text.replace("Not released yet", odd or "-", 1))
    check("a date line of %r is not a date" % odd, run(PYTHON, "-B", BUILD, os.path.join(work, "odd"), env=env).returncode != 0)
open(log_path, "w").write(text.replace("Not released yet", "2026-12-12", 1))
old_umask = os.umask(0o002)
one = run(PYTHON, "-B", BUILD, os.path.join(work, "r1"), env=dict(env, TZ="Asia/Tokyo", LC_ALL="C", PYTHONHASHSEED="7"))
os.umask(0o077)
two = run(PYTHON, "-B", BUILD, os.path.join(work, "r2"), env=dict(env, TZ="America/New_York", PYTHONHASHSEED="99"), cwd="/")
os.umask(old_umask)
check("a release builds", one.returncode == 0 and two.returncode == 0)
if one.returncode:
    print(one.stderr)
names = sorted(os.listdir(os.path.join(work, "r1")))
check("it holds the manifest and exactly the files the verifiers know", names == sorted(set(release.ASSETS) | {"manifest"}))
check("building again, in another folder, time zone and umask, gives the same bytes",
      names == sorted(os.listdir(os.path.join(work, "r2"))) and
      all(open(os.path.join(work, "r1", n), "rb").read() == open(os.path.join(work, "r2", n), "rb").read() for n in names))
built = open(os.path.join(work, "r1", "manifest"), "rb").read()
parsed = release.parse_manifest(built)
check("its manifest is accepted, says the day of the commit, and the hashes are the files'",
      parsed.version == open(os.path.join(ROOT, "VERSION")).read().strip() and parsed.date == "2023-11-14"
      and all(hashlib.sha256(open(os.path.join(work, "r1", n), "rb").read()).hexdigest() == h for n, h in parsed.hashes.items()))
check("every file has mode 644 and the commit's time",
      all(stat.S_IMODE(os.stat(os.path.join(work, "r1", n)).st_mode) == 0o644 and int(os.stat(os.path.join(work, "r1", n)).st_mtime) == 1700000000 for n in names))
program = open(os.path.join(work, "r1", "pc-wake.lua")).read()
check("the router program has its version in it and nothing left to fill", '"%s"' % parsed.version in program and "{{" not in program)
notes = json.load(open(os.path.join(work, "r1", "notes.json")))
check("notes.json is this version's entry of the change log, with its date", notes["v"] == parsed.version and notes["groups"] and "update" in notes
      and notes["when"] == "2026-12-12")
check("the package is the one build_deb makes",
      hashlib.sha256(open(os.path.join(work, "r1", "pc-control.deb"), "rb").read()).hexdigest() == parsed.hashes["pc-control.deb"]
      and run("dpkg-deb", "-f", os.path.join(work, "r1", "pc-control.deb"), "Version").stdout.strip() == parsed.version[1:])
check("the key list in the release is the project's", open(os.path.join(work, "r1", "release-keys.pub"), "rb").read()
      == open(os.path.join(ROOT, "files", "release-keys.pub"), "rb").read())
check("a folder that is not empty is not built into", run(PYTHON, "-B", BUILD, os.path.join(work, "r1"), env=env).returncode != 0)
os.remove(os.path.join(tree, "router", "pc-wake-update"))
done = run(PYTHON, "-B", BUILD, os.path.join(work, "r3"), env=env)
check("a release without a file it needs is not built", done.returncode != 0 and "pc-wake-update is missing" in done.stderr)
open(os.path.join(tree, "router", "pc-wake-update"), "w").write("#!/bin/sh\nexit 0\n")
open(os.path.join(tree, "files", "stats.py"), "a").write("#" * (600 * 1024))
done = run(PYTHON, "-B", BUILD, os.path.join(work, "r4"), env=env)
check("a file larger than installs will download is not built", done.returncode != 0 and "stats.py" in done.stderr)

# sign the built manifest, then check the whole folder
built_trusted = os.path.join(work, "built-trusted.pub")
open(built_trusted, "w").write(pub1)
done = run(PYTHON, "-B", os.path.join(ROOT, "tools", "sign.py"), os.path.join(work, "r1", "manifest"), "--trusted", built_trusted,
           env={"PATH": os.environ["PATH"], "RELEASE_KEY": one_line})
check("the built manifest is signed", done.returncode == 0 and os.path.exists(os.path.join(work, "r1", "manifest.sig")))
done = run(PYTHON, "-B", os.path.join(ROOT, "files", "release.py"), "check", os.path.join(work, "r1"), built_trusted)
check("release.py check accepts the signed folder", done.returncode == 0 and "match" in done.stdout)
done = run(PYTHON, "-B", os.path.join(ROOT, "files", "release.py"), "check", os.path.join(work, "r1"), trusted_file)
check("check accepts it when either of two listed keys signed it", done.returncode == 0)
done = run(PYTHON, "-B", os.path.join(ROOT, "files", "release.py"), "check", os.path.join(work, "r1"), os.path.join(ROOT, "files", "release-keys.pub"))
check("but not under the project's real keys", done.returncode != 0 and "Refused" in done.stderr)
shutil.copytree(os.path.join(work, "r1"), os.path.join(work, "r5"))
with open(os.path.join(work, "r5", "report.py"), "ab") as f:
    f.write(b"\n")
done = run(PYTHON, "-B", os.path.join(ROOT, "files", "release.py"), "check", os.path.join(work, "r5"), built_trusted)
check("a changed file in a signed folder is refused", done.returncode != 0 and "report.py" in done.stderr)
os.remove(os.path.join(work, "r5", "manifest.sig"))
done = run(PYTHON, "-B", os.path.join(ROOT, "files", "release.py"), "check", os.path.join(work, "r5"), built_trusted)
check("and a folder with no signature is refused", done.returncode != 0)

shutil.rmtree(work)
print("failures:", fails)
sys.exit(bool(fails))
