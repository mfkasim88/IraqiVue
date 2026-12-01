"""PACS networking for IraqiVue (DICOM C-ECHO / C-FIND / C-GET / C-MOVE / C-STORE) - no Qt in this module.

Uses the `pynetdicom` library (pip install pynetdicom).  Every function takes plain Python values and a
`progress(done, total, text)` callback that may return False to cancel, so it can be tested without a network
and run in a worker thread by the GUI."""
import json
import os
import re
import sys
import threading

SUCCESS, PENDING = 0x0000, (0xFF00, 0xFF01)
CANCELLED = 0xFE00


class PacsError(Exception):
    pass


def _lib():
    try:
        import pynetdicom as pn
        from pynetdicom import AE, evt, build_role, StoragePresentationContexts
        from pynetdicom import sop_class as sc
    except Exception as e:
        raise PacsError("The 'pynetdicom' package is not installed (pip install pynetdicom).\n%s" % e)
    ver = getattr(sc, "Verification", None) or getattr(sc, "VerificationSOPClass")
    ns = dict(AE=AE, evt=evt, build_role=build_role, STORAGE=list(StoragePresentationContexts), VERIFICATION=ver,
              FIND=sc.StudyRootQueryRetrieveInformationModelFind, GET=sc.StudyRootQueryRetrieveInformationModelGet,
              MOVE=sc.StudyRootQueryRetrieveInformationModelMove, pn=pn)
    try:
        from pydicom.uid import ImplicitVRLittleEndian, ExplicitVRLittleEndian
        ns["UNCOMPRESSED"] = [ExplicitVRLittleEndian, ImplicitVRLittleEndian]
        try:
            from pydicom.uid import AllTransferSyntaxes
            ns["ALL_TS"] = list(AllTransferSyntaxes)
        except Exception:
            ns["ALL_TS"] = None
    except Exception:
        ns["UNCOMPRESSED"] = ns["ALL_TS"] = None
    return ns


# ------------------------------------------------------------------ configuration
class Node:
    def __init__(self, name="", ae="", host="", port=104, method="C-GET"):
        self.name, self.ae, self.host, self.port, self.method = name, ae, host, int(port), method

    def to_dict(self):
        return dict(name=self.name, ae=self.ae, host=self.host, port=self.port, method=self.method)

    def __repr__(self):
        return "%s (%s@%s:%d)" % (self.name, self.ae, self.host, self.port)

    def check(self):
        if not self.ae or len(self.ae) > 16 or not re.match(r"^[ -~]+$", self.ae):
            raise PacsError("AE title must be 1-16 ASCII characters.")
        if not self.host.strip():
            raise PacsError("Host / IP address is empty.")
        if not 1 <= self.port <= 65535:
            raise PacsError("Port must be 1-65535.")


def config_dir():
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "IraqiVue")


def cache_dir():
    base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "IraqiVue", "pacs_cache")


class Config:
    DEFAULTS = dict(local_ae="IRAQIVUE", local_port=11112, compressed=False, delete_on_exit=False, last="", nodes=[])

    def __init__(self, path=None):
        self.path = path or os.path.join(config_dir(), "pacs.json")
        self.data = json.loads(json.dumps(self.DEFAULTS))
        self.load()

    def load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                d = json.load(f)
            for k in self.DEFAULTS:
                if k in d:
                    self.data[k] = d[k]
        except Exception:
            pass

    def save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=2)
        os.replace(tmp, self.path)

    def __getitem__(self, k):
        return self.data[k]

    def __setitem__(self, k, v):
        self.data[k] = v

    @property
    def nodes(self):
        out = []
        for d in self.data["nodes"]:
            try:
                out.append(Node(d["name"], d["ae"], d["host"], d.get("port", 104), d.get("method", "C-GET")))
            except Exception:
                pass
        return out

    @nodes.setter
    def nodes(self, lst):
        self.data["nodes"] = [n.to_dict() for n in lst]


# ------------------------------------------------------------------ helpers
def safe_name(s):
    return re.sub(r"[^0-9A-Za-z_.-]+", "_", str(s))[:80] or "x"


def _status(st):
    if st is None:
        return None
    return int(getattr(st, "Status", st))


def describe(code):
    if code is None:
        return "no response"
    return {0x0000: "success", 0xFF00: "pending", 0xFF01: "pending", 0xFE00: "cancelled", 0xA700: "out of resources",
            0xA900: "identifier does not match SOP class", 0xC000: "unable to process", 0xC001: "unable to process",
            0xA801: "move destination unknown (the PACS does not know this program's AE title)",
            0xB000: "completed with warnings"}.get(code, "status 0x%04X" % code)


def _assoc(node, local_ae, ae, **kw):
    node.check()
    assoc = ae.associate(node.host, node.port, ae_title=node.ae, **kw)
    if not assoc.is_established:
        raise PacsError("Could not connect to %s (%s:%d, AE '%s').\nCheck host, port, AE titles and that the PACS knows '%s'." %
                        (node.name or node.ae, node.host, node.port, node.ae, local_ae))
    return assoc


def _new_ae(L, local_ae, timeout=15):
    ae = L["AE"](ae_title=local_ae)
    ae.acse_timeout = ae.dimse_timeout = ae.network_timeout = timeout
    return ae


def _get(ds, name, default=""):
    v = getattr(ds, name, None)
    return default if v is None else str(v)


# ------------------------------------------------------------------ C-ECHO
def echo(node, local_ae, timeout=8):
    """-> (ok, message)"""
    L = _lib()
    ae = _new_ae(L, local_ae, timeout)
    ae.add_requested_context(L["VERIFICATION"])
    try:
        assoc = _assoc(node, local_ae, ae)
    except PacsError as e:
        return False, str(e)
    try:
        st = _status(assoc.send_c_echo())
        return (st == SUCCESS), ("Connection OK (C-ECHO success)" if st == SUCCESS else "C-ECHO failed: " + describe(st))
    finally:
        assoc.release()


# ------------------------------------------------------------------ C-FIND
STUDY_FIELDS = ["PatientName", "PatientID", "PatientBirthDate", "PatientSex", "StudyDate", "StudyTime", "StudyDescription",
                "AccessionNumber", "ModalitiesInStudy", "StudyInstanceUID", "NumberOfStudyRelatedSeries", "NumberOfStudyRelatedInstances"]
SERIES_FIELDS = ["Modality", "SeriesNumber", "SeriesDescription", "SeriesInstanceUID", "NumberOfSeriesRelatedInstances", "BodyPartExamined"]


def _wild(s):
    s = (s or "").strip()
    if not s:
        return "*"
    return s if "*" in s or "?" in s else s + "*"


def build_study_query(name="", pid="", accession="", date_from="", date_to="", modality="", description=""):
    """-> dict of DICOM keywords -> matching values ('' = return key). Dates as YYYYMMDD."""
    q = {k: "" for k in STUDY_FIELDS}
    q["QueryRetrieveLevel"] = "STUDY"
    q["PatientName"] = _wild(name)
    q["PatientID"] = (pid or "").strip()
    q["AccessionNumber"] = (accession or "").strip()
    df, dt = (date_from or "").strip(), (date_to or "").strip()
    q["StudyDate"] = df + "-" + dt if (df or dt) and df != dt else (df or dt)
    if modality and modality != "Any":
        q["ModalitiesInStudy"] = modality
    if description and description.strip():
        q["StudyDescription"] = _wild(description)
    return q


def _to_dataset(q):
    from pydicom.dataset import Dataset
    ds = Dataset()
    for k, v in q.items():
        setattr(ds, k, v)
    return ds


def _find(node, local_ae, query, fields, timeout=30):
    L = _lib()
    ae = _new_ae(L, local_ae, timeout)
    ae.add_requested_context(L["FIND"])
    assoc = _assoc(node, local_ae, ae)
    out = []
    try:
        for status, ident in assoc.send_c_find(_to_dataset(query), L["FIND"]):
            st = _status(status)
            if st in PENDING:
                if ident is not None:
                    out.append({k: _get(ident, k) for k in fields})
            elif st == SUCCESS:
                break
            else:
                raise PacsError("Query failed: " + describe(st))
    finally:
        assoc.release()
    return out


def find_studies(node, local_ae, query):
    rows = _find(node, local_ae, query, STUDY_FIELDS)
    for r in rows:
        r["PatientName"] = r["PatientName"].replace("^", " ").strip()
    rows.sort(key=lambda r: (r["StudyDate"], r["StudyTime"]), reverse=True)
    return rows


def find_series(node, local_ae, study_uid):
    q = {k: "" for k in SERIES_FIELDS}
    q.update(QueryRetrieveLevel="SERIES", StudyInstanceUID=study_uid)
    rows = _find(node, local_ae, q, SERIES_FIELDS + ["StudyInstanceUID"])
    for r in rows:
        r["StudyInstanceUID"] = study_uid

    def num(s):
        try:
            return int(s)
        except Exception:
            return 0
    rows.sort(key=lambda r: num(r["SeriesNumber"]))
    return rows


# ------------------------------------------------------------------ receiving (C-STORE SCP) - used by C-GET and C-MOVE
def save_dataset(ds, file_meta, out_dir):
    study, series, sop = safe_name(ds.StudyInstanceUID), safe_name(ds.SeriesInstanceUID), safe_name(ds.SOPInstanceUID)
    d = os.path.join(out_dir, study, series)
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, sop + ".dcm")
    ds.file_meta = file_meta
    tmp = path + ".part"
    try:
        ds.save_as(tmp, enforce_file_format=True)             # pydicom 3
    except TypeError:
        ds.save_as(tmp, write_like_original=False)           # pydicom 2
    os.replace(tmp, path)
    return path


class Receiver:
    """Storage SCP: accepts C-STORE from the PACS (needed for C-MOVE and for 'push' from a modality/PACS)."""

    def __init__(self, local_ae, port, out_dir, compressed=False, on_file=None):
        self.local_ae, self.port, self.out_dir, self.compressed, self.on_file = local_ae, int(port), out_dir, compressed, on_file
        self.server = None
        self.count = 0
        self.errors = []
        self.lock = threading.Lock()

    @property
    def running(self):
        return self.server is not None

    def _handler(self, event):
        try:
            path = save_dataset(event.dataset, event.file_meta, self.out_dir)
        except Exception as e:
            self.errors.append(str(e))
            return 0xC001
        with self.lock:
            self.count += 1
        if self.on_file:
            try:
                self.on_file(path)
            except Exception:
                pass
        return 0x0000

    def start(self):
        if self.server is not None:
            return
        L = _lib()
        ae = _new_ae(L, self.local_ae, 30)
        ts = L["ALL_TS"] if self.compressed else L["UNCOMPRESSED"]
        for cx in L["STORAGE"]:
            ae.add_supported_context(cx.abstract_syntax, ts) if ts else ae.add_supported_context(cx.abstract_syntax)
        try:
            self.server = ae.start_server(("0.0.0.0", self.port), block=False, evt_handlers=[(L["evt"].EVT_C_STORE, self._handler)])
        except OSError as e:
            raise PacsError("Cannot listen on port %d (already in use or blocked by the firewall): %s" % (self.port, e))

    def stop(self):
        if self.server is not None:
            try:
                self.server.shutdown()
            finally:
                self.server = None


def _sub_progress(status, progress, label):
    """C-GET / C-MOVE pending responses carry sub-operation counters."""
    n = lambda k: int(getattr(status, k, 0) or 0)
    done = n("NumberOfCompletedSuboperations") + n("NumberOfFailedSuboperations") + n("NumberOfWarningSuboperations")
    total = done + n("NumberOfRemainingSuboperations")
    if progress and progress(done, max(total, 1), "%s %d / %d" % (label, done, total)) is False:
        return False
    return True


def _retrieve_query(study_uid, series_uids):
    base = {"QueryRetrieveLevel": "STUDY", "StudyInstanceUID": study_uid}
    if series_uids and len(series_uids) == 1:
        base.update(QueryRetrieveLevel="SERIES", SeriesInstanceUID=series_uids[0])
    return base


def retrieve(node, local_ae, local_port, study_uid, series_uids, out_dir, compressed=False, progress=None, receiver=None):
    """Download a study (or chosen series) into out_dir. node.method = 'C-GET' (no setup needed on the PACS) or
    'C-MOVE' (the PACS must have this program registered: AE title + this PC's IP + port).
    Returns the number of images stored."""
    jobs = list(series_uids) if series_uids else [None]            # one request per chosen series, or the whole study
    total_files = 0
    for k, su in enumerate(jobs):
        q = _retrieve_query(study_uid, [su] if su else None)
        label = "Series %d/%d:" % (k + 1, len(jobs)) if len(jobs) > 1 else "Images"
        got = (_get_via_cget if node.method == "C-GET" else _get_via_cmove)(node, local_ae, local_port, q, out_dir, compressed, progress, label, receiver)
        if got is None:
            return total_files                      # cancelled
        total_files += got
    return total_files


def _get_via_cget(node, local_ae, local_port, q, out_dir, compressed, progress, label, receiver):
    L = _lib()
    ae = _new_ae(L, local_ae, 60)
    ae.add_requested_context(L["GET"])
    ts = L["ALL_TS"] if compressed else L["UNCOMPRESSED"]
    roles = []
    for cx in L["STORAGE"][:120]:
        ae.add_requested_context(cx.abstract_syntax, ts) if ts else ae.add_requested_context(cx.abstract_syntax)
        roles.append(L["build_role"](cx.abstract_syntax, scp_role=True))
    state = {"n": 0, "err": []}

    def on_store(event):
        try:
            save_dataset(event.dataset, event.file_meta, out_dir)
            state["n"] += 1
            return 0x0000
        except Exception as e:
            state["err"].append(str(e))
            return 0xC001
    assoc = _assoc(node, local_ae, ae, ext_neg=roles, evt_handlers=[(L["evt"].EVT_C_STORE, on_store)])
    cancelled = False
    try:
        final = None
        for status, _ident in assoc.send_c_get(_to_dataset(q), L["GET"]):
            st = _status(status)
            if st in PENDING:
                if not _sub_progress(status, progress, label):
                    cancelled = True
                    break
            else:
                final = st
        if cancelled:
            assoc.abort()
            return None
        if final not in (SUCCESS, 0xB000) and state["n"] == 0:
            raise PacsError("C-GET failed: %s%s" % (describe(final), "\n" + state["err"][0] if state["err"] else ""))
        if state["err"]:
            raise PacsError("Some images could not be saved: " + state["err"][0])
    finally:
        if assoc.is_alive():
            assoc.release()
    return state["n"]


def _get_via_cmove(node, local_ae, local_port, q, out_dir, compressed, progress, label, receiver):
    L = _lib()
    own = receiver is None or not receiver.running
    if own:
        receiver = Receiver(local_ae, local_port, out_dir, compressed)
        receiver.start()
    base = receiver.count
    saved_dir, receiver.out_dir = receiver.out_dir, out_dir
    ae = _new_ae(L, local_ae, 60)
    ae.add_requested_context(L["MOVE"])
    try:
        assoc = _assoc(node, local_ae, ae)
        cancelled, final = False, None
        try:
            for status, _ident in assoc.send_c_move(_to_dataset(q), local_ae, L["MOVE"]):
                st = _status(status)
                if st in PENDING:
                    if not _sub_progress(status, progress, label):
                        cancelled = True
                        break
                else:
                    final = st
            if cancelled:
                assoc.abort()
                return None
        finally:
            if assoc.is_alive():
                assoc.release()
        got = receiver.count - base
        if final not in (SUCCESS, 0xB000) and got == 0:
            raise PacsError("C-MOVE failed: %s" % describe(final))
        if receiver.errors:
            raise PacsError("Some images could not be saved: " + receiver.errors[-1])
        return got
    finally:
        receiver.out_dir = saved_dir
        if own:
            receiver.stop()


# ------------------------------------------------------------------ C-STORE SCU (send to PACS)
def send_files(node, local_ae, paths, progress=None):
    """Send DICOM files to the PACS. -> (sent, failed, messages)"""
    from pydicom import dcmread
    L = _lib()
    items = []
    for p in paths:
        try:
            ds = dcmread(p)
            items.append((p, ds))
        except Exception:
            continue
    if not items:
        raise PacsError("No readable DICOM files to send.")
    ae = _new_ae(L, local_ae, 60)
    seen = set()
    for _p, ds in items:
        key = (str(ds.SOPClassUID), str(ds.file_meta.TransferSyntaxUID))
        if key not in seen and len(seen) < 120:
            seen.add(key)
            ae.add_requested_context(*key)
    assoc = _assoc(node, local_ae, ae)
    sent, failed, msgs = 0, 0, []
    try:
        for i, (p, ds) in enumerate(items):
            if progress and progress(i, len(items), "Sending %d / %d" % (i + 1, len(items))) is False:
                break
            try:
                st = _status(assoc.send_c_store(ds))
            except Exception as e:
                st = None
                msgs.append("%s: %s" % (os.path.basename(p), e))
            if st in (SUCCESS, 0xB000, 0xB007, 0xB006):
                sent += 1
            else:
                failed += 1
                if len(msgs) < 5:
                    msgs.append("%s: %s" % (os.path.basename(p), describe(st)))
    finally:
        if assoc.is_alive():
            assoc.release()
    return sent, failed, msgs


def dir_size(path):
    tot = 0
    for r, _d, fs in os.walk(path):
        for f in fs:
            try:
                tot += os.path.getsize(os.path.join(r, f))
            except OSError:
                pass
    return tot
