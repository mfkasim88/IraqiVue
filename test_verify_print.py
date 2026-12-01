"""Qt-free tests: verify.py report and printlayout.py page maths."""
import types
import numpy as np
import printlayout as P
import verify

ds = types.SimpleNamespace(Rows=512, Columns=512, Modality="CT", BitsAllocated=16, BitsStored=12, HighBit=11, PixelRepresentation=0,
                           PhotometricInterpretation="MONOCHROME2", SamplesPerPixel=1, RescaleSlope=1, RescaleIntercept=-1024,
                           PixelSpacing=[0.7, 0.7], ImageOrientationPatient=[1, 0, 0, 0, 1, 0], ImagePositionPatient=[0, 0, 5],
                           GantryDetectorTilt=15.0, LossyImageCompression="01", InstanceNumber=4)
info = {"kind": "gray", "data": (np.arange(100).reshape(10, 10) - 500).astype(np.float32), "unit": "HU", "modality": "CT",
        "spacing": (0.7, 0.7), "center": 40, "width": 400, "path": "a.dcm", "frame": 0, "rowdir": [1, 0, 0], "coldir": [0, 1, 0], "mono1": False}
ser = types.SimpleNamespace(items=[{"inst": i} for i in range(5)], pos_arr=np.array([0, 3, 6, 12, 15.0]))
rep = verify.build_report(ds, info, ser, 2)
txt = verify.format_text(rep)
assert "3 of 5" in txt and "Gantry tilt" in txt and "Lossy" in txt and "Gaps in the series" in txt
assert "-500  to  -401 HU" in txt and "524  to  623" in txt
ok = verify.build_report(types.SimpleNamespace(PixelSpacing=[1, 1], RescaleIntercept=-1024), dict(info, spacing=(1, 1)),
                         types.SimpleNamespace(items=[{"inst": i} for i in range(4)], pos_arr=np.array([0, 3, 6, 9.0])), 0)
assert ok["warnings"] == [], ok["warnings"]
nosp = verify.build_report(None, dict(info, spacing=None, path=None, rowdir=None, coldir=None), None, 0)
assert any("pixel spacing" in w.lower() for w in nosp["warnings"]) and any("orientation" in w.lower() for w in nosp["warnings"])
dup = verify.build_report(None, info, types.SimpleNamespace(items=[{"inst": 1}] * 3, pos_arr=np.array([0, 0, 3.0])), 0)
assert any("duplicate" in w for w in dup["warnings"])
assert P.pick_indices(10, 2, 3) == [2, 5, 8] and P.pick_indices(10, 0, 1, 4) == [0, 1, 2, 3] and P.pick_indices(5, 9) == []
assert P.pages_needed(10, 4) == 3 and P.pages_needed(0, 4) == 1 and P.pages_needed(8, 4) == 2
c = P.grid_cells(0, 0, 100, 100, 2, 2, 10); assert len(c) == 4 and c[0] == (0, 0, 45, 45) and c[3] == (55, 55, 45, 45)
assert P.fit_rect(200, 100, (0, 0, 100, 100)) == (0.0, 25.0, 100.0, 50.0) and P.fit_rect(0, 5, (0, 0, 9, 9))[2] == 0
h = P.header_lines(types.SimpleNamespace(PatientName="Doe^John", PatientID="7", StudyDescription="CT brain", StudyDate="20250101"), False)
assert "Doe John" in h[0] and "ID 7" in h[0] and "CT brain" in h[1]
hh = P.header_lines(types.SimpleNamespace(PatientName="Doe^John"), True); assert "Doe" not in hh[0]
print("verify + print layout tests OK")
