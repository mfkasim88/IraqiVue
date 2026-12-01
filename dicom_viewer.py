"""IraqiVue - DICOM viewer for Windows (PySide6 + pydicom). RadiAnt-style workflow.
NOT a medical device - not for diagnostic use."""
import math
import os
import re
import sys
import tempfile
import threading
import time
import traceback

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt, QPointF, QRectF, Signal

import archives
import dicomio
import icons
import pacs
import pacs_ui
import imaging
import printing
import verify
import theme
import videoexport
import view3d

APP_NAME = "IraqiVue"
APP_TAGLINE = "DICOM Viewer"
APP_VERSION = "1.2"
PRESETS = [("CT Soft tissue", 40, 400), ("CT Brain", 40, 80), ("CT Lung", -600, 1500),
           ("CT Bone", 400, 1800), ("CT Abdomen", 60, 400), ("CT Liver", 60, 160),
           ("CT Angio", 300, 600)]
TOOLS = [("Window/Level", "wl"), ("Zoom", "zoom"), ("Pan", "pan"), ("Scroll", "scroll"),
         ("Magnifier", "mag"), ("Length", "len"), ("Angle", "angle"), ("Ellipse ROI", "ell"),
         ("Rectangle ROI", "rect"), ("Pixel probe", "probe"), ("Text", "text"), ("Select/Move", "sel")]
LAYOUTS = [(1, 1), (1, 2), (2, 1), (2, 2), (1, 3), (2, 3), (3, 3), (3, 4)]
YELLOW, CYAN, TEXT = QtGui.QColor(255, 220, 0), QtGui.QColor(0, 255, 255), QtGui.QColor(255, 235, 120)
F = Qt.AlignmentFlag


def resource_path(name):
    """Find a bundled file both when running from source and inside the PyInstaller exe."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def app_icon():
    p = resource_path("icon.png")
    return QtGui.QIcon(p) if os.path.exists(p) else QtGui.QIcon()


_LOGO = {}


def logo_pixmap():
    if "pm" not in _LOGO:
        _LOGO["pm"] = QtGui.QPixmap(resource_path("icon.png"))
    return _LOGO["pm"]


def wrap_option(align):
    o = QtGui.QTextOption(align)
    o.setWrapMode(QtGui.QTextOption.WrapMode.WordWrap)
    return o


def render_u8(info, center, width, invert, wb=None):
    """What the viewport shows for one image, as a uint8 array (gray HxW or RGB HxWx3)."""
    if info["kind"] == "gray":
        return imaging.window_to_u8(info["data"], center, width, invert ^ info.get("mono1", False))
    d = imaging.apply_wb(info["data"], wb if wb is not None else Viewport.WB)
    return 255 - d if invert else d


def safe_name(text, default="series"):
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", text or "").strip("_.") or default


def notify(widget, text, ms=7000):
    sb = getattr(widget, "statusBar", None)
    if callable(sb):
        sb().showMessage(text, ms)


class Mp4Dialog(QtWidgets.QDialog):
    def __init__(self, parent, n_images, fps):
        super().__init__(parent)
        self.setWindowTitle("Export MP4 video")
        self.setModal(True)
        self.setMinimumWidth(440)
        self.n = n_images
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 18)
        lay.setSpacing(14)
        head = QtWidgets.QLabel("<span style='font-size:14pt;font-weight:600'>Export MP4 video</span><br>"
                                "<span style='color:%s'>H.264 - plays in any video player</span>" % theme.C["muted"])
        lay.addWidget(head)
        form = QtWidgets.QFormLayout()
        form.setHorizontalSpacing(18)
        form.setVerticalSpacing(10)
        self.fps = QtWidgets.QSpinBox()
        self.fps.setRange(1, 60)
        self.fps.setValue(fps)
        self.fps.setSuffix(" images / second")
        self.quality = QtWidgets.QComboBox()
        self.quality.addItems(list(videoexport.QUALITY))
        form.addRow("Speed", self.fps)
        form.addRow("Quality", self.quality)
        lay.addLayout(form)
        self.counter = QtWidgets.QCheckBox("Show the image number on the video (e.g. 12 / 120)")
        self.pingpong = QtWidgets.QCheckBox("Play back and forth (forward, then backward)")
        lay.addWidget(self.counter)
        lay.addWidget(self.pingpong)
        self.summary = QtWidgets.QLabel()
        self.summary.setStyleSheet("color:%s;font-weight:600" % theme.C["accent"])
        lay.addWidget(self.summary)
        note = QtWidgets.QLabel("Uses the current window/level, invert and slab settings. The video contains "
                                "the pictures only - no patient information.")
        note.setWordWrap(True)
        note.setStyleSheet("color:%s" % theme.C["muted"])
        lay.addWidget(note)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok |
                                        QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        bb.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).setText("Export")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.fps.valueChanged.connect(self.update_summary)
        self.pingpong.toggled.connect(self.update_summary)
        self.update_summary()

    def update_summary(self):
        frames = len(videoexport.frame_sequence(self.n, self.pingpong.isChecked()))
        self.summary.setText("%d images  \u2192  %d frames,  %.1f seconds" % (self.n, frames, frames / self.fps.value()))

    def options(self):
        return dict(fps=self.fps.value(), quality=self.quality.currentText(),
                    counter=self.counter.isChecked(), pingpong=self.pingpong.isChecked())


def run_mp4_export(parent, jobs, default_name, fps_default=10):
    """jobs: list of dict(name, n, get_frame(i)->uint8 array, spacing).
    One job asks for a file name, several ask for a folder (one <name>.mp4 each). Returns written paths."""
    if not jobs:
        return []
    dlg = Mp4Dialog(parent, max(j["n"] for j in jobs), fps_default)
    if dlg.exec() != QtWidgets.QDialog.DialogCode.Accepted:
        return []
    opt = dlg.options()
    if len(jobs) == 1:
        target, _ = QtWidgets.QFileDialog.getSaveFileName(parent, "Save MP4 video", default_name + ".mp4",
                                                          "MP4 video (*.mp4)")
        if not target:
            return []
        if not target.lower().endswith(".mp4"):
            target += ".mp4"
        paths = [target]
    else:
        folder = QtWidgets.QFileDialog.getExistingDirectory(parent, "Choose the folder for the videos")
        if not folder:
            return []
        paths = [os.path.join(folder, j["name"] + ".mp4") for j in jobs]
    total = sum(len(videoexport.frame_sequence(j["n"], opt["pingpong"])) for j in jobs)
    prog = QtWidgets.QProgressDialog("Creating video...", "Cancel", 0, total, parent)
    prog.setWindowTitle("Export MP4")
    prog.setWindowModality(Qt.WindowModality.WindowModal)
    prog.setMinimumDuration(0)
    prog.setAutoClose(False)
    prog.setAutoReset(False)
    prog.setValue(0)
    written, base = [], 0
    try:
        for job, path in zip(jobs, paths):
            def cb(k, t, base=base, name=job["name"]):
                prog.setLabelText("Encoding %s:  frame %d of %d" % (name, k, t))
                prog.setValue(min(base + k, total))
                QtWidgets.QApplication.processEvents()
                return not prog.wasCanceled()

            videoexport.write_mp4(path, job["n"], job["get_frame"], fps=opt["fps"], quality=opt["quality"],
                                  spacing=job.get("spacing"), counter=opt["counter"], pingpong=opt["pingpong"],
                                  progress=cb)
            written.append(path)
            base += len(videoexport.frame_sequence(job["n"], opt["pingpong"]))
    except videoexport.ExportCancelled:
        prog.close()
        notify(parent, "MP4 export cancelled.")
        return written
    except Exception as e:
        prog.close()
        QtWidgets.QMessageBox.critical(parent, "MP4 export failed", str(e))
        return written
    prog.close()
    notify(parent, "Saved: " + ", ".join(written))
    box = QtWidgets.QMessageBox(parent)
    box.setWindowTitle("MP4 export")
    box.setIcon(QtWidgets.QMessageBox.Icon.Information)
    box.setText("Video saved." if len(written) == 1 else "%d videos saved." % len(written))
    box.setInformativeText("\n".join(written))
    show = box.addButton("Show in folder", QtWidgets.QMessageBox.ButtonRole.ActionRole)
    box.addButton(QtWidgets.QMessageBox.StandardButton.Close)
    box.exec()
    if box.clickedButton() is show:
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(os.path.dirname(written[0])))
    return written


def mk_action(parent, text, slot=None, shortcut=None, checkable=False, checked=False):
    a = QtGui.QAction(text, parent)
    if shortcut:
        a.setShortcut(QtGui.QKeySequence(shortcut))
    if checkable:
        a.setCheckable(True)
        a.setChecked(checked)
    if slot is not None:
        a.triggered.connect(lambda *_: slot())
    return a


def seg_dist(p, a, b):
    ax, ay, bx, by, px, py = a.x(), a.y(), b.x(), b.y(), p.x(), p.y()
    dx, dy = bx - ax, by - ay
    L = dx * dx + dy * dy
    t = 0.0 if L == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


# =============================================================== viewport
class _Dim:
    """Size of the current image. The viewport no longer keeps a full-size 8-bit copy (a 30 MP image would cost
    30 MB per repaint-buffer); what is drawn is rendered on demand from a pyramid, see Viewport._draw_image."""

    def __init__(self, w, h):
        self._w, self._h = int(w), int(h)

    def width(self):
        return self._w

    def height(self):
        return self._h


class Viewport(QtWidgets.QWidget):
    WB = None            # white balance gains (r, g, b) for colour images, or None
    PICK = None          # one-shot callback(rgb) for "pick neutral point"
    INTERP = "enhanced"   # zoom-in rendering: "pixel" (exact pixels) | "smooth" (bicubic) | "enhanced" (Lanczos + detail)
    activated = Signal(object)
    sliceChanged = Signal(object, int)
    viewChanged = Signal(object)
    seriesDropped = Signal(object, str)
    hover = Signal(str)
    pointClicked = Signal(object, float, float)
    doubleClicked = Signal(object)

    def __init__(self, plane=None):
        super().__init__()
        self.plane = plane
        self.setMinimumSize(160, 160)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.stack = None
        self.idx = 0
        self.info = None
        self.error = ""
        self.center, self.width_ = 40.0, 400.0
        self.invert = False
        self.zoom, self.fit = 1.0, True
        self.pan = QPointF(0, 0)
        self.rot, self.flipx, self.flipy = 0, False, False
        self.tool = "wl"
        self.meas = {}
        self.sel = None
        self._draft = None
        self._mode = None
        self._last = QPointF()
        self._start = QPointF()
        self._acc = 0.0
        self._mag = None
        self.crosshair = None
        self.overlay_on = True
        self.hide_phi = False
        self.active = False
        self.qimg = None
        self._rc = None
        self.sb = QtWidgets.QScrollBar(Qt.Orientation.Vertical, self)     # slice scroll bar (right edge)
        self.sb.setFixedWidth(14)
        self.sb.setToolTip("Scroll through the images")
        self.sb.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.sb.valueChanged.connect(self._on_sb)
        self.sb.hide()
        self._sb_guard = False

    def _on_sb(self, v):
        if not self._sb_guard and self.stack and v != self.idx:
            self.show_slice(v)

    def _sync_sb(self):
        n = self.stack.n if self.stack else 0
        self._sb_guard = True
        try:
            self.sb.setRange(0, max(0, n - 1))
            self.sb.setPageStep(max(1, n // 10))
            self.sb.setValue(self.idx)
        finally:
            self._sb_guard = False
        self.sb.setVisible(n > 1)
        self._place_sb()

    def _place_sb(self):
        try:
            self.sb.setGeometry(self.width() - 15, 1, 14, max(0, self.height() - 2))
            self.sb.raise_()
        except TypeError:        # (only in the headless test doubles)
            pass

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place_sb()

    # ------------------------------------------------ data
    def set_stack(self, stack, idx=None, reset_view=True):
        self.stack, self.meas, self.sel, self._draft = stack, {}, None, None
        if reset_view:
            self.fit, self.pan, self.rot = True, QPointF(0, 0), 0
            self.flipx = self.flipy = self.invert = False
        self.show_slice(stack.n // 2 if idx is None else idx, reset_wl=True)

    def show_slice(self, i, reset_wl=False, emit=True):
        if not self.stack or self.stack.n == 0:
            return
        i = max(0, min(self.stack.n - 1, i))
        if i != self.idx:
            self._draft = None
        try:
            info = self.stack.get(i)
        except Exception as e:  # undecodable image
            self.info, self.qimg = None, None
            self.error = "Cannot display this image:\n%s" % e
            self._sync_sb()
            self.update()
            return
        self.idx, self.info, self.error = i, info, ""
        if reset_wl and info["kind"] == "gray":
            self.center, self.width_ = info["center"], info["width"]
        self.refresh_image()
        self._sync_sb()
        if emit:
            self.sliceChanged.emit(self, i)

    def refresh_image(self):
        info = self.info
        if not info:
            return
        h, w = info["data"].shape[:2]
        if self.qimg is None or self.qimg.width() != w or self.qimg.height() != h:
            self.qimg = _Dim(w, h)
        self._rc = None                      # window/level/invert changed -> re-render the visible region
        self.update()

    def _levels(self):
        """Pyramid of the RAW data (built once per image, only for big images)."""
        info = self.info
        lv = info.get("pyr")
        if lv is None:
            d = info["data"]
            lv = imaging.build_pyramid(d) if d.shape[0] * d.shape[1] > 1_500_000 else [d]
            info["pyr"] = lv
        return lv

    def _draw_image(self, p, T, rect):
        """Draw only the part of the image that falls inside `rect` (screen coords), from the pyramid level that
        matches the zoom. Cost is proportional to the screen area, not to the image size."""
        info = self.info
        lv = self._levels()
        t6 = (T.m11(), T.m12(), T.m21(), T.m22(), T.dx(), T.dy())
        reg = imaging.view_region(t6, (rect.x(), rect.y(), rect.width(), rect.height()), [a.shape[:2] for a in lv])
        if reg is None:
            return
        gray = info["kind"] == "gray"
        inv = bool(self.invert ^ info.get("mono1", False)) if gray else bool(self.invert)
        mode = Viewport.INTERP
        sx, sy = math.hypot(t6[0], t6[1]), math.hypot(t6[2], t6[3])
        up = mode != "pixel" and reg["f"] == 1 and min(sx, sy) > 1.05
        fxy = (round(sx, 2), round(sy, 2)) if up else None
        wb = Viewport.WB if not gray else None
        key = (reg["level"], reg["x0"], reg["y0"], reg["x1"], reg["y1"], round(self.center, 3), round(self.width_, 3), inv, mode if up else "", fxy, wb)
        rc = getattr(self, "_rc", None)
        if rc is None or rc[0] != key or rc[1] is not info:
            arr = imaging.render_region(lv, reg, self.center, self.width_, inv, wb)
            ax = ay = 1.0
            if up:   # zoomed in: real resampling (cost ~ screen area) instead of blocky pixel doubling
                arr, ax, ay = imaging.upscale_u8(arr, min(sx, 8.0), min(sy, 8.0), mode)
            h, w = arr.shape[:2]
            fmt = QtGui.QImage.Format.Format_Grayscale8 if arr.ndim == 2 else QtGui.QImage.Format.Format_RGB888
            qi = QtGui.QImage(arr.data, w, h, (w if arr.ndim == 2 else 3 * w), fmt)
            rc = self._rc = (key, info, arr, qi, ax, ay)
        m = imaging.region_matrix(t6, reg)
        if rc[4] != 1.0 or rc[5] != 1.0:
            m = imaging.affine_compose((1.0 / rc[4], 0.0, 0.0, 1.0 / rc[5], 0.0, 0.0), m)
        p.setTransform(QtGui.QTransform(*m))
        p.drawImage(0, 0, rc[3])

    # ------------------------------------------------ view operations
    def set_wl(self, c, w, emit=True):
        if self.info and self.info["kind"] == "gray":
            self.center, self.width_ = float(c), max(1.0, float(w))
            self.refresh_image()
            if emit:
                self.viewChanged.emit(self)

    def auto_wl(self):
        if self.info and self.info["kind"] == "gray":
            c, w = imaging.auto_window(self.info["data"])
            self.set_wl(c, w)

    def reset_view(self):
        self.fit, self.pan, self.rot = True, QPointF(0, 0), 0
        self.flipx = self.flipy = self.invert = False
        self.show_slice(self.idx, reset_wl=True)
        self.viewChanged.emit(self)

    def fit_view(self):
        self.fit, self.pan = True, QPointF(0, 0)
        self.update()
        self.viewChanged.emit(self)

    def actual_size(self):
        self.zoom, self.fit = 1.0, False
        self.update()
        self.viewChanged.emit(self)

    def rotate(self, deg):
        self.rot = (self.rot + deg) % 360
        self.update()
        self.viewChanged.emit(self)

    def clear_transform(self):
        self.rot, self.flipx, self.flipy = 0, False, False
        self.update()
        self.viewChanged.emit(self)

    def flip(self, horizontal):
        if horizontal:
            self.flipx = not self.flipx
        else:
            self.flipy = not self.flipy
        self.update()
        self.viewChanged.emit(self)

    def toggle_invert(self):
        self.invert = not self.invert
        self.refresh_image()
        self.viewChanged.emit(self)

    def delete_selected(self):
        lst = self.meas.get(self.idx, [])
        if self.sel and self.sel[0] == self.idx and self.sel[1] < len(lst):
            lst.pop(self.sel[1])
        elif lst:
            lst.pop()
        self.sel = None
        self.update()

    def clear_measurements(self):
        self.meas, self.sel, self._draft = {}, None, None
        self.update()

    # ------------------------------------------------ geometry
    def _aspect(self):
        sp = self.info.get("spacing") if self.info else None
        if not sp:
            return 1.0, 1.0
        m = min(sp)
        return sp[1] / m, sp[0] / m  # (x, y) pixel aspect

    def _fit_scale(self):
        ax, ay = self._aspect()
        dw, dh = self.qimg.width() * ax, self.qimg.height() * ay
        if self.rot % 180:
            dw, dh = dh, dw
        return max(1e-6, min(self.width() / dw, self.height() / dh))

    def _s(self):
        return self._fit_scale() if self.fit else self.zoom

    def transform(self):
        s, (ax, ay) = self._s(), self._aspect()
        t = QtGui.QTransform()
        t.translate(self.width() / 2 + self.pan.x(), self.height() / 2 + self.pan.y())
        t.rotate(self.rot)
        t.scale(s * ax * (-1 if self.flipx else 1), s * ay * (-1 if self.flipy else 1))
        t.translate(-self.qimg.width() / 2, -self.qimg.height() / 2)
        return t

    def to_img(self, p):
        inv, ok = self.transform().inverted()
        return inv.map(p)

    def zoom_at(self, pos, ratio):
        s0 = self._s()
        s1 = max(0.02, min(60.0, s0 * ratio))
        r = s1 / s0
        u = QPointF(pos.x() - self.width() / 2, pos.y() - self.height() / 2)
        self.pan = u - (u - self.pan) * r
        self.zoom, self.fit = s1, False

    # ------------------------------------------------ painting
    def paintEvent(self, ev):
        p = QtGui.QPainter(self)
        p.fillRect(self.rect(), QtGui.QColor(0, 0, 0))
        if self.qimg is None:
            self._paint_empty(p)
            self._border(p)
            return
        T, s = self.transform(), self._s()
        p.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform, s < 1.0 or Viewport.INTERP != "pixel")
        self._draw_image(p, T, QRectF(self.rect()))
        p.resetTransform()
        if self._mag is not None:
            self._draw_mag(p, T)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        p.setFont(QtGui.QFont("Segoe UI", 9))
        for k, m in enumerate(self.meas.get(self.idx, [])):
            self._draw_meas(p, m, T, self.sel == (self.idx, k))
        if self._draft:
            self._draw_meas(p, self._draft, T, False)
        if self.crosshair:
            c = T.map(QPointF(*self.crosshair))
            p.setPen(QtGui.QPen(QtGui.QColor(0, 255, 120), 1))
            for a, b in (((c.x(), 0), (c.x(), c.y() - 8)), ((c.x(), c.y() + 8), (c.x(), self.height())),
                         ((0, c.y()), (c.x() - 8, c.y())), ((c.x() + 8, c.y()), (self.width(), c.y()))):
                p.drawLine(QPointF(*a), QPointF(*b))
        if self.overlay_on:
            self._draw_overlay(p, T, s)
        self._draw_slice_badge(p)
        self._border(p)

    def _draw_slice_badge(self, p):
        """'12 / 150' next to the scroll bar, at the height of its handle"""
        n = self.stack.n if self.stack else 0
        if n <= 1:
            return
        txt = "%d / %d" % (self.idx + 1, n)
        w, h = 9 * len(txt) + 14, 20
        top = 8
        y = top + (self.height() - 2 * top - h) * self.idx / float(n - 1)
        r = QRectF(self.width() - 20 - w, y, w, h)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor(15, 52, 71, 215))
        p.drawRoundedRect(r, 9, 9)
        p.setPen(QtGui.QColor(220, 240, 250))
        p.setFont(QtGui.QFont("Consolas", 9))
        p.drawText(r, F.AlignCenter, txt)

    def _paint_empty(self, p):
        r = self.rect()
        g = QtGui.QLinearGradient(0, 0, 0, r.height())
        g.setColorAt(0.0, QtGui.QColor("#0e1620"))
        g.setColorAt(1.0, QtGui.QColor("#070a0f"))
        p.fillRect(r, QtGui.QBrush(g))
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform, True)
        if self.error:
            p.setPen(QtGui.QColor("#ff9a85"))
            p.setFont(QtGui.QFont("Segoe UI", 10))
            p.drawText(QRectF(r.adjusted(24, 24, -24, -24)), self.error, wrap_option(F.AlignCenter))
            return
        cx, cy = r.width() / 2.0, r.height() / 2.0
        if r.height() >= 380 and r.width() >= 440:
            pm = logo_pixmap()
            if pm is not None and not pm.isNull():
                side = int(min(150, r.height() * 0.28))
                sp = pm.scaled(side, side, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                p.drawPixmap(int(cx - sp.width() / 2), int(cy - sp.height() - 36), sp)
            p.setPen(QtGui.QColor("#e8eef6"))
            p.setFont(QtGui.QFont("Segoe UI", 19, QtGui.QFont.Weight.DemiBold))
            p.drawText(QRectF(0, cy - 26, r.width(), 40), F.AlignCenter, APP_NAME)
            p.setPen(QtGui.QColor(theme.C["accent"]))
            p.setFont(QtGui.QFont("Segoe UI", 10, QtGui.QFont.Weight.DemiBold))
            p.drawText(QRectF(0, cy + 16, r.width(), 24), F.AlignCenter, "Drop DICOM files or a folder here")
            p.setPen(QtGui.QColor(theme.C["muted"]))
            p.setFont(QtGui.QFont("Segoe UI", 9))
            p.drawText(QRectF(0, cy + 42, r.width(), 22), F.AlignCenter, "Ctrl+O  open files        Ctrl+Shift+O  open folder")
            p.setPen(QtGui.QColor("#4d5f77"))
            p.setFont(QtGui.QFont("Segoe UI", 8))
            p.drawText(QRectF(0, r.height() - 36, r.width(), 20), F.AlignCenter, "%s   \u2022   Developed by Dr.Mohammad Fouad" % APP_TAGLINE)
        else:
            p.setPen(QtGui.QColor("#6b7a8f"))
            p.setFont(QtGui.QFont("Segoe UI", 9))
            p.drawText(QRectF(r.adjusted(10, 10, -10, -10)), "Empty viewport\nDouble-click a series\nor drag one here",
                       wrap_option(F.AlignCenter))

    def _border(self, p):
        p.setBrush(Qt.BrushStyle.NoBrush)
        if self.active:
            p.setPen(QtGui.QPen(QtGui.QColor(theme.C["accent"]), 2))
        else:
            p.setPen(QtGui.QPen(QtGui.QColor(theme.C["line"]), 1))
        p.drawRect(self.rect().adjusted(1, 1, -1, -1))

    def _draw_mag(self, p, T):
        c, r = self._mag, 90
        p.save()
        path = QtGui.QPainterPath()
        path.addEllipse(c, r, r)
        p.setClipPath(path)
        p.fillRect(self.rect(), QtGui.QColor(0, 0, 0))
        Z = QtGui.QTransform()
        Z.translate(c.x(), c.y())
        Z.scale(3, 3)
        Z.translate(-c.x(), -c.y())
        self._draw_image(p, T * Z, QRectF(c.x() - r, c.y() - r, 2 * r, 2 * r))
        p.restore()
        p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255), 2))
        p.drawEllipse(c, r, r)

    def _label(self, p, x, y, lines, col):
        fm = p.fontMetrics()
        w = max(fm.horizontalAdvance(t) for t in lines) + 14
        h = fm.height() * len(lines) + 8
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor(8, 12, 18, 195))
        p.drawRoundedRect(QRectF(x, y, w, h), 6, 6)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(col)
        for k, t in enumerate(lines):
            p.drawText(QPointF(x + 7, y + 4 + fm.ascent() + k * fm.height()), t)

    def _meas_lines(self, m):
        info, t, pts = self.info, m["t"], m["p"]
        if not info:
            return []
        sp, unit = info.get("spacing"), info.get("unit", "")
        if t == "len":
            d = imaging.distance(pts[0], pts[1], sp)
            return ["%.1f %s" % (d, "mm" if sp else "px")]
        if t == "angle":
            return ["%.1f\u00b0" % imaging.angle_deg(pts[0], pts[1], pts[2], sp)] if len(pts) == 3 else []
        if t == "text":
            return [m["text"]]
        if info["kind"] != "gray":
            return ["n/a (color image)"]
        if t == "probe":
            v = imaging.sample(info["data"], *pts[0])
            return ["-" if v is None else ("%.0f %s" % (v, unit)).strip()]
        key = (id(info["data"]), tuple(pts))
        c = m.get("cache")
        if c and c[0] == key:
            return c[1]
        st = imaging.roi_stats(info["data"], t, pts[0], pts[1], sp)
        if st is None:
            lines = ["-"]
        else:
            lines = ["Area %.1f %s" % (st["area"], st["aunit"]), ("Mean %.1f %s" % (st["mean"], unit)).strip(),
                     "SD %.1f" % st["std"], "Min %.0f  Max %.0f" % (st["min"], st["max"])]
        m["cache"] = (key, lines)
        return lines

    def _draw_meas(self, p, m, T, selected):
        col = CYAN if selected else YELLOW
        p.setPen(QtGui.QPen(col, 2))
        t = m["t"]
        pts = [T.map(QPointF(x, y)) for x, y in m["p"]]
        lines = self._meas_lines(m)

        def handles():
            for q in pts:
                p.drawRect(QRectF(q.x() - 3, q.y() - 3, 6, 6))

        if t == "len":
            p.drawLine(pts[0], pts[1])
            handles()
            mx, my = (pts[0].x() + pts[1].x()) / 2, (pts[0].y() + pts[1].y()) / 2
            self._label(p, mx + 8, my - 22, lines, col)
        elif t == "angle":
            p.drawLine(pts[0], pts[1])
            if len(pts) == 3:
                p.drawLine(pts[1], pts[2])
            handles()
            if lines:
                self._label(p, pts[1].x() + 10, pts[1].y() - 22, lines, col)
        elif t == "probe":
            q = pts[0]
            p.drawLine(QPointF(q.x() - 7, q.y()), QPointF(q.x() + 7, q.y()))
            p.drawLine(QPointF(q.x(), q.y() - 7), QPointF(q.x(), q.y() + 7))
            self._label(p, q.x() + 8, q.y() + 6, lines, col)
        elif t == "text":
            self._label(p, pts[0].x(), pts[0].y(), lines, col)
        else:  # ell / rect, drawn in image space so rotation/flip/aspect stay correct
            pen = QtGui.QPen(col, 2)
            pen.setCosmetic(True)
            p.setPen(pen)
            r = QRectF(QPointF(*m["p"][0]), QPointF(*m["p"][1])).normalized()
            p.setTransform(T)
            p.drawEllipse(r) if t == "ell" else p.drawRect(r)
            p.resetTransform()
            cs = [T.map(q) for q in (r.topLeft(), r.topRight(), r.bottomLeft(), r.bottomRight())]
            self._label(p, max(c.x() for c in cs) + 6, max(c.y() for c in cs) - 10, lines, col)

    def _draw_overlay(self, p, T, s):
        info, hdr = self.info, getattr(self.stack, "header", None)
        W, H = self.width(), self.height()

        def g(name):
            return "" if hdr is None else str(getattr(hdr, name, "") or "")

        meta = info.get("meta", {})
        if self.hide_phi:
            tl, tr0 = ["(patient info hidden)"], []
        else:
            sexage = (g("PatientSex") + " " + g("PatientAge")).strip()
            tl = [g("PatientName").replace("^", " "), "ID: " + g("PatientID"), sexage]
            tr0 = [g("InstitutionName")]
        tl += [g("StudyDescription"), g("StudyDate")]
        tr = tr0 + [g("SeriesDescription") or getattr(self.stack, "title", ""),
                    (info.get("modality", "") + "  " + info.get("label", "")).strip()]
        bl = ["Zoom %d%%" % round(s * 100)]
        if info["kind"] == "gray":
            bl.insert(0, "W %.0f  L %.0f" % (self.width_, self.center))
        if meta.get("thk"):
            bl.append("Thickness %.2f mm" % meta["thk"])
        if self.plane and self.stack and getattr(self.stack, "slab", 1) > 1:
            bl.append("Slab %d slices (%s)" % (self.stack.slab, self.stack.mode))
        br = ["Image %d / %d" % (self.idx + 1, self.stack.n)]
        if meta.get("loc") is not None:
            br.append("Loc %.1f mm" % meta["loc"])
        p.setFont(QtGui.QFont("Consolas", 9))
        box = self.rect().adjusted(8, 6, -8, -6)
        for lines, fl in ((tl, F.AlignTop | F.AlignLeft), (tr, F.AlignTop | F.AlignRight),
                          (bl, F.AlignBottom | F.AlignLeft), (br, F.AlignBottom | F.AlignRight)):
            txt = "\n".join(x for x in lines if x)
            p.setPen(QtGui.QColor(0, 0, 0))
            p.drawText(box.translated(1, 1), fl, txt)
            p.setPen(TEXT)
            p.drawText(box, fl, txt)
        # orientation markers
        rd, cd = info.get("rowdir"), info.get("coldir")
        if rd is not None and cd is not None:
            inv, ok = T.inverted()
            o = inv.map(QPointF(0, 0))
            vx, vy = inv.map(QPointF(1, 0)) - o, inv.map(QPointF(0, 1)) - o
            right = vx.x() * np.asarray(rd) + vx.y() * np.asarray(cd)
            down = vy.x() * np.asarray(rd) + vy.y() * np.asarray(cd)
            p.setFont(QtGui.QFont("Segoe UI", 13, QtGui.QFont.Weight.Bold))
            p.setPen(TEXT)
            p.drawText(QRectF(W - 34, H / 2 - 14, 28, 28), F.AlignCenter, imaging.dir_label(right))
            p.drawText(QRectF(6, H / 2 - 14, 28, 28), F.AlignCenter, imaging.dir_label(-right))
            p.drawText(QRectF(W / 2 - 14, 22, 28, 28), F.AlignCenter, imaging.dir_label(-down))
            p.drawText(QRectF(W / 2 - 14, H - 50, 28, 28), F.AlignCenter, imaging.dir_label(down))
        # scale bar
        sp = info.get("spacing")
        if sp:
            pxmm = s / min(sp)
            L = 500
            for cand in (1, 2, 5, 10, 20, 50, 100, 200, 500):
                if cand * pxmm >= 60:
                    L = cand
                    break
            ln = L * pxmm
            if ln < W * 0.6:
                x0, y0 = W / 2 - ln / 2, H - 22
                p.setPen(QtGui.QPen(TEXT, 2))
                p.drawLine(QPointF(x0, y0), QPointF(x0 + ln, y0))
                p.drawLine(QPointF(x0, y0 - 4), QPointF(x0, y0 + 4))
                p.drawLine(QPointF(x0 + ln, y0 - 4), QPointF(x0 + ln, y0 + 4))
                p.setFont(QtGui.QFont("Consolas", 8))
                p.drawText(QRectF(x0, y0 - 20, ln, 16), F.AlignCenter, "%d mm" % L)

    # ------------------------------------------------ mouse / keyboard
    def _hover_text(self, pos):
        ip = self.to_img(pos)
        x, y = int(math.floor(ip.x())), int(math.floor(ip.y()))
        d = self.info["data"]
        if not (0 <= x < d.shape[1] and 0 <= y < d.shape[0]):
            return ""
        if self.info["kind"] == "gray":
            return ("x=%d  y=%d  value=%.0f %s" % (x, y, float(d[y, x]), self.info.get("unit", ""))).strip()
        return "x=%d  y=%d  RGB=%s" % (x, y, tuple(int(c) for c in d[y, x]))

    def _hit(self, pos):
        T, best, bd = self.transform(), None, 12.0
        for k, m in enumerate(self.meas.get(self.idx, [])):
            pts = [T.map(QPointF(x, y)) for x, y in m["p"]]
            t = m["t"]
            if t == "len":
                d = seg_dist(pos, pts[0], pts[1])
            elif t == "angle":
                d = min(seg_dist(pos, pts[0], pts[1]), seg_dist(pos, pts[1], pts[2]))
            elif t in ("probe", "text"):
                d = math.hypot(pos.x() - pts[0].x(), pos.y() - pts[0].y())
            else:
                r = QRectF(QPointF(*m["p"][0]), QPointF(*m["p"][1])).normalized()
                ip = self.to_img(pos)
                if t == "rect":
                    d = 0 if r.contains(ip) else 11
                else:
                    if r.width() > 0 and r.height() > 0:
                        q = ((ip.x() - r.center().x()) / (r.width() / 2)) ** 2 + \
                            ((ip.y() - r.center().y()) / (r.height() / 2)) ** 2
                        d = 0 if q <= 1 else 99
                    else:
                        d = 99
            if d < bd:
                best, bd = k, d
        return best

    def mousePressEvent(self, e):
        self.activated.emit(self)
        self.setFocus()
        if self.qimg is None:
            return
        mode = {Qt.MouseButton.LeftButton: self.tool, Qt.MouseButton.RightButton: "wl",
                Qt.MouseButton.MiddleButton: "pan"}.get(e.button())
        if mode is None:
            return
        pos = e.position()
        if Viewport.PICK is not None and e.button() == Qt.MouseButton.LeftButton and self.info and self.info["kind"] == "rgb":
            ip = self.to_img(pos)
            h, w = self.info["data"].shape[:2]
            x, y = int(min(max(ip.x(), 0), w - 1)), int(min(max(ip.y(), 0), h - 1))
            patch = self.info["data"][max(0, y - 2):y + 3, max(0, x - 2):x + 3].reshape(-1, 3).mean(axis=0)
            cb, Viewport.PICK = Viewport.PICK, None
            self.unsetCursor()
            cb(tuple(float(c) for c in patch))
            return
        self._mode, self._last, self._start, self._acc = mode, pos, pos, 0.0
        ip = self.to_img(pos)
        pt = (ip.x(), ip.y())
        if mode in ("len", "ell", "rect"):
            self._draft = {"t": mode, "p": [pt, pt]}
        elif mode == "angle":
            d = self._draft
            if d is None or d["t"] != "angle":
                self._draft = {"t": "angle", "p": [pt, pt]}
            else:
                d["p"][-1] = pt
                if len(d["p"]) == 3:
                    self.meas.setdefault(self.idx, []).append(d)
                    self._draft = None
                else:
                    d["p"].append(pt)
        elif mode == "probe":
            self._draft = {"t": "probe", "p": [pt]}
        elif mode == "text":
            txt, ok = QtWidgets.QInputDialog.getText(self, "Annotation", "Text:")
            if ok and txt:
                self.meas.setdefault(self.idx, []).append({"t": "text", "p": [pt], "text": txt})
            self._mode = None
        elif mode == "sel":
            k = self._hit(pos)
            self.sel = (self.idx, k) if k is not None else None
            if k is None:
                self._mode = None
        elif mode == "cross":
            self.pointClicked.emit(self, pt[0], pt[1])
        elif mode == "mag":
            self._mag = pos
        self.update()

    def mouseMoveEvent(self, e):
        if self.qimg is None:
            return
        pos = e.position()
        self.hover.emit(self._hover_text(pos))
        ip = self.to_img(pos)
        pt = (ip.x(), ip.y())
        d = self._draft
        if d is not None and d["t"] == "angle":
            d["p"][-1] = pt
            self.update()
        if self._mode is None:
            return
        prev, self._last = self._last, pos
        delta, m = pos - prev, self._mode
        if m == "wl":
            if self.info and self.info["kind"] == "gray":
                k = max(self.width_ / 256.0, 0.5)
                self.set_wl(self.center + delta.y() * k, self.width_ + delta.x() * k)
        elif m == "pan":
            self.pan = self.pan + delta
            self.update()
            self.viewChanged.emit(self)
        elif m == "zoom":
            self.zoom_at(self._start, 1.01 ** (-delta.y()))
            self.update()
            self.viewChanged.emit(self)
        elif m == "scroll":
            self._acc += delta.y()
            steps = int(self._acc / 8)
            if steps:
                self._acc -= steps * 8
                self.show_slice(self.idx + steps)
        elif m in ("len", "ell", "rect") and d:
            d["p"][1] = pt
        elif m == "probe" and d:
            d["p"][0] = pt
        elif m == "sel" and self.sel:
            a, b = self.to_img(prev), ip
            mm = self.meas[self.sel[0]][self.sel[1]]
            mm["p"] = [(x + b.x() - a.x(), y + b.y() - a.y()) for x, y in mm["p"]]
        elif m == "cross":
            self.pointClicked.emit(self, pt[0], pt[1])
        elif m == "mag":
            self._mag = pos
        self.update()

    def mouseReleaseEvent(self, e):
        m, d = self._mode, self._draft
        if m in ("len", "ell", "rect") and d:
            a, b = d["p"]
            if abs(a[0] - b[0]) + abs(a[1] - b[1]) > 1:
                self.meas.setdefault(self.idx, []).append(d)
            self._draft = None
        elif m == "probe" and d:
            self.meas.setdefault(self.idx, []).append(d)
            self._draft = None
        elif m == "mag":
            self._mag = None
        self._mode = None
        self.update()

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.doubleClicked.emit(self)

    def leaveEvent(self, e):
        self.hover.emit("")

    def wheelEvent(self, e):
        dy = e.angleDelta().y()
        if dy == 0 or not self.stack or self.qimg is None:
            return
        if e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom_at(e.position(), 1.15 if dy > 0 else 1 / 1.15)
            self.update()
            self.viewChanged.emit(self)
        else:
            self.show_slice(self.idx + (-1 if dy > 0 else 1))

    def keyPressEvent(self, e):
        k = e.key()
        if not self.stack:
            return super().keyPressEvent(e)
        K = Qt.Key
        if k in (K.Key_Up, K.Key_Left, K.Key_PageUp):
            self.show_slice(self.idx - 1)
        elif k in (K.Key_Down, K.Key_Right, K.Key_PageDown):
            self.show_slice(self.idx + 1)
        elif k == K.Key_Home:
            self.show_slice(0)
        elif k == K.Key_End:
            self.show_slice(self.stack.n - 1)
        elif k in (K.Key_Delete, K.Key_Backspace):
            self.delete_selected()
        elif k == K.Key_Escape:
            self._draft = None
            self.update()
        else:
            super().keyPressEvent(e)

    def dragEnterEvent(self, e):
        if e.mimeData().hasText() and e.mimeData().text().startswith("series:"):
            e.acceptProposedAction()
        else:
            e.ignore()

    def dropEvent(self, e):
        t = e.mimeData().text()
        if t.startswith("series:"):
            self.seriesDropped.emit(self, t[7:])
            e.acceptProposedAction()


# =============================================================== MPR window
class MprWindow(QtWidgets.QMainWindow):
    def __init__(self, parent, vol, header, title):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("MPR / MIP - " + title)
        self.resize(1200, 820)
        self.vol = vol
        self.ix, self.iy, self.iz = vol.nx // 2, vol.ny // 2, vol.nz // 2
        self._guard = False
        central = QtWidgets.QWidget()
        g = QtWidgets.QGridLayout(central)
        g.setContentsMargins(2, 2, 2, 2)
        g.setSpacing(2)
        self.grid = g
        self.setCentralWidget(central)
        self._multi, self.mode_name = "2x2", "2x2"
        self.vps, self.stacks = {}, {}
        for plane in ("axial", "coronal", "sagittal"):
            st = dicomio.MprStack(vol, plane, header)
            vp = Viewport(plane)
            vp.tool = "cross"
            vp.set_stack(st)
            vp.sliceChanged.connect(self.on_slice)
            vp.pointClicked.connect(self.on_point)
            vp.viewChanged.connect(self.on_view)
            vp.activated.connect(self.on_active)
            vp.doubleClicked.connect(self.toggle_focus)
            vp.hover.connect(lambda t: self.statusBar().showMessage(t))
            self.vps[plane], self.stacks[plane] = vp, st
        info = QtWidgets.QLabel()
        info.setAlignment(F.AlignTop | F.AlignLeft)
        info.setMargin(12)
        info.setStyleSheet("background:%s;border:1px solid %s;border-radius:12px;color:#b4c0d0;padding:6px"
                           % (theme.C["bg2"], theme.C["line"]))
        txt = ("Volume: %d x %d x %d voxels\nVoxel: %.2f x %.2f x %.2f mm\n\n"
               "HOW TO USE\n"
               "- Click or drag in a view: move the crosshair\n"
               "- DOUBLE-CLICK a view: expand it to the whole window\n"
               "  (double-click again or Esc to go back)\n"
               "- F11: full screen        Keys 1/2/3: axial/coronal/sagittal only\n"
               "- Keys 4 / 5: 2x2 / 3-in-a-row layout\n"
               "- Wheel: scroll   Ctrl+wheel: zoom   Right drag: window/level\n"
               "- Middle drag: pan   Tools: C W Z P L E\n"
               "- Slab + MIP/MinIP: thick-slab projections\n"
               "Coronal / sagittal images are interpolated to square pixels;\n"
               "uneven slice spacing and gantry tilt are corrected.") % (
            vol.nx, vol.ny, vol.nz, vol.dx, vol.dy, vol.dz)
        if vol.warnings:
            txt += "\n\nWARNING: " + "; ".join(vol.warnings)
        info.setText(txt)
        self.info = info
        self._export_auto = False
        self.build_toolbar()
        self.build_export_panel()
        self.set_mode("2x2")
        self.on_active(self.vps["axial"])
        self.apply_orientation()
        self.sync()
        self.statusBar().showMessage("Double-click a view to expand it to the full window (Esc = back). F11 = full screen.")

    def build_toolbar(self):
        tb = self.addToolBar("MPR")
        self.toolbar_mpr = tb
        tb.setMovable(False)
        tb.setIconSize(QtCore.QSize(15, 15))
        tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        grp = QtGui.QActionGroup(self)
        mpr_icon = {"cross": "probe", "wl": "wl", "zoom": "zoom", "pan": "pan", "len": "len", "ell": "ell"}
        for label, key, sc in (("Crosshair", "cross", "C"), ("Window/Level", "wl", "W"), ("Zoom", "zoom", "Z"),
                               ("Pan", "pan", "P"), ("Length", "len", "L"), ("Ellipse ROI", "ell", "E")):
            a = mk_action(self, label, checkable=True, checked=(key == "cross"), shortcut=sc)
            a.setToolTip("%s (%s)" % (label, sc))
            a.setIcon(icons.make_icon(mpr_icon[key]))
            a.setIconVisibleInMenu(False)
            a.triggered.connect(lambda *_, k=key: [v.__setattr__("tool", k) for v in self.vps.values()])
            grp.addAction(a)
            tb.addAction(a)
        tb.addSeparator()
        tb.addWidget(QtWidgets.QLabel(" Slab: "))
        self.slab = QtWidgets.QComboBox()
        for lbl, mm in (("1 slice", 0), ("3 mm", 3), ("5 mm", 5), ("10 mm", 10), ("20 mm", 20),
                        ("50 mm", 50), ("100 mm", 100), ("Full volume", 10000)):
            self.slab.addItem(lbl, mm)
        self.slab.currentIndexChanged.connect(self.apply_slab)
        tb.addWidget(self.slab)
        self.mode = QtWidgets.QComboBox()
        for lbl, m in (("Average", "avg"), ("MIP (max)", "max"), ("MinIP (min)", "min")):
            self.mode.addItem(lbl, m)
        self.mode.currentIndexChanged.connect(self.apply_slab)
        tb.addWidget(self.mode)
        tb.addSeparator()
        self.act_cslink = mk_action(self, "Link", self.relink_cs, None, True, str(QtCore.QSettings("IraqiVue", "IraqiVue").value("mpr_cslink", "true")).lower() == "true")
        self.act_cslink.setIcon(icons.make_icon("link"))
        self.act_cslink.setToolTip("Link coronal and sagittal views: same zoom and the same vertical position (shared head-foot axis)")
        self.act_cslink.setIconVisibleInMenu(False)
        tb.addAction(self.act_cslink)
        a3 = mk_action(self, "3D", lambda: self.parent().show_3d(self.vol, self.windowTitle().replace("MPR / MIP - ", "")))
        a3.setIcon(icons.make_icon("cube"))
        a3.setToolTip("Open this volume in 3D rendering")
        tb.addAction(a3)
        tb.addSeparator()
        st_ = QtCore.QSettings("IraqiVue", "IraqiVue")
        self.act_rot180 = mk_action(self, "Rotate 180", self.apply_orientation, None, True, str(st_.value("mpr_rot180", "true")).lower() == "true")
        self.act_mirror = mk_action(self, "Mirror", self.apply_orientation, None, True, str(st_.value("mpr_mirror", "true")).lower() == "true")
        for a_, ic, tip in ((self.act_rot180, "rot180", "Rotate all MPR images (and exports) by 180 degrees"),
                            (self.act_mirror, "mirror", "Mirror all MPR images (and exports) left <-> right")):
            a_.setIcon(icons.make_icon(ic))
            a_.setToolTip(tip)
            a_.setIconVisibleInMenu(False)
            tb.addAction(a_)
        tb.addSeparator()
        self.preset = QtWidgets.QComboBox()
        self.preset.addItem("Presets...", None)
        for n, c, w in PRESETS:
            self.preset.addItem(n, (c, w))
        self.preset.currentIndexChanged.connect(self.apply_preset)
        tb.addWidget(self.preset)
        a_auto = mk_action(self, "Auto W/L", lambda: self.active_vp.auto_wl())
        a_auto.setIcon(icons.make_icon("auto"))
        a_inv = mk_action(self, "Invert", lambda: self.active_vp.toggle_invert())
        a_inv.setIcon(icons.make_icon("invert"))
        tb.addAction(a_auto)
        tb.addAction(a_inv)
        tb.addAction(mk_action(self, "Clear measurements",
                               lambda: [v.clear_measurements() for v in self.vps.values()]))
        tb.addSeparator()
        tb.addWidget(QtWidgets.QLabel(" View: "))
        self.layout_combo = QtWidgets.QComboBox()
        for lbl, m in (("2 x 2", "2x2"), ("3 in a row", "1x3"), ("Axial only", "axial"),
                       ("Coronal only", "coronal"), ("Sagittal only", "sagittal")):
            self.layout_combo.addItem(lbl, m)
        self.layout_combo.currentIndexChanged.connect(lambda: self.set_mode(self.layout_combo.currentData()))
        tb.addWidget(self.layout_combo)
        a_full = mk_action(self, "Full screen (F11)", self.toggle_full, "F11")
        a_full.setIconText("Full screen")
        a_full.setIcon(icons.make_icon("full"))
        a_reset = mk_action(self, "Reset views", self.reset_views, "Ctrl+R")
        a_reset.setIcon(icons.make_icon("reset"))
        tb.addAction(a_full)
        tb.addAction(a_reset)
        tb.addSeparator()
        eb = QtWidgets.QToolButton()
        eb.setText("Export")
        eb.setIcon(icons.make_icon("export"))
        eb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        eb.setToolTip("Export images / series from the MPR views")
        eb.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup)
        em = QtWidgets.QMenu(eb)
        em.addAction(mk_action(self, "Snapshot: active view (PNG/JPG)...", self.snapshot_view, "Ctrl+S"))
        em.addAction(mk_action(self, "Snapshot: whole MPR window (all visible views)...", self.snapshot_window))
        em.addAction(mk_action(self, "Copy active view to clipboard", self.copy_view, "Ctrl+C"))
        em.addSeparator()
        em.addAction(mk_action(self, "Series as PNG files - active plane...", lambda: self.export_series(False, "png")))
        em.addAction(mk_action(self, "Series as PNG files - all 3 planes...", lambda: self.export_series(True, "png")))
        em.addAction(mk_action(self, "Series as animated GIF - active plane...", lambda: self.export_series(False, "gif")))
        em.addAction(mk_action(self, "Series as animated GIF - all 3 planes...", lambda: self.export_series(True, "gif")))
        em.addSeparator()
        em.addAction(mk_action(self, "Series as MP4 video - active plane...", lambda: self.export_mp4(False)))
        em.addAction(mk_action(self, "Series as MP4 video - all 3 planes...", lambda: self.export_mp4(True)))
        em.addSeparator()
        self.act_phi = mk_action(self, "Hide patient info on views / snapshots", self.apply_phi, None, True, False)
        em.addAction(self.act_phi)
        eb.setMenu(em)
        self.export_button_action = tb.addWidget(eb)
        for key, plane in (("1", "axial"), ("2", "coronal"), ("3", "sagittal")):
            self.addAction(mk_action(self, plane, lambda p=plane: self.set_mode(p), key))
        self.addAction(mk_action(self, "2x2", lambda: self.set_mode("2x2"), "4"))
        self.addAction(mk_action(self, "row", lambda: self.set_mode("1x3"), "5"))
        self.addAction(mk_action(self, "back", self.escape, "Esc"))

    def apply_orientation(self):
        """Rotate-180 / Mirror of the MPR output: the three views, snapshots and every series export follow it."""
        st_ = QtCore.QSettings("IraqiVue", "IraqiVue")
        st_.setValue("mpr_rot180", bool(self.act_rot180.isChecked()))
        st_.setValue("mpr_mirror", bool(self.act_mirror.isChecked()))
        for vp in self.vps.values():
            vp.rot = 180 if self.act_rot180.isChecked() else 0
            vp.flipx, vp.flipy = bool(self.act_mirror.isChecked()), False
            vp.update()

    def orient_array(self, a):
        """the same transformation for exported images (a: HxW or HxWx3)"""
        if self.act_rot180.isChecked():
            a = a[::-1, ::-1]
        if self.act_mirror.isChecked():
            a = a[:, ::-1]
        return np.ascontiguousarray(a)

    def export_mp4(self, all_planes):
        """H.264 video of every reformatted slice (honours slab/MIP, window/level, physical proportions)."""
        planes = ["axial", "coronal", "sagittal"] if all_planes else [self.active_vp.plane]
        jobs = []
        for plane in planes:
            st, ref = self.stacks[plane], self.vps[plane]
            c, w, inv = ref.center, ref.width_, ref.invert
            jobs.append(dict(name=plane, n=st.n, spacing=imaging.plane_spacing(self.vol, plane),
                             get_frame=lambda i, st=st, c=c, w=w, inv=inv: self.orient_array(render_u8(st.get(i), c, w, inv))))
        run_mp4_export(self, jobs, planes[0], 10)

    def apply_phi(self):
        for vp in self.vps.values():
            vp.hide_phi = self.act_phi.isChecked()
            vp.update()
        if hasattr(self, "chk_phi"):
            self.chk_phi.blockSignals(True)
            self.chk_phi.setChecked(self.act_phi.isChecked())
            self.chk_phi.blockSignals(False)

    def build_export_panel(self):
        """Side panel with every export option for the selected view (opens when a single view is selected)."""
        dock = QtWidgets.QDockWidget("Export", self)
        dock.setObjectName("export_panel")
        dock.setMinimumWidth(250)
        dock.setFeatures(QtWidgets.QDockWidget.DockWidgetFeature.DockWidgetClosable)
        body = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(body)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)

        self.lbl_view = QtWidgets.QLabel()
        self.lbl_view.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self.lbl_view)

        def button(text, slot, icon=None):
            b = QtWidgets.QPushButton(text)
            if icon:
                b.setIcon(icons.make_icon(icon, 20))
            b.clicked.connect(lambda *_: slot())
            return b

        g1 = QtWidgets.QGroupBox("Picture of this view")
        l1 = QtWidgets.QVBoxLayout(g1)
        l1.addWidget(button("Save image (PNG / JPG)...", self.snapshot_view, "export"))
        l1.addWidget(button("Copy to clipboard", self.copy_view))
        l1.addWidget(button("Save whole MPR window...", self.snapshot_window))
        lay.addWidget(g1)

        g2 = QtWidgets.QGroupBox("Whole series (every slice)")
        l2 = QtWidgets.QVBoxLayout(g2)
        self.rb_one = QtWidgets.QRadioButton("This view only")
        self.rb_all = QtWidgets.QRadioButton("All three planes")
        self.rb_one.setChecked(True)
        l2.addWidget(self.rb_one)
        l2.addWidget(self.rb_all)
        l2.addWidget(button("PNG files...", lambda: self.export_series(self.rb_all.isChecked(), "png")))
        l2.addWidget(button("Animated GIF...", lambda: self.export_series(self.rb_all.isChecked(), "gif")))
        l2.addWidget(button("MP4 video...", lambda: self.export_mp4(self.rb_all.isChecked()), "film"))
        lay.addWidget(g2)

        self.chk_phi = QtWidgets.QCheckBox("Hide patient information")
        self.chk_phi.setChecked(self.act_phi.isChecked())
        self.chk_phi.toggled.connect(self.on_phi_checkbox)
        lay.addWidget(self.chk_phi)
        note = QtWidgets.QLabel("Series exports use the current window/level, invert and slab / MIP settings. "
                                "Set them first.")
        note.setWordWrap(True)
        note.setStyleSheet("color:%s" % theme.C["muted"])
        lay.addWidget(note)
        lay.addStretch(1)

        dock.setWidget(body)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
        dock.hide()
        self.export_dock = dock
        # toolbar toggle so the panel can also be opened by hand
        ta = dock.toggleViewAction()
        ta.setText("Export panel")
        ta.setIcon(icons.make_icon("export"))
        ta.setToolTip("Show / hide the export panel")
        ta.setIconVisibleInMenu(False)
        self.toolbar_mpr.insertAction(self.export_button_action, ta)

    def on_phi_checkbox(self, on):
        self.act_phi.setChecked(on)
        self.apply_phi()

    def snapshot_view(self):
        f, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save active view", self.active_vp.plane + ".png",
                                                     "PNG (*.png);;JPEG (*.jpg)")
        if f:
            self.active_vp.grab().save(f)
            self.statusBar().showMessage("Saved " + f, 6000)

    def snapshot_window(self):
        f, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save MPR window", "mpr.png", "PNG (*.png);;JPEG (*.jpg)")
        if f:
            self.centralWidget().grab().save(f)
            self.statusBar().showMessage("Saved " + f, 6000)

    def copy_view(self):
        QtWidgets.QApplication.clipboard().setPixmap(self.active_vp.grab())
        self.statusBar().showMessage("Active view copied to clipboard", 4000)

    def export_series(self, all_planes, kind):
        """Export every reformatted slice (honours slab/MIP, window/level, physical aspect)."""
        try:
            from PIL import Image
        except ImportError:
            QtWidgets.QMessageBox.warning(self, APP_NAME, "Pillow is not installed.")
            return
        planes = ["axial", "coronal", "sagittal"] if all_planes else [self.active_vp.plane]
        fps = 10
        if kind == "gif":
            fps, ok = QtWidgets.QInputDialog.getInt(self, "Animated GIF", "Frames per second:", 10, 1, 30)
            if not ok:
                return
            if len(planes) == 1:
                target, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save GIF", planes[0] + ".gif", "GIF (*.gif)")
            else:
                target = QtWidgets.QFileDialog.getExistingDirectory(self, "Choose output folder")
        else:
            target = QtWidgets.QFileDialog.getExistingDirectory(self, "Choose output folder")
        if not target:
            return
        total = sum(self.stacks[p].n for p in planes)
        dlg = QtWidgets.QProgressDialog("Exporting...", "Cancel", 0, total, self)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(0)
        done = 0
        try:
            for plane in planes:
                st, ref = self.stacks[plane], self.vps[plane]
                sp = imaging.plane_spacing(self.vol, plane)
                m = min(sp)
                ax, ay = sp[1] / m, sp[0] / m  # physical aspect of the reformatted plane
                frames = []
                for i in range(st.n):
                    dlg.setValue(done)
                    QtWidgets.QApplication.processEvents()
                    if dlg.wasCanceled():
                        return
                    done += 1
                    info = st.get(i)
                    im = Image.fromarray(self.orient_array(imaging.window_to_u8(info["data"], ref.center, ref.width_, ref.invert)))
                    if abs(ax - 1) > 1e-3 or abs(ay - 1) > 1e-3:
                        im = im.resize((max(1, round(im.width * ax)), max(1, round(im.height * ay))),
                                       Image.Resampling.LANCZOS)
                    if kind == "gif":
                        im.thumbnail((512, 512))
                        frames.append(im)
                    else:
                        im.save(os.path.join(target, "%s_%04d.png" % (plane, i + 1)))
                if kind == "gif" and frames:
                    path = target if len(planes) == 1 else os.path.join(target, plane + ".gif")
                    frames[0].save(path, save_all=True, append_images=frames[1:],
                                   duration=int(1000 / fps), loop=0)
        except Exception as e:
            dlg.close()
            QtWidgets.QMessageBox.critical(self, "Export failed", str(e))
            return
        dlg.setValue(total)
        self.statusBar().showMessage("Export finished: " + target, 8000)

    def set_mode(self, mode):
        if mode not in self.vps:
            self._multi = mode
        self.mode_name = mode
        for w in list(self.vps.values()) + [self.info]:
            self.grid.removeWidget(w)
            w.hide()
        for i in range(4):
            self.grid.setRowStretch(i, 0)
            self.grid.setColumnStretch(i, 0)
        v = self.vps
        if mode == "2x2":
            cells = [(v["axial"], 0, 0), (v["coronal"], 0, 1), (v["sagittal"], 1, 0), (self.info, 1, 1)]
        elif mode == "1x3":
            cells = [(v["axial"], 0, 0), (v["coronal"], 0, 1), (v["sagittal"], 0, 2)]
        else:
            cells = [(v[mode], 0, 0)]
        for w, r, c in cells:
            self.grid.addWidget(w, r, c)
            w.show()
            self.grid.setRowStretch(r, 1)
            self.grid.setColumnStretch(c, 1)
        self.layout_combo.blockSignals(True)
        self.layout_combo.setCurrentIndex(max(0, self.layout_combo.findData(mode)))
        self.layout_combo.blockSignals(False)
        if mode in v:
            self.on_active(v[mode])
            if self.export_dock.isHidden():       # a single view was selected: open its export options
                self.export_dock.show()
                self._export_auto = True
        elif self._export_auto:                    # back to the multi-view layout: close what we opened
            self.export_dock.hide()
            self._export_auto = False
        for vp in v.values():
            vp.update()

    def toggle_focus(self, vp):
        self.set_mode(self._multi if self.mode_name in self.vps else vp.plane)

    def toggle_full(self):
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    def escape(self):
        if self.isFullScreen():
            self.showNormal()
        elif self.mode_name in self.vps:
            self.set_mode(self._multi)

    def reset_views(self):
        self.ix, self.iy, self.iz = self.vol.nx // 2, self.vol.ny // 2, self.vol.nz // 2
        for vp in self.vps.values():
            vp.reset_view()
        self.sync()

    def on_active(self, vp):
        self.active_vp = vp
        for v in self.vps.values():
            v.active = v is vp
            v.update()
        if hasattr(self, "lbl_view"):
            self.lbl_view.setText("Selected view: <b style='color:%s'>%s</b>" % (theme.C["accent"], vp.plane.title()))

    def apply_slab(self):
        mm, mode = self.slab.currentData(), self.mode.currentData()
        for plane, st in self.stacks.items():
            st.slab, st.mode = imaging.slab_slices(self.vol, plane, mm), mode
        self.sync()

    def apply_preset(self):
        d = self.preset.currentData()
        if d:
            self.active_vp.set_wl(*d)

    def on_slice(self, vp, i):
        if vp.plane == "axial":
            self.iz = i
        elif vp.plane == "coronal":
            self.iy = i
        else:
            self.ix = i
        self.sync()

    def on_point(self, vp, x, y):
        v = self.vol
        cl = lambda a, n: max(0, min(n - 1, int(a)))
        if vp.plane == "axial":
            self.ix, self.iy = cl(x, v.nx), cl(y, v.ny)
        else:
            R, r = imaging.plane_rows(v, vp.plane)
            iz = cl(math.floor((R - y) / r), v.nz)            # image row -> voxel index (rows are interpolated)
            if vp.plane == "coronal":
                self.ix, self.iz = cl(x, v.nx), iz
            else:
                self.iy, self.iz = cl(x, v.ny), iz
        self.sync()

    def on_view(self, vp):
        if self._guard:
            return
        self._guard = True
        for o in self.vps.values():
            if o is not vp:
                o.center, o.width_, o.invert = vp.center, vp.width_, vp.invert
                o.refresh_image()
        self._link_cs(vp)
        self._guard = False

    def relink_cs(self):
        QtCore.QSettings("IraqiVue", "IraqiVue").setValue("mpr_cslink", bool(self.act_cslink.isChecked()))
        if self.act_cslink.isChecked():
            self._guard = True
            self._link_cs(self.vps["coronal"], force_fit=True)
            self._guard = False

    def _link_cs(self, vp, force_fit=False):
        """Coronal and sagittal share the head-foot axis: give both the same zoom (screen pixels per mm) and the same vertical
        position, so a structure is at the same height in both views.  Horizontal panning stays independent."""
        if not self.act_cslink.isChecked() or vp.plane not in ("coronal", "sagittal"):
            return
        o = self.vps["sagittal" if vp.plane == "coronal" else "coronal"]
        if vp.qimg is None or o.qimg is None:
            return
        m_vp, m_o = min(imaging.plane_spacing(self.vol, vp.plane)), min(imaging.plane_spacing(self.vol, o.plane))
        if vp.fit or force_fit:                       # fitted: use the same mm-scale for both (the smaller fit)
            px_per_mm = min(vp._fit_scale() / m_vp, o._fit_scale() / m_o)
            vp.zoom, vp.fit, vp.pan = px_per_mm * m_vp, False, QPointF(0, 0)
            o.zoom, o.fit, o.pan = px_per_mm * m_o, False, QPointF(0, 0)
            vp.update()
        else:
            px_per_mm = vp._s() / m_vp
            o.zoom, o.fit = px_per_mm * m_o, False
            if vp.rot % 180 == 0:
                o.pan = QPointF(o.pan.x(), vp.pan.y())
            else:
                o.pan = QPointF(vp.pan.x(), o.pan.y())
        o.update()

    def sync(self):
        v, ax, co, sa = self.vol, self.vps["axial"], self.vps["coronal"], self.vps["sagittal"]
        zrow = {p: imaging.plane_rows(v, p)[0] - (self.iz + 0.5) * imaging.plane_rows(v, p)[1] for p in ("coronal", "sagittal")}
        ax.show_slice(self.iz, emit=False)
        co.show_slice(self.iy, emit=False)
        sa.show_slice(self.ix, emit=False)
        ax.crosshair = (self.ix + 0.5, self.iy + 0.5)
        co.crosshair = (self.ix + 0.5, zrow["coronal"])
        sa.crosshair = (self.iy + 0.5, zrow["sagittal"])
        for vp in self.vps.values():
            vp.update()


# =============================================================== background scan
class DiscWorker(QtCore.QThread):
    """Copies the DICOM files of a CD/DVD to a local folder (retries on read errors), then reports."""
    progress = Signal(int, int, str)
    done = Signal(str, object, str)          # dest folder, failed [(path, error)], note

    def __init__(self, root, dest, files=None):
        super().__init__()
        self.root, self.dest, self.files, self.cancel = root, dest, files, False

    def run(self):
        import discs
        try:
            if self.files is not None:
                files, note = self.files, "%d files imported" % len(self.files)
            else:
                files, note = discs.disc_file_list(self.root, dicomio.pydicom.dcmread)
            out, bad = discs.copy_files(files, self.root, self.dest,
                                        progress=lambda i, n, name: (self.progress.emit(i, n, name), not self.cancel)[1],
                                        cancel=lambda: self.cancel)
        except Exception as e:
            out, bad, note = [], [("(disc)", str(e))], "error"
        self.done.emit(self.dest, bad, note)


class ScanWorker(QtCore.QThread):
    progress = Signal(int, int)
    done = Signal(object)
    thumb = Signal(str, object, bool)
    status = Signal(str)
    need_password = Signal(str, int)
    warnings = Signal(object)

    def __init__(self, paths):
        super().__init__()
        self.paths = paths
        self.cancel = False
        self.extracted = []
        self._pw_event = threading.Event()
        self._pw_value = None

    def give_password(self, pw):
        self._pw_value = pw
        self._pw_event.set()

    def _ask_password(self, name, attempt):
        self._pw_event.clear()
        self._pw_value = None
        self.need_password.emit(name, attempt)
        while not self._pw_event.wait(0.2):
            if self.cancel:
                raise archives.Cancelled()
        return self._pw_value

    def run(self):
        def aprog(done, total, text):
            self.status.emit(text)
            return not self.cancel

        paths = self.paths
        try:
            ex = archives.Expander(progress=aprog, password_cb=self._ask_password)
            paths = ex.run(self.paths)
            self.extracted = ex.dirs
            if ex.warnings:
                self.warnings.emit(list(ex.warnings))
        except Exception as e:
            self.warnings.emit(["Archive error: %s" % e])
        if self.cancel:
            self.done.emit([])
            return
        self.status.emit("Scanning for DICOM images...")

        def prog(i, n):
            self.progress.emit(i, n)
            return not self.cancel

        try:
            series = dicomio.scan_files(paths, prog)
        except Exception as e:                   # never leave the progress window hanging
            self.warnings.emit(["Scan error: %s" % e])
            series = []
        self.done.emit(series)
        for s in series:
            if self.cancel:
                break
            try:
                arr, rgb = dicomio.make_thumb(s)
                self.thumb.emit(s.uid, arr, rgb)
            except Exception:
                pass


class SeriesTree(QtWidgets.QTreeWidget):
    def mimeData(self, items):
        md = QtCore.QMimeData()
        uids = [i.data(0, Qt.ItemDataRole.UserRole) for i in items if i.data(0, Qt.ItemDataRole.UserRole)]
        md.setText("series:" + (uids[0] if uids else ""))
        return md


# =============================================================== main window
class MainWindow(QtWidgets.QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME + " - not for diagnostic use")
        scr = QtGui.QGuiApplication.primaryScreen()
        if scr is not None:                                  # use most of the screen
            ag = scr.availableGeometry()
            self.resize(int(ag.width() * 0.97), int(ag.height() * 0.95))
            self.move(ag.x() + (ag.width() - self.width()) // 2, ag.y() + (ag.height() - self.height()) // 2)
        else:
            self.resize(1700, 960)
        self.setAcceptDrops(True)
        self.settings = QtCore.QSettings("IraqiVue", "IraqiVue")
        self.series, self.stacks, self.thumbs, self.sitems = {}, {}, {}, {}
        self.worker, self.mprs = None, []
        self._sync_guard = self._link_guard = False
        self.vps, self.active, self.layout_rc, self.tool = [], None, (1, 1), "wl"
        central = QtWidgets.QWidget()
        self.grid = QtWidgets.QGridLayout(central)
        self.grid.setContentsMargins(2, 2, 2, 2)
        self.grid.setSpacing(2)
        self.setCentralWidget(central)

        self.tree = SeriesTree()
        self.tree.setHeaderHidden(True)
        self.tree.setWordWrap(True)
        self.tree.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.tree.header().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        self.tree.header().setStretchLastSection(False)
        self.tree.setIconSize(QtCore.QSize(48, 48))
        self.tree.setDragEnabled(True)
        self.tree.setDragDropMode(QtWidgets.QAbstractItemView.DragDropMode.DragOnly)
        self.tree.itemDoubleClicked.connect(self.on_tree_activate)
        self.tree.itemActivated.connect(self.on_tree_activate)
        d = QtWidgets.QDockWidget("Series", self)
        d.setWidget(self.tree)
        d.setMinimumWidth(120)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, d)
        self.resizeDocks([d], [200], Qt.Orientation.Horizontal)
        self.seriesdock = d

        w = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText("Search tags...")
        self.search.textChanged.connect(self.filter_tags)
        self.tags = QtWidgets.QTreeWidget()
        self.tags.setColumnCount(4)
        self.tags.setHeaderLabels(["Tag", "VR", "Name", "Value"])
        lay.addWidget(self.search)
        lay.addWidget(self.tags)
        self.tagdock = QtWidgets.QDockWidget("DICOM tags", self)
        self.tagdock.setWidget(w)
        self.tagdock.setMinimumWidth(380)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.tagdock)
        self.tagdock.hide()
        self.tagdock.visibilityChanged.connect(lambda v: v and self.fill_tags())

        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.cine_step)
        self.build_actions()
        self.set_layout(1, 1)
        self.statusBar().showMessage("Open files/folders (Ctrl+O / Ctrl+Shift+O) or drop them here. "
                                     "Right drag = window/level, middle drag = pan, wheel = scroll, Ctrl+wheel = zoom.")

    # ------------------------------------------------ actions / menus
    def build_actions(self):
        A = lambda *a, **k: mk_action(self, *a, **k)
        mb = self.menuBar()
        m = mb.addMenu("&File")
        tb0 = self.addToolBar("Actions")
        tb0.setObjectName("actions")
        self.style_toolbar(tb0)
        self.addToolBarBreak()
        self.act_disc_copy = A("Copy disc to computer before reading (recommended)", None, None, True,
                               str(self.settings.value("disc_copy", "true")).lower() == "true")
        self.act_disc_copy.toggled.connect(lambda v: self.settings.setValue("disc_copy", bool(v)))
        for a in (A("Open &files...", self.open_files, "Ctrl+O"),
                  A("Open f&older / DICOM CD...", self.open_folder, "Ctrl+Shift+O"),
                  A("Open CD / DVD drive...", self.open_disc, "Ctrl+Shift+D"),
                  A("Import DICOM files...", self.import_files, "Ctrl+I"),
                  A("Import DICOM folder...", self.import_folder),
                  self.act_disc_copy):
            m.addAction(a)
        m.addSeparator()
        for a in (A("Save view as image...", self.export_view, "Ctrl+S"),
                  A("Copy view to clipboard", self.copy_view, "Ctrl+C"),
                  A("Export series as PNG files...", lambda: self.export_series("png")),
                  A("Export series as animated GIF...", lambda: self.export_series("gif")),
                  A("Export series as MP4 video...", self.export_mp4, "Ctrl+Shift+E"),
                  A("Anonymize / export DICOM...", self.anonymize)):
            m.addAction(a)
        m.addSeparator()
        pmn = m.addMenu("&Print")
        pmn.addAction(A("Active image...", lambda: printing.print_active_image(self), "Ctrl+P"))
        pmn.addAction(A("Film sheet...", lambda: printing.print_sheet(self), "Ctrl+Shift+P"))
        pmn.addAction(A("Screen as displayed...", lambda: printing.print_screen(self)))
        pmn.addSeparator()
        hint = A("(PDF: pick a PDF printer)", None)
        hint.setEnabled(False)
        pmn.addAction(hint)
        m.addSeparator()
        m.addAction(A("E&xit", self.close))

        v = mb.addMenu("&View")
        lm = v.addMenu("Layout")
        for r, c in LAYOUTS:
            lm.addAction(A("%d x %d" % (r, c), lambda r=r, c=c: self.set_layout(r, c)))
        v.addSeparator()
        v.addAction(self.seriesdock.toggleViewAction())
        ta = self.tagdock.toggleViewAction()
        ta.setShortcut(QtGui.QKeySequence("T"))
        v.addAction(ta)
        self.act_overlay = A("Overlay information", self.apply_overlay, "O", True, True)
        self.act_phi = A("Hide patient information", self.apply_overlay, None, True, False)
        v.addAction(self.act_overlay)
        v.addAction(self.act_phi)
        v.addAction(A("Full screen", self.toggle_full, "F11"))
        v.addSeparator()
        im = v.addMenu("Zoom interpolation")
        self.interp_group = QtGui.QActionGroup(self)
        saved = self.settings.value("interp", "enhanced")
        Viewport.INTERP = saved if saved in ("pixel", "smooth", "enhanced") else "enhanced"
        for key, label in (("enhanced", "Enhanced"), ("smooth", "Smooth"), ("pixel", "Exact pixels")):
            ia = QtGui.QAction(label, self)
            ia.setCheckable(True)
            ia.setChecked(Viewport.INTERP == key)
            ia.triggered.connect(lambda _=False, k=key: self.set_interp(k))
            self.interp_group.addAction(ia)
            im.addAction(ia)
        v.addAction(A("White balance...", self.white_balance_dialog))
        v.addAction(A("Metal artifact reduction...", self.mar_dialog))
        _s = self.settings.value
        _b = lambda k, dflt: str(_s("mar_" + k, dflt)).lower() == "true"
        try:
            dicomio.MAR.update(enabled=_b("enabled", False), volume=_b("volume", False),
                               mode=str(_s("mar_mode", "normalized")), threshold=int(_s("mar_threshold", 2500)))
        except (TypeError, ValueError):
            pass
        for a in (A("Fit to window", lambda: self.av().fit_view(), "F"),
                  A("Actual size (100%)", lambda: self.av().actual_size(), "Ctrl+0"),
                  A("Invert", lambda: self.av().toggle_invert(), "I"),
                  A("Reset view", lambda: self.av().reset_view(), "R")):
            v.addAction(a)

        # ---- Transform menu (RadiAnt style); the old single-key shortcuts keep working
        self.transform_menu = mb.addMenu("T&ransform")
        def TA(text, fn, *keys):
            a = A(text, fn)
            a.setShortcuts([QtGui.QKeySequence(k) for k in keys])
            return a
        self.transform_actions = [
            TA("Rotate 90\u00b0 CCW", lambda: self.av().rotate(-90), "Ctrl+[", "["),
            TA("Rotate 90\u00b0 CW", lambda: self.av().rotate(90), "Ctrl+]", "]"),
            TA("Rotate 180\u00b0", lambda: self.av().rotate(180)),
            None,
            TA("Flip horizontal", lambda: self.av().flip(True), "Ctrl+Shift+[", "H"),
            TA("Flip vertical", lambda: self.av().flip(False), "Ctrl+Shift+]", "V"),
            None,
            TA("Clear transformations", lambda: self.av().clear_transform(), "Ctrl+Shift+\\"),
        ]
        for a in self.transform_actions:
            if a is None:
                self.transform_menu.addSeparator()
            else:
                self.transform_menu.addAction(a)

        # ---- MPR menu: 3D MPR window, or show Coronal / Sagittal / Axial in the active viewport
        self.mpr_menu = mb.addMenu("&MPR")
        self.act_mpr3d = A("3D MPR", self.open_mpr, "F2")
        self.mpr_menu.addAction(self.act_mpr3d)
        self.mpr_menu.addSeparator()
        self.plane_group = QtGui.QActionGroup(self)
        self.plane_actions = {}
        for plane, key in (("coronal", "Ctrl+Alt+1"), ("sagittal", "Ctrl+Alt+2"), ("axial", "Ctrl+Alt+3")):
            pa = A(plane.title(), lambda p=plane: self.show_plane(p), key, True, False)
            self.plane_group.addAction(pa)
            self.plane_actions[plane] = pa
            self.mpr_menu.addAction(pa)

        t = mb.addMenu("&Tools")
        self.tool_group = QtGui.QActionGroup(self)
        tb = self.addToolBar("Tools")
        tb.setObjectName("tools")
        self.style_toolbar(tb)
        for label, key in TOOLS:
            a = A(label, checkable=True, checked=(key == "wl"))
            a.setIcon(icons.make_icon(key))
            a.setIconVisibleInMenu(False)
            a.setToolTip(label)
            a.triggered.connect(lambda *_, k=key: self.set_tool(k))
            self.tool_group.addAction(a)
            t.addAction(a)
            tb.addAction(a)
        t.addSeparator()
        pm = t.addMenu("Window presets")
        for i, (n, c, w) in enumerate(PRESETS):
            pm.addAction(A("%s (%d/%d)" % (n, c, w), lambda c=c, w=w: self.av().set_wl(c, w),
                           "Ctrl+%d" % (i + 1) if i < 9 else None))
        t.addAction(A("Auto window/level", lambda: self.av().auto_wl(), "A"))
        t.addAction(A("Delete measurement", lambda: self.av().delete_selected()))
        t.addAction(A("Go to image number...", self.goto_slice, "Ctrl+G"))
        t.addAction(A("Verify image...", self.verify_image, "Ctrl+Shift+I"))
        t.addAction(A("Clear measurements on viewport", lambda: self.av().clear_measurements()))

        s = mb.addMenu("&Series")
        self.act_cine = A("Play / pause cine", self.toggle_cine, "Space", True, False)
        self.act_sync = A("Synchronize scrolling", None, None, True, True)
        self.act_link = A("Link zoom / pan / window", None, None, True, False)
        for a in (self.act_cine, self.act_sync, self.act_link):
            s.addAction(a)
        s.addSeparator()
        s.addAction(A("MPR / MIP...", self.open_mpr, "M"))
        s.addAction(A("3D rendering...", self.open_3d, "D"))

        pm_ = mb.addMenu("&PACS")
        pm_.addAction(A("Query / Retrieve...", self.open_pacs, "Ctrl+Alt+P"))
        pm_.addAction(A("Servers && settings...", self.pacs_settings))
        pm_.addAction(A("Send active series to PACS...", self.pacs_send))
        pm_.addAction(A("Receive images...", self.pacs_receive))

        h = mb.addMenu("&Help")
        h.addAction(A("Mouse && keyboard help", self.show_help))
        h.addAction(A("About", self.show_about))

        # ---- top toolbar: files | layout | playback | view | presets ... MPR / MP4 on the right
        def T(text, icon, slot, icon_text=None, tip=None):
            a = A(text, slot)
            a.setIcon(icons.make_icon(icon))
            a.setIconText(icon_text or text)
            a.setToolTip(tip or text)
            return a

        tb0.addAction(T("Open files", "files", self.open_files, tip="Open DICOM files (Ctrl+O)"))
        tb0.addAction(T("Open folder", "folder", self.open_folder, tip="Open a folder or DICOM CD (Ctrl+Shift+O)"))
        tb0.addAction(T("PACS", "pacs", self.open_pacs, tip="Search and download studies from a PACS (Ctrl+Alt+P)"))
        tb0.addSeparator()
        lb = QtWidgets.QToolButton()
        lb.setText("Layout")
        lb.setIcon(icons.make_icon("layout"))
        lb.setToolTip("Viewport layout")
        lb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        lb.setIconSize(QtCore.QSize(15, 15))
        lb.setMenu(lm)
        lb.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup)
        tb0.addWidget(lb)
        tb0.addSeparator()
        for act, icon, itxt, tip in ((self.act_cine, "play", "Cine", "Play / pause cine (Space)"),
                                     (self.act_sync, "sync", "Sync", "Synchronize scrolling between series"),
                                     (self.act_link, "link", "Link", "Link zoom / pan / window between viewports")):
            act.setIcon(icons.make_icon(icon))
            act.setIconText(itxt)
            act.setToolTip(tip)
            act.setIconVisibleInMenu(False)
        tb0.addAction(self.act_cine)
        self.fps = QtWidgets.QSpinBox()
        self.fps.setRange(1, 60)
        self.fps.setValue(10)
        self.fps.setSuffix(" fps")
        self.fps.setToolTip("Cine speed (also the default speed for video export)")
        self.fps.valueChanged.connect(lambda: self.timer.isActive() and self.timer.setInterval(1000 // self.fps.value()))
        tb0.addWidget(self.fps)
        tb0.addAction(self.act_sync)
        tb0.addAction(self.act_link)
        tb0.addSeparator()
        tb0.addAction(T("Invert", "invert", lambda: self.av().toggle_invert(), tip="Invert (I)"))
        tb0.addAction(T("Auto W/L", "auto", lambda: self.av().auto_wl(), tip="Automatic window/level (A)"))
        tb0.addAction(T("Reset", "reset", lambda: self.av().reset_view(), tip="Reset view (R)"))
        tb0.addAction(T("Full screen", "full", self.toggle_full, tip="Full screen (F11)"))
        self.preset_box = QtWidgets.QComboBox()
        self.preset_box.setToolTip("Window / level presets")
        self.preset_box.addItem("Window presets")
        for n, c, w in PRESETS:
            self.preset_box.addItem("%s   (%d / %d)" % (n, c, w), (c, w))
        self.preset_box.activated.connect(self.on_preset_box)
        tb0.addWidget(self.preset_box)
        spacer = QtWidgets.QWidget()
        spacer.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Preferred)
        tb0.addWidget(spacer)
        def drop_button(text, icon, tip, default_action, menu):
            b = QtWidgets.QToolButton()
            b.setText(text)
            b.setIcon(icons.make_icon(icon))
            b.setToolTip(tip)
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            b.setIconSize(QtCore.QSize(15, 15))
            if default_action is not None:
                b.setDefaultAction(default_action)
                b.setIcon(icons.make_icon(icon))
                b.setText(text)
                b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            b.setMenu(menu)
            b.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.MenuButtonPopup if default_action is not None
                           else QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup)
            return b
        tb0.addWidget(drop_button("Transform", "rot180", "Rotate / flip the active image (Transform menu)", None, self.transform_menu))
        mpr_default = T("MPR", "mpr", self.open_mpr, tip="3D MPR (F2) - arrow: Coronal / Sagittal / Axial in the active viewport")
        tb0.addWidget(drop_button("MPR", "mpr", mpr_default.toolTip(), mpr_default, self.mpr_menu))
        tb0.addAction(T("3D", "cube", self.open_3d, tip="3D volume rendering (D)"))
        tb0.addAction(T("MP4 video", "film", self.export_mp4, tip="Export the active series as an MP4 video (Ctrl+Shift+E)"))

    def style_toolbar(self, tb):
        tb.setMovable(False)
        tb.setFloatable(False)
        tb.setIconSize(QtCore.QSize(15, 15))
        tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)

    def on_preset_box(self, idx):
        d = self.preset_box.itemData(idx)
        if d and self.active is not None:
            self.active.set_wl(*d)
        self.preset_box.setCurrentIndex(0)

    def av(self):
        return self.active

    def set_tool(self, k):
        self.tool = k
        for vp in self.vps:
            vp.tool = k

    def apply_overlay(self):
        for vp in self.vps:
            vp.overlay_on = self.act_overlay.isChecked()
            vp.hide_phi = self.act_phi.isChecked()
            vp.update()

    def toggle_full(self):
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    # ------------------------------------------------ layout / viewports
    def add_vp(self):
        vp = Viewport()
        vp.tool = self.tool
        vp.overlay_on, vp.hide_phi = self.act_overlay.isChecked(), self.act_phi.isChecked()
        vp.activated.connect(self.set_active)
        vp.sliceChanged.connect(self.on_slice)
        vp.viewChanged.connect(self.on_view)
        vp.seriesDropped.connect(lambda v, uid: self.load_series_into(v, uid))
        vp.hover.connect(lambda t: self.statusBar().showMessage(t))
        self.vps.append(vp)

    def visible_vps(self):
        return self.vps[:self.layout_rc[0] * self.layout_rc[1]]

    def set_layout(self, r, c):
        self.layout_rc = (r, c)
        while len(self.vps) < r * c:
            self.add_vp()
        for vp in self.vps:
            self.grid.removeWidget(vp)
            vp.hide()
        for i in range(4):
            self.grid.setRowStretch(i, 1 if i < r else 0)
            self.grid.setColumnStretch(i, 1 if i < c else 0)
        for k, vp in enumerate(self.visible_vps()):
            self.grid.addWidget(vp, k // c, k % c)
            vp.show()
        if self.active not in self.visible_vps():
            self.set_active(self.vps[0])
        self.fill_empty()

    def set_active(self, vp):
        self.active = vp
        for o in self.vps:
            if o.active != (o is vp):
                o.active = o is vp
                o.update()
        if self.tagdock.isVisible():
            self.fill_tags()
        if hasattr(self, "plane_actions"):
            self.sync_plane_checks()

    def fill_empty(self):
        shown = {v.stack.series.uid for v in self.visible_vps() if isinstance(v.stack, dicomio.SeriesStack)}
        pending = [s for s in self.series.values() if s.uid not in shown]
        for vp in self.visible_vps():
            if vp.stack is None and pending:
                self.load_series_into(vp, pending.pop(0).uid, activate=False)

    # ------------------------------------------------ loading
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.load([u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()])

    # ------------------------------------------------ PACS
    def pacs_dialog(self):
        if getattr(self, "pacs_dlg", None) is None:
            self.pacs_cfg = pacs.Config()
            d = self.pacs_dlg = pacs_ui.PacsDialog(self, self.pacs_cfg, self.pacs_send_provider)
            d.filesReady.connect(self.load)
        return self.pacs_dlg

    def open_pacs(self):
        d = self.pacs_dialog()
        d.show()
        d.raise_()
        d.activateWindow()

    def pacs_settings(self):
        d = self.pacs_dialog()
        if pacs_ui.ServersDialog(d, self.pacs_cfg).exec():
            d.refresh_nodes()

    def pacs_send(self):
        d = self.pacs_dialog()
        self.open_pacs()
        d.do_send()

    def pacs_receive(self):
        d = self.pacs_dialog()
        self.open_pacs()
        d.chk_recv.setChecked(True)

    def pacs_send_provider(self):
        st = getattr(self.av(), "stack", None) if self.vps else None
        ser = getattr(st, "series", None)
        if ser is None:
            return None
        seen, paths = set(), []
        for r in ser.items:
            if r["path"] not in seen:
                seen.add(r["path"])
                paths.append(r["path"])
        return ser.desc, paths

    def open_files(self):
        files, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self, "Open DICOM files, DICOMDIR or archives (zip, 7z, rar, tar, gz ...)", self.settings.value("dir", ""), "All files (*)")
        if files:
            self.settings.setValue("dir", os.path.dirname(files[0]))
            self.load(files)

    def open_disc(self):
        import discs
        drives = discs.optical_drives()
        if not drives:
            QtWidgets.QMessageBox.information(
                self, "Open CD / DVD",
                "No disc was found in a CD/DVD drive.\nInsert the disc, wait until it is recognised, and try again - "
                "or use 'Open folder' and choose the drive yourself.")
            return
        root = drives[0][0]
        if len(drives) > 1:
            names = ["%s  %s" % (r, lbl) for r, lbl in drives]
            item, ok = QtWidgets.QInputDialog.getItem(self, "Open CD / DVD", "Drive:", names, 0, False)
            if not ok:
                return
            root = drives[names.index(item)][0]
        if not self.act_disc_copy.isChecked():
            self.load([root])
            return
        self.copy_then_load(root, "disc_cache", "disc", title="Open CD / DVD", keep=False)

    def copy_then_load(self, root, folder, prefix, title, files=None, keep=False):
        """Copy files (a whole disc via its DICOMDIR, or an explicit list) to a local folder with retries, then open them."""
        base = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "IraqiVue", folder)
        dest = os.path.join(base, "%s_%d" % (prefix, int(time.time())))
        os.makedirs(dest, exist_ok=True)
        if not keep:
            self._extracted_dirs = getattr(self, "_extracted_dirs", []) + [dest]     # removed when the program closes
        wk = self.disc_worker = DiscWorker(root, dest, files)
        dlg = QtWidgets.QProgressDialog("Reading...", "Cancel", 0, 0, self)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        dlg.canceled.connect(lambda: setattr(wk, "cancel", True))

        def prog(i, n, name):
            dlg.setMaximum(max(n, 1))
            dlg.setValue(i)
            dlg.setLabelText("Copying  %d / %d\n%s" % (i + 1, n, name))

        def finished(dst, bad, note):
            was_cancelled = bool(wk.cancel)          # read BEFORE closing: closing a QProgressDialog emits "canceled"
            try:
                dlg.canceled.disconnect()
            except Exception:
                pass
            dlg.close()
            if bad:
                QtWidgets.QMessageBox.warning(
                    self, title,
                    "%d file(s) could not be read (scratched / dirty disc, or the file is locked). The rest was loaded.\n\n%s"
                    % (len(bad), "\n".join("%s: %s" % (os.path.basename(p), e[:60]) for p, e in bad[:10])))
            self.statusBar().showMessage(note + (" - kept in " + dst if keep else ""), 8000)
            if not was_cancelled:
                self.load([dst])

        wk.progress.connect(prog)
        wk.done.connect(finished)
        wk.start()

    def import_files(self):
        files, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self, "Import DICOM files (any names; from CD, USB, network...)", self.settings.value("dir", ""), "All files (*)")
        if files:
            self.settings.setValue("dir", os.path.dirname(files[0]))
            self._import(files)

    def import_folder(self):
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "Import a folder of DICOM files", self.settings.value("dir", ""))
        if d:
            self.settings.setValue("dir", d)
            self._import(dicomio.collect_files([d]))

    def _import(self, files):
        """Copy the chosen files into the program's own folder (retrying unreadable ones) and open them."""
        try:
            root = os.path.commonpath([os.path.dirname(f) for f in files])
        except ValueError:                       # files on different drives
            root = None
        if root is None:
            import shutil
            tmp = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "IraqiVue", "imported", "stage_%d" % int(time.time()))
            os.makedirs(tmp, exist_ok=True)
            for i, f in enumerate(files):
                try:
                    shutil.copy2(f, os.path.join(tmp, "%05d_%s" % (i, os.path.basename(f))))
                except OSError:
                    pass
            self.load([tmp])
            return
        self.copy_then_load(root, "imported", "import", title="Import DICOM files", files=list(files), keep=True)

    def open_folder(self):
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "Open folder / DICOM CD", self.settings.value("dir", ""))
        if d:
            self.settings.setValue("dir", d)
            self.load([d])

    def load(self, paths):
        if not paths:
            return
        import discs
        if len(paths) == 1 and os.path.isdir(paths[0]) and discs.is_optical(paths[0]) and self.act_disc_copy.isChecked():
            self.copy_then_load(paths[0], "disc_cache", "disc", title="Open CD / DVD", keep=False)      # slow media: copy first
            return
        if self.worker and self.worker.isRunning():
            self.worker.cancel = True
            self.worker.wait()
        wk = self.worker = ScanWorker(paths)
        dlg = self.scan_dlg = QtWidgets.QProgressDialog("Scanning for DICOM images...", "Cancel", 0, 0, self)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(300)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        dlg.canceled.connect(lambda: setattr(wk, "cancel", True))
        Q = Qt.ConnectionType.QueuedConnection
        wk.progress.connect(self.on_scan_progress, Q)
        wk.done.connect(self.on_scanned, Q)
        wk.thumb.connect(self.on_thumb, Q)
        wk.status.connect(self.on_scan_status, Q)
        wk.need_password.connect(self.on_need_password, Q)
        wk.warnings.connect(self.on_scan_warnings, Q)
        self._scan_warnings = []
        wk.start()

    def set_wb(self, gains):
        Viewport.WB = None if gains is None else tuple(gains)
        for vp in self.findChildren(Viewport):
            vp._rc = None
            vp.update()

    def white_balance_dialog(self):
        vp = self.av()
        info = vp.info if vp else None
        if not info or info["kind"] != "rgb":
            QtWidgets.QMessageBox.information(
                self, "White balance",
                "White balance applies to colour images (ultrasound, endoscopy, photographs, secondary capture).\n"
                "Grayscale studies (CT, MR, X-ray) are adjusted with window / level instead.")
            return
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle("White balance")
        lay = QtWidgets.QVBoxLayout(dlg)
        row = QtWidgets.QHBoxLayout()
        for text, fn in (("Auto (gray world)", lambda: self.set_wb(imaging.wb_gray_world(vp.info["data"]))),
                         ("Auto (white patch)", lambda: self.set_wb(imaging.wb_white_patch(vp.info["data"]))),
                         ("Pick neutral point", lambda: self._pick_wb(dlg)),
                         ("Reset", lambda: (self.set_wb(None), ts.setValue(0), tn.setValue(0)))):
            b = QtWidgets.QPushButton(text)
            b.clicked.connect(lambda *_, f=fn: f())
            row.addWidget(b)
        lay.addLayout(row)
        ts = QtWidgets.QSlider(Qt.Orientation.Horizontal)
        tn = QtWidgets.QSlider(Qt.Orientation.Horizontal)
        for s, lbl in ((ts, "Temperature  (cool <-> warm)"), (tn, "Tint  (green <-> magenta)")):
            s.setRange(-100, 100)
            lay.addWidget(QtWidgets.QLabel(lbl))
            lay.addWidget(s)
        def manual(*_):
            self.set_wb(imaging.wb_manual(ts.value(), tn.value()))
        ts.valueChanged.connect(manual)
        tn.valueChanged.connect(manual)
        lay.addWidget(QtWidgets.QLabel("Display only; the DICOM data is not changed."))
        bb = QtWidgets.QPushButton("Close")
        bb.clicked.connect(dlg.accept)
        lay.addWidget(bb)
        dlg.show()
        self._wb_dlg = dlg

    def _pick_wb(self, dlg):
        dlg.hide()
        self.statusBar().showMessage("Click on something that should be white or gray...")
        def done(rgb):
            self.set_wb(imaging.wb_from_point(rgb))
            self.statusBar().clearMessage()
            dlg.show()
        Viewport.PICK = done
        for v in self.findChildren(Viewport):
            v.setCursor(Qt.CursorShape.CrossCursor)

    def mar_dialog(self):
        M = dicomio.MAR
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle("Metal artifact reduction")
        lay = QtWidgets.QFormLayout(dlg)
        en = QtWidgets.QCheckBox("Enable for CT slices that contain metal")
        en.setChecked(bool(M["enabled"]))
        mode = QtWidgets.QComboBox()
        mode.addItem("Strong (normalized, NMAR-style)", "normalized")
        mode.addItem("Fast (linear interpolation)", "linear")
        mode.setCurrentIndex(0 if M["mode"] == "normalized" else 1)
        th = QtWidgets.QSpinBox()
        th.setRange(1000, 3500)
        th.setSingleStep(100)
        th.setSuffix(" HU")
        th.setValue(int(M["threshold"]))
        vol = QtWidgets.QCheckBox("Also apply to MPR / 3D volumes (slower to build)")
        vol.setChecked(bool(M["volume"]))
        lay.addRow(en)
        lay.addRow("Method", mode)
        lay.addRow("Metal threshold", th)
        lay.addRow(vol)
        note = QtWidgets.QLabel("Image-based approximation for viewing only. The DICOM data is not changed. "
                                "Take care with measurements near metal; compare with the original (switch off) when in doubt.")
        note.setWordWrap(True)
        lay.addRow(note)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        lay.addRow(bb)
        if dlg.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return
        M.update(enabled=en.isChecked(), mode=mode.currentData(), threshold=th.value(), volume=vol.isChecked())
        for k in ("enabled", "mode", "threshold", "volume"):
            self.settings.setValue("mar_" + k, M[k])
        self.apply_mar()

    def apply_mar(self):
        """Settings changed: drop cached images and re-read what is on screen."""
        dicomio.IMAGE_CACHE.d.clear()
        self._vol_cache = None
        for vp in self.findChildren(Viewport):
            if vp.stack is not None and getattr(vp, "idx", None) is not None:
                vp._rc = None
                vp.show_slice(vp.idx, emit=False)
        self.statusBar().showMessage("Metal artifact reduction: " + ("ON" if dicomio.MAR["enabled"] else "off"), 4000)

    def set_interp(self, k):
        Viewport.INTERP = k
        self.settings.setValue("interp", k)
        for vp in self.findChildren(Viewport):
            vp._rc = None
            vp.update()

    def on_scan_status(self, text):
        dlg = getattr(self, "scan_dlg", None)
        if dlg is not None:
            dlg.setLabelText(text)

    def on_need_password(self, name, attempt):
        wk = self.worker
        label = "Enter the password for '%s':" % name
        if attempt:
            label = "Wrong password. " + label
        pw, ok = QtWidgets.QInputDialog.getText(self, APP_NAME, label, QtWidgets.QLineEdit.EchoMode.Password)
        wk.give_password(pw if ok and pw else None)

    def on_scan_warnings(self, msgs):
        self._scan_warnings = list(msgs)

    def on_scan_progress(self, i, n):
        dlg = getattr(self, "scan_dlg", None)
        if dlg is not None:
            dlg.setMaximum(max(n, 1))
            dlg.setValue(i)

    def on_scanned(self, found):
        self._extracted_dirs = getattr(self, "_extracted_dirs", []) + list(getattr(self.worker, "extracted", []))
        if getattr(self, "scan_dlg", None) is not None:
            try:
                self.scan_dlg.canceled.disconnect()      # closing would otherwise emit "canceled" and stop the thumbnails
            except Exception:
                pass
            self.scan_dlg.close()
            self.scan_dlg = None
        warn = getattr(self, "_scan_warnings", [])
        self._scan_warnings = []
        try:                                       # a small log to send if something goes wrong
            lp = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "IraqiVue", "scan.log")
            os.makedirs(os.path.dirname(lp), exist_ok=True)
            with open(lp, "a", encoding="utf-8") as lf:
                lf.write("%s  paths=%s  series=%d  %s  warnings=%s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"),
                         [str(p)[:80] for p in getattr(self.worker, "paths", [])][:3], len(found), dict(dicomio.LAST_SCAN), warn[:3]))
        except Exception:
            pass
        if not found:
            st = dicomio.LAST_SCAN
            detail = ("\n\nFiles seen: %(files)d\nNot DICOM (skipped): %(not_dicom)d\nUnreadable: %(unreadable)d\n"
                      "DICOM without an image (DICOMDIR, reports...): %(no_image)d" % st) if st else ""
            if st and st.get("errors"):
                detail += "\n\n" + "\n".join(st["errors"])
            QtWidgets.QMessageBox.warning(self, APP_NAME, "No DICOM images were found." + detail + ("\n\n" + "\n".join(warn[:8]) if warn else ""))
            return
        if warn:
            QtWidgets.QMessageBox.information(self, APP_NAME, "Some archives could not be opened:\n\n" + "\n".join(warn[:8]))
        new = []
        for s in found:
            old = self.series.get(s.uid)
            if old:  # same series loaded again: merge new files
                have = {(r["path"], r["frame"]) for r in old.items}
                old.items += [r for r in s.items if (r["path"], r["frame"]) not in have]
                old.finish()
                self.stacks.pop(s.uid, None)
            else:
                self.series[s.uid] = s
                new.append(s)
        self.rebuild_tree()
        self.seriesdock.show()
        st = dicomio.LAST_SCAN
        if st:
            self.statusBar().showMessage("%d series, %d images found (%d files checked)" % (len(found), st.get("images", 0), st.get("files", 0)), 8000)
        pending, filled = list(new), False
        for vp in self.visible_vps():
            if vp.stack is None and pending:
                self.load_series_into(vp, pending.pop(0).uid, activate=False)
                filled = True
        if not filled and new:
            self.load_series_into(self.active, new[0].uid)

    def on_thumb(self, uid, arr, rgb):
        h, w = arr.shape[:2]
        fmt = QtGui.QImage.Format.Format_RGB888 if rgb else QtGui.QImage.Format.Format_Grayscale8
        img = QtGui.QImage(arr.data, w, h, (3 if rgb else 1) * w, fmt).copy()
        self.thumbs[uid] = QtGui.QPixmap.fromImage(img)
        it = self.sitems.get(uid)
        if it is not None:
            it.setIcon(0, QtGui.QIcon(self.thumbs[uid]))

    def rebuild_tree(self):
        self.tree.clear()
        self.sitems = {}
        pats, studies = {}, {}
        for s in sorted(self.series.values(), key=lambda s: (s.patient, s.study[1], s.study[2], s.number)):
            if s.patient not in pats:
                pats[s.patient] = QtWidgets.QTreeWidgetItem(self.tree, ["%s  (%s)" % (s.patient[0].replace("^", " "), s.patient[1])])
            sk = (s.patient, s.study[2])
            if sk not in studies:
                studies[sk] = QtWidgets.QTreeWidgetItem(pats[s.patient], ["%s  %s" % (s.study[1], s.study[0])])
            it = QtWidgets.QTreeWidgetItem(studies[sk], ["%s  %s  [%d]" % (s.modality, s.desc or "series %d" % s.number, len(s.items))])
            it.setData(0, Qt.ItemDataRole.UserRole, s.uid)
            it.setToolTip(0, "Drag into a viewport, or double-click to load into the active one")
            if s.uid in self.thumbs:
                it.setIcon(0, QtGui.QIcon(self.thumbs[s.uid]))
            self.sitems[s.uid] = it
        self.tree.expandAll()

    def on_tree_activate(self, item, _col=0):
        uid = item.data(0, Qt.ItemDataRole.UserRole)
        if uid:
            self.load_series_into(self.active, uid)

    def get_stack(self, uid):
        if uid not in self.stacks:
            self.stacks[uid] = dicomio.SeriesStack(self.series[uid])
        return self.stacks[uid]

    def load_series_into(self, vp, uid, activate=True):
        if uid not in self.series:
            return
        vp.set_stack(self.get_stack(uid))
        if activate:
            self.set_active(vp)

    # ------------------------------------------------ synchronization
    def on_slice(self, vp, i):
        if vp is self.active and self.tagdock.isVisible():
            self.fill_tags()
        if self._sync_guard or not self.act_sync.isChecked() or not isinstance(vp.stack, dicomio.SeriesStack):
            return
        pos = vp.stack.position(i)
        if pos is None:
            return
        self._sync_guard = True
        for o in self.visible_vps():
            if o is vp or not isinstance(o.stack, dicomio.SeriesStack):
                continue
            sign = dicomio.same_space(vp.stack, o.stack)
            if sign:
                j = o.stack.nearest(pos * sign)
                if j is not None and j != o.idx:
                    o.show_slice(j, emit=False)
        self._sync_guard = False

    def on_view(self, vp):
        if self._link_guard or not self.act_link.isChecked():
            return
        self._link_guard = True
        for o in self.visible_vps():
            if o is vp or o.stack is None:
                continue
            if o.info and vp.info and o.info["kind"] == vp.info["kind"] == "gray" and \
                    o.info.get("modality") == vp.info.get("modality"):
                o.center, o.width_, o.invert = vp.center, vp.width_, vp.invert
                o.refresh_image()
            o.fit, o.zoom, o.pan = vp.fit, vp.zoom, QPointF(vp.pan)
            o.rot, o.flipx, o.flipy = vp.rot, vp.flipx, vp.flipy
            o.update()
        self._link_guard = False

    # ------------------------------------------------ go to / verify
    def goto_slice(self):
        vp = self.active
        if vp is None or vp.stack is None or vp.stack.n < 1:
            return
        n, ok = QtWidgets.QInputDialog.getInt(self, "Go to image", "Image number (1 - %d):" % vp.stack.n, vp.idx + 1, 1, vp.stack.n)
        if ok:
            vp.show_slice(n - 1)

    def verify_image(self):
        vp = self.active
        if vp is None or vp.info is None:
            QtWidgets.QMessageBox.information(self, APP_NAME, "There is no image in the active viewport.")
            return
        ds = None
        if vp.info.get("path"):
            try:
                ds = dicomio.read_header(vp.info["path"])
            except Exception:
                ds = None
        series = vp.stack.series if isinstance(vp.stack, dicomio.SeriesStack) else None
        text = verify.format_text(verify.build_report(ds, vp.info, series, vp.idx))
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle("Verify image - DICOM report")
        dlg.resize(760, 680)
        lay = QtWidgets.QVBoxLayout(dlg)
        ed = QtWidgets.QPlainTextEdit()
        ed.setReadOnly(True)
        ed.setFont(QtGui.QFont("Consolas", 9))
        ed.setPlainText(text)
        lay.addWidget(ed)
        row = QtWidgets.QHBoxLayout()
        bc, bs, bx = QtWidgets.QPushButton("Copy"), QtWidgets.QPushButton("Save as text..."), QtWidgets.QPushButton("Close")
        bc.clicked.connect(lambda: QtWidgets.QApplication.clipboard().setText(text))

        def save():
            f, _ = QtWidgets.QFileDialog.getSaveFileName(dlg, "Save report", "dicom_report.txt", "Text (*.txt)")
            if f:
                with open(f, "w", encoding="utf-8") as fh:
                    fh.write(text)
        bs.clicked.connect(save)
        bx.clicked.connect(dlg.accept)
        row.addStretch(1)
        for b in (bc, bs, bx):
            row.addWidget(b)
        lay.addLayout(row)
        dlg.exec()

    # ------------------------------------------------ cine
    def toggle_cine(self):
        if self.act_cine.isChecked():
            self.timer.start(1000 // self.fps.value())
        else:
            self.timer.stop()

    def cine_step(self):
        vp = self.active
        if vp and vp.stack and vp.stack.n > 1:
            vp.show_slice((vp.idx + 1) % vp.stack.n)

    # ------------------------------------------------ tag viewer
    def fill_tags(self):
        self.tags.clear()
        vp = self.active
        if not vp or not vp.info or not vp.info.get("path"):
            return
        try:
            ds = dicomio.read_header(vp.info["path"])
        except Exception:
            return

        def add(parent, dset):
            for el in dset:
                val = "" if el.VR == "SQ" else str(el.value)
                if len(val) > 160:
                    val = val[:160] + "..."
                it = QtWidgets.QTreeWidgetItem(parent, [str(el.tag), el.VR, el.name, val])
                if el.VR == "SQ":
                    for k, sub in enumerate(el.value):
                        add(QtWidgets.QTreeWidgetItem(it, ["Item %d" % (k + 1), "", "", ""]), sub)

        add(self.tags, ds)
        for c in range(3):
            self.tags.resizeColumnToContents(c)
        self.filter_tags(self.search.text())

    def filter_tags(self, text):
        text = text.lower()

        def walk(it):
            hit = not text or any(text in it.text(c).lower() for c in range(4))
            for i in range(it.childCount()):
                hit = walk(it.child(i)) or hit
            it.setHidden(not hit)
            return hit

        for i in range(self.tags.topLevelItemCount()):
            walk(self.tags.topLevelItem(i))

    # ------------------------------------------------ export
    def export_view(self):
        vp = self.active
        if vp.qimg is None:
            return
        f, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save view", "view.png", "PNG (*.png);;JPEG (*.jpg)")
        if f:
            vp.grab().save(f)

    def copy_view(self):
        if self.active.qimg is not None:
            QtWidgets.QApplication.clipboard().setPixmap(self.active.grab())

    def export_series(self, kind):
        vp = self.active
        if not vp.stack or vp.qimg is None:
            return
        try:
            from PIL import Image
        except ImportError:
            QtWidgets.QMessageBox.warning(self, APP_NAME, "Pillow is not installed.")
            return
        if kind == "gif":
            target, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save GIF", "series.gif", "GIF (*.gif)")
        else:
            target = QtWidgets.QFileDialog.getExistingDirectory(self, "Choose output folder")
        if not target:
            return
        n = vp.stack.n
        dlg = QtWidgets.QProgressDialog("Exporting...", "Cancel", 0, n, self)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        frames = []
        for i in range(n):
            dlg.setValue(i)
            if dlg.wasCanceled():
                return
            info = vp.stack.get(i)
            arr = imaging.window_to_u8(info["data"], vp.center, vp.width_, vp.invert ^ info.get("mono1", False)) \
                if info["kind"] == "gray" else imaging.apply_wb(info["data"], Viewport.WB)
            im = Image.fromarray(arr)
            if kind == "gif":
                im.thumbnail((512, 512))
                frames.append(im)
            else:
                im.save(os.path.join(target, "image_%04d.png" % (i + 1)))
        dlg.setValue(n)
        if kind == "gif" and frames:
            frames[0].save(target, save_all=True, append_images=frames[1:],
                           duration=int(1000 / self.fps.value()), loop=0)
        self.statusBar().showMessage("Export finished.", 5000)

    def export_mp4(self):
        vp = self.active
        if not vp or not vp.stack or vp.info is None:
            QtWidgets.QMessageBox.information(self, APP_NAME, "Open a series first, then choose Export MP4.")
            return
        st, c, w, inv = vp.stack, vp.center, vp.width_, vp.invert
        name = safe_name(getattr(st, "title", "") or "series")
        job = dict(name=name, n=st.n, spacing=vp.info.get("spacing"),
                   get_frame=lambda i: render_u8(st.get(i), c, w, inv))
        run_mp4_export(self, [job], name, self.fps.value())

    def anonymize(self):
        vp = self.active
        if not isinstance(vp.stack, dicomio.SeriesStack):
            return
        ok = QtWidgets.QMessageBox.question(
            self, "Anonymize", "Write an anonymized copy of this series?\n\nNames, IDs, dates, UIDs and private tags "
            "are replaced/removed. Text burned into the pixels is NOT removed - check images before sharing.")
        if ok != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        out = QtWidgets.QFileDialog.getExistingDirectory(self, "Output folder")
        if not out:
            return
        paths = list(dict.fromkeys(r["path"] for r in vp.stack.series.items))
        dlg = QtWidgets.QProgressDialog("Anonymizing...", "Cancel", 0, len(paths), self)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)

        def prog(i, n):
            dlg.setValue(i)
            QtWidgets.QApplication.processEvents()
            return not dlg.wasCanceled()

        try:
            n = dicomio.anonymize_files(paths, out, prog)
        except Exception as e:
            QtWidgets.QMessageBox.critical(self, APP_NAME, "Failed: %s" % e)
            return
        dlg.close()
        QtWidgets.QMessageBox.information(self, APP_NAME, "%d file(s) written to\n%s" % (n, out))

    # ------------------------------------------------ MPR
    def _active_series(self):
        """Series shown in the active viewport (also while it shows a coronal / sagittal reformat of it)."""
        vp = self.active
        if vp is not None and isinstance(vp.stack, dicomio.SeriesStack):
            return vp.stack.series
        if vp is not None and isinstance(vp.stack, dicomio.MprStack) and getattr(vp, "src_uid", None) in self.series:
            return self.series[vp.src_uid]
        return None

    def show_plane(self, plane):
        """RadiAnt style: show the Coronal / Sagittal / Axial plane of the active series in the active viewport."""
        vp = self.active
        s = self._active_series()
        if vp is None or s is None:
            QtWidgets.QMessageBox.information(self, APP_NAME, "Load a CT/MR series in the active viewport first.")
            self.sync_plane_checks()
            return
        if plane == "axial":
            if isinstance(vp.stack, dicomio.MprStack):
                self.load_series_into(vp, s.uid)
            self.sync_plane_checks()
            return
        vol, _ = self._build_volume(s, "MPR")
        if vol is None:
            self.sync_plane_checks()
            return
        st = dicomio.MprStack(vol, plane, s.header)
        vp.src_uid = s.uid
        vp.set_stack(st)
        vp.setFocus()
        self.sync_plane_checks()

    def sync_plane_checks(self):
        vp = self.active
        cur = "axial"
        if vp is not None and isinstance(vp.stack, dicomio.MprStack):
            cur = vp.stack.plane
        for p, a in self.plane_actions.items():
            a.setChecked(p == cur and vp is not None and vp.stack is not None)

    def _build_active_volume(self, why):
        s = self._active_series()
        if s is None:
            QtWidgets.QMessageBox.information(self, APP_NAME, "Load a CT/MR series in the active viewport first.")
            return None, None
        return self._build_volume(s, why)

    def _build_volume(self, s, why):
        c = getattr(self, "_vol_cache", None)          # the last volume is kept, so switching planes / opening MPR is instant
        if c is not None and c[0] == s.uid and c[1] == len(s.items):
            return c[2], s
        dlg = QtWidgets.QProgressDialog("Building 3D volume...", "Cancel", 0, len(s.items), self)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(0)

        def prog(i, n):
            dlg.setValue(i)
            QtWidgets.QApplication.processEvents()
            return not dlg.wasCanceled()

        try:
            vol = dicomio.build_volume_from_series(s, prog)
        except Exception as e:
            dlg.close()
            QtWidgets.QMessageBox.warning(self, why + " not possible", str(e))
            return None, None
        dlg.close()
        if vol is not None:
            self._vol_cache = (s.uid, len(s.items), vol)
        return vol, s

    def open_mpr(self):
        vol, s = self._build_active_volume("MPR")
        if vol is None:
            return
        try:
            w = MprWindow(self, vol, s.header, s.desc or s.modality)
        except Exception as e:
            QtWidgets.QMessageBox.critical(self, "MPR error", "Could not open the MPR window:\n%s" % e)
            return
        self.mprs.append(w)
        # the window deletes itself on close: drop our reference WITHOUT calling any Qt method on it
        w.destroyed.connect(lambda *_, ref=w: self.forget_mpr(ref))
        w.show()
        w.raise_()
        w.activateWindow()

    def open_3d(self):
        vol, s = self._build_active_volume("3D rendering")
        if vol is None:
            return
        self.show_3d(vol, s.desc or s.modality)

    def show_3d(self, vol, title):
        try:
            w = view3d.Volume3DWindow(self, vol, title)
        except Exception as e:
            QtWidgets.QMessageBox.critical(self, "3D error", "Could not open the 3D window:\n%s" % e)
            return
        self.mprs.append(w)
        w.destroyed.connect(lambda *_, ref=w: self.forget_mpr(ref))
        w.show()
        w.raise_()
        w.activateWindow()

    def forget_mpr(self, ref):
        self.mprs = [m for m in self.mprs if m is not ref]

    # ------------------------------------------------ help
    def show_help(self):
        QtWidgets.QMessageBox.information(self, "Mouse & keyboard", (
            "Left button: active tool (toolbar)\nRight button: window/level\nMiddle button: pan\n"
            "Wheel: scroll   Ctrl+wheel: zoom (at cursor)\n\n"
            "Up/Down/PgUp/PgDn/Home/End: scroll\nSpace: cine   I: invert   R: reset   F: fit\n"
            "[ ]: rotate   H/V: flip   A: auto W/L   Ctrl+1..7: presets\nO: overlay   T: tags   M: MPR   F11: full screen\n\n"
            "Measurements: Length (drag), Angle (3 clicks), Ellipse/Rectangle ROI (drag),\n"
            "Pixel probe, Text. Use Select/Move to pick one; Delete removes it.\n"
            "Drag a series from the left panel into any viewport."))

    def show_about(self):
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle("About " + APP_NAME)
        pm = QtGui.QPixmap(resource_path("icon.png"))
        if not pm.isNull():
            box.setIconPixmap(pm.scaled(120, 120, Qt.AspectRatioMode.KeepAspectRatio,
                                        Qt.TransformationMode.SmoothTransformation))
        box.setTextFormat(Qt.TextFormat.RichText)
        box.setText("<h2 style='margin-bottom:0'>%s</h2>"
                    "<p style='color:%s'>%s &nbsp;&bull;&nbsp; Version %s</p>"
                    "<p style='font-size:11pt'><b>Developed by: Dr.Mohammad Fouad</b></p>"
                    "<p>Built with PySide6, pydicom, pynetdicom and ffmpeg.</p>" % (APP_NAME, theme.C["muted"], APP_TAGLINE, APP_VERSION))
        box.exec()

    def pacs_cleanup(self):
        """Stop the receiver; delete downloaded images if the user asked for that (privacy)."""
        try:
            d = getattr(self, "pacs_dlg", None)
            if d is not None:
                d.stop_receiver()
            if pacs.Config()["delete_on_exit"]:
                import shutil
                shutil.rmtree(pacs.cache_dir(), ignore_errors=True)
        except Exception:
            pass

    def closeEvent(self, e):
        if self.worker and self.worker.isRunning():
            self.worker.cancel = True
            self.worker.wait(2000)
        self.pacs_cleanup()
        archives.cleanup(getattr(self, "_extracted_dirs", []))
        super().closeEvent(e)


def apply_theme(app):
    app.setStyle("Fusion")
    pal = QtGui.QPalette()
    R = QtGui.QPalette.ColorRole
    for role, key in ((R.Window, "bg1"), (R.WindowText, "text"), (R.Base, "bg0"), (R.AlternateBase, "bg2"),
                      (R.Text, "text"), (R.Button, "bg3"), (R.ButtonText, "text"), (R.ToolTipBase, "bg2"),
                      (R.ToolTipText, "text"), (R.Highlight, "accent"), (R.HighlightedText, "accent_text"),
                      (R.PlaceholderText, "muted")):
        pal.setColor(role, QtGui.QColor(theme.C[key]))
    app.setPalette(pal)
    app.setStyleSheet(theme.build_stylesheet())


def make_splash():
    W, H = 440, 310
    pm = QtGui.QPixmap(W, H)
    pm.fill(QtGui.QColor(theme.C["bg1"]))
    p = QtGui.QPainter(pm)
    p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform, True)
    p.setPen(QtGui.QPen(QtGui.QColor(theme.C["line2"]), 2))
    p.drawRect(1, 1, W - 2, H - 2)
    logo = logo_pixmap()
    if not logo.isNull():
        logo = logo.scaled(132, 132, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        p.drawPixmap((W - logo.width()) // 2, 26, logo)
    p.setPen(QtGui.QColor(theme.C["text"]))
    p.setFont(QtGui.QFont("Segoe UI", 18, QtGui.QFont.Weight.DemiBold))
    p.drawText(QRectF(0, 172, W, 36), F.AlignCenter, APP_NAME)
    p.setPen(QtGui.QColor(theme.C["muted"]))
    p.setFont(QtGui.QFont("Segoe UI", 11))
    p.drawText(QRectF(0, 206, W, 22), F.AlignCenter, APP_TAGLINE)
    p.setPen(QtGui.QColor(theme.C["accent"]))
    p.setFont(QtGui.QFont("Segoe UI", 10))
    p.drawText(QRectF(0, 232, W, 22), F.AlignCenter, "Developed by Dr.Mohammad Fouad")
    p.setPen(QtGui.QColor(theme.C["muted"]))
    p.setFont(QtGui.QFont("Segoe UI", 9))
    p.drawText(QRectF(0, 262, W, 22), F.AlignCenter, "Loading...")
    p.end()
    return pm


_shown_errors = set()


def install_error_handler():
    """A windowed .exe has no console: make unexpected errors visible (dialog + log file) instead of silent."""
    def hook(etype, value, tb):
        text = "".join(traceback.format_exception(etype, value, tb))
        path = os.path.join(tempfile.gettempdir(), "IraqiVue_error.log")
        try:
            with open(path, "a", encoding="utf-8") as f:
                f.write(text + "\n")
        except Exception:
            pass
        try:
            sys.__excepthook__(etype, value, tb)
        except Exception:
            pass
        if QtWidgets.QApplication.instance() is None or text in _shown_errors or len(_shown_errors) >= 3:
            return
        _shown_errors.add(text)
        short = "".join(traceback.format_exception_only(etype, value)).strip()
        QtCore.QTimer.singleShot(0, lambda: QtWidgets.QMessageBox.critical(
            None, APP_NAME, "An unexpected error occurred:\n\n%s\n\nDetails were saved to:\n%s" % (short, path)))

    sys.excepthook = hook


def main():
    if sys.platform == "win32":  # own taskbar identity so our icon is shown (not python's)
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("DrMohammadFouad.IraqiVue")
        except Exception:
            pass
    app = QtWidgets.QApplication(sys.argv)
    archives.purge_old()
    install_error_handler()
    app.setWindowIcon(app_icon())
    apply_theme(app)
    splash = None
    try:
        splash = QtWidgets.QSplashScreen(make_splash())
        splash.show()
        app.processEvents()
    except Exception:
        splash = None
    w = MainWindow()
    w.setWindowIcon(app_icon())
    w.show()
    if splash is not None:
        splash.finish(w)
    args = [a for a in sys.argv[1:] if os.path.exists(a)]
    if args:
        QtCore.QTimer.singleShot(200, lambda: w.load(args))
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
