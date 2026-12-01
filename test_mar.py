import numpy as np, time, mar
n = 256; yy, xx = np.mgrid[:n, :n]
img = np.full((n, n), -1000.0, np.float32)
img[(yy - 128) ** 2 / 100 ** 2 + (xx - 128) ** 2 / 85 ** 2 < 1] = 40                          # soft tissue ellipse
img[(yy - 128) ** 2 + (xx - 128) ** 2 < 22 ** 2] = 300                                         # "bone"
clean = img.copy()
for cx in (96, 160):                                                                           # two metal implants
    img[(yy - 128) ** 2 + (xx - cx) ** 2 < 5 ** 2] = 4000
# simulate real metal artifacts: metal-trace samples of the sinogram are corrupted (photon starvation), then reconstructed
sz = 361; py = (sz - n) // 2
def emb(x): o = np.full((sz, sz), 0, np.float32); o[py:py + n, py:py + n] = x; return o
angs = np.linspace(0, 180, 180, endpoint=False)
mu_clean = (np.where(img > 2500, 400.0, img) + 1000) / 1000.0
mu_full = (img + 1000) / 1000.0
sino = mar.radon(emb(mu_full), angs); trace = mar.radon(emb((img > 2500).astype(np.float32)), angs) > 0.5
rng = np.random.default_rng(3)
sino_bad = sino + trace * rng.normal(0, 12, sino.shape).astype(np.float32) - 0.25 * mar.radon(emb((img > 2500).astype(np.float32)), angs) * 0
rec = mar.fbp(sino_bad, angs)[py:py + n, py:py + n] * 1000 - 1000
bad = np.where(img > 2500, img, rec).astype(np.float32)
clean = np.where(img > 2500, 400.0, img)
body = (clean > -500) & ~((yy - 128) ** 2 + (xx - 128) ** 2 < 8 ** 2)
for mode in ("linear", "normalized"):
    t = time.time(); out, m = mar.reduce_metal(bad, 2500, mode, 120); dt = time.time() - t
    ev = lambda x: float(np.abs((x - clean)[body & ~m]).mean())
    print(mode, "error before %.1f after %.1f HU, %.2fs" % (ev(bad), ev(out), dt))
    assert out.shape == bad.shape and (out[m] == bad[m]).all()
    assert ev(out) < ev(bad) * 0.9
# no metal -> unchanged; int16 in -> int16 out
x = clean.astype(np.int16); o, m = mar.reduce_metal(x); assert o is x and not m.any()
o, m = mar.reduce_metal(bad.astype(np.int16)); assert o.dtype == np.int16
# sanity: radon/fbp round trip of a disc
d = np.zeros((129, 129), np.float32); d[(np.mgrid[:129, :129][0] - 64) ** 2 + (np.mgrid[:129, :129][1] - 64) ** 2 < 30 ** 2] = 1
an = np.linspace(0, 180, 180, endpoint=False); r = mar.fbp(mar.radon(d, an), an)
assert abs(r[64, 64] - 1) < 0.2 and abs(r[5, 5]) < 0.1, (r[64, 64], r[5, 5])
print("MAR OK")
# integration with dicomio.load_slice wrapper (fake pydicom)
import sys, types
pyd = types.ModuleType("pydicom"); pyd.multival = types.SimpleNamespace(MultiValue=list); sys.modules.setdefault("pydicom", pyd)
for n in ("pydicom.pixels", "pydicom.pixels.utils", "pydicom.pixel_data_handlers", "pydicom.pixel_data_handlers.util"): sys.modules.setdefault(n, types.ModuleType(n))
import dicomio
dicomio._load_slice_raw = lambda p, f=0, c=True: {"kind": "gray", "modality": "CT", "data": bad.astype(np.int16), "pyr": [1]}
dicomio.MAR.update(enabled=False); assert "mar" not in dicomio.load_slice("x")
dicomio.MAR.update(enabled=True, mode="linear", angles=90); i = dicomio.load_slice("x")
assert i["mar"] and "pyr" not in i and i["data"].dtype == np.int16
i = dicomio.load_slice("x", for_volume=True); assert "mar" not in i          # volume option off
dicomio.MAR.update(volume=True); assert dicomio.load_slice("x", for_volume=True)["mar"]
print("MAR integration OK")
