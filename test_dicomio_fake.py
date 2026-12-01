"""Tests dicomio logic with a FAKE pydicom (real pydicom isn't installable in my sandbox)."""
import os, sys, types, tempfile, random
import numpy as np

# ---- fake pydicom
class DS:
    def __init__(self, **kw): self.__dict__.update(kw)
    def __getattr__(self, n): raise AttributeError(n)
reg = {}
pyd = types.ModuleType("pydicom")
pyd.multival = types.SimpleNamespace(MultiValue=list)
pyd.dcmread = lambda path, **kw: reg[path]
pyd.uid = types.SimpleNamespace(generate_uid=lambda: "1.2.3")
sys.modules["pydicom"] = pyd
for name in ("pydicom.pixels", "pydicom.pixels.utils", "pydicom.pixel_data_handlers", "pydicom.pixel_data_handlers.util"):
    sys.modules[name] = types.ModuleType(name)
import dicomio, imaging

tmp = tempfile.mkdtemp()
order = list(range(6)); random.Random(1).shuffle(order)
for k in order:
    p = os.path.join(tmp, "f%d" % k)
    with open(p, "wb") as f: f.write(b"\0" * 128 + b"DICM" + b"x" * 10)
    arr = np.full((8, 10), 1000 + k, dtype=np.uint16)          # raw stored values
    reg[p] = DS(SeriesInstanceUID="S1", SOPClassUID="x", Rows=8, Columns=10, Modality="CT",
                PatientName="Doe^J", PatientID="1", StudyInstanceUID="ST", StudyDate="20250101",
                SeriesDescription="axial", SeriesNumber=2, InstanceNumber=99 - k,   # misleading numbers
                FrameOfReferenceUID="FOR", ImageOrientationPatient=[1, 0, 0, 0, 1, 0],
                ImagePositionPatient=[0, 0, 2.5 * k], PixelSpacing=[0.8, 0.6], SliceThickness=2.5,
                RescaleSlope=1, RescaleIntercept=-1024, WindowCenter=[40, 400], WindowWidth=[400, 1500],
                PhotometricInterpretation="MONOCHROME2", SamplesPerPixel=1, pixel_array=arr)
# non-DICOM + non-image files must be skipped
open(os.path.join(tmp, "notes.txt"), "w").write("hello")
open(os.path.join(tmp, "DICOMDIR"), "wb").write(b"\0" * 128 + b"DICM")
reg[os.path.join(tmp, "DICOMDIR")] = DS(DirectoryRecordSequence=[])

ser = dicomio.scan_files([tmp])
assert len(ser) == 1, ser
s = ser[0]
assert len(s.items) == 6 and [r["pos"] for r in s.items] == [0, 2.5, 5, 7.5, 10, 12.5], "sorted by position, not instance#"
assert np.allclose(s.normal, [0, 0, 1]) and s.pos_arr is not None
st = dicomio.SeriesStack(s)
info = st.get(2)
assert info["kind"] == "gray" and info["data"].dtype == np.int16 and info["data"][0, 0] == 1000 + 2 - 1024
assert info["center"] == 40 and info["width"] == 400 and info["unit"] == "HU" and info["spacing"] == (0.8, 0.6)
assert st.nearest(6.0) == 2 and st.position(4) == 10
assert dicomio.same_space(st, dicomio.SeriesStack(s)) == 1
thumb, rgb = dicomio.make_thumb(s); assert thumb.dtype == np.uint8 and not rgb
vol = dicomio.build_volume_from_series(s)
assert vol.data.shape == (6, 8, 10) and abs(vol.dz - 2.5) < 1e-9 and vol.dx == 0.6 and vol.dy == 0.8
assert (vol.center, vol.width) == (40, 400)
assert vol.data[3, 0, 0] == 1000 + 3 - 1024
ms = dicomio.MprStack(vol, "coronal", s.header)
mi = ms.get(4)
assert mi["data"].shape == (25, 10) and np.allclose(mi["spacing"], (0.6, 0.6)) and mi["label"] == "Coronal"   # 2.5 mm slices -> 0.6 mm square pixels
assert imaging.dir_label(mi["coldir"]) == "F"
# multi-frame / DICOMDIR-as-path / progress cancel
assert len(dicomio.scan_files([os.path.join(tmp, "DICOMDIR")])[0].items) == 6
assert dicomio.scan_files([tmp], progress=lambda i, n: False) == []
# series without positions falls back to instance number
for p, d in reg.items():
    if hasattr(d, "ImagePositionPatient"): del d.__dict__["ImagePositionPatient"]
s2 = dicomio.scan_files([tmp])[0]
assert s2.pos_arr is None and [r["inst"] for r in s2.items] == sorted(r["inst"] for r in s2.items)
try: dicomio.build_volume_from_series(s2); raise SystemExit("should fail")
except ValueError as e: assert "position" in str(e)
print("ALL dicomio (fake pydicom) TESTS PASSED")
