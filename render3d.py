"""3D rendering of a CT/MR volume on the CPU (numpy only, no OpenGL needed).

 * Volume rendering (ray casting with a colour/opacity transfer function and gradient shading)
 * MIP / MinIP projections
 * Shaded surface (iso-surface at a chosen threshold)
The volume is first resampled to a smaller isotropic grid (<= ~288 voxels on the long side), so rotating stays interactive."""
import math

import numpy as np

import imaging

NB = 1024                      # transfer-function bins


# ------------------------------------------------------------------ rotation helpers
def _unit(v):
    v = np.asarray(v, float)
    return v / (np.linalg.norm(v) or 1.0)


def view_basis(name):
    """Rows = screen-right, screen-down, into-the-screen, expressed in patient (LPS) axes."""
    P = {"anterior": ((1, 0, 0), (0, 0, -1)), "posterior": ((-1, 0, 0), (0, 0, -1)),
         "left": ((0, 1, 0), (0, 0, -1)), "right": ((0, -1, 0), (0, 0, -1)),
         "superior": ((-1, 0, 0), (0, 1, 0)), "inferior": ((1, 0, 0), (0, 1, 0))}
    r, d = (np.array(x, float) for x in P[name])
    return np.array([r, d, np.cross(r, d)])


def rot_axis(axis, deg):
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    x, y, z = _unit(axis)
    return np.array([[c + x * x * (1 - c), x * y * (1 - c) - z * s, x * z * (1 - c) + y * s],
                     [y * x * (1 - c) + z * s, c + y * y * (1 - c), y * z * (1 - c) - x * s],
                     [z * x * (1 - c) - y * s, z * y * (1 - c) + x * s, c + z * z * (1 - c)]])


def orthonormalize(V):
    u, _, vt = np.linalg.svd(V)
    return u @ vt


def rotate_view(V, dx_deg, dy_deg):
    """Trackball: drag right = rotate about the screen's vertical axis, drag down = about the horizontal axis."""
    R = rot_axis((0, 1, 0), dx_deg) @ rot_axis((1, 0, 0), dy_deg)
    return orthonormalize(R @ V)


# ------------------------------------------------------------------ transfer functions (CT, in HU)
# (HU, r, g, b, opacity)
CT_PRESETS = {
    "Bone": [(-1024, 0, 0, 0, 0), (150, 0, 0, 0, 0), (250, .85, .80, .70, .35), (600, .95, .92, .85, .8), (1500, 1, 1, .97, .95), (3100, 1, 1, 1, 1)],
    "Skin & soft tissue": [(-1024, 0, 0, 0, 0), (-350, 0, 0, 0, 0), (-250, .80, .55, .45, .25), (0, .85, .60, .50, .35), (120, .90, .70, .60, .5),
                           (300, .95, .90, .85, .8), (3100, 1, 1, 1, 1)],
    "Muscle & bone": [(-1024, 0, 0, 0, 0), (-100, 0, 0, 0, 0), (-20, .70, .25, .20, .25), (100, .80, .35, .30, .35), (220, .90, .85, .70, .6),
                      (800, 1, 1, .95, .95), (3100, 1, 1, 1, 1)],
    "Vessels (CT angio)": [(-1024, 0, 0, 0, 0), (100, 0, 0, 0, 0), (180, .75, .10, .10, .35), (350, .95, .35, .25, .8), (600, 1, .85, .75, .95),
                           (3100, 1, 1, 1, 1)],
    "Lungs & airways": [(-1024, 0, 0, 0, 0), (-950, .25, .45, .85, .05), (-700, .45, .65, .95, .2), (-400, .8, .85, .95, .3), (-250, 0, 0, 0, 0),
                        (3100, 0, 0, 0, 0)],
    "Everything (X-ray look)": [(-1024, 0, 0, 0, 0), (-500, .3, .3, .35, .02), (0, .7, .7, .75, .12), (400, .9, .9, .95, .3), (3100, 1, 1, 1, .6)],
}
# relative (0..1 of the data range) for MR and other modalities
GENERIC_PRESETS = {
    "Bright structures": [(0.0, 0, 0, 0, 0), (0.25, 0, 0, 0, 0), (0.4, .75, .6, .5, .2), (0.7, .95, .88, .8, .6), (1.0, 1, 1, 1, .95)],
    "Soft tissue": [(0.0, 0, 0, 0, 0), (0.10, 0, 0, 0, 0), (0.25, .8, .55, .45, .15), (0.55, .9, .75, .65, .45), (1.0, 1, 1, 1, .9)],
    "Everything (X-ray look)": [(0.0, 0, 0, 0, 0), (0.05, .3, .3, .35, .02), (0.5, .8, .8, .85, .2), (1.0, 1, 1, 1, .6)],
}


def presets(is_ct):
    return list(CT_PRESETS if is_ct else GENERIC_PRESETS)


def build_lut(points, lo, hi, shift=0.0, opacity=1.0, step=1.0, relative=False):
    """-> (rgb (NB,3) float32, alpha (NB,) float32 per ray step). `points` in HU (or 0..1 if relative); `shift` in the same
    units as the bins' value (HU) moves the whole function; opacity scales the opacities."""
    pts = np.array(points, float)
    xs = pts[:, 0] * ((hi - lo) if relative else 1.0) + (lo if relative else 0.0) + shift
    centers = lo + (hi - lo) * (np.arange(NB) / float(NB - 1))
    rgb = np.stack([np.interp(centers, xs, pts[:, 1 + k]) for k in range(3)], axis=1).astype(np.float32)
    a = np.clip(np.interp(centers, xs, pts[:, 4]) * float(opacity), 0.0, 0.999)
    a = 1.0 - (1.0 - a) ** float(step)               # opacity correction for the step length
    return rgb, a.astype(np.float32)


# ------------------------------------------------------------------ the renderer
class Renderer3D:
    def __init__(self, vol, max_dim=288, progress=None):
        self.is_ct = (getattr(vol, "modality", "") == "CT")
        self.default_window = (float(vol.center), float(vol.width))
        data = vol.data
        nz, ny, nx = data.shape
        k = max(1, int(math.ceil(max(nx, ny) / float(max_dim))))
        vs = float(np.mean([vol.dx, vol.dy])) * k           # voxel size of the working grid (mm)
        self.voxel_mm = vs
        # in-plane block mean, z to isotropic by linear interpolation of neighbouring slices
        n2 = max(2, int(round(nz * vol.dz / vs)))
        zs = np.linspace(0, nz - 1, n2)
        z0 = np.floor(zs).astype(int)
        z1 = np.minimum(z0 + 1, nz - 1)
        fz = (zs - z0).astype(np.float32)
        cache = {}

        def sl(i):
            if i not in cache:
                if len(cache) > 3:
                    cache.pop(next(iter(cache)))
                cache[i] = imaging.downsample_mean(np.asarray(data[i], np.float32), k)
            return cache[i]

        first = sl(0)
        small = np.empty((n2,) + first.shape, np.float32)
        for j in range(n2):
            a = sl(int(z0[j]))
            small[j] = a if fz[j] < 1e-3 else a * (1 - fz[j]) + sl(int(z1[j])) * fz[j]
            if progress and j % 8 == 0 and progress(j, n2) is False:
                raise InterruptedError()
        # quantise to transfer-function bins
        if self.is_ct:
            lo, hi = -1024.0, 3071.0
        else:
            sample = small[:: max(1, n2 // 24)].ravel()
            sample = sample[:: max(1, sample.size // 400000)]
            lo, hi = (float(np.percentile(sample, 0.5)), float(np.percentile(sample, 99.8))) if sample.size else (0.0, 1.0)
            if hi <= lo:
                hi = lo + 1.0
        self.lo, self.hi = lo, hi
        q = np.clip((small - lo) * ((NB - 1) / (hi - lo)), 0, NB - 1)
        self.dims = small.shape[::-1]                     # (nx, ny, nz) of the working grid
        self.vq = np.pad(np.rint(q).astype(np.uint16), 1)  # 1-voxel empty border: out-of-range reads are "air"
        self._normals(q)
        self.M = np.array([vol.rowvec, vol.colvec, vol.normal], float).T   # voxel axes (x, y, z) -> patient axes
        self.center = (np.array(self.dims, float) - 1) / 2.0
        self.diag = float(np.linalg.norm(self.dims))
        self.default_levels = presets(self.is_ct)

    def _normals(self, q):
        """unit gradient (pointing to denser material) of a lightly smoothed volume, int8, padded like vq."""
        s = q.astype(np.float32)
        for ax in range(3):
            a = np.pad(s, [(1, 1) if i == ax else (0, 0) for i in range(3)], mode="edge")
            n = s.shape[ax]
            s = (np.take(a, range(0, n), ax) + 2 * np.take(a, range(1, n + 1), ax) + np.take(a, range(2, n + 2), ax)) / 4.0
        g = np.gradient(s)                                  # (gz, gy, gx)
        gx, gy, gz = g[2], g[1], g[0]
        mag = np.sqrt(gx * gx + gy * gy + gz * gz) + 1e-3
        self.nx_ = np.pad(np.rint(127 * gx / mag).astype(np.int8), 1).ravel()
        self.ny_ = np.pad(np.rint(127 * gy / mag).astype(np.int8), 1).ravel()
        self.nz_ = np.pad(np.rint(127 * gz / mag).astype(np.int8), 1).ravel()
        self.vflat = self.vq.ravel()

    # ---------------------------------------------------------- geometry
    def _rays(self, V, N, zoom, clip, jitter, step):
        A = V @ self.M                                     # voxel offset -> view coordinates
        At = A.T
        ext = self.diag / max(zoom, 1e-3)
        u = ((np.arange(N) + 0.5) / N - 0.5) * ext
        uu, vv = np.meshgrid(u, u)
        uu, vv = uu.ravel().astype(np.float32), vv.ravel().astype(np.float32)
        o = [At[:, 0:1] * uu + At[:, 1:2] * vv + (self.center - 0.0)[:, None]]    # ray origin (t = 0) in voxel units
        o = o[0]
        d = At[:, 2]
        lo_b = np.array([-0.5] * 3)
        hi_b = np.array(self.dims, float) - 0.5
        with np.errstate(divide="ignore", invalid="ignore"):
            t1 = (lo_b[:, None] - o) / d[:, None]
            t2 = (hi_b[:, None] - o) / d[:, None]
        for ax in range(3):                                # ray parallel to a slab and outside it -> miss
            par = np.abs(d[ax]) < 1e-9
            if par.any():
                inside = (o[ax] >= lo_b[ax]) & (o[ax] <= hi_b[ax])
                t1[ax] = np.where(par, np.where(inside, -1e9, 1e9), t1[ax])
                t2[ax] = np.where(par, np.where(inside, 1e9, -1e9), t2[ax])
        tmin = np.minimum(t1, t2).max(axis=0)
        tmax = np.maximum(t1, t2).min(axis=0)
        L = self.diag / 2.0
        tmin = np.maximum(tmin, -L + clip * 2.0 * L)
        hit = np.nonzero(tmax > tmin)[0]
        start = tmin[hit] + (jitter * step * np.random.RandomState(7).rand(hit.size) if jitter else 0.0)
        pos = (o[:, hit] + d[:, None] * start).astype(np.float32) + 1.5      # +1 border, +0.5 for rounding
        return A, hit, pos, (d * step).astype(np.float32), (tmax[hit] - start).astype(np.float32)

    def _flat(self, pos):
        W, H, D = self.dims
        ix = np.clip(pos[0].astype(np.int32), 0, W + 1)
        iy = np.clip(pos[1].astype(np.int32), 0, H + 1)
        iz = np.clip(pos[2].astype(np.int32), 0, D + 1)
        return (iz * (H + 2) + iy) * (W + 2) + ix

    # ---------------------------------------------------------- rendering
    def render(self, V, mode="vr", size=256, zoom=1.0, step=1.0, clip=0.0, rgb_lut=None, alpha_lut=None,
               window=None, threshold_bin=None, light=(-0.3, -0.4, -1.0), background=(0, 0, 0), jitter=True, brightness=1.0):
        """-> uint8 (size, size, 3).  mode: vr | mip | minip | surface."""
        N = int(size)
        A, hit, pos, d, rem = self._rays(V, N, zoom, clip, jitter, step)
        out = np.zeros((N * N, 3), np.float32)
        bg = np.array(background, np.float32)
        if hit.size == 0:
            out[:] = bg
            return out.reshape(N, N, 3).astype(np.uint8)
        if mode in ("mip", "minip"):
            g = self._project(pos, d, rem, mode == "mip")
            c, w = window or self.default_window
            hu = self.lo + g.astype(np.float32) * ((self.hi - self.lo) / (NB - 1))
            v = np.clip((hu - (c - w / 2.0)) / max(w, 1e-6), 0, 1) * 255.0 * brightness
            out[:] = bg
            out[hit] = np.clip(v, 0, 255)[:, None]
        else:
            ldir = A.T @ _unit(light)                      # light (view space, towards the light) -> voxel space
            ldir = (ldir / 127.0).astype(np.float32)
            col, alpha = self._cast(pos, d, rem, rgb_lut, alpha_lut, ldir, surface=(mode == "surface"), thr=threshold_bin)
            acc, T = col
            res = acc * brightness + T[:, None] * bg
            out[:] = bg
            out[hit] = res * 255.0
        return np.clip(out, 0, 255).reshape(N, N, 3).astype(np.uint8)

    def _project(self, pos, d, rem, is_max):
        n = pos.shape[1]
        best = np.zeros(n, np.uint16) if is_max else np.full(n, NB - 1, np.uint16)
        idx = np.arange(n)
        pos = pos.copy()
        rem = rem.copy()
        while idx.size:
            s = self.vflat[self._flat(pos)]
            b = best[idx]
            best[idx] = np.maximum(b, s) if is_max else np.minimum(b, s)
            pos += d[:, None]
            rem -= 1.0
            keep = rem > 0
            if not keep.all():
                idx, pos, rem = idx[keep], pos[:, keep], rem[keep]
        return best

    def _cast(self, pos, d, rem, rgb_lut, alpha_lut, ldir, surface=False, thr=None):
        n = pos.shape[1]
        acc = np.zeros((n, 3), np.float32)
        T = np.ones(n, np.float32)
        idx = np.arange(n)
        pos = pos.copy()
        rem = rem.copy()
        Tl = T.copy()
        al = np.zeros(n, np.float32)
        it = 0
        thr = NB // 2 if thr is None else int(thr)
        while idx.size:
            f = self._flat(pos)
            s = self.vflat[f]
            if surface:
                a = (s >= thr).astype(np.float32)
                cc = None
            else:
                a = alpha_lut[s]
            hit = np.nonzero(a > 0.004)[0]
            if hit.size:
                fh = f[hit]
                gx = self.nx_[fh].astype(np.float32)
                gy = self.ny_[fh].astype(np.float32)
                gz = self.nz_[fh].astype(np.float32)
                dot = -(gx * ldir[0] + gy * ldir[1] + gz * ldir[2])           # outward normal . light
                shade = 0.30 + 0.70 * np.clip(np.abs(dot), 0, 1)
                if surface:
                    base = np.array([0.93, 0.88, 0.80], np.float32)[None, :]
                    col = base * shade[:, None]
                else:
                    col = rgb_lut[s[hit]] * shade[:, None]
                ah = a[hit]
                w = (Tl[hit] * ah)[:, None]
                acc[idx[hit]] += w * col
                Tl[hit] *= (1 - ah)
                if surface:
                    Tl[hit] = 0.0
            pos += d[:, None]
            rem -= 1.0
            it += 1
            if it % 6 == 0 or True:
                keep = (rem > 0) & (Tl > 0.02)
                if not keep.all():
                    T[idx[~keep]] = Tl[~keep]
                    idx, pos, rem, Tl = idx[keep], pos[:, keep], rem[keep], Tl[keep]
        if idx.size:
            T[idx] = Tl
        return (acc, T), None
