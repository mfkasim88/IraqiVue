"""MP4 (H.264) export for image stacks.  No Qt / pydicom dependency, so it can be tested anywhere.

The encoder is ffmpeg: the copy bundled by the `imageio-ffmpeg` package (shipped inside the exe),
or an `ffmpeg` found on PATH.  Frames are streamed to ffmpeg one at a time, so memory use stays small.
"""
import os
import shutil
import subprocess
import tempfile

import numpy as np
from PIL import Image, ImageDraw, ImageFont

QUALITY = {"High": 17, "Medium": 21, "Small file": 26}  # x264 CRF values (lower = better)
_MPEG4_Q = {"High": 3, "Medium": 5, "Small file": 9}    # fallback encoder quality


class ExportCancelled(Exception):
    pass


class ExportError(Exception):
    pass


# ------------------------------------------------------------------ helpers
def find_ffmpeg():
    try:
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and os.path.exists(exe):
            return exe
    except Exception:
        pass
    return shutil.which("ffmpeg")


_enc_cache = {}


def _has_encoder(exe, name):
    key = (exe, name)
    if key not in _enc_cache:
        try:
            out = subprocess.run([exe, "-hide_banner", "-encoders"], capture_output=True, text=True,
                                 timeout=20, creationflags=_NOWIN).stdout
            _enc_cache[key] = (" " + name + " ") in out
        except Exception:
            _enc_cache[key] = False
    return _enc_cache[key]


_NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def frame_sequence(n, pingpong=False):
    """Indices of the frames to encode. Ping-pong = forward then backward (without repeating the ends)."""
    seq = list(range(n))
    if pingpong and n > 2:
        seq += list(range(n - 2, 0, -1))
    return seq


def to_rgb(arr):
    a = np.asarray(arr)
    if a.dtype != np.uint8:
        a = np.clip(a, 0, 255).astype(np.uint8)
    if a.ndim == 2:
        a = np.stack([a, a, a], axis=-1)
    elif a.shape[2] == 4:
        a = a[..., :3]
    elif a.shape[2] == 1:
        a = np.repeat(a, 3, axis=2)
    return np.ascontiguousarray(a)


def video_size(w, h, spacing=None, min_side=480, max_side=1280):
    """Even-numbered (width, height) with the right physical aspect and a sensible resolution.
    spacing = (row spacing, column spacing) in mm, or None for square pixels."""
    dw, dh = float(w), float(h)
    if spacing and spacing[0] > 0 and spacing[1] > 0:
        m = min(spacing)
        dw, dh = w * spacing[1] / m, h * spacing[0] / m
    longest = max(dw, dh)
    scale = 1.0
    if longest < min_side:
        scale = min_side / longest
    elif longest > max_side:
        scale = max_side / longest
    tw, th = max(2, int(round(dw * scale))), max(2, int(round(dh * scale)))
    return tw + (tw & 1), th + (th & 1)


def _font(px):
    try:
        return ImageFont.load_default(size=px)
    except TypeError:  # old Pillow
        return ImageFont.load_default()


def prepare_frame(arr, size, counter=None):
    """uint8 gray/RGB array -> RGB array of exactly `size` (w, h), optional 'k / n' counter burned in."""
    rgb = to_rgb(arr)
    img = Image.fromarray(rgb)
    if img.size != tuple(size):
        up = size[0] * size[1] > img.size[0] * img.size[1]
        img = img.resize(tuple(size), Image.Resampling.BICUBIC if up else Image.Resampling.LANCZOS)
    if counter:
        d = ImageDraw.Draw(img)
        f = _font(max(14, size[1] // 28))
        box = d.textbbox((0, 0), counter, font=f)
        x = size[0] - (box[2] - box[0]) - 12 - box[0]
        y = size[1] - (box[3] - box[1]) - 10 - box[1]
        for dx, dy in ((-1, -1), (-1, 1), (1, -1), (1, 1), (0, 2), (2, 0)):
            d.text((x + dx, y + dy), counter, font=f, fill=(0, 0, 0))
        d.text((x, y), counter, font=f, fill=(255, 235, 120))
    return np.asarray(img)


# ------------------------------------------------------------------ main entry
def write_mp4(path, n, get_frame, fps=10, quality="High", spacing=None, counter=False,
              pingpong=False, progress=None):
    """Encode frames get_frame(0..n-1) (uint8 gray HxW or RGB HxWx3) into an H.264 .mp4 at `path`.

    progress(done, total) may return False to cancel (raises ExportCancelled; no partial file is left).
    Returns the number of frames written."""
    if n < 1:
        raise ExportError("There are no images to export.")
    exe = find_ffmpeg()
    if exe is None:
        raise ExportError("The video encoder (ffmpeg) was not found.\n"
                          "Reinstall the program, or put ffmpeg.exe on the PATH.")
    seq = frame_sequence(n, pingpong)
    total = len(seq)
    first = np.asarray(get_frame(seq[0]))
    size = video_size(first.shape[1], first.shape[0], spacing)
    q = quality if quality in QUALITY else "High"
    if _has_encoder(exe, "libx264"):
        codec = ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(QUALITY[q]),
                 "-pix_fmt", "yuv420p", "-profile:v", "high"]
    else:  # very unusual ffmpeg build without x264
        codec = ["-c:v", "mpeg4", "-q:v", str(_MPEG4_Q[q]), "-pix_fmt", "yuv420p"]
    part = path + ".part"
    cmd = [exe, "-y", "-hide_banner", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "%dx%d" % size, "-r", str(int(fps)), "-i", "-",
           "-an"] + codec + ["-movflags", "+faststart", "-f", "mp4", part]
    err = tempfile.TemporaryFile()
    proc = None
    ok = False
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=err,
                                creationflags=_NOWIN)
        for k, idx in enumerate(seq):
            if progress and progress(k, total) is False:
                raise ExportCancelled()
            arr = first if (k == 0) else get_frame(idx)
            label = "%d / %d" % (idx + 1, n) if counter else None
            proc.stdin.write(prepare_frame(arr, size, label).tobytes())
        proc.stdin.close()
        rc = proc.wait()
        if rc != 0:
            err.seek(0)
            raise ExportError("The video encoder failed:\n" + err.read().decode("utf-8", "replace")[-600:])
        os.replace(part, path)
        ok = True
        if progress:
            progress(total, total)
        return total
    except (BrokenPipeError, OSError) as e:
        if isinstance(e, (FileNotFoundError, PermissionError)) or proc is None:
            raise ExportError("Cannot write the video: %s" % e)
        err.seek(0)
        raise ExportError("The video encoder stopped unexpectedly:\n" + err.read().decode("utf-8", "replace")[-600:])
    finally:
        if proc is not None and proc.poll() is None:
            try:
                proc.stdin.close()
            except Exception:
                pass
            proc.kill()
            proc.wait()
        err.close()
        if not ok and os.path.exists(part):
            try:
                os.remove(part)
            except OSError:
                pass
