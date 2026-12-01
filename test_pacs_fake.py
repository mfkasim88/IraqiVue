"""pacs.py logic against a FAKE pynetdicom/pydicom: query building, response parsing, progress, cancel, C-GET / C-MOVE /
C-STORE flows, config persistence, error messages.  This checks MY code's control flow and API usage shape - it can NOT
prove protocol interoperability (pynetdicom isn't installable here); test against a real PACS (e.g. Orthanc) once."""
import os, sys, types, tempfile, json
import numpy as np

# ---------------- fake pydicom
class Dataset:
    def __init__(self, **kw): self.__dict__.update(kw)
    def save_as(self, path, enforce_file_format=False, write_like_original=None):
        if write_like_original is not None and enforce_file_format is False: pass
        open(path, "wb").write(b"\0" * 128 + b"DICM" + self.SOPInstanceUID.encode())
SERVER = {"studies": [], "series": {}, "images": {}, "echo": 0x0000, "move_unknown": False, "reject": False, "log": []}
pyd = types.ModuleType("pydicom"); pyd.dcmread = lambda p: Dataset(SOPClassUID="1.2.840.10008.5.1.4.1.1.2", SOPInstanceUID=os.path.basename(p), file_meta=Dataset(TransferSyntaxUID="1.2.840.10008.1.2.1"))
dsmod = types.ModuleType("pydicom.dataset"); dsmod.Dataset = Dataset
uidm = types.ModuleType("pydicom.uid"); uidm.ImplicitVRLittleEndian = "1.2.840.10008.1.2"; uidm.ExplicitVRLittleEndian = "1.2.840.10008.1.2.1"; uidm.AllTransferSyntaxes = ["a", "b", "c"]
sys.modules.update({"pydicom": pyd, "pydicom.dataset": dsmod, "pydicom.uid": uidm})

# ---------------- fake pynetdicom
class St:
    def __init__(self, s, **kw): self.Status = s; self.__dict__.update(kw)
class Ev:
    EVT_C_STORE = "c-store"
class Assoc:
    def __init__(self, ae, host, port, ae_title, ext_neg, handlers): self.ae, self.host, self.port, self.remote, self.roles, self.handlers = ae, host, port, ae_title, ext_neg, dict(handlers or [])
    is_established = True
    def is_alive(self): return True
    def release(self): SERVER["log"].append("release")
    def abort(self): SERVER["log"].append("abort")
    def send_c_echo(self): return St(SERVER["echo"])
    def send_c_find(self, ds, model):
        lvl = ds.QueryRetrieveLevel; SERVER["log"].append(("find", lvl, dict(ds.__dict__)))
        rows = SERVER["studies"] if lvl == "STUDY" else SERVER["series"].get(ds.StudyInstanceUID, [])
        for r in rows: yield St(0xFF00), Dataset(**r)
        yield St(0x0000), None
    def _images(self, ds):
        su = getattr(ds, "SeriesInstanceUID", None)
        return [(st, se, sop) for (st, se, sop) in SERVER["images"].get(ds.StudyInstanceUID, []) if su is None or se == su]
    def send_c_get(self, ds, model):
        imgs = self._images(ds); SERVER["log"].append(("get", ds.QueryRetrieveLevel, [r.scp_role for r in self.roles]))
        for i, (st, se, sop) in enumerate(imgs):
            x = Dataset(StudyInstanceUID=st, SeriesInstanceUID=se, SOPInstanceUID=sop, SOPClassUID="1"); r = self.handlers["c-store"](types.SimpleNamespace(dataset=x, file_meta=Dataset()))
            yield St(0xFF00, NumberOfCompletedSuboperations=i + 1, NumberOfRemainingSuboperations=len(imgs) - i - 1, NumberOfFailedSuboperations=0, NumberOfWarningSuboperations=0), None
        yield St(0x0000), None
    def send_c_move(self, ds, dest, model):
        imgs = self._images(ds); SERVER["log"].append(("move", dest))
        if SERVER["move_unknown"]: yield St(0xA801), None; return
        srv = SERVERS[-1]
        for i, (st, se, sop) in enumerate(imgs):
            x = Dataset(StudyInstanceUID=st, SeriesInstanceUID=se, SOPInstanceUID=sop, SOPClassUID="1"); srv.handler(types.SimpleNamespace(dataset=x, file_meta=Dataset()))
            yield St(0xFF00, NumberOfCompletedSuboperations=i + 1, NumberOfRemainingSuboperations=len(imgs) - i - 1, NumberOfFailedSuboperations=0, NumberOfWarningSuboperations=0), None
        yield St(0x0000), None
    def send_c_store(self, ds):
        SERVER["log"].append(("store", ds.SOPInstanceUID)); return St(0xA700 if SERVER["reject"] and ds.SOPInstanceUID.endswith("3") else 0x0000)
SERVERS = []
class AE:
    def __init__(self, ae_title=""): self.ae_title, self.ctx, self.sup = ae_title, [], []
    def add_requested_context(self, a, ts=None): self.ctx.append((a, ts))
    def add_supported_context(self, a, ts=None): self.sup.append((a, ts))
    def associate(self, host, port, ae_title="", ext_neg=None, evt_handlers=None):
        a = Assoc(self, host, port, ae_title, ext_neg, evt_handlers); a.is_established = host != "unreachable"; return a
    def start_server(self, addr, block=False, evt_handlers=None):
        if addr[1] == 1: raise OSError("Address already in use")
        class Srv:
            handler = dict(evt_handlers)["c-store"]
            def shutdown(s): SERVER["log"].append("srv-shutdown")
        s = Srv(); SERVERS.append(s); return s
pn = types.ModuleType("pynetdicom"); pn.AE = AE; pn.evt = Ev; pn.build_role = lambda uid, scu_role=None, scp_role=None: types.SimpleNamespace(uid=uid, scp_role=scp_role)
pn.StoragePresentationContexts = [types.SimpleNamespace(abstract_syntax="1.2.3.%d" % i) for i in range(130)]
sc = types.ModuleType("pynetdicom.sop_class"); sc.Verification = "ver"; sc.StudyRootQueryRetrieveInformationModelFind = "find"; sc.StudyRootQueryRetrieveInformationModelGet = "get"; sc.StudyRootQueryRetrieveInformationModelMove = "move"
pn.sop_class = sc; sys.modules.update({"pynetdicom": pn, "pynetdicom.sop_class": sc})

import pacs
ok = lambda m: print("  ok", m)
node = pacs.Node("Orthanc", "ORTHANC", "10.0.0.5", 4242, "C-GET")

# ---- node validation
for bad, msg in ((pacs.Node("x", "", "h", 104), "AE"), (pacs.Node("x", "A" * 17, "h", 104), "AE"), (pacs.Node("x", "OK", " ", 104), "Host"), (pacs.Node("x", "OK", "h", 0), "Port"), (pacs.Node("x", "OK", "h", 70000), "Port")):
    try: bad.check(); raise SystemExit("should fail")
    except pacs.PacsError as e: assert msg in str(e)
node.check(); ok("node validation")

# ---- echo
assert pacs.echo(node, "IRAQIVUE") == (True, "Connection OK (C-ECHO success)")
SERVER["echo"] = 0xC000; r = pacs.echo(node, "IRAQIVUE"); assert not r[0] and "unable to process" in r[1]; SERVER["echo"] = 0
r = pacs.echo(pacs.Node("n", "A", "unreachable", 104), "ME"); assert not r[0] and "Could not connect" in r[1] and "'ME'" in r[1]; ok("echo ok / failure / unreachable")

# ---- query building + find
q = pacs.build_study_query(name="smith", pid=" 123 ", date_from="20250101", date_to="20250131", modality="CT", description="head")
assert q["PatientName"] == "smith*" and q["PatientID"] == "123" and q["StudyDate"] == "20250101-20250131" and q["ModalitiesInStudy"] == "CT" and q["StudyDescription"] == "head*" and q["QueryRetrieveLevel"] == "STUDY"
q0 = pacs.build_study_query(); assert q0["PatientName"] == "*" and q0["StudyDate"] == "" and q0["ModalitiesInStudy"] == "" and q0["StudyInstanceUID"] == ""
assert pacs.build_study_query(date_from="20250105", date_to="20250105")["StudyDate"] == "20250105" and pacs.build_study_query(date_from="20250105")["StudyDate"] == "20250105-"
assert pacs.build_study_query(name="a*b")["PatientName"] == "a*b" and pacs.build_study_query(modality="Any")["ModalitiesInStudy"] == ""
SERVER["studies"] = [dict(PatientName="Doe^John", PatientID="1", StudyDate="20240101", StudyTime="101010", StudyInstanceUID="S1", StudyDescription="old", ModalitiesInStudy="CT", NumberOfStudyRelatedInstances=3),
                     dict(PatientName="Roe^Jane", PatientID="2", StudyDate="20250202", StudyTime="090000", StudyInstanceUID="S2", StudyDescription="new", ModalitiesInStudy="MR")]
res = pacs.find_studies(node, "IRAQIVUE", q0)
assert [r["StudyInstanceUID"] for r in res] == ["S2", "S1"] and res[1]["PatientName"] == "Doe John" and res[1]["NumberOfStudyRelatedInstances"] == "3" and res[0]["AccessionNumber"] == ""
SERVER["series"]["S1"] = [dict(SeriesNumber="2", SeriesInstanceUID="E2", Modality="CT"), dict(SeriesNumber="1", SeriesInstanceUID="E1", Modality="CT", NumberOfSeriesRelatedInstances=2)]
se = pacs.find_series(node, "IRAQIVUE", "S1"); assert [r["SeriesInstanceUID"] for r in se] == ["E1", "E2"] and se[0]["StudyInstanceUID"] == "S1"
ok("study/series query, sorting, parsing")

# ---- C-GET
out = tempfile.mkdtemp(); SERVER["images"]["S1"] = [("S1", "E1", "I1"), ("S1", "E1", "I2"), ("S1", "E2", "I3")]; prog = []
n = pacs.retrieve(node, "IRAQIVUE", 11112, "S1", None, out, progress=lambda d, t, s: prog.append((d, t, s)))
assert n == 3 and os.path.exists(os.path.join(out, "S1", "E1", "I1.dcm")) and os.path.exists(os.path.join(out, "S1", "E2", "I3.dcm")) and prog[-1][:2] == (3, 3), (n, prog)
assert not any(f.endswith(".part") for r, d, fs in os.walk(out) for f in fs)
get_log = [l for l in SERVER["log"] if isinstance(l, tuple) and l[0] == "get"][-1]; assert get_log[1] == "STUDY" and len(get_log[2]) == 120 and all(get_log[2]); ok("C-GET whole study (roles negotiated, files atomic, progress)")
out2 = tempfile.mkdtemp(); n = pacs.retrieve(node, "IRAQIVUE", 11112, "S1", ["E2"], out2); assert n == 1 and os.listdir(os.path.join(out2, "S1")) == ["E2"]
assert [l for l in SERVER["log"] if isinstance(l, tuple) and l[0] == "get"][-1][1] == "SERIES"
out3 = tempfile.mkdtemp(); n = pacs.retrieve(node, "IRAQIVUE", 11112, "S1", ["E1", "E2"], out3); assert n == 3; ok("C-GET one series / several series")
out4 = tempfile.mkdtemp(); n = pacs.retrieve(node, "IRAQIVUE", 11112, "S1", None, out4, progress=lambda d, t, s: d < 1); assert n == 0 and "abort" in SERVER["log"][-2:] ; ok("C-GET cancel -> abort")
SERVER["images"]["EMPTY"] = []
try: pacs.retrieve(node, "IRAQIVUE", 11112, "EMPTY", None, tempfile.mkdtemp()); r = "no error"
except pacs.PacsError as e: r = str(e)
print("     (empty study ->", r[:40].replace("\n", " "), ")")

# ---- C-MOVE
mnode = pacs.Node("Orthanc", "ORTHANC", "10.0.0.5", 4242, "C-MOVE"); out5 = tempfile.mkdtemp(); SERVER["log"].clear()
n = pacs.retrieve(mnode, "IRAQIVUE", 11112, "S1", None, out5); assert n == 3 and os.path.exists(os.path.join(out5, "S1", "E1", "I2.dcm"))
assert ("move", "IRAQIVUE") in SERVER["log"] and "srv-shutdown" in SERVER["log"], SERVER["log"]; ok("C-MOVE with temporary receiver (destination AE = local AE, receiver shut down)")
SERVER["move_unknown"] = True
try: pacs.retrieve(mnode, "IRAQIVUE", 11112, "S1", None, tempfile.mkdtemp()); raise SystemExit("should fail")
except pacs.PacsError as e: assert "move destination unknown" in str(e) and "AE title" in str(e)
SERVER["move_unknown"] = False; ok("C-MOVE destination-unknown message")
try: pacs.retrieve(mnode, "IRAQIVUE", 1, "S1", None, tempfile.mkdtemp()); raise SystemExit("should fail")
except pacs.PacsError as e: assert "Cannot listen on port 1" in str(e)
ok("port-in-use message")
got = []; rc = pacs.Receiver("IRAQIVUE", 11112, tempfile.mkdtemp(), on_file=got.append); rc.start(); assert rc.running
rc.server.handler(types.SimpleNamespace(dataset=Dataset(StudyInstanceUID="S9", SeriesInstanceUID="E9", SOPInstanceUID="I9", SOPClassUID="1"), file_meta=Dataset())); assert rc.count == 1 and got and got[0].endswith("I9.dcm")
SERVER["log"].clear(); n = pacs.retrieve(mnode, "IRAQIVUE", 11112, "S1", None, tempfile.mkdtemp(), receiver=rc); assert n == 3 and rc.running and "srv-shutdown" not in SERVER["log"]
rc.stop(); assert not rc.running and "srv-shutdown" in SERVER["log"]; ok("always-on receiver is reused by C-MOVE and not shut down")

# ---- C-STORE send
files = []
for k in range(4):
    p = os.path.join(out, "f%d" % k); open(p, "wb").write(b"x"); files.append(p)
SERVER["log"].clear(); sent, failed, msgs = pacs.send_files(node, "IRAQIVUE", files); assert (sent, failed) == (4, 0)
SERVER["reject"] = True; sent, failed, msgs = pacs.send_files(node, "IRAQIVUE", files); assert (sent, failed) == (3, 1) and "out of resources" in msgs[0], msgs; SERVER["reject"] = False
sent, failed, _ = pacs.send_files(node, "IRAQIVUE", files, progress=lambda d, t, s: d < 2); assert sent == 2; ok("C-STORE send: all / partial failure / cancel")

# ---- missing library
real = sys.modules.pop("pynetdicom"); sys.modules["pynetdicom"] = None
try: pacs.echo(node, "X"); raise SystemExit("should fail")
except pacs.PacsError as e: assert "pip install pynetdicom" in str(e)
sys.modules["pynetdicom"] = real; ok("clear message when pynetdicom is not installed")

# ---- config
d = tempfile.mkdtemp(); c = pacs.Config(os.path.join(d, "sub", "pacs.json")); assert c["local_ae"] == "IRAQIVUE" and c.nodes == []
c.nodes = [node, mnode]; c["local_port"] = 11113; c["last"] = "Orthanc"; c.save()
c2 = pacs.Config(c.path); assert c2["local_port"] == 11113 and [n.method for n in c2.nodes] == ["C-GET", "C-MOVE"] and c2.nodes[0].port == 4242
open(c.path, "w").write("{broken"); c3 = pacs.Config(c.path); assert c3["local_ae"] == "IRAQIVUE"                         # corrupt file -> defaults
assert pacs.safe_name("1.2.840../..\\x") == "1.2.840..___x" or "/" not in pacs.safe_name("1.2.840../..\\x"); assert pacs.dir_size(out) > 0
ok("config save/load/corruption, safe file names")
print("ALL pacs (fake pynetdicom) TESTS PASSED")
