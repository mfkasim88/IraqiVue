import os, sys, tempfile, types, shutil, discs
DOT = "" if sys.platform.startswith("win") else "."      # Windows drops a trailing dot from file names
r = tempfile.mkdtemp(); os.makedirs(r + "/DICOM/S0001"); os.makedirs(r + "/VIEWER")
for n in ("I0001;1", "i0002" + DOT, "I0003"): open(r + "/DICOM/S0001/" + n, "wb").write(b"x" * 5)
open(r + "/VIEWER/big.dll", "wb").write(b"y" * 100); open(r + "/dicomdir;1", "wb").write(b"d")
assert discs.find_dicomdir(r).lower().endswith(("dicomdir;1", "dicomdir"))
assert discs.resolve(r, ["DICOM", "S0001", "I0001"]).endswith("I0001;1")
assert discs.resolve(r, ["dicom", "s0001", "I0002"]).endswith("i0002" + DOT)
assert discs.resolve(r, ["DICOM", "S0001", "NOPE"]) is None
ds = types.SimpleNamespace(DirectoryRecordSequence=[types.SimpleNamespace(ReferencedFileID=x) for x in
        (["DICOM", "S0001", "I0001"], ["DICOM", "S0001", "I0002"], None, ["DICOM", "S0001", "I0003"], ["DICOM", "S0001", "GONE"], "I0001")]
        + [types.SimpleNamespace()])
files, missing = discs.referenced_files(ds, r)
assert len(files) == 3 and missing == 2, (files, missing)               # "I0001" alone (str) is not found at the root
fl, note = discs.disc_file_list(r, lambda p, force=True: ds); assert len(fl) == 4 and "DICOMDIR" in note and not any("big.dll" in f for f in fl)
fl, note = discs.disc_file_list(r, lambda p, force=True: 1 / 0); assert any("big.dll" in f for f in fl) and "every file" in note
d = tempfile.mkdtemp(); calls = []
out, bad = discs.copy_files(files, r, d, progress=lambda i, n, name: calls.append(name))
assert not bad and sorted(os.path.basename(o) for o in out) == ["I0001", "I0003", "i0002"], out
assert all(open(o, "rb").read() == b"x" * 5 for o in out) and len(calls) == 3
# unreadable file: reported, partial output removed, others still copied
real = discs._copy_one
def flaky(src, dst, retries, cancel):
    if src.endswith("i0002" + DOT): raise OSError("CRC error")
    return real(src, dst, retries, cancel)
discs._copy_one = flaky; d2 = tempfile.mkdtemp()
out, bad = discs.copy_files(files, r, d2); assert len(out) == 2 and len(bad) == 1 and "CRC" in bad[0][1]
discs._copy_one = real
# retry_read
n = {"c": 0}
def f():
    n["c"] += 1
    if n["c"] < 3: raise OSError("busy")
    return 7
assert discs.retry_read(f, 3, 0.01) == 7 and n["c"] == 3
try: discs.retry_read(lambda: (_ for _ in ()).throw(OSError("dead")), 1, 0.01); assert 0
except OSError: pass
# cancel
out, bad = discs.copy_files(files, r, tempfile.mkdtemp(), cancel=lambda: True); assert out == []
print("discs OK", discs.optical_drives()[:1])
