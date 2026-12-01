"""Generates icon.png / icon.ico (run once; the results are shipped in the zip)."""
import math
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

S = 1024  # master size

def vgrad(size, top, bottom):
    t = np.linspace(0, 1, size)[:, None, None]
    a = np.array(top, float)[None, None, :] * (1 - t) + np.array(bottom, float)[None, None, :] * t
    return np.repeat(a, size, axis=1).astype(np.uint8)

img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
# rounded-square background, deep navy -> blue
bg = Image.fromarray(vgrad(S, (10, 24, 52), (22, 74, 140)), "RGB").convert("RGBA")
mask = Image.new("L", (S, S), 0)
ImageDraw.Draw(mask).rounded_rectangle((24, 24, S - 24, S - 24), radius=210, fill=255)
img.paste(bg, (0, 0), mask)

# axial brain-CT style slice
cx = cy = S // 2
R = 335
rng = np.random.default_rng(7)
def noise(sigma):
    n = rng.normal(size=(S, S)).astype(np.float32)
    im = Image.fromarray(((n - n.min()) / (n.max() - n.min()) * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(sigma))
    a = np.array(im, np.float32); return (a - a.mean()) / (a.std() + 1e-6)
tex = 0.7 * noise(9) + 0.5 * noise(22)

disc = Image.new("RGBA", (S, S), (18, 22, 30, 255))
clip = Image.new("L", (S, S), 0)
ImageDraw.Draw(clip).ellipse((cx - R, cy - R, cx + R, cy + R), fill=255)
base = Image.new("RGBA", (S, S), (0, 0, 0, 0)); base.paste(disc, (0, 0), clip); img.alpha_composite(base)

# brain tissue (textured grey inside an egg-shaped skull)
bx0, by0, bx1, by1 = cx - 215, cy - 262, cx + 215, cy + 235
bm = Image.new("L", (S, S), 0)
ImageDraw.Draw(bm).ellipse((bx0, by0, bx1, by1), fill=255)
bm = bm.filter(ImageFilter.GaussianBlur(2))
grey = np.clip(128 + 26 * tex, 60, 210).astype(np.uint8)
brain = Image.merge("RGBA", [Image.fromarray(grey), Image.fromarray(grey), Image.fromarray(np.clip(grey + 6, 0, 255).astype(np.uint8)), bm])
img.alpha_composite(brain)

sh = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(sh)
d.ellipse((cx - 250, cy - 296, cx + 250, cy + 268), outline=(240, 244, 250, 255), width=30)      # skull
d.line([(cx, cy - 235), (cx, cy + 205)], fill=(70, 80, 98, 200), width=10)                        # falx
def wing(sign):
    pts = [(0, -95), (62, -88), (112, -40), (118, 30), (92, 78), (48, 62), (30, 8), (10, -30)]
    return [(cx + sign * x, cy + y) for x, y in pts]
for sg in (1, -1):
    d.polygon(wing(sg), fill=(22, 28, 40, 245))                                                   # lateral ventricles
d.ellipse((cx - 14, cy + 70, cx + 14, cy + 110), fill=(22, 28, 40, 230))                          # 3rd ventricle
sh = sh.filter(ImageFilter.GaussianBlur(2.5))
tmp = Image.new("RGBA", (S, S), (0, 0, 0, 0)); tmp.paste(sh, (0, 0), clip); img.alpha_composite(tmp)

# gantry ring + MPR crosshair stubs (cyan) + viewport corner ticks
ov = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(ov)
d.ellipse((cx - R - 24, cy - R - 24, cx + R + 24, cy + R + 24), outline=(0, 225, 255, 255), width=20)
ext0, ext1 = R + 24 + 26, R + 24 + 118
cyc = (0, 225, 255, 255)
for a_, b_ in (((cx, cy - ext1), (cx, cy - ext0)), ((cx, cy + ext0), (cx, cy + ext1)),
               ((cx - ext1, cy), (cx - ext0, cy)), ((cx + ext0, cy), (cx + ext1, cy))):
    d.line([a_, b_], fill=cyc, width=24)
for sx in (1, -1):
    for sy in (1, -1):
        px, py = S // 2 + sx * 420, S // 2 + sy * 420
        d.line([(px, py), (px - sx * 64, py)], fill=(255, 255, 255, 170), width=14)
        d.line([(px, py), (px, py - sy * 64)], fill=(255, 255, 255, 170), width=14)
img.alpha_composite(ov)
gl = Image.new("RGBA", (S, S), (0, 0, 0, 0))
ImageDraw.Draw(gl).ellipse((-200, -560, S + 200, 340), fill=(255, 255, 255, 24))
gl.putalpha(Image.fromarray(np.minimum(np.array(gl.getchannel("A")), np.array(mask))))
img.alpha_composite(gl)

img.resize((512, 512), Image.LANCZOS).save("icon.png")
img.save("icon.ico", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (24, 24), (16, 16)])
print("icon.png / icon.ico written")
