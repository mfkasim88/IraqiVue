"""Metal artifact reduction (MAR) for CT slices - an image-domain approximation, for DISPLAY only.

Method (sinogram inpainting, as in LI-MAR / NMAR):
  1. metal = pixels above `threshold` HU (dilated a little);
  2. forward-project the image and the metal mask with a parallel-beam model (rotate + sum);
  3. in every projection angle, replace the samples that cross metal by interpolation
     - "linear": straight line between the neighbouring good samples,
     - "normalized": the same, but on projections divided by the projection of a tissue-class prior (NMAR),
       which keeps bone and soft-tissue edges and gives fewer new streaks;
  4. filtered back-projection, then the original metal pixels are put back.
Limits: the scanner's real geometry (fan beam, raw data) is not available, so this cannot match a vendor MAR. The original
DICOM data is never modified; use the result for viewing, not for measurements near the metal."""
import numpy as np
from PIL import Image

DEFAULTS = {"enabled": False, "mode": "normalized", "threshold": 2500, "angles": 180, "volume": False}


def _rot(a, deg):
    return np.asarray(Image.fromarray(a, "F").rotate(deg, resample=Image.BILINEAR, fillcolor=0), np.float32)


def radon(img, angles):
    """img: float32 NxN -> sinogram [n_angles, N] (sum along columns after rotating by each angle)."""
    return np.stack([_rot(img, a).sum(axis=0) for a in angles]).astype(np.float32)


def fbp(sino, angles):
    n = sino.shape[1]
    freq = np.fft.fftfreq(n)
    ramp = 2.0 * np.abs(freq)                       # Ram-Lak ramp filter
    filt = np.real(np.fft.ifft(np.fft.fft(sino, axis=1) * ramp[None, :], axis=1)).astype(np.float32)
    out = np.zeros((n, n), np.float32)
    for row, a in zip(filt, angles):
        out += _rot(np.tile(row, (n, 1)).astype(np.float32), -a)
    return out * (np.pi / (2.0 * len(angles)))


def _dilate(m, it=1):
    for _ in range(it):
        p = np.pad(m, 1)
        m = (p[1:-1, 1:-1] | p[:-2, 1:-1] | p[2:, 1:-1] | p[1:-1, :-2] | p[1:-1, 2:] |
             p[:-2, :-2] | p[:-2, 2:] | p[2:, :-2] | p[2:, 2:])
    return m


def _fill_lines(sino, bad):
    """Linear interpolation along each row across the samples flagged in `bad`."""
    out = sino.copy()
    x = np.arange(sino.shape[1])
    for i in range(sino.shape[0]):
        b = bad[i]
        if b.any() and (~b).sum() >= 2:
            out[i, b] = np.interp(x[b], x[~b], sino[i, ~b])
    return out


def gaussian_filter(a, sigma):
    """Separable Gaussian blur (edge-replicated), numpy only."""
    r = max(1, int(3 * sigma + 0.5))
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / float(sigma)) ** 2)
    k = (k / k.sum()).astype(np.float32)
    out = np.asarray(a, np.float32)
    for ax in (0, 1):
        p = np.pad(out, [(r, r) if i == ax else (0, 0) for i in range(2)], mode="edge")
        acc = np.zeros_like(out)
        for i, w in enumerate(k):
            acc += w * (p[i:i + out.shape[0]] if ax == 0 else p[:, i:i + out.shape[1]])
        out = acc
    return out


def _prior(img_nometal):
    """Tissue-class prior: smoothed image, air -> air, soft tissue -> flat, bone kept (coarsely)."""
    s = gaussian_filter(img_nometal, 2.0)
    p = np.where(s < -500, -1000.0, np.where(s < 250, 40.0, np.clip(s, 250, 1500)))
    return gaussian_filter(p, 1.0).astype(np.float32)


def has_metal(hu, threshold=2500):
    return bool((np.asarray(hu) > threshold).sum() >= 4)


def _delta(a, threshold, mode, n_angles):
    """Correction image (float32, HU) to ADD to `a`, or None if there is no metal."""
    metal = a > threshold
    if metal.sum() < 4:
        return None
    h, w = a.shape
    mask = _dilate(metal, 2)
    n = int(np.ceil(np.hypot(h, w))) | 1
    pad_y, pad_x = (n - h) // 2, (n - w) // 2

    def embed(x):
        o = np.zeros((n, n), np.float32)
        o[pad_y:pad_y + h, pad_x:pad_x + w] = x
        return o

    mu = np.clip((a.astype(np.float32) + 1000.0) / 1000.0, 0, None)      # attenuation in water units (air 0, water 1)
    angles = np.linspace(0, 180, int(n_angles), endpoint=False)
    sino = radon(embed(mu), angles)
    trace = radon(embed(mask.astype(np.float32)), angles) > 0.5
    if mode == "normalized":
        nm = np.where(mask, 40.0, a).astype(np.float32)               # metal -> soft tissue before building the prior
        pm = np.clip((_prior(nm) + 1000.0) / 1000.0, 0.02, None)
        psino = np.maximum(radon(embed(pm), angles), 1e-3)
        fixed = _fill_lines(sino / psino, trace) * psino
    else:
        fixed = _fill_lines(sino, trace)
    d = fbp(fixed - sino, angles)[pad_y:pad_y + h, pad_x:pad_x + w] * 1000.0
    return np.where(metal, 0, d).astype(np.float32)


def reduce_metal(hu, threshold=2500, mode="normalized", n_angles=180):
    """hu: 2D array in HU (any numeric dtype) -> (corrected array in the same dtype, metal mask).
    The correction is computed at <= ~300 px (fast) and added to the full-resolution image; metal pixels are untouched.
    If no metal is found the input is returned unchanged."""
    a = np.asarray(hu)
    metal = a > threshold
    if metal.sum() < 4:
        return a, metal
    h, w = a.shape
    k = int(np.ceil(max(h, w) / 300.0))
    if k > 1:
        ph, pw = (-h) % k, (-w) % k
        sm = np.pad(a.astype(np.float32), ((0, ph), (0, pw)), mode="edge")
        sm = sm.reshape(sm.shape[0] // k, k, sm.shape[1] // k, k).mean(axis=(1, 3))
        d = _delta(sm, threshold, mode, n_angles)
        if d is None:
            return a, metal
        d = np.asarray(Image.fromarray(d, "F").resize((w + pw, h + ph), Image.BILINEAR))[:h, :w]
    else:
        d = _delta(a.astype(np.float32), threshold, mode, n_angles)
        if d is None:
            return a, metal
    out = np.where(metal, a.astype(np.float32), a.astype(np.float32) + d)
    out = np.clip(out, -1024, max(float(a.max()), 3071))
    if a.dtype.kind in "iu":
        i = np.iinfo(a.dtype)
        out = np.clip(np.rint(out), i.min, i.max)
    return out.astype(a.dtype), metal
