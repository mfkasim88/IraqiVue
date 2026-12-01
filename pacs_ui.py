"""PACS dialogs (Qt). Network logic lives in pacs.py; every network call runs in a worker thread."""
import datetime
import os
import shutil

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt, Signal

import pacs

MODALITIES = ["Any", "CT", "MR", "CR", "DX", "MG", "US", "XA", "RF", "NM", "PT", "OT", "SC"]
DATES = ["Any date", "Today", "Last 7 days", "Last 30 days", "Last year", "Custom range"]


def date_range(choice, d_from=None, d_to=None, today=None):
    """-> (from, to) as YYYYMMDD strings ('' = open)."""
    t = today or datetime.date.today()
    f = lambda d: d.strftime("%Y%m%d")
    if choice == "Today":
        return f(t), f(t)
    if choice == "Last 7 days":
        return f(t - datetime.timedelta(days=7)), f(t)
    if choice == "Last 30 days":
        return f(t - datetime.timedelta(days=30)), f(t)
    if choice == "Last year":
        return f(t - datetime.timedelta(days=365)), f(t)
    if choice == "Custom range":
        return d_from or "", d_to or ""
    return "", ""


def pretty_date(s):
    return "%s-%s-%s" % (s[:4], s[4:6], s[6:8]) if len(s) == 8 and s.isdigit() else s


class Worker(QtCore.QThread):
    progress = Signal(int, int, str)
    result = Signal(object)
    failed = Signal(str)

    def __init__(self, fn):
        super().__init__()
        self.fn, self.cancel = fn, False

    def run(self):
        def cb(done, total, text=""):
            self.progress.emit(int(done), int(total), text)
            return not self.cancel
        try:
            self.result.emit(self.fn(cb))
        except pacs.PacsError as e:
            self.failed.emit(str(e))
        except Exception as e:  # never let a thread die silently
            self.failed.emit("%s: %s" % (type(e).__name__, e))


class ServersDialog(QtWidgets.QDialog):
    """PACS servers + this program's own DICOM identity."""

    def __init__(self, parent, cfg):
        super().__init__(parent)
        self.cfg = cfg
        self.setWindowTitle("PACS servers and settings")
        self.setMinimumSize(760, 460)
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(QtWidgets.QLabel("<b>PACS servers</b> - ask your PACS administrator for the AE title, IP address and port."))
        self.table = QtWidgets.QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Name", "AE title", "Host / IP", "Port", "Retrieve with"])
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 170)
        self.table.setColumnWidth(1, 130)
        self.table.setColumnWidth(2, 190)
        self.table.setColumnWidth(3, 70)
        lay.addWidget(self.table, 1)
        row = QtWidgets.QHBoxLayout()
        b_add, b_del, b_test = QtWidgets.QPushButton("Add server"), QtWidgets.QPushButton("Remove"), QtWidgets.QPushButton("Test selected (C-ECHO)")
        b_add.clicked.connect(lambda: self.add_row(pacs.Node("New server", "PACS", "192.168.1.10", 104, "C-GET")))
        b_del.clicked.connect(self.remove_row)
        b_test.clicked.connect(self.test_row)
        for b in (b_add, b_del, b_test):
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        hint = QtWidgets.QLabel("C-GET: simplest, works through firewalls (the PACS sends images back on the same connection).<br>"
                                "C-MOVE: the PACS must be configured to send to this program (AE title, this PC's IP address and the port below).")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#8795a8")
        lay.addWidget(hint)
        box = QtWidgets.QGroupBox("This program (local DICOM node)")
        form = QtWidgets.QFormLayout(box)
        self.ae = QtWidgets.QLineEdit(cfg["local_ae"])
        self.ae.setMaxLength(16)
        self.port = QtWidgets.QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(int(cfg["local_port"]))
        self.comp = QtWidgets.QCheckBox("Accept compressed images (JPEG, JPEG 2000...) - otherwise the PACS converts to uncompressed")
        self.comp.setChecked(bool(cfg["compressed"]))
        self.dele = QtWidgets.QCheckBox("Delete downloaded images when the program closes (privacy)")
        self.dele.setChecked(bool(cfg["delete_on_exit"]))
        form.addRow("My AE title", self.ae)
        form.addRow("My port (C-MOVE / receiver)", self.port)
        form.addRow(self.comp)
        form.addRow(self.dele)
        lay.addWidget(box)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept_)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        for n in cfg.nodes:
            self.add_row(n)

    def add_row(self, n):
        r = self.table.rowCount()
        self.table.insertRow(r)
        for c, v in enumerate((n.name, n.ae, n.host, str(n.port))):
            self.table.setItem(r, c, QtWidgets.QTableWidgetItem(v))
        cb = QtWidgets.QComboBox()
        cb.addItems(["C-GET", "C-MOVE"])
        cb.setCurrentText(n.method)
        self.table.setCellWidget(r, 4, cb)

    def remove_row(self):
        r = self.table.currentRow()
        if r >= 0:
            self.table.removeRow(r)

    def node_at(self, r):
        t = lambda c: (self.table.item(r, c).text() if self.table.item(r, c) else "").strip()
        try:
            port = int(t(3))
        except ValueError:
            raise pacs.PacsError("Port must be a number (row %d)." % (r + 1))
        return pacs.Node(t(0) or t(1), t(1), t(2), port, self.table.cellWidget(r, 4).currentText())

    def test_row(self):
        r = self.table.currentRow()
        if r < 0:
            return
        try:
            n = self.node_at(r)
            n.check()
        except pacs.PacsError as e:
            QtWidgets.QMessageBox.warning(self, "PACS", str(e))
            return
        QtWidgets.QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            ok, msg = pacs.echo(n, self.ae.text().strip() or "IRAQIVUE")
        except pacs.PacsError as e:
            ok, msg = False, str(e)
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        (QtWidgets.QMessageBox.information if ok else QtWidgets.QMessageBox.warning)(self, "PACS", msg)

    def accept_(self):
        try:
            nodes = [self.node_at(r) for r in range(self.table.rowCount())]
            for n in nodes:
                n.check()
            ae = self.ae.text().strip()
            pacs.Node("x", ae, "h", 1).check()
        except pacs.PacsError as e:
            QtWidgets.QMessageBox.warning(self, "PACS", str(e))
            return
        self.cfg.nodes = nodes
        self.cfg["local_ae"], self.cfg["local_port"] = ae, int(self.port.value())
        self.cfg["compressed"], self.cfg["delete_on_exit"] = self.comp.isChecked(), self.dele.isChecked()
        try:
            self.cfg.save()
        except OSError as e:
            QtWidgets.QMessageBox.warning(self, "PACS", "Could not save settings: %s" % e)
        self.accept()


class PacsDialog(QtWidgets.QDialog):
    """Query / retrieve window.  Emits filesReady(paths) when images have been downloaded."""
    filesReady = Signal(object)
    received = Signal(int)

    def __init__(self, parent, cfg, send_provider=None):
        super().__init__(parent)
        self.cfg, self.send_provider = cfg, send_provider
        self.setWindowTitle("PACS - query / retrieve")
        self.resize(1100, 700)
        self.worker = None
        self.receiver = None
        self.studies = []
        lay = QtWidgets.QVBoxLayout(self)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(QtWidgets.QLabel("Server:"))
        self.node = QtWidgets.QComboBox()
        self.node.setMinimumWidth(220)
        top.addWidget(self.node)
        b = QtWidgets.QPushButton("Servers && settings...")
        b.clicked.connect(self.edit_servers)
        top.addWidget(b)
        self.b_echo = QtWidgets.QPushButton("Test connection")
        self.b_echo.clicked.connect(self.do_echo)
        top.addWidget(self.b_echo)
        top.addStretch(1)
        self.chk_recv = QtWidgets.QCheckBox("Receive images (listen)")
        self.chk_recv.toggled.connect(self.toggle_receiver)
        top.addWidget(self.chk_recv)
        self.b_recv = QtWidgets.QPushButton("Open received")
        self.b_recv.setEnabled(False)
        self.b_recv.clicked.connect(self.open_received)
        top.addWidget(self.b_recv)
        lay.addLayout(top)

        box = QtWidgets.QGroupBox("Search studies")
        g = QtWidgets.QGridLayout(box)
        self.e_name, self.e_id, self.e_acc, self.e_desc = (QtWidgets.QLineEdit() for _ in range(4))
        self.e_name.setPlaceholderText("e.g. smith (wildcards * ?)")
        self.e_id.setPlaceholderText("exact ID")
        self.e_acc.setPlaceholderText("exact accession")
        self.e_desc.setPlaceholderText("e.g. brain")
        self.c_mod = QtWidgets.QComboBox()
        self.c_mod.addItems(MODALITIES)
        self.c_date = QtWidgets.QComboBox()
        self.c_date.addItems(DATES)
        self.d_from, self.d_to = QtWidgets.QDateEdit(), QtWidgets.QDateEdit()
        for d in (self.d_from, self.d_to):
            d.setCalendarPopup(True)
            d.setDisplayFormat("yyyy-MM-dd")
            d.setDate(QtCore.QDate.currentDate())
            d.setEnabled(False)
        self.c_date.currentTextChanged.connect(lambda t: [d.setEnabled(t == "Custom range") for d in (self.d_from, self.d_to)])
        for c, (lbl, w) in enumerate((("Patient name", self.e_name), ("Patient ID", self.e_id), ("Accession", self.e_acc), ("Description", self.e_desc))):
            g.addWidget(QtWidgets.QLabel(lbl), 0, c * 2)
            g.addWidget(w, 0, c * 2 + 1)
        g.addWidget(QtWidgets.QLabel("Modality"), 1, 0)
        g.addWidget(self.c_mod, 1, 1)
        g.addWidget(QtWidgets.QLabel("Date"), 1, 2)
        g.addWidget(self.c_date, 1, 3)
        g.addWidget(self.d_from, 1, 4)
        g.addWidget(self.d_to, 1, 5)
        self.b_search = QtWidgets.QPushButton("Search")
        self.b_search.setDefault(True)
        self.b_search.clicked.connect(self.do_search)
        b_clear = QtWidgets.QPushButton("Clear")
        b_clear.clicked.connect(self.clear_form)
        g.addWidget(self.b_search, 1, 6)
        g.addWidget(b_clear, 1, 7)
        for w in (self.e_name, self.e_id, self.e_acc, self.e_desc):
            w.returnPressed.connect(self.do_search)
        lay.addWidget(box)

        split = QtWidgets.QSplitter(Qt.Orientation.Vertical)
        self.t_study = self.make_table(["Patient", "ID", "Date", "Description", "Modality", "Series", "Images", "Accession"], split)
        self.t_study.itemSelectionChanged.connect(self.on_study_selected)
        self.t_series = self.make_table(["Series #", "Modality", "Description", "Images", "Body part"], split)
        lay.addWidget(split, 1)

        row = QtWidgets.QHBoxLayout()
        self.b_get = QtWidgets.QPushButton("Download && open selected study")
        self.b_get.clicked.connect(lambda: self.do_retrieve(False))
        self.b_get_s = QtWidgets.QPushButton("Download && open selected series")
        self.b_get_s.clicked.connect(lambda: self.do_retrieve(True))
        self.b_send = QtWidgets.QPushButton("Send open series to this PACS...")
        self.b_send.clicked.connect(self.do_send)
        b_cache = QtWidgets.QPushButton("Clear downloaded images")
        b_cache.clicked.connect(self.clear_cache)
        for w in (self.b_get, self.b_get_s, self.b_send, b_cache):
            row.addWidget(w)
        row.addStretch(1)
        lay.addLayout(row)
        pr = QtWidgets.QHBoxLayout()
        self.bar = QtWidgets.QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setMaximum(1)
        self.bar.setValue(0)
        self.status = QtWidgets.QLabel("Ready.")
        self.b_cancel = QtWidgets.QPushButton("Cancel")
        self.b_cancel.setEnabled(False)
        self.b_cancel.clicked.connect(self.cancel)
        pr.addWidget(self.bar, 2)
        pr.addWidget(self.status, 3)
        pr.addWidget(self.b_cancel)
        lay.addLayout(pr)
        warn = QtWidgets.QLabel("Note: DICOM network traffic is not encrypted. Use it only on a trusted hospital network or VPN.")
        warn.setStyleSheet("color:#8795a8")
        lay.addWidget(warn)
        self.received.connect(self.on_received)
        self.refresh_nodes()

    # ---------------------------------------------------------------- helpers
    def make_table(self, headers, parent):
        t = QtWidgets.QTableWidget(0, len(headers), parent)
        t.setHorizontalHeaderLabels(headers)
        t.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        t.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        t.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        t.verticalHeader().setVisible(False)
        t.setAlternatingRowColors(True)
        t.horizontalHeader().setStretchLastSection(True)
        return t

    def fill(self, table, rows, cols):
        table.setRowCount(0)
        for r in rows:
            i = table.rowCount()
            table.insertRow(i)
            for c, k in enumerate(cols):
                v = r.get(k, "")
                it = QtWidgets.QTableWidgetItem(pretty_date(v) if k == "StudyDate" else v)
                if c == 0:
                    it.setData(Qt.ItemDataRole.UserRole, r)
                table.setItem(i, c, it)
        table.resizeColumnsToContents()

    def selected_rows(self, table):
        out = []
        for idx in table.selectionModel().selectedRows():
            it = table.item(idx.row(), 0)
            if it is not None:
                out.append(it.data(Qt.ItemDataRole.UserRole))
        return out

    def current_node(self):
        i = self.node.currentIndex()
        nodes = self.cfg.nodes
        return nodes[i] if 0 <= i < len(nodes) else None

    def refresh_nodes(self):
        self.node.clear()
        for n in self.cfg.nodes:
            self.node.addItem("%s  (%s @ %s:%d, %s)" % (n.name, n.ae, n.host, n.port, n.method))
        names = [n.name for n in self.cfg.nodes]
        if self.cfg["last"] in names:
            self.node.setCurrentIndex(names.index(self.cfg["last"]))
        if not names:
            self.say("No PACS server yet - click 'Servers && settings...' to add one.")

    def say(self, text):
        self.status.setText(text)

    def need_node(self):
        n = self.current_node()
        if n is None:
            self.say("Add a PACS server first (Servers && settings...).")
            QtWidgets.QMessageBox.information(self, "PACS", "Add a PACS server first.")
        else:
            self.cfg["last"] = n.name
        return n

    def busy(self, on):
        for b in (self.b_search, self.b_get, self.b_get_s, self.b_send, self.b_echo):
            b.setEnabled(not on)
        self.b_cancel.setEnabled(on)
        if not on:
            self.bar.setMaximum(1)
            self.bar.setValue(0)

    def run(self, fn, on_result, busy_text):
        if self.worker is not None and self.worker.isRunning():
            return
        self.busy(True)
        self.say(busy_text)
        self.bar.setMaximum(0)                                    # busy indicator until the first progress report
        w = self.worker = Worker(fn)
        Q = Qt.ConnectionType.QueuedConnection
        w.progress.connect(self.on_progress, Q)
        w.result.connect(lambda r: self.finished(on_result, r), Q)
        w.failed.connect(self.on_failed, Q)
        w.start()

    def on_progress(self, done, total, text):
        self.bar.setMaximum(max(total, 1))
        self.bar.setValue(min(done, max(total, 1)))
        if text:
            self.say(text)

    def finished(self, cb, result):
        self.busy(False)
        cb(result)

    def on_failed(self, msg):
        self.busy(False)
        self.say("Failed.")
        QtWidgets.QMessageBox.warning(self, "PACS", msg)

    def cancel(self):
        if self.worker is not None:
            self.worker.cancel = True
            self.say("Cancelling...")

    # ---------------------------------------------------------------- actions
    def edit_servers(self):
        if ServersDialog(self, self.cfg).exec():
            self.refresh_nodes()

    def do_echo(self):
        n = self.need_node()
        if n:
            ae = self.cfg["local_ae"]
            self.run(lambda cb: pacs.echo(n, ae), lambda r: (self.say(r[1]), (QtWidgets.QMessageBox.information if r[0] else QtWidgets.QMessageBox.warning)(self, "PACS", r[1])), "Connecting...")

    def clear_form(self):
        for w in (self.e_name, self.e_id, self.e_acc, self.e_desc):
            w.clear()
        self.c_mod.setCurrentIndex(0)
        self.c_date.setCurrentIndex(0)

    def build_query(self):
        f = t = ""
        if self.c_date.currentText() == "Custom range":
            f, t = self.d_from.date().toString("yyyyMMdd"), self.d_to.date().toString("yyyyMMdd")
        f, t = date_range(self.c_date.currentText(), f, t)
        return pacs.build_study_query(self.e_name.text(), self.e_id.text(), self.e_acc.text(), f, t, self.c_mod.currentText(), self.e_desc.text())

    def do_search(self):
        n = self.need_node()
        if not n:
            return
        q, ae = self.build_query(), self.cfg["local_ae"]
        self.t_series.setRowCount(0)
        self.run(lambda cb: pacs.find_studies(n, ae, q), self.on_studies, "Searching...")

    def on_studies(self, rows):
        self.studies = rows
        self.fill(self.t_study, rows, ["PatientName", "PatientID", "StudyDate", "StudyDescription", "ModalitiesInStudy", "NumberOfStudyRelatedSeries",
                                       "NumberOfStudyRelatedInstances", "AccessionNumber"])
        self.say("%d stud%s found." % (len(rows), "y" if len(rows) == 1 else "ies") + ("  (The PACS may limit the number of results - narrow the search.)" if len(rows) >= 500 else ""))

    def on_study_selected(self):
        rows = self.selected_rows(self.t_study)
        if len(rows) != 1:
            return
        n, ae, uid = self.current_node(), self.cfg["local_ae"], rows[0]["StudyInstanceUID"]
        if n is None or self.worker is not None and self.worker.isRunning():
            return
        self.run(lambda cb: pacs.find_series(n, ae, uid), lambda s: (self.fill(self.t_series, s, ["SeriesNumber", "Modality", "SeriesDescription", "NumberOfSeriesRelatedInstances", "BodyPartExamined"]),
                                                                    self.say("%d series." % len(s))), "Loading series...")

    def do_retrieve(self, series_only):
        n = self.need_node()
        if not n:
            return
        studies = self.selected_rows(self.t_study)
        if series_only:
            ser = self.selected_rows(self.t_series)
            if not ser:
                self.say("Select one or more series first.")
                return
            jobs = [(ser[0]["StudyInstanceUID"], [s["SeriesInstanceUID"] for s in ser])]
        else:
            if not studies:
                self.say("Select a study first.")
                return
            jobs = [(s["StudyInstanceUID"], None) for s in studies]
        ae, port, comp, out = self.cfg["local_ae"], int(self.cfg["local_port"]), bool(self.cfg["compressed"]), pacs.cache_dir()
        recv = self.receiver

        def work(cb):
            tot, dirs = 0, []
            for k, (uid, ser) in enumerate(jobs):
                tot_k = pacs.retrieve(n, ae, port, uid, ser, out, comp, lambda d, t, s: cb(d, t, "Study %d/%d: %s" % (k + 1, len(jobs), s)), recv)
                tot += tot_k
                dirs.append(os.path.join(out, pacs.safe_name(uid)))
            return tot, dirs

        def done(r):
            tot, dirs = r
            if tot == 0:
                self.say("No images were received (cancelled, or the PACS has none for this selection).")
                return
            self.say("%d image(s) downloaded." % tot)
            self.filesReady.emit([d for d in dirs if os.path.isdir(d)])
        self.run(work, done, "Downloading...")

    def do_send(self):
        n = self.need_node()
        if not n:
            return
        got = self.send_provider() if self.send_provider else None
        if not got or not got[1]:
            QtWidgets.QMessageBox.information(self, "PACS", "Open a series in the viewer first.")
            return
        desc, paths = got
        if QtWidgets.QMessageBox.question(self, "Send to PACS", "Send %d image(s) of '%s' to %s (%s)?" % (len(paths), desc, n.name, n.ae)) != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        ae = self.cfg["local_ae"]
        self.run(lambda cb: pacs.send_files(n, ae, paths, cb), self.on_sent, "Sending...")

    def on_sent(self, r):
        sent, failed, msgs = r
        text = "Sent %d image(s)%s." % (sent, ", %d failed" % failed if failed else "")
        self.say(text)
        (QtWidgets.QMessageBox.warning if failed else QtWidgets.QMessageBox.information)(self, "PACS", text + ("\n" + "\n".join(msgs) if msgs else ""))

    def clear_cache(self):
        d = pacs.cache_dir()
        size = pacs.dir_size(d) if os.path.isdir(d) else 0
        if QtWidgets.QMessageBox.question(self, "PACS", "Delete all downloaded images (%.0f MB)? Images currently open stay on screen until you close them." % (size / 1e6)) != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        shutil.rmtree(d, ignore_errors=True)
        self.say("Downloaded images deleted.")

    # ---------------------------------------------------------------- receiver
    def incoming_dir(self):
        return os.path.join(pacs.cache_dir(), "_incoming")

    def toggle_receiver(self, on):
        if on:
            try:
                r = pacs.Receiver(self.cfg["local_ae"], int(self.cfg["local_port"]), self.incoming_dir(), bool(self.cfg["compressed"]),
                                  on_file=lambda p: self.received.emit(self.receiver.count if self.receiver else 0))
                r.start()
            except pacs.PacsError as e:
                self.chk_recv.blockSignals(True)
                self.chk_recv.setChecked(False)
                self.chk_recv.blockSignals(False)
                QtWidgets.QMessageBox.warning(self, "PACS", str(e))
                return
            self.receiver = r
            self.say("Listening as '%s' on port %d - send images to this PC from your PACS/modality." % (self.cfg["local_ae"], int(self.cfg["local_port"])))
        else:
            self.stop_receiver()
            self.say("Receiver stopped.")

    def stop_receiver(self):
        if self.receiver is not None:
            self.receiver.stop()
            self.receiver = None

    def on_received(self, n):
        self.b_recv.setEnabled(n > 0)
        self.say("Received %d image(s)." % n)

    def open_received(self):
        if os.path.isdir(self.incoming_dir()):
            self.filesReady.emit([self.incoming_dir()])

    def closeEvent(self, ev):
        self.cancel()
        super().closeEvent(ev)
