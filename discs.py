"""Reading DICOM CDs / DVDs: drive detection, DICOMDIR-driven file list, tolerant path resolution (ISO-9660 names such as
"IM0001;1", upper / lower case), and a robust copy to the local disk with retries, so a scratched or slow disc is read once,
sequentially, instead of thousands of times in small random reads."""
import os
import shutil
import sys
import time

CHUNK = 4 << 20


def optical_drives():
    """-> [(root, label)] of drives that look like CD/DVD with a disc in them."""
    out = []
    if sys.platform.startswith("win"):
        try:
            import ctypes
            k32 = ctypes.windll.kernel32
            mask = k32.GetLogicalDrives()
            for i in range(26):
                if mask & (1 << i):
                    root = "%s:\\" % chr(65 + i)
                    if k32.GetDriveTypeW(root) == 5:          # DRIVE_CDROM
                        buf = ctypes.create_unicode_buffer(261)
                        ok = k32.GetVolumeInformationW(root, buf, 261, None, None, None, None, 0)
                        if ok:                                  # media present
                            out.append((root, buf.value or "DISC"))
        except Exception:
            pass
    else:
        for base in ("/media", "/mnt", "/Volumes", "/run/media"):
            if os.path.isdir(base):
                for d in sorted(os.listdir(base)):
                    p = os.path.join(base, d)
                    if os.path.isdir(p) and find_dicomdir(p):
                        out.append((p, d))
                    elif os.path.isdir(p):                      # /run/media/<user>/<label>
                        for d2 in sorted(os.listdir(p)):
                            q = os.path.join(p, d2)
                            if os.path.isdir(q) and find_dicomdir(q):
                                out.append((q, d2))
    return out


def is_optical(path):
    """True if `path` is on a CD/DVD drive (Windows)."""
    if not sys.platform.startswith("win"):
        return False
    try:
        import ctypes
        drive = os.path.splitdrive(os.path.abspath(path))[0]
        return bool(drive) and ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") == 5
    except Exception:
        return False


def find_dicomdir(root):
    try:
        for n in os.listdir(root):
            if n.upper().split(";")[0].rstrip(".") == "DICOMDIR":
                return os.path.join(root, n)
    except OSError:
        pass
    return None


def resolve(root, comps):
    """Find a path under `root` for the DICOMDIR components ['DICOM', 'S0001', 'I0001'], ignoring case, ';1' version suffixes
    and a trailing '.'.  -> real path or None."""
    cur = root
    for c in comps:
        c = str(c).strip()
        try:
            names = os.listdir(cur)
        except OSError:
            return None
        want = c.upper()
        hit = None
        for n in names:
            u = n.upper()
            if u == want or u.split(";")[0] == want or u.split(";")[0].rstrip(".") == want.rstrip("."):
                hit = n
                break
        if hit is None:
            return None
        cur = os.path.join(cur, hit)
    return cur


def referenced_files(ds, root):
    """ds: a parsed DICOMDIR (needs .DirectoryRecordSequence). -> (resolved paths in disc order, number of missing references)"""
    found, missing, seen = [], 0, set()
    for rec in getattr(ds, "DirectoryRecordSequence", None) or []:
        ref = getattr(rec, "ReferencedFileID", None)
        if not ref:
            continue
        comps = [ref] if isinstance(ref, str) else list(ref)
        p = resolve(root, comps)
        if p and os.path.isfile(p):
            if p not in seen:
                seen.add(p)
                found.append(p)
        else:
            missing += 1
    return found, missing


def disc_file_list(root, dcmread=None):
    """Files to read from a disc: the ones the DICOMDIR lists (plus the DICOMDIR itself); falls back to every file on the disc
    if there is no DICOMDIR, it cannot be parsed, or fewer than half of its references can be found.  -> (files, note)"""
    dd = find_dicomdir(root)
    everything = lambda: [os.path.join(r, n) for r, _, ns in os.walk(root) for n in sorted(ns)]
    if dd and dcmread is not None:
        try:
            ds = dcmread(dd, force=True)
            files, missing = referenced_files(ds, root)
            if files and len(files) >= missing:
                return [dd] + files, "DICOMDIR: %d files%s" % (len(files), (", %d not found" % missing) if missing else "")
        except Exception:
            pass
    return everything(), "no usable DICOMDIR - reading every file on the disc"


def clean_name(n):
    """ISO-9660 leftovers: 'IM0001;1' -> 'IM0001', 'IM0001.' -> 'IM0001'."""
    c = n.split(";")[0].rstrip(".")
    return c or n


def _copy_one(src, dst, retries, cancel):
    """Chunked copy; a failing chunk is retried (re-seeking) and finally zero-filled is NOT done - the file is reported bad."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(src, "rb") as fi, open(dst, "wb") as fo:
        pos = 0
        while True:
            if cancel and cancel():
                raise InterruptedError
            for attempt in range(retries + 1):
                try:
                    fi.seek(pos)
                    buf = fi.read(CHUNK)
                    break
                except OSError:
                    if attempt >= retries:
                        raise
                    time.sleep(0.4 * (attempt + 1))
            if not buf:
                return
            fo.write(buf)
            pos += len(buf)


def copy_files(files, root, dest, progress=None, retries=3, cancel=None):
    """Copy `files` (all under `root`) into `dest`, keeping relative paths (';1' stripped).  -> (copied paths, failed [(path, error)])"""
    out, bad = [], []
    total = len(files)
    for i, f in enumerate(files):
        if cancel and cancel():
            break
        if progress and progress(i, total, os.path.basename(f)) is False:
            break
        rel = os.path.relpath(f, root)
        rel = os.sep.join(clean_name(p) for p in rel.split(os.sep))
        dst = os.path.join(dest, rel)
        try:
            _copy_one(f, dst, retries, cancel)
            out.append(dst)
        except InterruptedError:
            break
        except OSError as e:
            bad.append((f, str(e)))
            try:
                os.remove(dst)
            except OSError:
                pass
    return out, bad


def retry_read(fn, retries=3, delay=0.4):
    """Run fn(); on OSError wait and try again (a disc that has spun down or has a marginal sector often succeeds)."""
    for attempt in range(retries + 1):
        try:
            return fn()
        except OSError:
            if attempt >= retries:
                raise
            time.sleep(delay * (attempt + 1))
