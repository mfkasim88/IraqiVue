"""DICOM reading / series model / MPR stacks / anonymization (pydicom, no Qt)."""
import os
from collections import OrderedDict

import numpy as np
import pydicom

import imaging
import mar
import discs
import sys

try:  # pydicom 3.x
    from pydicom.pixels.utils import convert_color_space
except Exception:  # pydicom 2.x
    try:
        from pydicom.pixel_data_handlers.util import convert_color_space
    except Exception:
        convert_color_space = None
try:
    from pydicom.pixels import apply_color_lut
except Exception:
    try:
        from pydicom.pixel_data_handlers.util import apply_color_lut
    except Exception:
        apply_color_lut = None


def _num(v, default=None):
    """First numeric value of a DS/IS/MultiValue, or default."""
    if v is None:
        return default
    try:
        if isinstance(v, (list, tuple, pydicom.multival.MultiValue)):
            return float(v[0]) if len(v) else default
        return float(v)
    except Exception:
        return default


def _s(ds, name):
    v = getattr(ds, name, "")
    return "" if v is None else str(v)


# ---------------------------------------------------------------- series model
class Series:
    def __init__(self, uid, header):
        self.uid = uid
        self.header = header
        self.desc = _s(header, "SeriesDescription")
        self.modality = _s(header, "Modality")
        self.number = int(_num(getattr(header, "SeriesNumber", None), 0) or 0)
        self.patient = (_s(header, "PatientName"), _s(header, "PatientID"))
        self.study = (_s(header, "StudyDescription"), _s(header, "StudyDate"),
                      _s(header, "StudyInstanceUID"))
        self.frame_uid = _s(header, "FrameOfReferenceUID")
        self.items = []
        self.pos_arr = None
        self.normal = None

    def finish(self):
        have = bool(self.items) and all(r["pos"] is not None for r in self.items)
        if have:
            self.items.sort(key=lambda r: (r["pos"], r["frame"]))
            self.pos_arr = np.array([r["pos"] for r in self.items], float)
        else:
            self.items.sort(key=lambda r: (r["inst"], r["frame"]))
            self.pos_arr = None
        iop = getattr(self.header, "ImageOrientationPatient", None)
        self.normal = None
        if iop is not None and len(iop) == 6:
            r = np.array(iop[:3], float)
            c = np.array(iop[3:], float)
            self.normal = np.cross(r, c)


_NOT_DICOM_EXT = {".exe", ".dll", ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".tif", ".tiff", ".html", ".htm", ".txt", ".xml", ".pdf",
                  ".ini", ".inf", ".bat", ".js", ".css", ".ico", ".zip", ".7z", ".rar", ".lnk", ".db", ".dat", ".cfg", ".log",
                  ".mp4", ".avi", ".wmv", ".mov", ".swf", ".chm", ".hlp", ".so", ".dylib", ".manifest", ".sys", ".ocx"}


def _looks_dicom(path):
    """True for files worth parsing: standard 'DICM' files, files without the preamble (implicit VR, starting with group 0002 or
    0008) and anything with an unusual / numeric extension that is not obviously something else (CD files are often named
    IM0001, 00000001.000, I1234 ...)."""
    try:
        with open(path, "rb") as f:
            pre = f.read(132)
    except OSError:
        return False
    if len(pre) >= 132 and pre[128:132] == b"DICM":
        return True
    ext = os.path.splitext(path.split(";")[0])[1].lower()
    if ext in _NOT_DICOM_EXT:
        return False
    if len(pre) >= 8 and pre[:2] in (b"\x08\x00", b"\x02\x00") and pre[2:4] == b"\x00\x00" or ext in ("", ".dcm", ".dicom", ".ima", ".img", ".dic"):
        return True
    return len(pre) > 8 and os.path.getsize(path) > 2048 and (ext.lstrip(".").isdigit() or len(ext) <= 4)


def collect_files(paths):
    files = []
    for p in paths:
        if os.path.isfile(p) and os.path.basename(p).upper() == "DICOMDIR":
            p = os.path.dirname(p)  # DICOMDIR: scan the media folder it lives in
        if os.path.isdir(p):
            for root, _, names in os.walk(p):
                files += [os.path.join(root, n) for n in sorted(names)]
        elif os.path.isfile(p):
            files.append(p)
    return files


LAST_SCAN = {}          # what the last scan saw (shown when nothing is found)


def scan_files(paths, progress=None):
    """Read headers only. progress(i, n) may return False to cancel."""
    files = collect_files(paths)
    stat = LAST_SCAN
    stat.clear()
    stat.update(files=len(files), not_dicom=0, unreadable=0, no_image=0, images=0, errors=[])
    total = len(files)
    series = {}
    def hdr(f):
        if not _looks_dicom(f):
            stat["not_dicom"] += 1
            return f, None
        try:
            return f, discs.retry_read(lambda: pydicom.dcmread(f, stop_before_pixels=True, force=True), retries=2, delay=0.2)
        except Exception as e:
            stat["unreadable"] += 1
            if len(stat["errors"]) < 3:
                stat["errors"].append("%s: %s" % (os.path.basename(f), str(e)[:80]))
            return f, None

    def headers():
        for i0, f in enumerate(files):
            if progress and i0 % 10 == 0 and progress(i0, total) is False:
                return
            yield hdr(f)

    hdrs = headers()
    for f, ds in hdrs:
        if ds is None:
            continue
        uid = getattr(ds, "SeriesInstanceUID", None)
        if not uid or not hasattr(ds, "Rows"):
            stat["no_image"] += 1
            continue  # not an image (DICOMDIR, SR, ...)
        stat["images"] += 1
        s = series.get(str(uid))
        if s is None:
            s = Series(str(uid), ds)
            series[str(uid)] = s
        nf = int(_num(getattr(ds, "NumberOfFrames", None), 1) or 1)
        pos = None
        ipp = getattr(ds, "ImagePositionPatient", None)
        iop = getattr(ds, "ImageOrientationPatient", None)
        if nf == 1 and ipp is not None and iop is not None and len(ipp) == 3 and len(iop) == 6:
            try:
                r = np.array(iop[:3], float)
                c = np.array(iop[3:], float)
                pos = float(np.dot(np.cross(r, c), np.array(ipp, float)))
            except Exception:
                pos = None
        meta = {"inst": int(_num(getattr(ds, "InstanceNumber", None), 0) or 0),
                "loc": _num(getattr(ds, "SliceLocation", None)),
                "thk": _num(getattr(ds, "SliceThickness", None))}
        ipp3 = None
        if nf == 1 and ipp is not None and len(ipp) == 3:
            try:
                ipp3 = tuple(float(x) for x in ipp)
            except Exception:
                ipp3 = None
        for fr in range(nf):
            s.items.append({"path": f, "frame": fr, "pos": pos, "ipp": ipp3,
                            "inst": meta["inst"], "meta": meta})
    out = list(series.values())
    for s in out:
        s.finish()
    out.sort(key=lambda s: (s.patient, s.study[1], s.study[2], s.number))
    return out


def read_header(path):
    return pydicom.dcmread(path, stop_before_pixels=True, force=True)


# ---------------------------------------------------------------- memory budget
def total_ram():
    """Physical RAM in bytes (0 if unknown)."""
    try:
        if sys.platform == "win32":
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("l", ctypes.c_ulong), ("load", ctypes.c_ulong), ("tp", ctypes.c_ulonglong), ("ap", ctypes.c_ulonglong),
                            ("tpf", ctypes.c_ulonglong), ("apf", ctypes.c_ulonglong), ("tv", ctypes.c_ulonglong), ("av", ctypes.c_ulonglong),
                            ("ae", ctypes.c_ulonglong)]
            m = MS(); m.l = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return int(m.tp)
        return int(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES"))
    except Exception:
        return 0


def cache_budget():
    """Bytes the decoded-image cache may use: 25% of RAM, between 512 MB and 4 GB (override: IRAQIVUE_CACHE_MB)."""
    env = os.environ.get("IRAQIVUE_CACHE_MB")
    if env and env.isdigit():
        return int(env) * 1024 * 1024
    ram = total_ram()
    return int(min(4 * 2 ** 30, max(512 * 2 ** 20, ram * 0.25))) if ram else 1024 * 2 ** 20


def volume_limit():
    """Largest MPR volume (bytes) built at full resolution: 35% of RAM, between 1 and 3 GB (override: IRAQIVUE_VOLUME_MB)."""
    env = os.environ.get("IRAQIVUE_VOLUME_MB")
    if env and env.isdigit():
        return int(env) * 1024 * 1024
    ram = total_ram()
    return int(min(3e9, max(1e9, ram * 0.35))) if ram else int(1.5e9)


def info_nbytes(info):
    d = info.get("data")
    n = int(getattr(d, "nbytes", 0))
    for lv in (info.get("pyr") or [])[1:]:       # level 0 is `data` itself
        n += int(lv.nbytes)
    return n


class ImageCache:
    """LRU of decoded images limited by BYTES (a 30 MP 16-bit image is 60 MB, so a count limit is useless)."""

    def __init__(self, budget=None, max_items=150):
        self.d = OrderedDict()
        self.budget, self.max_items = budget, max_items

    def get(self, key):
        v = self.d.get(key)
        if v is not None:
            self.d.move_to_end(key)
        return v

    def put(self, key, info):
        self.d[key] = info
        self.trim()

    def nbytes(self):
        return sum(info_nbytes(v) for v in self.d.values())

    def trim(self):
        budget = self.budget if self.budget is not None else cache_budget()
        total = self.nbytes()
        while len(self.d) > 1 and (len(self.d) > self.max_items or total > budget):
            _, old = self.d.popitem(last=False)
            total -= info_nbytes(old)


IMAGE_CACHE = ImageCache()


def rescale_data(arr, slope, inter):
    """Stored pixels -> modality units with the smallest dtype that holds them exactly.
    int16 if it fits, uint16 if it fits (e.g. DR/mammo 0..65535), else float32."""
    if slope == 1.0 and inter == float(int(inter)):
        inter = int(inter)
        if arr.dtype == np.int16 and inter == 0:
            return arr
        lo, hi = int(arr.min()) + inter, int(arr.max()) + inter
        if lo >= -32768 and hi <= 32767:
            return arr.astype(np.int16) if inter == 0 else (arr.astype(np.int32) + inter).astype(np.int16)
        if lo >= 0 and hi <= 65535:
            return arr.astype(np.uint16) if inter == 0 else (arr.astype(np.int32) + inter).astype(np.uint16)
        return arr.astype(np.float32) + inter
    return arr.astype(np.float32) * slope + inter


def native_frame(ds, frame):
    """One frame of UNCOMPRESSED multi-frame pixel data without decoding the other frames. None if not applicable."""
    try:
        ts = ds.file_meta.TransferSyntaxUID
        if ts.is_compressed or not ts.is_little_endian:
            return None
        bits = int(ds.BitsAllocated)
        spp = int(getattr(ds, "SamplesPerPixel", 1) or 1)
        if bits not in (8, 16) or (spp != 1 and int(getattr(ds, "PlanarConfiguration", 0) or 0) != 0):
            return None
        dt = np.dtype("<u%d" % (bits // 8))
        if bits == 16 and int(getattr(ds, "PixelRepresentation", 0) or 0) == 1:
            dt = np.dtype("<i2")
        n = int(ds.Rows) * int(ds.Columns) * spp
        buf = np.frombuffer(ds.PixelData, dtype=dt, count=n, offset=frame * n * dt.itemsize)
        shape = (int(ds.Rows), int(ds.Columns)) + ((spp,) if spp > 1 else ())
        return buf.reshape(shape).astype(dt.newbyteorder("="), copy=False)
    except Exception:
        return None


def frame_pixels(ds, frame):
    """Pixels of one frame, decoding only that frame when possible (multi-frame files can be gigabytes)."""
    nf = int(_num(getattr(ds, "NumberOfFrames", None), 1) or 1)
    if nf <= 1:
        return ds.pixel_array
    arr = native_frame(ds, frame)
    if arr is not None:
        return arr
    try:                                                    # pydicom >= 3: decode a single frame of a compressed file
        from pydicom.pixels import pixel_array as _pa
        return _pa(ds, index=frame)
    except Exception:
        return ds.pixel_array[frame]


# ---------------------------------------------------------------- pixel loading
_mf = None  # single cached multi-frame dataset (path, ds)


def _get_ds(path, use_cache):
    global _mf
    if use_cache and _mf is not None and _mf[0] == path:
        return _mf[1]
    ds = discs.retry_read(lambda: pydicom.dcmread(path, force=True))
    if use_cache and int(_num(getattr(ds, "NumberOfFrames", None), 1) or 1) > 1:
        _mf = (path, ds)
    return ds


def _to_u8(arr):
    if arr.dtype == np.uint8:
        return arr
    a = arr.astype(np.float32)
    return (a / max(float(a.max()), 1.0) * 255).astype(np.uint8)


def _load_slice_raw(path, frame=0, cache=True):
    ds = _get_ds(path, cache)
    arr = frame_pixels(ds, frame)
    nf = int(_num(getattr(ds, "NumberOfFrames", None), 1) or 1)
    spp = int(_num(getattr(ds, "SamplesPerPixel", None), 1) or 1)
    photo = str(getattr(ds, "PhotometricInterpretation", "MONOCHROME2"))  # after decode
    sp = getattr(ds, "PixelSpacing", None) or getattr(ds, "ImagerPixelSpacing", None)
    spacing = None
    if sp is not None and len(sp) == 2 and float(sp[0]) > 0 and float(sp[1]) > 0:
        spacing = (float(sp[0]), float(sp[1]))
    iop = getattr(ds, "ImageOrientationPatient", None)
    rowdir = coldir = None
    if iop is not None and len(iop) == 6:
        rowdir, coldir = np.array(iop[:3], float), np.array(iop[3:], float)
    modality = _s(ds, "Modality")
    info = {"spacing": spacing, "path": path, "frame": frame, "rowdir": rowdir,
            "coldir": coldir, "modality": modality, "mono1": False,
            "unit": "HU" if modality == "CT" else ""}

    if photo == "PALETTE COLOR" and apply_color_lut is not None:
        try:
            rgb = apply_color_lut(arr, ds)
            info.update(kind="rgb", data=np.ascontiguousarray(_to_u8(rgb)[..., :3]))
            return info
        except Exception:
            pass
    if spp >= 3 or arr.ndim == 3:
        if photo.startswith("YBR") and convert_color_space is not None:
            try:
                arr = convert_color_space(arr, photo, "RGB")
            except Exception:
                pass
        info.update(kind="rgb", data=np.ascontiguousarray(_to_u8(arr)[..., :3]))
        return info

    slope = float(_num(getattr(ds, "RescaleSlope", None), 1.0) or 1.0)
    inter = float(_num(getattr(ds, "RescaleIntercept", None), 0.0) or 0.0)
    data = rescale_data(arr, slope, inter)
    wc = _num(getattr(ds, "WindowCenter", None))
    ww = _num(getattr(ds, "WindowWidth", None))
    if wc is None or ww is None or ww <= 0:
        wc, ww = imaging.auto_window(data)
    info.update(kind="gray", data=data, center=wc, width=ww, mono1=(photo == "MONOCHROME1"))
    return info


MAR = dict(mar.DEFAULTS)          # metal artifact reduction settings (see mar.py); changed from the View menu


def load_slice(path, frame=0, cache=True, for_volume=False):
    """Decoded image dict. CT slices that contain metal are corrected when MAR is on (display copy only)."""
    info = _load_slice_raw(path, frame, cache)
    if MAR.get("enabled") and info.get("kind") == "gray" and info.get("modality") == "CT" and (MAR.get("volume") or not for_volume):
        try:
            if mar.has_metal(info["data"], MAR["threshold"]):
                out, _ = mar.reduce_metal(info["data"], MAR["threshold"], MAR["mode"], MAR["angles"])
                info = dict(info, data=out)
                info.pop("pyr", None)
                info["mar"] = True
        except Exception:
            pass
    return info


def make_thumb(series, size=96):
    rec = series.items[len(series.items) // 2]
    info = load_slice(rec["path"], rec["frame"], cache=False)
    if info["kind"] == "gray":
        arr = imaging.window_to_u8(info["data"], info["center"], info["width"], info["mono1"])
    else:
        arr = info["data"]
    step = max(1, max(arr.shape[:2]) // size)
    return np.ascontiguousarray(arr[::step, ::step]), info["kind"] == "rgb"


# ---------------------------------------------------------------- stacks
class SeriesStack:
    """A scrollable list of images from one series."""

    def __init__(self, series):
        self.series = series
        self.header = series.header
        self.n = len(series.items)
        self.title = series.desc
        self.cache = IMAGE_CACHE

    @property
    def frame_uid(self):
        return self.series.frame_uid

    def get(self, i):
        rec = self.series.items[i]
        key = (rec["path"], rec["frame"])
        info = self.cache.get(key)
        if info is None:
            info = load_slice(rec["path"], rec["frame"])
            self.cache.put(key, info)
        info["meta"] = rec["meta"]
        return info

    def position(self, i):
        return self.series.items[i]["pos"]

    def nearest(self, pos):
        a = self.series.pos_arr
        return None if a is None else int(np.argmin(np.abs(a - pos)))


def same_space(a, b):
    """+1 / -1 if two series share a frame of reference and slice orientation, else 0."""
    if not a.frame_uid or a.frame_uid != b.frame_uid:
        return 0
    na, nb = a.series.normal, b.series.normal
    if na is None or nb is None:
        return 0
    d = float(np.dot(na, nb))
    return 1 if d > 0.98 else (-1 if d < -0.98 else 0)


class MprStack:
    """One reformatted plane (axial / coronal / sagittal) of a Volume."""

    def __init__(self, vol, plane, header):
        self.vol, self.plane, self.header = vol, plane, header
        self.n = imaging.plane_count(vol, plane)
        self.title = plane.title()
        self.slab, self.mode = 1, "avg"

    def get(self, i):
        v = self.vol
        rd, cd = imaging.plane_dirs(v, self.plane)
        return {"kind": "gray", "data": imaging.mpr_slice(v, self.plane, i, self.slab, self.mode),
                "spacing": imaging.plane_spacing(v, self.plane), "center": v.center,
                "width": v.width, "mono1": False, "rowdir": rd, "coldir": cd,
                "modality": v.modality, "unit": "HU" if v.modality == "CT" else "",
                "meta": {}, "path": None, "frame": 0, "label": self.plane.title()}


def build_volume_from_series(series, progress=None):
    items = series.items
    n = len(items)
    if n < 3:
        raise ValueError("The series has fewer than 3 images.")
    if series.pos_arr is None:
        raise ValueError("Images have no position information (ImagePositionPatient).")
    iop = getattr(series.header, "ImageOrientationPatient", None)
    if iop is None or len(iop) != 6:
        raise ValueError("Images have no orientation information.")
    first = load_slice(items[0]["path"], items[0]["frame"], cache=False, for_volume=True)
    if first["kind"] != "gray":
        raise ValueError("MPR needs grayscale images.")
    h, w = first["data"].shape
    item = first["data"].dtype.itemsize
    # slices at uneven positions or a gantry-tilted stack are re-gridded (needs a second copy of the data while doing so)
    ipps = [r.get("ipp") for r in items]
    rect = False
    if all(p is not None for p in ipps):
        sp0 = first["spacing"] or (1.0, 1.0)
        dep0, sx0, sy0 = imaging.stack_geometry(ipps, iop[:3], iop[3:], sp0[1], sp0[0])
        rect = imaging.needs_rectify(dep0, sx0, sy0)
    k = 1                                           # in-plane reduction factor needed to fit the memory limit
    tilted = imaging.axis_deviation(iop[:3], iop[3:]) > 1.0
    while (2 if (rect or tilted) else 1) * n * -(-h // k) * -(-w // k) * item > volume_limit():
        k += 1
    if k > 1 and (n * -(-h // k) * -(-w // k) * item) > 3.5e9:
        raise MemoryError("Volume is too large even after reduction.")
    first_data = imaging.downsample_mean(first["data"], k)
    data = np.empty((n,) + first_data.shape, dtype=first["data"].dtype)
    data[0] = first_data
    workers = max(2, min(8, (os.cpu_count() or 4)))

    def fetch(j):
        info = load_slice(items[j]["path"], items[j]["frame"], cache=False, for_volume=True)
        if info["kind"] != "gray" or info["data"].shape != (h, w):
            raise ValueError("Images in the series differ in size or type.")
        return j, imaging.downsample_mean(info["data"], k)

    try:                                   # slices are read / decoded in parallel when threads are available ...
        from concurrent.futures.thread import ThreadPoolExecutor
        ex = ThreadPoolExecutor(workers)
    except Exception:                      # ... otherwise one by one
        ex = None
    try:
        step = workers * 4
        for j0 in range(1, n, step):
            if progress and progress(j0, n) is False:
                return None
            rng = range(j0, min(n, j0 + step))
            for j, arr in (ex.map(fetch, rng) if ex is not None else map(fetch, rng)):
                data[j] = arr
    finally:
        if ex is not None:
            ex.shutdown()
    spacing = first["spacing"]
    if k > 1:
        spacing = (spacing[0] * k, spacing[1] * k) if spacing else (float(k), float(k))
    notes = []
    positions = series.pos_arr
    if rect:
        sp = spacing or (1.0, 1.0)
        dep, sxs, sys_ = imaging.stack_geometry(ipps, iop[:3], iop[3:], sp[1], sp[0])
        tilt = float(np.degrees(np.arctan2(np.abs(sys_ - sys_[0]).max() * sp[0], max(abs(dep[-1] - dep[0]), 1e-6))))
        uneven = np.abs(np.abs(np.diff(dep)) - np.median(np.abs(np.diff(dep)))).max() > 0.05 * np.median(np.abs(np.diff(dep)))
        if np.any(np.diff(dep) <= 1e-6):
            raise ValueError("Slices share the same position (duplicate or overlapping images): MPR is not possible.")
        data, dzr = imaging.rectify_volume(data, dep, sxs, sys_)
        positions = np.arange(data.shape[0]) * dzr
        if tilt > 0.5:
            notes.append("Gantry tilt of about %.1f deg was corrected (the volume was re-gridded)." % tilt)
        if uneven:
            notes.append("Uneven slice spacing was corrected by interpolation (%d -> %d slices)." % (n, data.shape[0]))
    vol = imaging.make_volume(data, positions, spacing, iop[:3], iop[3:])
    vol.warnings += notes
    dev = imaging.axis_deviation(iop[:3], iop[3:])
    if tilted:                                   # tilted / oblique acquisition: make the planes anatomical
        def rprog(i, m):
            return progress(n - 1, n) if progress else True
        vol.modality = series.modality
        if series.modality == "CT":
            vol.center, vol.width = 40.0, 400.0
        al = imaging.resample_to_patient(vol, max_bytes=volume_limit(), progress=rprog)
        if al is None:
            return None
        al.warnings.append("The volume was tilted by %.1f deg relative to the patient; it was re-sampled so that axial, coronal and "
                           "sagittal views are aligned with the patient axes." % dev)
        vol = al
    if k > 1:
        vol.warnings.append("Large series: in-plane resolution reduced %dx (%d x %d -> %d x %d) to fit in memory." % (k, w, h, -(-w // k), -(-h // k)))
    vol.modality = series.modality
    if series.modality == "CT":
        vol.center, vol.width = 40.0, 400.0
    else:
        vol.center, vol.width = imaging.auto_window(vol.data[vol.nz // 2])
    return vol


# ---------------------------------------------------------------- anonymization
_BLANK = ["PatientBirthDate", "PatientBirthTime", "PatientAddress", "PatientTelephoneNumbers",
          "OtherPatientIDs", "OtherPatientNames", "PatientMotherBirthName", "MedicalRecordLocator",
          "InstitutionName", "InstitutionAddress", "InstitutionalDepartmentName",
          "ReferringPhysicianName", "PerformingPhysicianName", "OperatorsName",
          "PhysiciansOfRecord", "NameOfPhysiciansReadingStudy", "RequestingPhysician",
          "StationName", "AccessionNumber", "StudyID", "PatientAge", "PatientWeight",
          "PatientSize", "AdditionalPatientHistory", "PatientComments", "StudyComments"]


def anonymize_files(paths, out_dir, progress=None):
    """Approximate DICOM PS3.15 Basic Profile. Does NOT remove burned-in pixel text."""
    os.makedirs(out_dir, exist_ok=True)
    uid_map = {}

    def map_uid(u):
        u = str(u)
        if u not in uid_map:
            uid_map[u] = pydicom.uid.generate_uid()
        return uid_map[u]

    def cb(ds, el):
        if el.VR == "UI":
            if el.keyword.endswith("SOPClassUID") or el.keyword == "SOPClassesInStudy" or not el.value:
                return
            el.value = [map_uid(v) for v in el.value] if el.VM > 1 else map_uid(el.value)
        elif el.VR == "DA" and el.value:
            el.value = "19000101"
        elif el.VR == "DT" and el.value:
            el.value = "19000101000000"
        elif el.VR == "TM" and el.value:
            el.value = "000000"
        elif el.VR == "PN" and el.value:
            el.value = "ANONYMOUS"

    done = 0
    for k, p in enumerate(paths):
        if progress and progress(k, len(paths)) is False:
            break
        ds = pydicom.dcmread(p, force=True)
        ds.remove_private_tags()
        ds.walk(cb)
        for kw in _BLANK:
            if kw in ds:
                setattr(ds, kw, "")
        ds.PatientName = "ANONYMOUS"
        ds.PatientID = "ANON"
        ds.PatientIdentityRemoved = "YES"
        ds.DeidentificationMethod = "IraqiVue basic profile (burned-in text not removed)"
        if hasattr(ds, "file_meta") and hasattr(ds, "SOPInstanceUID"):
            ds.file_meta.MediaStorageSOPInstanceUID = ds.SOPInstanceUID
        ds.save_as(os.path.join(out_dir, "IM%05d.dcm" % (k + 1)))
        done += 1
    return done
