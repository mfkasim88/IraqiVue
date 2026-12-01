"""Printing: active image (full resolution), film sheet with many images, and the screen as displayed.
Everything goes through a print-preview window; its Print button also offers 'Microsoft Print to PDF' / PDF printers."""
import datetime
import math

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt, QRectF

import imaging
import printlayout as PL

APP = "IraqiVue"


def _ps():
    from PySide6 import QtPrintSupport
    return QtPrintSupport


def _qimage(info, vp, max_px=None):
    """QImage (own copy) of one DICOM image with the viewport's window/level/invert, optionally reduced to ~max_px."""
    d = info["data"]
    if max_px:
        k = int(math.ceil(max(d.shape[:2]) / float(max_px)))
        if k > 1:
            d = imaging.downsample_mean(d, k)
    if info["kind"] == "gray":
        inv = bool(vp.invert ^ info.get("mono1", False))
        arr = imaging.window_to_u8(d, vp.center, vp.width_, inv)
        fmt = QtGui.QImage.Format.Format_Grayscale8
        stride = arr.shape[1]
    else:
        d = imaging.apply_wb(d, getattr(type(vp), "WB", None))
        arr = np.ascontiguousarray(255 - d if vp.invert else d, dtype=np.uint8)
        fmt = QtGui.QImage.Format.Format_RGB888
        stride = 3 * arr.shape[1]
    arr = np.ascontiguousarray(arr)
    return QtGui.QImage(arr.data, arr.shape[1], arr.shape[0], stride, fmt).copy()


def _draw_image(p, qimg, box, info, vp):
    sp = info.get("spacing")
    ax, ay = (sp[1] / min(sp), sp[0] / min(sp)) if sp else (1.0, 1.0)
    iw, ih = qimg.width() * ax, qimg.height() * ay
    if vp.rot % 180:
        iw, ih = ih, iw
    x, y, w, h = PL.fit_rect(iw, ih, box)
    if w <= 0:
        return
    k = w / iw
    p.save()
    p.translate(x + w / 2.0, y + h / 2.0)
    p.rotate(vp.rot)
    p.scale(k * ax * (-1 if vp.flipx else 1), k * ay * (-1 if vp.flipy else 1))
    p.drawImage(QRectF(-qimg.width() / 2.0, -qimg.height() / 2.0, qimg.width(), qimg.height()), qimg)
    p.restore()


def _text(p, rect, flags, txt, size, bold=False, color="#000000"):
    f = QtGui.QFont("Segoe UI", size)
    f.setBold(bold)
    p.setFont(f)
    p.setPen(QtGui.QColor(color))
    p.drawText(rect, flags, txt)


def _header(p, W, m, lines, title, u):
    _text(p, QRectF(m, m, W - 2 * m, 16 * u), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, lines[0] or title, 13, True)
    _text(p, QRectF(m, m + 17 * u, W - 2 * m, 12 * u), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, lines[1], 9)
    _text(p, QRectF(W - m - 200 * u, m, 200 * u, 16 * u), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, title, 9, False, "#555555")
    p.setPen(QtGui.QPen(QtGui.QColor("#999999"), max(1.0, u * 0.6)))
    p.drawLine(QtCore.QPointF(m, m + 31 * u), QtCore.QPointF(W - m, m + 31 * u))
    return m + 36 * u


def _footer(p, W, H, m, text, u):
    _text(p, QRectF(m, H - m - 12 * u, W - 2 * m, 12 * u), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text, 8, False, "#555555")
    _text(p, QRectF(m, H - m - 12 * u, W - 2 * m, 12 * u), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
          "%s  -  printed %s" % (APP, datetime.datetime.now().strftime("%Y-%m-%d %H:%M")), 8, False, "#555555")


def _run(win, title, paint, landscape=False):
    PS = _ps()
    pr = PS.QPrinter(PS.QPrinter.PrinterMode.HighResolution)
    pr.setPageOrientation(QtGui.QPageLayout.Orientation.Landscape if landscape else QtGui.QPageLayout.Orientation.Portrait)
    dlg = PS.QPrintPreviewDialog(pr, win)
    dlg.setWindowTitle(title)
    dlg.resize(1100, 800)
    dlg.paintRequested.connect(paint)
    dlg.exec()


def _page(printer):
    r = printer.pageRect(_ps().QPrinter.Unit.DevicePixel)
    u = printer.resolution() / 96.0                  # one screen pixel in device pixels
    return r.width(), r.height(), u


def _hdr(win, vp):
    return PL.header_lines(getattr(vp.stack, "header", None), vp.hide_phi)


# ---------------------------------------------------------------- active image
def print_active_image(win):
    vp = win.active
    if vp is None or vp.info is None:
        QtWidgets.QMessageBox.information(win, APP, "There is no image in the active viewport.")
        return
    info = vp.info
    q = _qimage(info, vp)
    lines = _hdr(win, vp)
    title = (getattr(vp.stack, "title", "") or info.get("modality", ""))
    foot = "Image %d / %d   %s" % (vp.idx + 1, vp.stack.n, ("W %.0f  L %.0f" % (vp.width_, vp.center)) if info["kind"] == "gray" else "")
    meta = info.get("meta", {})
    if meta.get("loc") is not None:
        foot += "   Loc %.1f mm" % meta["loc"]
    land = q.width() > q.height() * 1.15

    def paint(pr):
        p = QtGui.QPainter()
        p.begin(pr)
        p.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform, True)
        W, H, u = _page(pr)
        m = 28 * u
        y = _header(p, W, m, lines, title, u)
        _draw_image(p, q, (m, y, W - 2 * m, H - y - m - 18 * u), info, vp)
        _footer(p, W, H, m, foot, u)
        p.end()
    _run(win, "Print image", paint, land)


# ---------------------------------------------------------------- film sheet
class SheetDialog(QtWidgets.QDialog):
    def __init__(self, parent, n, cur):
        super().__init__(parent)
        self.setWindowTitle("Print film sheet")
        f = QtWidgets.QFormLayout(self)
        self.cols, self.rows = QtWidgets.QSpinBox(), QtWidgets.QSpinBox()
        for s, v in ((self.cols, 3), (self.rows, 4)):
            s.setRange(1, 8)
            s.setValue(v)
        self.start, self.step, self.count = QtWidgets.QSpinBox(), QtWidgets.QSpinBox(), QtWidgets.QSpinBox()
        self.start.setRange(1, max(1, n))
        self.start.setValue(1)
        self.step.setRange(1, max(1, n))
        self.step.setValue(1)
        self.count.setRange(0, max(1, n))
        self.count.setSpecialValueText("all")
        self.count.setValue(0)
        self.land = QtWidgets.QCheckBox("Landscape paper")
        self.fromcur = QtWidgets.QPushButton("Start at the current image (%d)" % (cur + 1))
        self.fromcur.clicked.connect(lambda: self.start.setValue(cur + 1))
        f.addRow("Columns", self.cols)
        f.addRow("Rows", self.rows)
        f.addRow("First image", self.start)
        f.addRow("", self.fromcur)
        f.addRow("Every n-th image", self.step)
        f.addRow("Number of images", self.count)
        f.addRow(self.land)
        f.addRow(QtWidgets.QLabel("Images use the window/level, rotation and flips of the active viewport."))
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        bb.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).setText("Preview / print")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        f.addRow(bb)


def print_sheet(win):
    vp = win.active
    if vp is None or vp.stack is None or vp.info is None or vp.stack.n < 1:
        QtWidgets.QMessageBox.information(win, APP, "Load a series in the active viewport first.")
        return
    n = vp.stack.n
    d = SheetDialog(win, n, vp.idx)
    if not d.exec():
        return
    cols, rows = d.cols.value(), d.rows.value()
    idx = PL.pick_indices(n, d.start.value() - 1, d.step.value(), d.count.value() or None)
    if not idx:
        return
    per = cols * rows
    pages = PL.pages_needed(len(idx), per)
    lines = _hdr(win, vp)
    title = getattr(vp.stack, "title", "") or ""
    cell_px = 900
    cache = {}                                    # the preview repaints on every zoom: render each image once

    def cell(i):
        if i not in cache:
            try:
                info = vp.stack.get(i)
                meta = info.get("meta", {})
                cache[i] = (_qimage(info, vp, cell_px), info, "%d / %d" % (i + 1, n) + ("   %.1f mm" % meta["loc"] if meta.get("loc") is not None else ""))
            except Exception:
                cache[i] = (None, None, "%d / %d  (cannot be read)" % (i + 1, n))
        return cache[i]

    def paint(pr):
        p = QtGui.QPainter()
        p.begin(pr)
        p.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform, True)
        W, H, u = _page(pr)
        m = 24 * u
        prog = QtWidgets.QProgressDialog("Preparing pages...", "Cancel", 0, len(idx), win)
        prog.setWindowModality(Qt.WindowModality.WindowModal)
        prog.setMinimumDuration(400)
        done = 0
        for pg in range(pages):
            if pg:
                pr.newPage()
            y = _header(p, W, m, lines, title, u)
            cells = PL.grid_cells(m, y, W - 2 * m, H - y - m - 18 * u, cols, rows, 5 * u)
            p.fillRect(QRectF(m, y, W - 2 * m, H - y - m - 18 * u), QtGui.QColor("#000000"))
            for k, i in enumerate(idx[pg * per:(pg + 1) * per]):
                x0, y0, w0, h0 = cells[k]
                q, info, t = cell(i)
                if q is not None:
                    _draw_image(p, q, (x0, y0, w0, h0), info, vp)
                _text(p, QRectF(x0 + 3 * u, y0 + 2 * u, w0 - 6 * u, 12 * u), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, t, 8, False, "#e8e8e8")
                done += 1
                prog.setValue(done)
                QtWidgets.QApplication.processEvents()
            _footer(p, W, H, m, "Page %d / %d   %s" % (pg + 1, pages,
                    ("W %.0f  L %.0f" % (vp.width_, vp.center)) if vp.info["kind"] == "gray" else ""), u)
        prog.close()
        p.end()
    _run(win, "Print film sheet", paint, d.land.isChecked())


# ---------------------------------------------------------------- the screen
def print_screen(win):
    pm = win.centralWidget().grab()
    if pm.isNull():
        return

    def paint(pr):
        p = QtGui.QPainter()
        p.begin(pr)
        p.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform, True)
        W, H, u = _page(pr)
        m = 24 * u
        x, y, w, h = PL.fit_rect(pm.width(), pm.height(), (m, m, W - 2 * m, H - 2 * m - 14 * u))
        p.drawPixmap(QRectF(x, y, w, h), pm, QRectF(0, 0, pm.width(), pm.height()))
        _footer(p, W, H, m, "Screen print", u)
        p.end()
    _run(win, "Print screen", paint, pm.width() > pm.height())
