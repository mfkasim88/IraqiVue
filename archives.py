"""Open DICOM studies that are packed in archives: zip, 7z, rar, tar (+gz/bz2/xz), gz/bz2/xz/zst single files, iso, cab ...
No Qt here.  zip / tar / gzip / bzip2 / xz use Python's standard library.  7z uses `py7zr` when installed; 7z, rar, iso, cab,
zst and zip-with-AES use an installed 7-Zip / WinRAR(UnRAR) / Windows' built-in `tar.exe` (bsdtar) automatically.
Extraction is safe against path tricks ("zip-slip"), skips obviously useless files (viewers, html, jpg ...) and checks disk space."""
import bz2
import gzip
import hashlib
import lzma
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile

ARCHIVE_EXT = {".zip", ".7z", ".rar", ".tar", ".tgz", ".gz", ".bz2", ".tbz", ".tbz2", ".xz", ".txz", ".iso", ".cab", ".zst", ".001", ".lz", ".z"}
SKIP_EXT = {"exe", "dll", "msi", "jar", "js", "css", "htm", "html", "jpg", "jpeg", "png", "gif", "bmp", "pdf", "txt", "ini", "inf", "ico", "bat", "mp4", "avi"}
JUNK_NAMES = {".ds_store", "thumbs.db", "desktop.ini"}


class ArchiveError(Exception):
    pass


class NeedPassword(ArchiveError):
    pass


class Cancelled(Exception):
    pass


# ------------------------------------------------------------------ detection
def kind(path):
    """Archive type by content (not by name): zip 7z rar tar gz bz2 xz zst cab iso, or None (e.g. a DICOM file)."""
    try:
        with open(path, "rb") as f:
            head = f.read(512)
            if len(head) >= 132 and head[128:132] == b"DICM":
                return None
            f.seek(32769)
            iso = f.read(5)
    except OSError:
        return None
    if head[:4] in (b"PK\x03\x04", b"PK\x05\x06"):
        return "zip"
    if head[:6] == b"7z\xbc\xaf\x27\x1c":
        return "7z"
    if head[:7] == b"Rar!\x1a\x07\x00" or head[:8] == b"Rar!\x1a\x07\x01\x00":
        return "rar"
    if head[:2] == b"\x1f\x8b":
        return "gz"
    if head[:3] == b"BZh":
        return "bz2"
    if head[:6] == b"\xfd7zXZ\x00":
        return "xz"
    if head[:4] == b"\x28\xb5\x2f\xfd":
        return "zst"
    if head[:4] == b"MSCF":
        return "cab"
    if head[257:262] == b"ustar":
        return "tar"
    if iso == b"CD001":
        return "iso"
    return None


def has_archive_ext(name):
    n = name.lower()
    return os.path.splitext(n)[1] in ARCHIVE_EXT or n.endswith(".tar.gz") or re.search(r"\.7z\.\d{3}$", n) is not None


# ------------------------------------------------------------------ safety helpers
_BAD = re.compile(r'[<>:"|?*\x00-\x1f]')


def safe_parts(name):
    """Archive member name -> list of safe path components, or None if it tries to escape the folder."""
    name = name.replace("\\", "/")
    name = re.sub(r"^[A-Za-z]:", "", name)
    parts = []
    for p in name.split("/"):
        if p in ("", "."):
            continue
        if p == "..":
            return None
        p = _BAD.sub("_", p).rstrip(" .") or "_"
        parts.append(p[:150])
    return parts or None


def target_path(dest, name):
    parts = safe_parts(name)
    if parts is None:
        return None
    path = os.path.join(dest, *parts)
    if os.path.commonpath([os.path.abspath(path), os.path.abspath(dest)]) != os.path.abspath(dest):
        return None
    base, ext = os.path.splitext(path)
    k = 1
    while os.path.exists(path):                       # same name twice (case / sanitising): keep both
        k += 1
        path = "%s_%d%s" % (base, k, ext)
    return path


def wanted(name):
    n = name.replace("\\", "/")
    base = os.path.basename(n).lower()
    if not base or base in JUNK_NAMES or "__macosx/" in n.lower():
        return False
    ext = os.path.splitext(base)[1][1:]
    return ext not in SKIP_EXT


def extract_root():
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "IraqiVue", "extracted")


def cleanup(dirs):
    for d in dirs:
        shutil.rmtree(d, ignore_errors=True)


def purge_old(root=None, max_age=86400):
    """Remove leftovers of crashed sessions (older than a day)."""
    root = root or extract_root()
    try:
        for n in os.listdir(root):
            p = os.path.join(root, n)
            if time.time() - os.path.getmtime(p) > max_age:
                shutil.rmtree(p, ignore_errors=True)
    except OSError:
        pass


# ------------------------------------------------------------------ external tools
def find_tools():
    """-> list of (kind_of_tool, exe) in order of preference."""
    out = []
    names = ["7z", "7za", "7zr"]
    cands = [shutil.which(n) for n in names]
    for env in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        base = os.environ.get(env)
        if base:
            cands.append(os.path.join(base, "7-Zip", "7z.exe"))
    for c in cands:
        if c and os.path.isfile(c) and ("7z", c) not in out:
            out.append(("7z", c))
    u = shutil.which("unrar") or shutil.which("UnRAR")
    for env in ("ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(env)
        if base and not u and os.path.isfile(os.path.join(base, "WinRAR", "UnRAR.exe")):
            u = os.path.join(base, "WinRAR", "UnRAR.exe")
    if u:
        out.append(("unrar", u))
    t = shutil.which("bsdtar") or shutil.which("tar")
    if t:
        try:
            v = subprocess.run([t, "--version"], capture_output=True, text=True, timeout=10).stdout.lower()
            if "bsdtar" in v or "libarchive" in v:
                out.append(("bsdtar", t))
        except Exception:
            pass
    return out


def build_cmd(tool, exe, archive, dest, password=None):
    archive = os.path.abspath(archive)
    if tool == "7z":
        cmd = [exe, "x", "-y", "-aou", "-bd", "-o" + dest] + ["-xr!*." + e for e in sorted(SKIP_EXT)]
        if password:
            cmd.append("-p" + password)
        return cmd + ["--", archive]
    if tool == "unrar":
        return [exe, "x", "-y", "-o+", "-p" + (password or "-")] + ["-x*." + e for e in sorted(SKIP_EXT)] + [archive, dest + os.sep]
    return [exe, "-xf", archive, "-C", dest]


# ------------------------------------------------------------------ the expander
_DONE = {}          # (path, size, mtime) -> extracted dir, so opening the same archive twice does not duplicate images


class Expander:
    """expander.run(paths) -> paths to scan (original files/folders + folders with the extracted content)."""

    def __init__(self, root=None, progress=None, password_cb=None, max_depth=3):
        self.root = root or extract_root()
        self.progress, self.password_cb, self.max_depth = progress, password_cb, max_depth
        self.dirs, self.warnings = [], []

    # -- progress / helpers
    def _tick(self, done, total, text):
        if self.progress and self.progress(done, total, text) is False:
            raise Cancelled()

    def _newdir(self, archive):
        os.makedirs(self.root, exist_ok=True)
        d = tempfile.mkdtemp(prefix=re.sub(r"[^\w.-]+", "_", os.path.basename(archive))[:30] + "_", dir=self.root)
        self.dirs.append(d)
        return d

    @staticmethod
    def _space(dest, need):
        try:
            free = shutil.disk_usage(dest).free
        except OSError:
            return
        if need * 1.05 > free:
            raise ArchiveError("Not enough disk space to extract: need about %.1f GB, only %.1f GB free." % (need / 2 ** 30, free / 2 ** 30))

    def _ask(self, archive, attempt):
        if self.password_cb:
            pw = self.password_cb(os.path.basename(archive), attempt)
            if pw is not None:
                return pw
        raise NeedPassword("'%s' is password-protected." % os.path.basename(archive))

    # -- driver
    def run(self, paths):
        out = []
        try:
            for p in paths:
                out += self._path(p, 0, True)
        except Cancelled:
            pass
        return out

    def _path(self, p, depth, explicit):
        if os.path.isdir(p):
            res = [p]
            for root, _dirs, names in os.walk(p):
                for n in sorted(names):
                    if has_archive_ext(n):
                        res += self._archive(os.path.join(root, n), depth)
            return res
        if os.path.isfile(p):
            if explicit or has_archive_ext(p):
                k = kind(p)
                if k:
                    return self._archive(p, depth, k)
            return [p]
        return []

    def _archive(self, p, depth, k=None):
        k = k or kind(p)
        if not k or depth >= self.max_depth:
            return []
        st = os.stat(p)
        key = (os.path.abspath(p), st.st_size, int(st.st_mtime))
        if key in _DONE and os.path.isdir(_DONE[key]):
            d = _DONE[key]
        else:
            d = self._newdir(p)
            try:
                self._tick(0, 0, "Extracting %s ..." % os.path.basename(p))
                self.extract(p, k, d)
                _DONE[key] = d
            except Cancelled:
                raise
            except ArchiveError as e:
                self.warnings.append("%s: %s" % (os.path.basename(p), e))
                shutil.rmtree(d, ignore_errors=True)
                return []
            except Exception as e:                       # corrupt archive etc.
                self.warnings.append("%s: cannot be extracted (%s: %s)" % (os.path.basename(p), type(e).__name__, e))
                shutil.rmtree(d, ignore_errors=True)
                return []
        res = [d]
        for root, _dirs, names in os.walk(d):             # archives inside archives
            for n in sorted(names):
                if has_archive_ext(n):
                    res += self._archive(os.path.join(root, n), depth + 1)
        return res

    # -- formats
    def extract(self, p, k, dest):
        if k == "zip":
            try:
                return self._zip(p, dest)
            except (NotImplementedError, zipfile.BadZipFile) as e:   # AES / unusual compression / damaged central directory
                if not find_tools():
                    raise ArchiveError("this zip needs 7-Zip (AES encryption or an unusual compression method): %s" % e)
                return self._external(p, k, dest)
        if k in ("tar", "gz", "bz2", "xz"):
            try:
                if tarfile.is_tarfile(p):
                    return self._tar(p, dest)
            except (tarfile.TarError, OSError, EOFError):
                pass
            if k in ("gz", "bz2", "xz"):
                return self._single(p, k, dest)
            raise ArchiveError("damaged tar file")
        if k == "7z":
            try:
                import py7zr
            except Exception:
                py7zr = None
            if py7zr is not None:
                try:
                    return self._py7zr(py7zr, p, dest)
                except NeedPassword:
                    raise
                except Exception:
                    if not find_tools():
                        raise
        return self._external(p, k, dest)

    def _zip(self, p, dest):
        with zipfile.ZipFile(p) as z:
            infos = [i for i in z.infolist() if not i.is_dir() and wanted(i.filename)]
            total = sum(i.file_size for i in infos)
            self._space(dest, total)
            pw, attempt = None, 0
            if any(i.flag_bits & 1 for i in infos):
                while True:                                    # find the password with the smallest encrypted member
                    pw = self._ask(p, attempt)
                    attempt += 1
                    probe = min((i for i in infos if i.flag_bits & 1), key=lambda i: i.file_size)
                    try:
                        z.open(probe, pwd=pw.encode()).read(16)
                        break
                    except RuntimeError:
                        if attempt >= 3:
                            raise NeedPassword("wrong password for '%s'" % os.path.basename(p))
            done = 0
            for n, i in enumerate(infos):
                t = target_path(dest, i.filename)
                if t is None:
                    self.warnings.append("%s: skipped unsafe name '%s'" % (os.path.basename(p), i.filename))
                    continue
                os.makedirs(os.path.dirname(t), exist_ok=True)
                with z.open(i, pwd=pw.encode() if pw else None) as src, open(t, "wb") as out:
                    shutil.copyfileobj(src, out, 1 << 20)
                done += i.file_size
                if n % 20 == 0:
                    self._tick(done, max(total, 1), "Extracting %s (%d / %d)" % (os.path.basename(p), n + 1, len(infos)))

    def _tar(self, p, dest):
        with tarfile.open(p, "r:*") as t:
            members = [m for m in t.getmembers() if m.isfile() and wanted(m.name)]
            total = sum(m.size for m in members)
            self._space(dest, total)
            done = 0
            for n, m in enumerate(members):
                tp = target_path(dest, m.name)
                if tp is None:
                    self.warnings.append("%s: skipped unsafe name '%s'" % (os.path.basename(p), m.name))
                    continue
                os.makedirs(os.path.dirname(tp), exist_ok=True)
                src = t.extractfile(m)
                with open(tp, "wb") as out:
                    shutil.copyfileobj(src, out, 1 << 20)
                done += m.size
                if n % 20 == 0:
                    self._tick(done, max(total, 1), "Extracting %s (%d / %d)" % (os.path.basename(p), n + 1, len(members)))

    def _single(self, p, k, dest):
        opener = {"gz": gzip.open, "bz2": bz2.open, "xz": lzma.open}[k]
        base = os.path.basename(p)
        name = re.sub(r"\.(gz|bz2|xz)$", "", base, flags=re.I) or "decompressed"
        if name == base:
            name += ".out"
        t = target_path(dest, name)
        self._space(dest, os.path.getsize(p) * 4)
        n = 0
        with opener(p, "rb") as src, open(t, "wb") as out:
            while True:
                chunk = src.read(1 << 20)
                if not chunk:
                    break
                out.write(chunk)
                n += len(chunk)
                self._tick(n, 0, "Decompressing %s (%.0f MB)" % (base, n / 1e6))

    def _py7zr(self, py7zr, p, dest):
        try:
            with py7zr.SevenZipFile(p, "r") as z:
                enc = z.needs_password()
        except Exception as e:
            if "password" in str(e).lower():
                enc = True
            else:
                raise
        pw, attempt = None, 0
        while True:
            if enc:
                pw = self._ask(p, attempt)
                attempt += 1
            try:
                with py7zr.SevenZipFile(p, "r", password=pw) as z:
                    names = [n for n in z.getnames() if wanted(n) and safe_parts(n)]
                    self._space(dest, sum(getattr(i, "uncompressed", 0) or 0 for i in z.list()))
                    z.extract(path=dest, targets=names) if names else None
                return
            except Exception as e:
                if enc and ("password" in str(e).lower() or "bad" in str(e).lower() or "crc" in str(e).lower()) and attempt < 3:
                    continue
                if enc and attempt >= 3:
                    raise NeedPassword("wrong password for '%s'" % os.path.basename(p))
                raise

    def _external(self, p, k, dest):
        tools = find_tools()
        if k == "rar":
            tools = [t for t in tools if t[0] in ("unrar", "7z", "bsdtar")]
        if not tools:
            raise ArchiveError("a %s archive needs an extractor. Install the free 7-Zip (https://www.7-zip.org) and open the file again." % k.upper())
        err, pw, attempt = "", None, 0
        for tool, exe in tools:
            while True:
                cmd = build_cmd(tool, exe, p, dest, pw)
                rc, out = self._run(cmd, os.path.basename(p))
                low = out.lower()
                need_pw = any(s in low for s in ("wrong password", "enter password", "encrypted", "incorrect password", "password is incorrect", "cannot open encrypted"))
                if rc in (0, 1) and not (rc == 1 and need_pw):
                    return
                if need_pw and tool != "bsdtar":
                    if attempt >= 3:
                        raise NeedPassword("wrong password for '%s'" % os.path.basename(p))
                    pw = self._ask(p, attempt)
                    attempt += 1
                    continue
                err = (out.strip().splitlines() or ["unknown error"])[-1]
                break
        raise ArchiveError("extraction failed (%s)" % err)

    def _run(self, cmd, name):
        flags = 0x08000000 if sys.platform == "win32" else 0                # no console window
        pr = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=flags)
        t0 = time.time()
        try:
            while pr.poll() is None:
                time.sleep(0.15)
                self._tick(0, 0, "Extracting %s ... %ds" % (name, time.time() - t0))
        except Cancelled:
            pr.kill()
            pr.wait()
            raise
        out = pr.stdout.read().decode("utf-8", "replace") if pr.stdout else ""
        return pr.returncode, out
