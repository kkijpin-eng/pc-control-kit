"""Writes tests/release_cases.json (or the path given): the table every implementation of the release rules (python in
files/release.py, sh in router/pc-wake-update) must give the same answer on. Edit the cases here and run it again:

    python3 -B tests/make_release_cases.py

tests/test_release.py checks that the committed table is what this makes, and that python gives each row's answer.
Every row marked refused is checked here to be refused by python, and every accepted one accepted."""
import base64, hashlib, json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "files"))
import release

NAMES = sorted(release.ASSETS)
def h(n): return hashlib.sha256(n.encode()).hexdigest()
def lines(version="v1.2", date="2026-12-12", names=NAMES, extra=()):
    out = ["pc-control " + version, "released " + date] + ["%s  %s" % (h(n), n) for n in names] + list(extra)
    return out
def text(ls, end="\n"): return "\n".join(ls) + end

manifests = []
def case(name, t, ok=None):
    if ok is None: ok = True
    e = {"name": name, "text": t, "ok": ok}
    manifests.append(e)

case("a complete manifest", text(lines()))
case("lines in another order", text(lines()[:2] + list(reversed(lines()[2:]))))
case("a one part version", text(lines("v1")))
case("a three part version", text(lines("v1.2.3")))
case("the largest version", text(lines("v999999.999999.999999")))
case("a date that is only checked for its shape", text(lines(date="2026-02-31")))
case("leading zeros in a version", text(lines("v01.002")))
bad = {
 "no newline at the end": text(lines(), ""),
 "two newlines at the end": text(lines(), "\n\n"),
 "a blank line in the middle": text(lines()[:5] + [""] + lines()[5:]),
 "carriage returns": text(lines()).replace("\n", "\r\n"),
 "a NUL byte": text(lines()).replace("released", "relea\0sed"),
 "a character that is not ASCII": text(lines()).replace("released 2026", "released 2026").replace("pc-control v", "pc-control v") .replace("2026-12-12", "2026-12-1é"),
 "no header": text(lines()[1:]),
 "a header without the v": text(lines("1.2")),
 "a header with another name": text(lines()).replace("pc-control v1.2", "other v1.2"),
 "a four part version": text(lines("v1.2.3.4")),
 "a version part of seven digits": text(lines("v1234567")),
 "a version with a sign": text(lines("v+1")),
 "no date line": text([lines()[0]] + lines()[2:]),
 "a date with a bad month": text(lines(date="2026-13-01")),
 "a date with a bad day": text(lines(date="2026-12-32")),
 "a date with short parts": text(lines(date="2026-1-1")),
 "a hash in capitals": text(lines()).replace(h("stats.py"), h("stats.py").upper()),
 "a hash of 63 characters": text(lines()).replace(h("stats.py"), h("stats.py")[:63]),
 "a hash of 65 characters": text(lines()).replace(h("stats.py"), h("stats.py") + "0"),
 "one space between hash and name": text(lines()).replace(h("stats.py") + "  ", h("stats.py") + " "),
 "three spaces between hash and name": text(lines()).replace(h("stats.py") + "  ", h("stats.py") + "   "),
 "a tab between hash and name": text(lines()).replace(h("stats.py") + "  ", h("stats.py") + "\t"),
 "a space at the end of a line": text(lines()).replace("stats.py\n", "stats.py \n"),
 "a file that is not known": text(lines(extra=[h("evil.sh") + "  evil.sh"])),
 "a name with a slash": text([l.replace("  stats.py", "  sub/stats.py") for l in lines()]),
 "a name that climbs out": text([l.replace("  stats.py", "  ../stats.py") for l in lines()]),
 "a file listed twice": text(lines(extra=[h("stats.py") + "  stats.py"])),
 "a known file missing": text(lines(names=[n for n in NAMES if n != "pc-control.deb"])),
 "only the header": text(lines(names=[])),
 "an empty manifest": "",
 "too many lines": text(lines(extra=["x"] * 20)),
 "more than 16 KB": text(lines(extra=["x" * 17000])),
}
for k, v in bad.items(): case(k, v, False)

# every refusal must be for the reason named: a case that is not refused for it proves nothing
for m in manifests:
    try:
        r = release.parse_manifest(m["text"].encode("utf-8"))
        assert m["ok"], m["name"]
        m["version"], m["date"] = r.version, r.date
    except release.ReleaseError:
        assert not m["ok"], m["name"]

def pubfile(i, comment="untrusted comment: pc-control release key %d"):
    keynum = bytes([i] * 8); pub = hashlib.sha256(b"key%d" % i).digest()
    return keynum, comment % i + "\n" + base64.b64encode(b"Ed" + keynum + pub).decode() + "\n"
k = [pubfile(i) for i in range(1, 5)]
keysets = []
def ks(name, t, ok, nums=()):
    keysets.append({"name": name, "text": t, "ok": ok, "keynums": [n.hex() for n in nums]})
ks("one key", k[0][1], True, [k[0][0]])
ks("two keys", k[0][1] + k[1][1], True, [k[0][0], k[1][0]])
ks("three keys", "".join(x[1] for x in k[:3]), True, [x[0] for x in k[:3]])
ks("four keys", "".join(x[1] for x in k), False)
ks("no keys", "", False)
ks("a key listed twice", k[0][1] + k[0][1], False)
ks("two keys with one key number", k[0][1] + "untrusted comment: x\n" + base64.b64encode(b"Ed" + k[0][0] + hashlib.sha256(b"other").digest()).decode() + "\n", False)
ks("no comment line", k[0][1].split("\n", 1)[1], False)
ks("another comment line", k[0][1].replace("untrusted comment:", "comment:"), False)
ks("a comment of 121 characters", "untrusted comment: " + "x" * 102 + "\n" + k[0][1].split("\n", 1)[1], False)
ks("a comment of 120 characters", "untrusted comment: " + "x" * 101 + "\n" + k[0][1].split("\n", 1)[1], True, [k[0][0]])
ks("a key line that is too short", k[0][1].replace("\n", "A\n", 2)[:-1] if False else k[0][1].split("\n")[0] + "\n" + base64.b64encode(b"Ed" + k[0][0] + b"x" * 31).decode() + "\n", False)
ks("a key line that is too long", k[0][1].split("\n")[0] + "\n" + base64.b64encode(b"Ed" + k[0][0] + b"x" * 33).decode() + "\n", False)
ks("the hashed kind (ED)", k[0][1].split("\n")[0] + "\n" + base64.b64encode(b"ED" + k[0][0] + hashlib.sha256(b"key1").digest()).decode() + "\n", False)
ks("a key line that is not base64", k[0][1].split("\n")[0] + "\n" + "!" * 56 + "\n", False)
ks("carriage returns", k[0][1].replace("\n", "\r\n"), False)
ks("no newline at the end", k[0][1][:-1], False)
ks("a blank line after a key", k[0][1] + "\n", False)
ks("a blank line between keys", k[0][1] + "\n" + k[1][1], False)
ks("an odd number of lines", k[0][1] + k[1][1].split("\n")[0] + "\n", False)
for label, ch in (("a DEL", "\x7f"), ("a tab", "\t"), ("an escape", "\x1b"), ("a bell", "\x07"), ("a form feed", "\x0c"), ("a vertical tab", "\x0b")):
    ks(label + " in the comment", k[0][1].replace("release key", "release" + ch + "key"), False)
ks("a DEL in the key line", k[0][1][:-5] + "\x7f" + k[0][1][-5:], False)
ks("a space and a tilde in the comment (the first and the last printable)", k[0][1].replace("release key", "release  ~key"), True, [k[0][0]])
ks("a character that is not ASCII", k[0][1].replace("release key", "release kéy"), False)
for e in keysets:
    try:
        r = release.parse_keys(e["text"].encode("utf-8"))
        assert e["ok"], e["name"]
        assert [x.keynum.hex() for x in r] == e["keynums"], e["name"]
    except release.ReleaseError:
        assert not e["ok"], e["name"]

versions = {
 "valid": ["v0", "v1", "v1.2", "v1.2.3", "v01.002", "v999999.999999.999999", "v10.0.0"],
 "invalid": ["", "v", "1.2", "V1.2", "v1.", "v.1", "v1..2", "v1.2.3.4", "v1234567", "v1.2 ", " v1.2", "v1.2\n", "v-1", "v+1",
             "v1_0", "v١٢", "v1.2-rc1", "v1,2", "vx", "v1.2.x", "v 1"],
 "compare": [["v1.2", "v1.2.1", -1], ["v1.2.1", "v1.2", 1], ["v1.2.1", "v1.3", -1], ["v1.2", "v1.2", 0],
             ["v1.2", "v1.2.0", -1], ["v1.2.0", "v1.2", 1], ["v2", "v1.9.9", 1], ["v1.10", "v1.9", 1], ["v1.9", "v1.10", -1],
             ["v1.2.10", "v1.2.9", 1], ["v999999", "v999998.999999.999999", 1], ["v0", "v0.0", -1], ["v1", "v1.0.0", -1],
             ["v1.02", "v1.2", 0], ["v1.2.3", "v1.2.3", 0], ["v3", "v2.99.99", 1], ["v1.0.1", "v1.1", -1]],
}
for v in versions["valid"]: release.parse_version(v)
for v in versions["invalid"]:
    try: release.parse_version(v); raise SystemExit("accepted " + repr(v))
    except release.ReleaseError: pass
for a, b, r in versions["compare"]: assert release.compare(a, b) == r, (a, b)

out = {"about": "Cases every implementation of the release rules (python in files/release.py, sh in router/pc-wake-update) must give the same answer on. A manifest, a key file or a version is either accepted (with what it holds) or refused.",
       "versions": versions, "manifests": manifests, "keysets": keysets}
with open(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "release_cases.json"), "w") as f:
    json.dump(out, f, indent=1, ensure_ascii=True); f.write("\n")
print(len(manifests), "manifests", len(keysets), "keysets")
