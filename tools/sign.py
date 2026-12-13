"""Sign a release manifest with the release key. Prints nothing secret, and writes only the signature.

    python3 tools/sign.py manifest                 reads the key from the environment (RELEASE_KEY)
    python3 tools/sign.py manifest --key FILE      or from a key file made by release_key.py, to sign by hand
    python3 tools/sign.py manifest -o OTHER.sig    where the signature goes (default: manifest.sig beside it)

RELEASE_KEY, or the file, may be the whole usign secret key file or only its key line (what CI keeps).
It signs only a well formed manifest, and only with a key that files/release-keys.pub lists (--trusted FILE for
another list): a wrong secret or a stray file is refused here, before anything is published. The signature is
checked again before it is written."""
import argparse
import base64
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "files"))
sys.path.insert(0, HERE)
import release  # noqa: E402
import release_key  # noqa: E402


def signature_file(private, keynum, message):
    """What usign and signify write: a comment line, then base64 of 'Ed' + keynum + the 64 byte signature."""
    body = b"Ed" + keynum + private.sign(message)
    return ("untrusted comment: signature from pc-control release key " + keynum.hex() + "\n"
            + base64.b64encode(body).decode() + "\n")


def sign(manifest, secret_text, trusted):
    """The signature file's text for `manifest` (bytes). Refuses what it should not sign."""
    release.parse_manifest(manifest)  # only a release manifest is ever signed
    try:
        private, keynum = release_key.load_secret(secret_text)
    except (ValueError, TypeError):  # never repeat what was read
        raise release.ReleaseError("The secret key is not a usable key")
    if keynum not in {k.keynum for k in trusted}:
        raise release.ReleaseError("This key (%s) is not one that releases are trusted with" % keynum.hex())
    text = signature_file(private, keynum, manifest)
    release.verify(manifest, text.encode(), trusted)
    return text


def main(argv):
    parser = argparse.ArgumentParser(description="Sign a release manifest.")
    parser.add_argument("manifest")
    parser.add_argument("--key", help="a secret key file; without it, the environment variable RELEASE_KEY")
    parser.add_argument("--trusted", default=os.path.join(HERE, "..", "files", "release-keys.pub"))
    parser.add_argument("-o", "--out")
    args = parser.parse_args(argv)
    try:
        if args.key:
            with open(args.key, encoding="ascii") as f:
                secret = f.read(4096)
        else:
            secret = os.environ.get("RELEASE_KEY", "")
            if not secret.strip():
                raise release.ReleaseError("No key: set RELEASE_KEY or pass --key FILE")
        with open(args.manifest, "rb") as f:
            manifest = f.read(release.MANIFEST_MAX + 1)
        with open(args.trusted, "rb") as f:
            trusted = release.parse_keys(f.read(release.KEYS_MAX + 1))
        text = sign(manifest, secret, trusted)
        out = args.out or args.manifest + ".sig"
        with open(out, "x", encoding="ascii") as f:  # an existing signature is never overwritten
            f.write(text)
    except (release.ReleaseError, OSError, UnicodeError) as e:
        sys.exit("Not signed: %s" % (e if isinstance(e, release.ReleaseError) else type(e).__name__))
    print("Signed %s: %s" % (args.manifest, out))


if __name__ == "__main__":
    main(sys.argv[1:])
