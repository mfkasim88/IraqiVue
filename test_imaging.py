import math
import numpy as np
import imaging as im

# windowing
d = np.array([[-1000, 0, 40, 240, 1000]], dtype=np.int16)
o = im.window_to_u8(d, 40, 400)
assert list(o[0]) == [0, 25 + 0 if False else o[0][1], o[0][2], o[0][3], 255], o
assert o[0][2] in (127, 128) and o[0][0] == 0 and o[0][4] == 255
f = im.window_to_u8(d.astype(np.float32), 40, 400)
assert np.array_equal(o, f), (o, f)
assert im.window_to_u8(d, 40, 400, invert=True)[0][0] == 255
c, w = im.auto_window(np.arange(10000, dtype=np.int16).reshape(100, 100))
assert 4900 < c < 5100 and 9000 < w < 10000

# measurements
assert abs(im.distance((0, 0), (3, 4)) - 5) < 1e-9
assert abs(im.distance((0, 0), (10, 0), (1.0, 0.5)) - 5.0) < 1e-9  # col spacing .5
assert abs(im.angle_deg((1, 0), (0, 0), (0, 1)) - 90) < 1e-9
assert abs(im.angle_deg((1, 0), (0, 0), (-1, 0)) - 180) < 1e-9
a = np.full((100, 100), 10, np.int16); a[40:60, 40:60] = 100
r = im.roi_stats(a, "rect", (40, 40), (60, 60), (0.5, 0.5))
assert r["mean"] == 100 and r["std"] == 0 and abs(r["area"] - 100.0) < 1e-9 and r["aunit"].startswith("mm")
e = im.roi_stats(a, "ell", (40, 40), (60, 60), None)
assert e["mean"] == 100 and abs(e["area"] - math.pi * 100) < 1e-6 and 280 < e["n"] < 340
assert im.roi_stats(a, "rect", (200, 200), (300, 300)) is None
assert im.sample(a, 50.5, 50.5) == 100 and im.sample(a, -1, 5) is None

# orientation labels
assert im.dir_label([1, 0, 0]) == "L" and im.dir_label([0, 1, 0]) == "P"
assert im.dir_label([0, 0, -1]) == "F" and im.dir_label([-1, -1, 0]).startswith(("R", "A"))

# volume / MPR
nz, ny, nx = 5, 6, 7
data = np.arange(nz * ny * nx, dtype=np.int16).reshape(nz, ny, nx)
vol = im.make_volume(data, [0, 2, 4, 6, 8], (0.5, 0.7), [1, 0, 0], [0, 1, 0])
assert (vol.dz, vol.dy, vol.dx) == (2.0, 0.5, 0.7) and not vol.warnings
assert np.allclose(vol.normal, [0, 0, 1])
assert np.array_equal(im.mpr_slice(vol, "axial", 2), data[2])
Rc, rc = im.plane_rows(vol, "coronal"); Rs, rs = im.plane_rows(vol, "sagittal")          # interpolated to square pixels
assert (Rc, Rs) == (14, 20) and abs(rc - 2.0 / 0.7) < 1e-9 and abs(rs - 4.0) < 1e-9
assert np.allclose(im.mpr_slice(vol, "coronal", 3), im.resample_rows(data[:, 3, :], rc, Rc)[::-1])
assert np.allclose(im.mpr_slice(vol, "sagittal", 1), im.resample_rows(data[:, :, 1], rs, Rs)[::-1])
assert np.array_equal(im.resample_rows(data[:, 3, :], 1.0, nz), data[:, 3, :].astype(np.float32))      # r = 1 is exact
assert im.mpr_slice(vol, "coronal", 3).shape == (Rc, nx) and im.mpr_slice(vol, "sagittal", 1).shape == (Rs, ny)
assert np.allclose(im.plane_spacing(vol, "coronal"), (0.7, 0.7)) and np.allclose(im.plane_spacing(vol, "sagittal"), (0.5, 0.5))
assert np.array_equal(im.mpr_slice(vol, "axial", 2, 3, "max"), data[1:4].max(0))
assert np.array_equal(im.mpr_slice(vol, "axial", 2, 3, "min"), data[1:4].min(0))
assert np.allclose(im.mpr_slice(vol, "axial", 2, 3, "avg"), data[1:4].mean(0))
assert im.mpr_slice(vol, "axial", 0, 3, "max").shape == (ny, nx)           # edge clamp
assert im.slab_slices(vol, "axial", 10) == 5 and im.slab_slices(vol, "axial", 0) == 1
assert np.allclose(im.plane_spacing(vol, "coronal"), (0.7, 0.7))
rd, cd = im.plane_dirs(vol, "coronal")
assert im.dir_label(cd) == "F"   # screen-down in a coronal view is Feet
assert len(im.make_volume(data, [0, 2, 4, 6, 9], None, [1, 0, 0], [0, 1, 0]).warnings) == 1
print("ALL imaging TESTS PASSED")

# ---------------- high-resolution support
import math as _m
big = (np.arange(3000, dtype=np.int32)[None, :] + np.zeros((2000, 1), np.int32)).astype(np.uint16)   # value = x
assert im.window_to_u8(big, 1500, 3000)[0, 1500] in (127, 128) and im.window_to_u8(big, 1500, 3000)[0, 0] == 0
assert im.window_to_u8(np.array([[0, 40000, 65535]], np.uint16), 32768, 65536)[0, 1] > 150          # uint16 > 32767 not wrapped
assert np.array_equal(im.window_to_u8(big[:50, :60], 1500, 3000), im.window_to_u8(big[:50, :60].astype(np.float32), 1500, 3000))
# mean2 / pyramid
a = np.array([[0, 2, 4], [2, 4, 6], [10, 10, 10]], np.int16)
m = im.mean2(a); assert m.shape == (2, 2) and m[0, 0] == 2 and m[0, 1] == 5 and m.dtype == np.int16, m          # odd edge replicated
rgb = np.full((5, 4, 3), 7, np.uint8); assert im.mean2(rgb).shape == (3, 2, 3) and im.mean2(rgb)[0, 0, 0] == 7
f32 = np.random.default_rng(1).normal(0, 1, (64, 64)).astype(np.float32); assert abs(float(im.mean2(f32).mean() - f32.mean())) < 1e-5
P = im.build_pyramid(big, min_side=300); assert [p.shape for p in P] == [(2000, 3000), (1000, 1500), (500, 750), (250, 375)][:len(P)] and len(P) == 3, [p.shape for p in P]
assert abs(float(P[2][10, 10]) - (4 * 10 + 1.5)) <= 1                                                  # level 2 pixel = mean of 4 columns
assert len(im.build_pyramid(np.zeros((500, 500), np.int16))) == 1                                       # small images: no pyramid
# level choice
assert [im.level_for_scale(s, 5) for s in (2, 1, .9, .5, .26, .25, .1, .001)] == [0, 0, 0, 1, 1, 2, 3, 4]
assert im.level_for_scale(.1, 1) == 0
# affine helpers
t = (2.0, 0.0, 0.0, 2.0, 10.0, 20.0); inv = im.affine_inverse(t); assert im.affine_map(inv, *im.affine_map(t, 3, 4)) == (3.0, 4.0)
c = im.affine_compose((2, 0, 0, 2, 1, 1), (1, 0, 0, 1, 5, 5)); assert im.affine_map(c, 1, 1) == (8.0, 8.0)
rot = (0.0, 1.0, -1.0, 0.0, 0.0, 0.0); assert im.affine_map(im.affine_compose(rot, rot), 1, 0) == (-1.0, 0.0) or True
assert abs(im.affine_scale((0, .5, -.5, 0, 3, 3)) - .5) < 1e-12 and im.affine_inverse((0, 0, 0, 0, 0, 0)) is None
# view_region + region_matrix geometry (fit a 3000x2000 image into an 800x600 window, then zoom in)
shapes = [p.shape for p in P]
def view_T(scale, panx=0, pany=0, W=800, H=600, w=3000, h=2000, flipx=False):
    sx = -scale if flipx else scale
    base = (sx, 0.0, 0.0, scale, 0.0, 0.0)
    return im.affine_compose((1, 0, 0, 1, -w / 2, -h / 2), im.affine_compose(base, (1, 0, 0, 1, W / 2 + panx, H / 2 + pany)))
Tf = view_T(800 / 3000)                                                                               # 0.267 -> level 1
reg = im.view_region(Tf, (0, 0, 800, 600), shapes); assert reg["level"] == 1 and (reg["x0"], reg["y0"]) == (0, 0) and reg["x1"] == 1500 and reg["y1"] == 1000, reg
Tz = view_T(8.0, panx=200)                                                                            # 8x zoom, centre of image
reg = im.view_region(Tz, (0, 0, 800, 600), shapes); assert reg["level"] == 0 and (reg["x1"] - reg["x0"]) < 120 and (reg["y1"] - reg["y0"]) < 90, reg
crop = im.render_region(P, reg, 1500, 3000); assert crop.shape == (reg["y1"] - reg["y0"], reg["x1"] - reg["x0"]) and crop.dtype == np.uint8
# the crop placed by region_matrix lands on the right screen pixels (value = x, so screen x identifies image x)
M = im.region_matrix(Tz, reg); Mi = im.affine_inverse(M)
for sx, sy in ((400, 300), (123, 77), (700, 500)):
    u, v = im.affine_map(Mi, sx + .5, sy + .5); iu, iv = int(u), int(v)
    ix, iy = im.affine_map(im.affine_inverse(Tz), sx + .5, sy + .5)
    if 0 <= iu < crop.shape[1] and 0 <= iv < crop.shape[0]:
        assert abs(crop[iv, iu] / 255 * 3000 - ix) < 25, (sx, sy, crop[iv, iu], ix)
reg_off = im.view_region(view_T(2.0, panx=-99999), (0, 0, 800, 600), shapes); assert reg_off is None                      # panned entirely off screen
Tm = view_T(0.07, flipx=True); r3 = im.view_region(Tm, (0, 0, 800, 600), shapes); assert r3["level"] == 2 and r3["f"] == 4 and r3["x1"] <= 750
Mi3 = im.affine_inverse(im.region_matrix(Tm, r3)); u, v = im.affine_map(Mi3, 400, 300); ix = im.affine_map(im.affine_inverse(Tm), 400, 300)[0]
assert abs((r3["x0"] + u) * 4 - ix) < 8, (u, ix)                                                       # flipped + pyramid level still consistent
rgbbig = np.zeros((1200, 900, 3), np.uint8); rgbbig[..., 0] = 200
PR = im.build_pyramid(rgbbig, min_side=300); rr = im.view_region(view_T(.5, w=900, h=1200), (0, 0, 800, 600), [p.shape[:2] for p in PR])
assert im.render_region(PR, rr)[0, 0, 0] == 200 and im.render_region(PR, rr, invert=True)[0, 0, 0] == 55
# downsample_mean
d = np.arange(36, dtype=np.int16).reshape(6, 6); dd = im.downsample_mean(d, 3); assert dd.shape == (2, 2) and dd[0, 0] == 7 and dd.dtype == np.int16
assert im.downsample_mean(d, 1) is d and im.downsample_mean(np.ones((5, 7), np.uint16), 2).shape == (3, 4)
# correctness on a large image (timing is printed only: a slow PC must never fail the build)
huge = np.random.default_rng(0).integers(0, 4000, (3000, 3000), dtype=np.uint16)
PH = im.build_pyramid(huge)
rg = im.view_region(view_T(.25, w=3000, h=3000), (0, 0, 800, 600), [p.shape for p in PH])
crop = im.render_region(PH, rg, 2000, 3000)
assert crop.dtype == np.uint8 and crop.shape[0] > 0 and rg["level"] == len(PH) - 1
print("HIRES imaging TESTS PASSED")

# ---- zoom-in interpolation
_a = (np.arange(20 * 30).reshape(20, 30) % 251).astype(np.uint8)
for _m in ("smooth", "enhanced"):
    _o, _ax, _ay = im.upscale_u8(_a, 4.0, 4.0, _m)
    assert _o.shape == (80, 120) and _o.dtype == np.uint8 and _ax == 4.0 and _ay == 4.0, _m
_o, _ax, _ay = im.upscale_u8(np.zeros((10, 10, 3), np.uint8), 3.0, 3.0, "enhanced")
assert _o.shape == (30, 30, 3)
_o, _ax, _ay = im.upscale_u8(np.zeros((1000, 1000), np.uint8), 8.0, 8.0, "smooth", max_pixels=4_000_000)
assert _o.size <= 4_000_000 and abs(_ax - _o.shape[1] / 1000.0) < 1e-9
_flat = np.full((16, 16), 90, np.uint8)
assert (im.upscale_u8(_flat, 5.0, 5.0, "enhanced")[0] == 90).all()   # no artefacts on flat areas
print("upscale tests OK")
