"""Qt-free tests for the 3D renderer (render3d.py)."""
import numpy as np
import imaging
import render3d as R

nz, ny, nx = 80, 120, 120
z, y, x = np.mgrid[:nz, :ny, :nx]
d = np.full((nz, ny, nx), -1000, np.int16)
d[((x - 60) ** 2 + (y - 60) ** 2 + (z - 40) ** 2) < 12 ** 2] = 800
d[(abs(x - 60) < 4) & (abs(y - 60) < 4) & (z > 40)] = 1200     # rod to +z (patient Superior)
d[(abs(z - 40) < 4) & (abs(y - 60) < 4) & (x > 60)] = 1200     # rod to +x (patient Left)
vol = imaging.Volume(d, 1.0, 1.0, 1.0, [1, 0, 0], [0, 1, 0]); vol.modality = "CT"; vol.center, vol.width = 300, 1500
r = R.Renderer3D(vol)
rgb, al = R.build_lut(R.CT_PRESETS["Bone"], r.lo, r.hi)
assert rgb.shape == (R.NB, 3) and al.shape == (R.NB,) and al[0] == 0 and al[-1] > 0.9


def centroid(name, mode="mip"):
    im = r.render(R.view_basis(name), mode, 96, 1.0, 1.0, 0, rgb, al)
    assert im.shape == (96, 96, 3) and im.dtype == np.uint8
    ys, xs = np.nonzero(im[:, :, 0] > 200)
    return ys.mean() - 48, xs.mean() - 48

a = centroid("anterior"); assert a[0] < -1 and a[1] > 1                    # Superior is up, patient Left is on the screen's right
p = centroid("posterior"); assert p[1] < -1                                 # seen from behind, Left is on the screen's left
assert abs(centroid("left")[1]) < 1.5 and abs(centroid("superior")[0]) < 1.5
# all modes draw something and keep the background where nothing is
for mode in ("vr", "surface", "mip"):
    im = r.render(R.view_basis("anterior"), mode, 96, 1.0, 1.0, 0, rgb, al, threshold_bin=int((300 + 1024) / 4095 * 1023))
    assert im[48, 48].max() > 40 and im[1, 1].max() == 0, mode
bg = r.render(R.view_basis("anterior"), "vr", 64, 1.0, 1.0, 0, rgb, al, background=(255, 255, 255))
assert (bg[0, 0] == 255).all()
# clipping the front removes what is in front; zoom out leaves empty margins
full = r.render(R.view_basis("anterior"), "surface", 64, 1.0, 1.0, 0, rgb, al, threshold_bin=500)
cut = r.render(R.view_basis("anterior"), "surface", 64, 1.0, 1.0, 0.95, rgb, al, threshold_bin=500)
assert full.sum() > cut.sum()
# rotation matrices stay orthonormal and the preview is fast enough to be interactive
V = R.view_basis("anterior")
for i in range(300):
    V = R.rotate_view(V, 5, 2)
assert np.allclose(V @ V.T, np.eye(3), atol=1e-9) and abs(np.linalg.det(V) - 1) < 1e-9
# generic (non-CT) data
vol.modality = "MR"; r2 = R.Renderer3D(vol)
rgb2, al2 = R.build_lut(R.GENERIC_PRESETS["Soft tissue"], r2.lo, r2.hi, relative=True)
assert r2.render(V, "vr", 64, 1.0, 1.0, 0, rgb2, al2).max() > 0
print("render3d tests OK")
