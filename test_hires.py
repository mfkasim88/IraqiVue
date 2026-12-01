"""High-resolution handling: dtype choice, byte-budget cache, per-frame reads, memory-safe MPR volumes."""
import os, sys, types, tempfile
import numpy as np
exec(open("test_dicomio_fake.py").read().split("tmp = tempfile.mkdtemp()")[0])          # reuse the fake pydicom set-up (DS, reg, dicomio, imaging)

# ---- rescale_data picks the smallest exact dtype
u = np.array([[0, 500, 65535]], np.uint16)
r = dicomio.rescale_data(u, 1.0, 0.0); assert r.dtype == np.uint16 and r.max() == 65535                    # DR/mammo 16-bit stays uint16 (no float copy)
r = dicomio.rescale_data(np.array([[0, 4095]], np.uint16), 1.0, -1024.0); assert r.dtype == np.int16 and list(r[0]) == [-1024, 3071]
r = dicomio.rescale_data(np.array([[0, 60000]], np.uint16), 1.0, -1024.0); assert r.dtype == np.float32 and r[0, 1] == 58976.0
r = dicomio.rescale_data(np.array([[100, 65000]], np.uint16), 1.0, -50.0); assert r.dtype == np.uint16 and list(r[0]) == [50, 64950]
r = dicomio.rescale_data(np.array([[0, 60000]], np.uint16), 1.0, -40000.0); assert r.dtype == np.float32 and r[0, 1] == 20000.0
r = dicomio.rescale_data(np.array([[1, 2]], np.int16), 1.0, 0.0); assert r.dtype == np.int16
r = dicomio.rescale_data(np.array([[10, 20]], np.uint16), 0.5, 3.0); assert r.dtype == np.float32 and list(r[0]) == [8.0, 13.0]
assert dicomio.rescale_data(np.array([[3000, 100]], np.int16), 1.0, -1000.0).tolist() == [[2000, -900]]
print("  ok rescale_data")

# ---- byte-budget cache
c = dicomio.ImageCache(budget=2_500_000, max_items=100)
for k in range(6): c.put(k, {"data": np.zeros(500_000, np.uint8)})                                           # 0.5 MB each
assert list(c.d) == [1, 2, 3, 4, 5] or len(c.d) == 5, list(c.d)
c.get(1); c.put(9, {"data": np.zeros(500_000, np.uint8)}); assert 1 in c.d and 2 not in c.d, list(c.d)       # LRU touch protects entry 1
big = {"data": np.zeros(3_000_000, np.uint8)}; c.put("big", big); assert "big" in c.d and len(c.d) == 1      # one oversized image is still kept
pyr_img = {"data": np.zeros(1000, np.uint8), "pyr": [np.zeros(1000, np.uint8), np.zeros(400_000, np.uint8)]}
assert dicomio.info_nbytes(pyr_img) == 401_000                                                              # pyramid memory is counted
c2 = dicomio.ImageCache(budget=10**9, max_items=3)
for k in range(5): c2.put(k, {"data": np.zeros(10, np.uint8)})
assert len(c2.d) == 3
os.environ["IRAQIVUE_CACHE_MB"] = "64"; assert dicomio.cache_budget() == 64 * 2 ** 20; del os.environ["IRAQIVUE_CACHE_MB"]
assert 512 * 2 ** 20 <= dicomio.cache_budget() <= 4 * 2 ** 30
os.environ["IRAQIVUE_VOLUME_MB"] = "7"; assert dicomio.volume_limit() == 7 * 2 ** 20; del os.environ["IRAQIVUE_VOLUME_MB"]
print("  ok byte-budget cache (ram=%.1f GB -> cache %.0f MB, volume %.0f MB)" % (dicomio.total_ram() / 2 ** 30, dicomio.cache_budget() / 2 ** 20, dicomio.volume_limit() / 2 ** 20))

# ---- 30 MP image through load_slice keeps uint16 and the pyramid memory is accounted for
tmp = tempfile.mkdtemp(); p = os.path.join(tmp, "mammo"); open(p, "wb").write(b"\0" * 128 + b"DICM")
rng = np.random.default_rng(3); mammo = rng.integers(0, 16383, (5500, 5500), dtype=np.uint16); mammo[100, 100] = 40000
reg[p] = DS(SeriesInstanceUID="M", Rows=5500, Columns=5500, Modality="MG", PhotometricInterpretation="MONOCHROME1", SamplesPerPixel=1,
            ImagerPixelSpacing=[0.07, 0.07], pixel_array=mammo)
info = dicomio.load_slice(p, cache=False)
assert info["kind"] == "gray" and info["data"].dtype == np.uint16 and info["mono1"] and info["spacing"] == (0.07, 0.07)
assert info["data"][100, 100] == 40000 and info["center"] > 0 and info["width"] >= 1
lv = imaging.build_pyramid(info["data"]); info["pyr"] = lv
assert len(lv) >= 3 and dicomio.info_nbytes(info) > info["data"].nbytes
print("  ok 30 MP uint16 MONOCHROME1 image, %d pyramid levels, %.0f MB total" % (len(lv), dicomio.info_nbytes(info) / 1e6))

# ---- native multi-frame: one frame is read without touching the others
class TS:
    is_compressed = False; is_little_endian = True
nf, R, C = 5, 40, 50
frames = np.stack([np.full((R, C), 100 * (k + 1), np.uint16) for k in range(nf)])
ds = DS(file_meta=DS(TransferSyntaxUID=TS()), BitsAllocated=16, SamplesPerPixel=1, PixelRepresentation=0, Rows=R, Columns=C, NumberOfFrames=nf,
        PixelData=frames.tobytes())
for k in (0, 3, 4): assert (dicomio.native_frame(ds, k) == 100 * (k + 1)).all() and dicomio.native_frame(ds, k).dtype == np.uint16
ds_s = DS(file_meta=DS(TransferSyntaxUID=TS()), BitsAllocated=16, SamplesPerPixel=1, PixelRepresentation=1, Rows=2, Columns=2, NumberOfFrames=2, PixelData=np.array([[[-5, 7], [1, 2]], [[3, 4], [5, -6]]], "<i2").tobytes())
assert dicomio.native_frame(ds_s, 1)[1, 1] == -6 and dicomio.native_frame(ds_s, 0)[0, 0] == -5
rgbf = np.arange(2 * 3 * 4 * 3, dtype=np.uint8).reshape(2, 3, 4, 3)
ds_r = DS(file_meta=DS(TransferSyntaxUID=TS()), BitsAllocated=8, SamplesPerPixel=3, PlanarConfiguration=0, PixelRepresentation=0, Rows=3, Columns=4, NumberOfFrames=2, PixelData=rgbf.tobytes())
assert (dicomio.native_frame(ds_r, 1) == rgbf[1]).all()
class TSC: is_compressed = True; is_little_endian = True
assert dicomio.native_frame(DS(file_meta=DS(TransferSyntaxUID=TSC()), BitsAllocated=16, SamplesPerPixel=1, Rows=1, Columns=1, PixelData=b"xx"), 0) is None
ds_big = DS(file_meta=DS(TransferSyntaxUID=TS()), BitsAllocated=16, SamplesPerPixel=1, PixelRepresentation=0, Rows=R, Columns=C, NumberOfFrames=nf, PixelData=frames.tobytes(),
            pixel_array=property(lambda s: (_ for _ in ()).throw(AssertionError("pixel_array must not be decoded"))))
assert (dicomio.frame_pixels(ds, 2) == 300).all()
print("  ok native multi-frame frame access (uint16, int16, RGB, compressed->None)")

# ---- memory-safe MPR volume: forced low limit -> in-plane reduction + warning + spacing doubled
tmp = tempfile.mkdtemp()
for k in range(8):
    p = os.path.join(tmp, "v%d" % k); open(p, "wb").write(b"\0" * 128 + b"DICM")
    reg[p] = DS(SeriesInstanceUID="V", SOPClassUID="x", Rows=200, Columns=240, Modality="CT", PatientName="A", PatientID="1", StudyInstanceUID="ST", StudyDate="20250101",
                SeriesNumber=1, InstanceNumber=k, FrameOfReferenceUID="F", ImageOrientationPatient=[1, 0, 0, 0, 1, 0], ImagePositionPatient=[0, 0, 3.0 * k],
                PixelSpacing=[0.5, 0.4], RescaleSlope=1, RescaleIntercept=-1024, PhotometricInterpretation="MONOCHROME2", SamplesPerPixel=1,
                pixel_array=np.full((200, 240), 1024 + 10 * k, np.uint16))
s = dicomio.scan_files([tmp])[0]
v_full = dicomio.build_volume_from_series(s); assert v_full.data.shape == (8, 200, 240) and not v_full.warnings and v_full.dy == 0.5
limit = 8 * 200 * 240 * 2 // 2                                                                               # half of the full size -> needs 2x reduction
import dicomio as dm
dm.volume_limit = lambda: limit
v = dm.build_volume_from_series(s)
assert v.data.shape[0] == 8 and v.data.shape[1] == 100 + 0 * 1 and v.data.shape[2] == 120, v.data.shape
assert abs(v.dy - 1.0) < 1e-9 and abs(v.dx - 0.8) < 1e-9 and abs(v.dz - 3.0) < 1e-9 and v.warnings and "reduced 2x" in v.warnings[0], (v.dy, v.dx, v.warnings)
assert (v.data[5] == 10 * 5).all() and v.data.nbytes <= limit
print("  ok MPR volume reduced to fit memory:", v.data.shape, v.warnings[0][:48])
print("ALL hi-res TESTS PASSED")
