"""The keys that sign releases, in the format OpenWrt's usign and OpenBSD's signify use.

    python3 tools/release_key.py new DIR    make a key: DIR/release.sec (secret) and DIR/release.pub
    python3 tools/release_key.py pub FILE   print the public key a secret key file belongs to

The secret file is written with mode 600 and never printed.

There are two keys, and files/release-keys.pub holds both public halves (the two public key files, one after the
other). Every install trusts a release signed by either:
  - the primary key signs releases. Its secret goes into the repository's "release" environment as RELEASE_KEY, as ONE
    line (the second line of release.sec, which is all the key is):   gh secret set RELEASE_KEY --env release < <(tail -n 1 release.sec)
  - the backup key's secret is kept offline and never goes to GitHub. It is used only if the primary is lost or leaked
    (README, "If a key is lost or leaked").
Without a key an install trusts, no release can be accepted by it: keep a copy of each secret somewhere safe."""
import base64
import hashlib
import os
import sys

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

COMMENT = "untrusted comment: "


def raw_public(private):
    return private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def secret_file(seed, keynum):
    """usign's struct seckey: Ed, BK, rounds 0 (no passphrase), salt, checksum, keynum, seed+public."""
    private = Ed25519PrivateKey.from_private_bytes(seed)
    both = seed + raw_public(private)
    body = b"Ed" + b"BK" + bytes(4) + os.urandom(16) + hashlib.sha512(both).digest()[:8] + keynum + both
    return COMMENT + "pc-control release key, secret\n" + base64.b64encode(body).decode() + "\n"


def public_file(private, keynum):
    body = b"Ed" + keynum + raw_public(private)
    return COMMENT + "pc-control release key " + keynum.hex() + "\n" + base64.b64encode(body).decode() + "\n"


def load_secret(text):
    """(private key, keynum) from a secret key file, or just its key line; refuses one with a passphrase or a bad checksum."""
    lines = text.strip().splitlines()
    if len(lines) == 1:  # RELEASE_KEY holds only the key line: the comment says nothing that counts
        lines.insert(0, COMMENT + "pc-control release key, secret")
    if len(lines) != 2 or not lines[0].startswith(COMMENT):
        raise ValueError("not a usign secret key file")
    body = base64.b64decode(lines[1], validate=True)
    if len(body) != 104 or body[:4] != b"EdBK":
        raise ValueError("not an Ed25519 secret key")
    if body[4:8] != bytes(4):
        raise ValueError("the key has a passphrase; make one without")
    checksum, keynum, both = body[24:32], body[32:40], body[40:104]
    if hashlib.sha512(both).digest()[:8] != checksum:
        raise ValueError("the key file is damaged")
    private = Ed25519PrivateKey.from_private_bytes(both[:32])
    if raw_public(private) != both[32:]:
        raise ValueError("the key file is damaged")
    return private, keynum


def main(args):
    if len(args) == 2 and args[0] == "new":
        os.makedirs(args[1], mode=0o700, exist_ok=True)
        sec, pub = os.path.join(args[1], "release.sec"), os.path.join(args[1], "release.pub")
        keynum = os.urandom(8)
        text = secret_file(os.urandom(32), keynum)
        # O_EXCL: an existing key is never overwritten
        with os.fdopen(os.open(sec, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            f.write(text)
        private, _ = load_secret(text)
        with open(pub, "x") as f:
            f.write(public_file(private, keynum))
        print("Secret key:", sec, "(mode 600, not shown)")
        print("Public key:", pub)
        print(public_file(private, keynum), end="")
    elif len(args) == 2 and args[0] == "pub":
        with open(args[1]) as f:
            private, keynum = load_secret(f.read())
        print(public_file(private, keynum), end="")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
