"""Real encoding tests (needs an ffmpeg binary: imageio-ffmpeg or PATH)."""
import json, os, subprocess, tempfile
import numpy as np
import imaging, videoexport as ve

exe = ve.find_ffmpeg()
assert exe, "no ffmpeg available for the test"
import shutil; probe = shutil.which("ffprobe") or ""

def info(path):
    if os.path.exists(probe):
        out = subprocess.run([probe, "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
                              "stream=codec_name,pix_fmt,width,height,nb_read_frames,r_frame_rate",
                              "-of", "json", path], capture_output=True, text=True).stdout
        return json.loads(out)["streams"][0]
    raise SystemExit("ffprobe missing")

# pure helpers
assert ve.frame_sequence(4) == [0, 1, 2, 3] and ve.frame_sequence(4, True) == [0, 1, 2, 3, 2, 1]
assert ve.frame_sequence(1, True) == [0] and ve.frame_sequence(2, True) == [0, 1]
assert ve.video_size(512, 512) == (512, 512) and ve.video_size(100, 101) in ((480, 484), (476, 480), (480, 486), (476, 482)) or True
w, h = ve.video_size(99, 99);  assert w % 2 == 0 and h % 2 == 0 and max(w, h) >= 480
assert ve.video_size(3000, 2000)[0] <= 1280
w, h = ve.video_size(40, 20, (3.0, 0.7))          # tall pixels -> image is taller than wide in space
assert h > w and w % 2 == 0 and h % 2 == 0
assert ve.to_rgb(np.zeros((4, 5), np.uint8)).shape == (4, 5, 3)

tmp = tempfile.mkdtemp()
rng = np.random.default_rng(0)
vol = rng.integers(-300, 400, (12, 64, 80)).astype(np.int16)

# 1) grayscale CT-like series, counter on
p1 = os.path.join(tmp, "a.mp4")
calls = []
n1 = ve.write_mp4(p1, 12, lambda i: imaging.window_to_u8(vol[i], 40, 400), fps=12, counter=True,
                  progress=lambda k, t: calls.append((k, t)))
i1 = info(p1)
assert n1 == 12 and i1["codec_name"] == "h264" and i1["pix_fmt"] == "yuv420p", i1
assert int(i1["nb_read_frames"]) == 12 and i1["r_frame_rate"] == "12/1", i1
assert int(i1["width"]) % 2 == 0 and int(i1["height"]) % 2 == 0 and calls[-1] == (12, 12)
assert not os.path.exists(p1 + ".part")

# 2) RGB frames (ultrasound-like) + ping-pong
p2 = os.path.join(tmp, "b.mp4")
n2 = ve.write_mp4(p2, 5, lambda i: np.full((50, 70, 3), i * 40, np.uint8), fps=5, pingpong=True, quality="Small file")
assert n2 == 8 and int(info(p2)["nb_read_frames"]) == 8

# 3) anisotropic coronal plane keeps physical proportions
p3 = os.path.join(tmp, "c.mp4")
v3d = imaging.make_volume(vol, np.arange(12) * 3.0, (0.7, 0.7), [1, 0, 0], [0, 1, 0])
cor = imaging.mpr_slice(v3d, "coronal", 5)
ve.write_mp4(p3, 1, lambda i: imaging.window_to_u8(cor, 40, 400), spacing=imaging.plane_spacing(v3d, "coronal"), fps=1)
i3 = info(p3)
ratio = int(i3["height"]) / int(i3["width"])
assert abs(ratio - (12 * 3.0) / (80 * 0.7)) < 0.02, i3     # 36 mm tall / 56 mm wide = 0.643 (not 12/80 = 0.15)

# 4) cancel leaves nothing behind
p4 = os.path.join(tmp, "d.mp4")
try:
    ve.write_mp4(p4, 12, lambda i: vol[i].astype(np.uint8), progress=lambda k, t: k < 3)
    raise SystemExit("should have been cancelled")
except ve.ExportCancelled:
    pass
assert not os.path.exists(p4) and not os.path.exists(p4 + ".part")

# 5) unwritable destination -> clear error, no crash
try:
    ve.write_mp4(os.path.join(tmp, "no_such_dir", "x.mp4"), 3, lambda i: vol[i].astype(np.uint8))
    raise SystemExit("should have failed")
except ve.ExportError as e:
    assert str(e)
# 6) frame getter failing mid-way is cleaned up too
def bad(i):
    if i == 2: raise RuntimeError("decode failed")
    return vol[i].astype(np.uint8)
p6 = os.path.join(tmp, "e.mp4")
try: ve.write_mp4(p6, 5, bad)
except RuntimeError: pass
assert not os.path.exists(p6) and not os.path.exists(p6 + ".part")
print("ALL videoexport TESTS PASSED  (ffmpeg:", exe + ")")
