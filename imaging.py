"""Pure-numpy image helpers (no Qt / pydicom) so they can be unit-tested anywhere."""
import math
import numpy as np


# ------------------------------------------------------------------ windowing
def auto_window(data, lo_pct=0.5, hi_pct=99.5):
    sample = data
    if data.ndim == 2 and data.size > 1_000_000:           # ~1 M samples are plenty for a percentile
        k = int(math.ceil(math.sqrt(data.size / 1_000_000.0)))
        sample = data[::k, ::k]
    lo, hi = np.percentile(sample, [lo_pct, hi_pct])
    if hi - lo < 1:
        lo, hi = float(sample.min()), float(sample.max())
    return (float(lo) + float(hi)) / 2.0, max(float(hi) - float(lo), 1.0)


def window_to_u8(data, center, width, invert=False):
    """Linear VOI window -> uint8. int16 data uses a 64k lookup table (fast)."""
    width = max(float(width), 1e-3)
    lo = float(center) - width / 2.0
    k = 255.0 / width
    if data.dtype == np.int16:
        x = np.arange(-32768, 32768, dtype=np.float32)
        lut = np.clip((x - lo) * k, 0, 255).astype(np.uint8)
        out = lut[data.astype(np.intp) + 32768]
    elif data.dtype == np.uint16:
        x = np.arange(0, 65536, dtype=np.float32)
        lut = np.clip((x - lo) * k, 0, 255).astype(np.uint8)
        out = lut[data]
    else:
        out = np.clip((data.astype(np.float32) - lo) * k, 0, 255).astype(np.uint8)
    if invert:
        out = 255 - out
    return np.ascontiguousarray(out)


# ------------------------------------------------------------------ measurements
def _sp(spacing):
    return spacing if spacing else (1.0, 1.0)  # (row, col)


def distance(a, b, spacing=None):
    r, c = _sp(spacing)
    return math.hypot((a[0] - b[0]) * c, (a[1] - b[1]) * r)


def angle_deg(a, v, b, spacing=None):
    r, c = _sp(spacing)
    v1 = ((a[0] - v[0]) * c, (a[1] - v[1]) * r)
    v2 = ((b[0] - v[0]) * c, (b[1] - v[1]) * r)
    if math.hypot(*v1) == 0 or math.hypot(*v2) == 0:
        return 0.0
    cross = v1[0] * v2[1] - v1[1] * v2[0]
    dot = v1[0] * v2[0] + v1[1] * v2[1]
    return abs(math.degrees(math.atan2(cross, dot)))


def sample(data, x, y):
    ix, iy = int(math.floor(x)), int(math.floor(y))
    h, w = data.shape[:2]
    if 0 <= ix < w and 0 <= iy < h:
        return float(data[iy, ix])
    return None


def roi_stats(data, kind, p0, p1, spacing=None):
    """kind: 'ell' or 'rect'; points in image coords (pixel i spans [i, i+1))."""
    h, w = data.shape[:2]
    rsp, csp = _sp(spacing)
    xa, xb = sorted((p0[0], p1[0]))
    ya, yb = sorted((p0[1], p1[1]))
    ix0, ix1 = max(int(math.floor(xa)), 0), min(int(math.ceil(xb)), w)
    iy0, iy1 = max(int(math.floor(ya)), 0), min(int(math.ceil(yb)), h)
    if ix1 <= ix0 or iy1 <= iy0:
        return None
    block = data[iy0:iy1, ix0:ix1]
    if kind == "ell":
        rx, ry = (xb - xa) / 2.0, (yb - ya) / 2.0
        if rx <= 0 or ry <= 0:
            return None
        cx, cy = (xa + xb) / 2.0, (ya + yb) / 2.0
        xs = np.arange(ix0, ix1) + 0.5
        ys = np.arange(iy0, iy1) + 0.5
        mask = (((xs[None, :] - cx) / rx) ** 2 + ((ys[:, None] - cy) / ry) ** 2) <= 1.0
        vals = block[mask]
        area = math.pi * rx * ry * csp * rsp
    else:
        vals = np.ravel(block)
        area = (xb - xa) * (yb - ya) * csp * rsp
    if vals.size == 0:
        return None
    v = vals.astype(np.float64)
    return dict(mean=float(v.mean()), std=float(v.std()), min=float(v.min()),
                max=float(v.max()), n=int(v.size), area=area,
                aunit="mm\u00b2" if spacing else "px\u00b2")


def dir_label(v):
    """Patient direction (LPS) -> orientation letters, e.g. 'L', 'AR'."""
    names = [("L", "R"), ("P", "A"), ("H", "F")]
    v = np.asarray(v, float)
    n = np.linalg.norm(v)
    if n == 0:
        return ""
    v = v / n
    s = ""
    for k, i in enumerate(np.argsort(-np.abs(v))[:2]):
        if k == 0 or abs(v[i]) > 0.35:
            s += names[i][0 if v[i] > 0 else 1]
    return s


# ------------------------------------------------------------------ volume / MPR
class Volume:
    def __init__(self, data, dz, dy, dx, rowvec, colvec):
        self.data = data
        self.dz, self.dy, self.dx = dz, dy, dx
        self.rowvec = np.asarray(rowvec, float)
        self.colvec = np.asarray(colvec, float)
        self.normal = np.cross(self.rowvec, self.colvec)
        self.warnings = []
        self.center, self.width = 40.0, 400.0
        self.modality = ""

    @property
    def nz(self):
        return self.data.shape[0]

    @property
    def ny(self):
        return self.data.shape[1]

    @property
    def nx(self):
        return self.data.shape[2]


def make_volume(data, positions, spacing, rowvec, colvec):
    pos = np.asarray(positions, float)
    diffs = np.abs(np.diff(pos))
    if diffs.size == 0:
        raise ValueError("Need at least 2 slices")
    dz = float(np.median(diffs))
    if dz <= 1e-6:
        raise ValueError("Slices share the same position")
    rsp, csp = _sp(spacing)
    vol = Volume(data, dz, rsp, csp, rowvec, colvec)
    if np.max(np.abs(diffs - dz)) > 0.1 * dz:
        vol.warnings.append("Uneven slice spacing - geometry may be distorted")
    return vol


def shift_bilinear(a, sx, sy):
    """out(x, y) = a(x - sx, y - sy) with bilinear interpolation (edges replicated); float32."""
    a = np.asarray(a, dtype=np.float32)
    if abs(sx) < 0.01 and abs(sy) < 0.01:
        return a
    h, w = a.shape
    xs = np.clip(np.arange(w, dtype=np.float32) - sx, 0, w - 1)
    ys = np.clip(np.arange(h, dtype=np.float32) - sy, 0, h - 1)
    x0, y0 = np.floor(xs).astype(np.int64), np.floor(ys).astype(np.int64)
    x1, y1 = np.minimum(x0 + 1, w - 1), np.minimum(y0 + 1, h - 1)
    fx, fy = (xs - x0)[None, :], (ys - y0)[:, None]
    top = a[np.ix_(y0, x0)] * (1 - fx) + a[np.ix_(y0, x1)] * fx
    bot = a[np.ix_(y1, x0)] * (1 - fx) + a[np.ix_(y1, x1)] * fx
    return top * (1 - fy) + bot * fy


def stack_geometry(ipps, rowvec, colvec, dx, dy):
    """From each slice's ImagePositionPatient: depth along the slice normal and in-plane shifts (in pixels).
    -> (depth[n], sx[n], sy[n]) relative to slice 0.  A gantry-tilted stack shows up as non-zero shifts, uneven spacing as
    non-uniform depth."""
    p = np.asarray(ipps, float)
    off = p - p[0]
    rv, cv = np.asarray(rowvec, float), np.asarray(colvec, float)
    nv = np.cross(rv, cv)
    return off @ nv, (off @ rv) / dx, (off @ cv) / dy


def needs_rectify(depth, sx, sy, tol=0.05):
    d = np.diff(depth)
    if d.size == 0:
        return False
    med = float(np.median(np.abs(d)))
    uneven = med > 0 and (np.abs(np.abs(d) - med).max() > tol * med)
    return bool(uneven or np.abs(sx - sx[0]).max() > 0.1 or np.abs(sy - sy[0]).max() > 0.1)


def rectify_plan(depth, sx, sy):
    """Uniform output depths and, for each, the two source slices + weight.
    -> (dz, nz_out, k0[nz], k1[nz], t[nz], sx_c[n], sy_c[n]) ; shifts are centred so the content is not pushed out of the frame."""
    d = np.diff(depth)
    dz = float(np.median(np.abs(d)))
    n = len(depth)
    nz_out = int(round((depth[-1] - depth[0]) / dz)) + 1
    c = depth[0] + np.arange(nz_out) * dz
    k0 = np.clip(np.searchsorted(depth, c, side="right") - 1, 0, n - 2)
    t = np.clip((c - depth[k0]) / np.maximum(depth[k0 + 1] - depth[k0], 1e-9), 0, 1)
    return dz, nz_out, k0, k0 + 1, t, sx - (sx.max() + sx.min()) / 2.0, sy - (sy.max() + sy.min()) / 2.0


def rectify_volume(data, depth, sx, sy):
    """Resample a stack (n, h, w) to a regular grid: uniform slice spacing and no gantry-tilt shear. -> (new data, dz)."""
    dz, nzo, k0, k1, t, sxc, syc = rectify_plan(depth, sx, sy)
    out = np.empty((nzo,) + data.shape[1:], dtype=data.dtype)
    cache = {}

    def sl(k):
        if k not in cache:
            if len(cache) > 3:
                cache.pop(next(iter(cache)))
            cache[k] = shift_bilinear(data[k], sxc[k], syc[k])
        return cache[k]
    integer = data.dtype.kind in "iu"
    info = np.iinfo(data.dtype) if integer else None
    for j in range(nzo):
        a = sl(int(k0[j])) if t[j] < 1e-3 else sl(int(k0[j])) * (1 - t[j]) + sl(int(k1[j])) * t[j]
        out[j] = np.clip(np.rint(a), info.min, info.max).astype(data.dtype) if integer else a
    return out, dz


def axis_deviation(rowvec, colvec):
    """largest angle (degrees) between the volume axes (row, column, normal) and the nearest patient axis (L/P/S)."""
    r, c = np.asarray(rowvec, float), np.asarray(colvec, float)
    worst = 1.0
    for v in (r, c, np.cross(r, c)):
        v = v / (np.linalg.norm(v) or 1.0)
        worst = min(worst, float(np.abs(v).max()))
    return math.degrees(math.acos(max(-1.0, min(1.0, worst))))


def resample_to_patient(vol, max_bytes=None, progress=None):
    """Re-sample a volume whose axes are tilted / oblique to the patient (gantry tilt, oblique acquisition) onto a grid aligned
    with the patient axes (x = Left, y = Posterior, z = Superior) by trilinear interpolation, so axial / coronal / sagittal are
    true anatomical planes.  Returns a new Volume (or None if progress() asked to cancel)."""
    A = np.array([vol.rowvec, vol.colvec, vol.normal], float).T                 # voxel axes -> patient axes (columns)
    sp = np.array([vol.dx, vol.dy, vol.dz], float)
    n_src = np.array([vol.nx, vol.ny, vol.nz], float)
    corners = np.array([[i, j, k] for i in (0, n_src[0] - 1) for j in (0, n_src[1] - 1) for k in (0, n_src[2] - 1)], float)
    P = (corners * sp) @ A.T
    mn, mx = P.min(axis=0), P.max(axis=0)
    out_sp = np.array([sp[int(np.argmax(np.abs(A[a])))] for a in range(3)], float)   # spacing of the source axis closest to each patient axis
    item = vol.data.dtype.itemsize
    while True:
        dims = np.floor((mx - mn) / out_sp).astype(int) + 1
        if max_bytes is None or int(dims.prod()) * item <= max_bytes:
            break
        out_sp = out_sp * 1.15
    nx, ny, nz = (int(d) for d in dims)
    lo = float(vol.data[:: max(1, vol.nz // 16)].min())
    fill = max(lo, -1024.0) if vol.modality == "CT" else lo
    data = vol.data
    flat = data.reshape(-1)
    out = np.empty((nz, ny, nx), dtype=data.dtype)
    integer = data.dtype.kind in "iu"
    info = np.iinfo(data.dtype) if integer else None
    fillv = float(np.clip(fill, info.min, info.max)) if integer else fill
    uu, vv = np.meshgrid(np.arange(nx, dtype=np.float64) * out_sp[0], np.arange(ny, dtype=np.float64) * out_sp[1])
    inv = (A.T / sp[:, None])                                                   # patient offset -> source voxel index
    base = inv @ mn
    cu = inv[:, 0][:, None, None] * uu[None] + inv[:, 1][:, None, None] * vv[None] + base[:, None, None]    # (3, ny, nx), w = 0
    cz = inv[:, 2] * out_sp[2]
    NX, NY, NZ = vol.nx, vol.ny, vol.nz
    for w in range(nz):
        if progress and w % 8 == 0 and progress(w, nz) is False:
            return None
        c = cu + (cz * w)[:, None, None]
        x, y, z = c[0], c[1], c[2]
        inside = (x >= -0.01) & (x <= NX - 0.99) & (y >= -0.01) & (y <= NY - 0.99) & (z >= -0.01) & (z <= NZ - 0.99)
        sl = np.full((ny, nx), fillv, np.float32)
        if inside.any():
            xs, ys, zs = x[inside], y[inside], z[inside]
            x0 = np.clip(np.floor(xs), 0, NX - 2).astype(np.int64)
            y0 = np.clip(np.floor(ys), 0, NY - 2).astype(np.int64)
            z0 = np.clip(np.floor(zs), 0, NZ - 2).astype(np.int64)
            fx, fy, fz = (xs - x0).astype(np.float32), (ys - y0).astype(np.float32), (zs - z0).astype(np.float32)
            b = (z0 * NY + y0) * NX + x0

            def g(o):
                return flat[b + o].astype(np.float32)
            c00 = g(0) * (1 - fx) + g(1) * fx
            c10 = g(NX) * (1 - fx) + g(NX + 1) * fx
            c01 = g(NY * NX) * (1 - fx) + g(NY * NX + 1) * fx
            c11 = g(NY * NX + NX) * (1 - fx) + g(NY * NX + NX + 1) * fx
            sl[inside] = (c00 * (1 - fy) + c10 * fy) * (1 - fz) + (c01 * (1 - fy) + c11 * fy) * fz
        out[w] = np.clip(np.rint(sl), info.min, info.max).astype(data.dtype) if integer else sl
    nv = Volume(out, float(out_sp[2]), float(out_sp[1]), float(out_sp[0]), [1.0, 0.0, 0.0], [0.0, 1.0, 0.0])
    nv.warnings = list(vol.warnings)
    nv.center, nv.width, nv.modality = vol.center, vol.width, vol.modality
    return nv


_AXIS = {"axial": 0, "coronal": 1, "sagittal": 2}


def plane_count(vol, plane):
    return vol.data.shape[_AXIS[plane]]


def plane_rows(vol, plane):
    """Coronal / sagittal images are interpolated between slices so that their pixels are square (like other MPR viewers do):
    -> (R, r) = number of image rows and rows per voxel step in z (r >= 1). Axial: (ny, 1)."""
    if plane == "axial":
        return vol.ny, 1.0
    colsp = vol.dx if plane == "coronal" else vol.dy
    r = max(1.0, vol.dz / colsp)
    if vol.nz * r > 3000:
        r = max(1.0, 3000.0 / vol.nz)
    return int(round(vol.nz * r)), r


def plane_spacing(vol, plane):
    """(row spacing, column spacing) of the displayed 2D plane, in mm."""
    if plane == "axial":
        return (vol.dy, vol.dx)
    R, r = plane_rows(vol, plane)
    return (vol.dz / r, vol.dx if plane == "coronal" else vol.dy)


def resample_rows(a, r, R):
    """Linear interpolation of the rows of a (nz x W) to R rows; output row j is centred on voxel coordinate (j+0.5)/r-0.5."""
    nz = a.shape[0]
    zc = np.clip((np.arange(R) + 0.5) / r - 0.5, 0, nz - 1)
    i0 = np.floor(zc).astype(np.int64)
    i1 = np.minimum(i0 + 1, nz - 1)
    f = (zc - i0).astype(np.float32)[:, None]
    a = np.asarray(a, dtype=np.float32)
    return a[i0] * (1.0 - f) + a[i1] * f


def plane_dirs(vol, plane):
    """Patient-space direction of increasing column / row on screen."""
    return {"axial": (vol.rowvec, vol.colvec),
            "coronal": (vol.rowvec, -vol.normal),
            "sagittal": (vol.colvec, -vol.normal)}[plane]


def slab_slices(vol, plane, mm):
    if mm <= 0:
        return 1
    step = {"axial": vol.dz, "coronal": vol.dy, "sagittal": vol.dx}[plane]
    return max(1, int(round(mm / step)))


def mpr_slice(vol, plane, idx, slab=1, mode="avg"):
    axis = _AXIS[plane]
    n = vol.data.shape[axis]
    idx = max(0, min(n - 1, int(idx)))
    slab = max(1, min(int(slab), n))
    lo = max(0, idx - slab // 2)
    hi = min(n, lo + slab)
    lo = max(0, hi - slab)
    sl = [slice(None)] * 3
    sl[axis] = slice(lo, hi)
    blk = vol.data[tuple(sl)]
    if hi - lo == 1:
        out = np.squeeze(blk, axis=axis)
    elif mode == "max":
        out = blk.max(axis=axis)
    elif mode == "min":
        out = blk.min(axis=axis)
    else:
        out = blk.mean(axis=axis, dtype=np.float32)
    if plane != "axial":
        R, r = plane_rows(vol, plane)
        if R != out.shape[0]:
            out = resample_rows(out, r, R)
        out = out[::-1]  # head at top
    return np.ascontiguousarray(out)


# ------------------------------------------------------------------ large images: pyramid + region rendering
# The viewer never converts a whole 30-megapixel image to 8 bit.  It keeps a pyramid of 2x2-mean levels of the RAW data
# and, for every repaint, windows only the part that is on screen from the level that matches the zoom.
def mean2(a):
    """Halve an HxW or HxWx3 array by 2x2 averaging (odd edges are replicated). Keeps the dtype."""
    h, w = a.shape[:2]
    if h & 1 or w & 1:
        a = np.pad(a, ((0, h & 1), (0, w & 1)) + ((0, 0),) * (a.ndim - 2), mode="edge")
    if a.dtype == np.float32 or a.dtype == np.float64:
        return ((a[0::2, 0::2] + a[1::2, 0::2] + a[0::2, 1::2] + a[1::2, 1::2]) * 0.25).astype(a.dtype)
    t = a[0::2, 0::2].astype(np.int32) + a[1::2, 0::2] + a[0::2, 1::2] + a[1::2, 1::2]
    return ((t + 2) >> 2).astype(a.dtype)


def build_pyramid(data, min_side=768, max_levels=8):
    """[level0 (the array itself), level1, ...]; stops when the shorter side would drop below min_side."""
    levels = [data]
    while len(levels) < max_levels and min(levels[-1].shape[:2]) // 2 >= min_side:
        levels.append(mean2(levels[-1]))
    return levels


def level_for_scale(s, nlevels):
    """Pyramid level to use when one image pixel is drawn s screen pixels wide."""
    if s >= 1.0 or nlevels <= 1:
        return 0
    return int(max(0, min(nlevels - 1, math.floor(math.log2(1.0 / s) + 1e-9))))


# affine transforms as Qt tuples (m11, m12, m21, m22, dx, dy):  x' = m11*x + m21*y + dx ,  y' = m12*x + m22*y + dy
def affine_map(t, x, y):
    return t[0] * x + t[2] * y + t[4], t[1] * x + t[3] * y + t[5]


def affine_inverse(t):
    det = t[0] * t[3] - t[1] * t[2]
    if abs(det) < 1e-18:
        return None
    a, b, c, d = t[3] / det, -t[1] / det, -t[2] / det, t[0] / det
    return (a, b, c, d, -(a * t[4] + c * t[5]), -(b * t[4] + d * t[5]))


def affine_compose(a, b):
    """apply a first, then b"""
    return (b[0] * a[0] + b[2] * a[1], b[1] * a[0] + b[3] * a[1], b[0] * a[2] + b[2] * a[3], b[1] * a[2] + b[3] * a[3],
            b[0] * a[4] + b[2] * a[5] + b[4], b[1] * a[4] + b[3] * a[5] + b[5])


def affine_scale(t):
    return math.sqrt(abs(t[0] * t[3] - t[1] * t[2]))


def view_region(t, rect, level_shapes):
    """t: image->screen affine, rect: (x, y, w, h) on screen, level_shapes: [(h, w) per pyramid level].
    -> dict(level, f, x0, y0, x1, y1) region in pixels of that level that must be drawn, or None."""
    inv = affine_inverse(t)
    if inv is None:
        return None
    x, y, w, h = rect
    pts = [affine_map(inv, px, py) for px, py in ((x, y), (x + w, y), (x, y + h), (x + w, y + h))]
    bx0, bx1 = min(p[0] for p in pts), max(p[0] for p in pts)
    by0, by1 = min(p[1] for p in pts), max(p[1] for p in pts)
    lv = level_for_scale(affine_scale(t), len(level_shapes))
    f = 2 ** lv
    lh, lw = level_shapes[lv]
    x0, x1 = max(0, int(math.floor(bx0 / f)) - 1), min(lw, int(math.ceil(bx1 / f)) + 1)
    y0, y1 = max(0, int(math.floor(by0 / f)) - 1), min(lh, int(math.ceil(by1 / f)) + 1)
    if x1 <= x0 or y1 <= y0:
        return None
    return dict(level=lv, f=f, x0=x0, y0=y0, x1=x1, y1=y1)


def region_matrix(t, reg):
    """affine mapping pixels of the cropped region (crop pixel (0,0) = level pixel (x0,y0)) to screen"""
    f = reg["f"]
    return affine_compose((f, 0.0, 0.0, f, reg["x0"] * f, reg["y0"] * f), t)


# ---- white balance (colour images only; grayscale CT/MR/X-ray use window/level instead) -------------------------------
def _clip_gains(g):
    g = np.asarray(g, np.float64)
    g = g / max(g.max(), 1e-6)                        # brightest channel keeps its level, the others are raised
    g = np.clip(g / max(g.min(), 1e-6) * g.min(), 0, 1)
    return tuple(float(x) for x in np.clip(g, 0.25, 1.0))


def wb_gray_world(a):
    """Gains that make the average colour neutral (ignores near-black and near-white pixels)."""
    a = np.asarray(a)[::4, ::4].reshape(-1, 3).astype(np.float64)
    luma = a.mean(axis=1)
    m = (luma > 12) & (luma < 243)
    if not m.any():
        return (1.0, 1.0, 1.0)
    mean = a[m].mean(axis=0)
    return _clip_gains(mean.max() / np.maximum(mean, 1.0))


def wb_white_patch(a, pct=99.0):
    """Gains that make the brightest (high percentile) value of each channel equal."""
    a = np.asarray(a)[::4, ::4].reshape(-1, 3)
    hi = np.percentile(a, pct, axis=0).astype(np.float64)
    return _clip_gains(hi.max() / np.maximum(hi, 1.0))


def wb_from_point(rgb):
    """Gains that turn the picked colour into neutral gray."""
    c = np.maximum(np.asarray(rgb, np.float64), 1.0)
    return _clip_gains(c.max() / c)


def wb_manual(temp=0, tint=0):
    """temp, tint in -100..100.  +temp = warmer (more red, less blue); +tint = more magenta (less green)."""
    t, n = float(temp) / 100.0, float(tint) / 100.0
    return _clip_gains((1.0 + 0.35 * t, 1.0 - 0.35 * n, 1.0 - 0.35 * t))


def apply_wb(a, gains):
    """Multiply the R, G, B channels of a uint8 HxWx3 array by `gains` (None / identity -> unchanged)."""
    if gains is None or tuple(round(g, 4) for g in gains) == (1.0, 1.0, 1.0) or a.ndim != 3:
        return a
    lut = [np.clip(np.arange(256) * g + 0.5, 0, 255).astype(np.uint8) for g in gains]
    out = np.empty(a.shape[:2] + (3,), np.uint8)
    for c in range(3):
        out[..., c] = lut[c][a[..., c]]
    return out


def render_region(levels, reg, center=None, width=None, invert=False, wb=None):
    """uint8 crop (HxW gray or HxWx3 rgb) of the requested region. gray: windowed with center/width. rgb: white balance `wb`."""
    a = levels[reg["level"]][reg["y0"]:reg["y1"], reg["x0"]:reg["x1"]]
    if a.ndim == 3:
        a = apply_wb(a, wb)
        return np.ascontiguousarray(255 - a if invert else a)
    return window_to_u8(a, center, width, invert)


def upscale_u8(a, fx, fy, mode="enhanced", max_pixels=12_000_000):
    """Resample a windowed uint8 crop (gray or rgb) by (fx, fy) > 1 with a high quality filter, so zoomed-in images stay
    smooth and detailed instead of blocky. mode: "smooth" = bicubic, "enhanced" = Lanczos + a light detail boost.
    -> (array, ax, ay) where ax, ay are the factors really applied (output size is rounded to whole pixels)."""
    from PIL import Image, ImageFilter
    h, w = a.shape[:2]
    k = (max_pixels / float(max(1, w * h) * fx * fy)) ** 0.5
    if k < 1.0:
        fx, fy = fx * k, fy * k
    W, H = int(round(w * fx)), int(round(h * fy))
    if W <= w and H <= h:
        return a, 1.0, 1.0
    im = Image.fromarray(np.ascontiguousarray(a))
    im = im.resize((max(W, 1), max(H, 1)), Image.LANCZOS if mode == "enhanced" else Image.BICUBIC)
    if mode == "enhanced":
        im = im.filter(ImageFilter.UnsharpMask(radius=max(1.0, 0.5 * min(fx, fy)), percent=20, threshold=1))
    return np.ascontiguousarray(np.asarray(im)), W / float(w), H / float(h)


def downsample_mean(a, k):
    """k x k block mean (integer k >= 1), edges replicated; keeps dtype."""
    if k <= 1:
        return a
    h, w = a.shape[:2]
    ph, pw = (-h) % k, (-w) % k
    if ph or pw:
        a = np.pad(a, ((0, ph), (0, pw)) + ((0, 0),) * (a.ndim - 2), mode="edge")
    H, W = a.shape[0] // k, a.shape[1] // k
    out = a.reshape(H, k, W, k, *a.shape[2:]).mean(axis=(1, 3), dtype=np.float32)
    return np.rint(out).astype(a.dtype) if a.dtype.kind in "iu" else out.astype(a.dtype)
