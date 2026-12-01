"""Qt-free tests for archives.py (deterministic)."""
import bz2, gzip, io, lzma, os, shutil, stat, subprocess, sys, tarfile, tempfile, zipfile
import archives as A

tmp = tempfile.mkdtemp()
def P(*a): return os.path.join(tmp, *a)
def dcm(n): return b"\0" * 128 + b"DICM" + (b"x%d" % n) * 50
def exp(paths, **kw):
    A._DONE.clear()
    e = A.Expander(root=P("out"), **kw)
    r = e.run(paths)
    return e, r
def files_in(paths):
    out = []
    for p in paths:
        for r, _, ns in os.walk(p):
            out += [os.path.join(r, n) for n in ns]
    return out

# detection
with zipfile.ZipFile(P("a.zip"), "w") as z:
    z.writestr("study/1.dcm", dcm(1)); z.writestr("study/2", dcm(2)); z.writestr("viewer.exe", b"MZ"); z.writestr("__MACOSX/x", b"1"); z.writestr("../evil.dcm", dcm(9)); z.writestr("..\\evil2.dcm", dcm(9))
assert A.kind(P("a.zip")) == "zip"
open(P("p.dcm"), "wb").write(dcm(5)); assert A.kind(P("p.dcm")) is None
e, r = exp([P("a.zip")])
fs = files_in(r)
names = sorted(os.path.relpath(f, r[0]) for f in fs)
assert names == [os.path.join("study", "1.dcm"), os.path.join("study", "2")], names
assert not os.path.exists(P("evil.dcm")) and not os.path.exists(P("out", "evil.dcm"))
assert len(e.warnings) == 2, e.warnings
# tar family
for mode, ext in (("w", ".tar"), ("w:gz", ".tgz"), ("w:bz2", ".tar.bz2"), ("w:xz", ".tar.xz")):
    with tarfile.open(P("t" + ext), mode) as t:
        for n in (1, 2):
            data = dcm(n); ti = tarfile.TarInfo("s/%d.dcm" % n); ti.size = len(data); t.addfile(ti, io.BytesIO(data))
        ti = tarfile.TarInfo("../../bad.dcm"); ti.size = 3; t.addfile(ti, io.BytesIO(b"abc"))
    e, r = exp([P("t" + ext)])
    assert len(files_in(r)) == 2, (ext, files_in(r))
    assert e.warnings, ext
# single-file compressions
for k, op in (("gz", gzip.open), ("bz2", bz2.open), ("xz", lzma.open)):
    with op(P("one.dcm." + k), "wb") as f: f.write(dcm(7))
    assert A.kind(P("one.dcm." + k)) == k
    e, r = exp([P("one.dcm." + k)])
    fs = files_in(r); assert len(fs) == 1 and fs[0].endswith("one.dcm") and open(fs[0], "rb").read() == dcm(7)
# nested + folder scan + plain file untouched
os.makedirs(P("folder/sub"))
shutil.copy(P("a.zip"), P("folder/sub/inner.zip")); shutil.copy(P("p.dcm"), P("folder/p.dcm"))
with zipfile.ZipFile(P("outer.zip"), "w") as z: z.write(P("a.zip"), "deep/a.zip")
e, r = exp([P("outer.zip")]); assert len(files_in(r)) >= 2 and any(f.endswith("1.dcm") for f in files_in(r))
e, r = exp([P("folder")]); assert r[0] == P("folder") and len(r) == 2 and len(files_in(r[1:])) == 2
e, r = exp([P("p.dcm")]); assert r == [P("p.dcm")]
# depth limit
cur = P("a.zip")
for i in range(5):
    nxt = P("n%d.zip" % i)
    with zipfile.ZipFile(nxt, "w") as z: z.write(cur, "x.zip")
    cur = nxt
e, r = exp([cur]); assert len(r) <= 4
# corrupt / missing tools
open(P("bad.zip"), "wb").write(b"PK\x03\x04garbage")
e, r = exp([P("bad.zip")]); assert r == [] and e.warnings
open(P("x.rar"), "wb").write(b"Rar!\x1a\x07\x00" + b"0" * 50)
_ft = A.find_tools; A.find_tools = lambda: []
e, r = exp([P("x.rar")]); assert r == [] and "7-Zip" in e.warnings[0], e.warnings
A.find_tools = _ft
# password zip: zipfile can't create encrypted, so patch flag bits via fake
class FI:  # simulate NeedPassword with no callback
    pass
if sys.platform != 'win32':   # needs a POSIX executable script
    # external tool command + password retry using a fake 7z script
    fake = P("fake7z.py")
    import textwrap
    open(fake, "w").write(textwrap.dedent('''\
    #!/usr/bin/env python3
    import sys, os
    a = sys.argv[1:]
    out = [x for x in a if x.startswith("-o")][0][2:]
    pw = [x for x in a if x.startswith("-p")]
    if not pw or pw[0] != "-pgood":
        print("ERROR: Wrong password"); sys.exit(2)
    os.makedirs(out, exist_ok=True); open(os.path.join(out, "1.dcm"), "wb").write(b"D" * 200)
    '''))
    os.chmod(fake, 0o755)
    A.find_tools = lambda: [("7z", fake)]
    cmd = A.build_cmd("7z", fake, P("x.rar"), "/d", "pw"); assert "-o/d" in cmd and "-ppw" in cmd and cmd[-2] == "--"
    tries = []
    def cb(name, attempt):
        tries.append(attempt); return "good" if attempt == 1 else "bad"
    e, r = exp([P("x.rar")], password_cb=cb); assert tries == [0, 1] and len(files_in(r)) == 1, (tries, e.warnings)
    e, r = exp([P("x.rar")], password_cb=lambda n, a: "bad"); assert r == [] and "password" in e.warnings[0].lower()
    e, r = exp([P("x.rar")]); assert r == [] and "password" in e.warnings[0].lower()
    A.find_tools = _ft
# cancel
def stop(d, t, text): return False
e, r = exp([P("a.zip")], progress=stop); assert r == []
# safe_parts
assert A.safe_parts("a/../b") is None and A.safe_parts("C:\\x\\y.dcm") == ["x", "y.dcm"] and A.safe_parts("a/b:c") == ["a", "b_c"]
# purge
old = P("out", "old"); os.makedirs(old); os.utime(old, (1, 1)); A.purge_old(P("out")); assert not os.path.exists(old), "purge"
A.cleanup(e.dirs)
shutil.rmtree(tmp, ignore_errors=True)
print("archives tests OK")
