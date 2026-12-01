"""MPR accuracy tests (fake pydicom; deterministic): interpolation to square pixels, crosshair <-> row mapping,
uneven spacing + gantry tilt re-gridding through the real build_volume_from_series."""
import sys, types
import numpy as np
pyd = types.ModuleType("pydicom"); pyd.multival = types.SimpleNamespace(MultiValue=list); sys.modules["pydicom"] = pyd
for n in ("pydicom.pixels", "pydicom.pixels.utils", "pydicom.pixel_data_handlers", "pydicom.pixel_data_handlers.util"): sys.modules[n] = types.ModuleType(n)
import dicomio, imaging as im

# ---- 1. coronal / sagittal: square pixels, linear interpolation, crosshair row <-> voxel index
nz, ny, nx = 10, 6, 8
data = np.repeat(np.arange(nz, dtype=np.float32)[:, None, None], ny * nx, axis=1).reshape(nz, ny, nx)      # value = z index
vol = im.Volume(data, 5.0, 1.25, 1.25, [1, 0, 0], [0, 1, 0])
for plane, colsp in (("coronal", vol.dx), ("sagittal", vol.dy)):
    R, r = im.plane_rows(vol, plane)
    assert r == 4.0 and R == 40 and im.plane_spacing(vol, plane) == (1.25, colsp), (plane, R, r)
    img = im.mpr_slice(vol, plane, 2)
    assert img.shape[0] == R
    col = img[:, 0]                                        # head (z = nz-1) at the top
    assert abs(col[0] - (nz - 1)) < 1e-4 and abs(col[-1]) < 1e-4 and np.all(np.diff(col) <= 1e-5)       # monotonic, no staircase
    assert len(np.unique(np.round(col, 3))) > 30
    for iz in range(nz):                                   # crosshair of voxel iz sits where the interpolated value is iz
        y = R - (iz + 0.5) * r                              # same formula as MprWindow.sync
        row = int(np.floor(y))
        assert abs(img[row, 0] - iz) <= 0.5 / r * 1.0 + 1e-3, (plane, iz, img[row, 0])
        back = int(np.floor((R - (row + 0.5)) / r))         # same formula as MprWindow.on_point
        assert back == iz, (iz, back)
assert im.plane_rows(vol, "axial") == (ny, 1.0) and im.plane_spacing(vol, "axial") == (1.25, 1.25)
thin = im.Volume(data, 0.5, 1.0, 1.0, [1, 0, 0], [0, 1, 0]); assert im.plane_rows(thin, "coronal") == (nz, 1.0)       # never down-sampled
assert im.mpr_slice(thin, "coronal", 1).shape[0] == nz
huge = im.Volume(np.zeros((400, 4, 4), np.float32), 8.0, 0.5, 0.5, [1, 0, 0], [0, 1, 0]); assert im.plane_rows(huge, "coronal")[0] <= 3000
# slab + MIP still work with interpolation
assert im.mpr_slice(vol, "coronal", 3, slab=3, mode="max").shape == (40, nx)

# ---- 2. real build_volume_from_series on a tilted + uneven stack
row = np.array([1.0, 0, 0]); tilt = np.radians(25); col = np.array([0, np.cos(tilt), np.sin(tilt)]); nv = np.cross(row, col)
dx = dy = 1.0; h, w = 40, 48
depth = np.array([0, 3, 6, 9, 15, 18, 21, 24.0]); along_col = np.array([0, 2, 4, 6, 10, 12, 14, 16.0])           # tilt-like drift of the slice origin
ipps = [tuple(nv * d + col * s) for d, s in zip(depth, along_col)]
F = lambda P: 2 * P[..., 0] + 3 * P[..., 1] - 1.5 * P[..., 2] + 500                                               # linear field in patient space
yy, xx = np.mgrid[:h, :w]
slices = [F(np.array(ip) + xx[..., None] * dx * row + yy[..., None] * dy * col).astype(np.float32) for ip in ipps]
dicomio.load_slice = lambda path, frame=0, cache=True, **kw: {"kind": "gray", "data": slices[int(path) % len(slices)], "spacing": (dy, dx)}
items = [{"path": str(i), "frame": 0, "pos": float(np.dot(nv, ipps[i])), "ipp": ipps[i], "inst": i} for i in range(len(ipps))]
series = types.SimpleNamespace(items=items, pos_arr=np.array([it["pos"] for it in items]), modality="MR",
                               header=types.SimpleNamespace(ImageOrientationPatient=list(row) + list(col)))
vol2 = dicomio.build_volume_from_series(series)
assert any("tilt" in x.lower() for x in vol2.warnings) and any("uneven" in x.lower() for x in vol2.warnings), vol2.warnings
assert np.allclose(vol2.rowvec, [1, 0, 0]) and np.allclose(vol2.colvec, [0, 1, 0]) and np.allclose(vol2.normal, [0, 0, 1])
# patient-aligned grid: a linear field must keep exact finite differences along X (2/mm), Y (3/mm), Z (-1.5/mm)
cz, cy, cx = vol2.nz // 2, vol2.ny // 2, vol2.nx // 2
d0 = float(vol2.data[cz, cy, cx])
assert abs(vol2.data[cz, cy, cx + 1] - d0 - 2.0 * vol2.dx) < 0.05, (vol2.data[cz, cy, cx + 1] - d0, vol2.dx)
assert abs(vol2.data[cz, cy + 1, cx] - d0 - 3.0 * vol2.dy) < 0.05
assert abs(vol2.data[cz + 1, cy, cx] - d0 + 1.5 * vol2.dz) < 0.05
# an already regular stack takes the untouched fast path
reg_ipps = [(0.0, 0.0, 3.0 * i) for i in range(6)]
items2 = [{"path": str(i), "frame": 0, "pos": 3.0 * i, "ipp": reg_ipps[i], "inst": i} for i in range(6)]
series2 = types.SimpleNamespace(items=items2, pos_arr=np.arange(6) * 3.0, modality="MR",
                                header=types.SimpleNamespace(ImageOrientationPatient=[1, 0, 0, 0, 1, 0]))
v3 = dicomio.build_volume_from_series(series2); assert v3.nz == 6 and not v3.warnings and v3.data.dtype == np.float32
print("MPR accuracy tests OK")

# ---- 3. tilted acquisition -> the volume is re-sampled to the PATIENT axes (structures must not look tilted)
row = np.array([1.0, 0, 0]); tilt = np.radians(20); col = np.array([0, np.cos(tilt), np.sin(tilt)]); nv = np.cross(row, col)
dx = dy = 1.0; h, w = 60, 60; dz_t = 2.0
# a vertical rod along patient Z (superior) through (X, Y) = (30, 40) mm, plus a linear field for exact interpolation checks
table = np.arange(30) * 3.0                                                           # table feed along patient Z -> IPPs
ipps = [(0.0, 0.0, float(z)) for z in table]
def rod(P): return np.where((P[..., 0] - 30) ** 2 + (P[..., 1] - 40) ** 2 < 36, 1000.0, 0.0)
yy, xx = np.mgrid[:h, :w]
slices = [rod(np.array(ip) + xx[..., None] * dx * row + yy[..., None] * dy * col).astype(np.float32) for ip in ipps]
dicomio.load_slice = lambda path, frame=0, cache=True, **kw: {"kind": "gray", "data": slices[int(path) % len(slices)], "spacing": (dy, dx)}
items = [{"path": str(i), "frame": 0, "pos": float(np.dot(nv, ipps[i])), "ipp": ipps[i], "inst": i} for i in range(len(ipps))]
series = types.SimpleNamespace(items=items, pos_arr=np.array([it["pos"] for it in items]), modality="MR",
                               header=types.SimpleNamespace(ImageOrientationPatient=list(row) + list(col)))
vol3 = dicomio.build_volume_from_series(series)
assert np.allclose(vol3.rowvec, [1, 0, 0]) and np.allclose(vol3.colvec, [0, 1, 0]) and np.allclose(vol3.normal, [0, 0, 1])
assert any("aligned with the patient axes" in x for x in vol3.warnings), vol3.warnings
# coronal slice through the rod axis: the rod must be VERTICAL (same column in every row), i.e. no tilt in either direction
iy = int(np.argmax((vol3.data > 500).sum(axis=(0, 2))))
cor = im.mpr_slice(vol3, "coronal", iy)
cols = []
for r_ in range(cor.shape[0] // 4, cor.shape[0] * 3 // 4):
    xs = np.nonzero(cor[r_] > 500)[0]
    assert xs.size, r_
    cols.append(xs.mean())
assert max(cols) - min(cols) < 1.5, (min(cols), max(cols))                      # un-tilted would drift by tan(20 deg) * height
# and the sagittal view too
ix = int(np.argmax((vol3.data > 500).sum(axis=(0, 1))))
sag = im.mpr_slice(vol3, "sagittal", ix)
cols = [np.nonzero(sag[r_] > 500)[0].mean() for r_ in range(sag.shape[0] // 4, sag.shape[0] * 3 // 4)]
assert max(cols) - min(cols) < 1.5, (min(cols), max(cols))
print("tilt alignment OK; axis deviation of the input:", round(im.axis_deviation(row, col), 1), "deg")
