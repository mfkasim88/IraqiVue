"""3D rendering window (volume rendering / MIP / MinIP / shaded surface). Rendering happens in a background thread."""
import threading

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt, Signal

import render3d
import theme

BACKGROUNDS = (("Black", (0, 0, 0)), ("Dark blue-grey", (14, 20, 30)), ("Grey", (110, 110, 118)), ("White", (255, 255, 255)))
MODES = (("Volume rendering", "vr"), ("Shaded surface", "surface"), ("MIP (brightest)", "mip"), ("MinIP (darkest)", "minip"))


class RenderThread(QtCore.QThread):
    prepared = Signal(object)          # None or error text
    ready = Signal(int, object, bool)  # seq, uint8 array, final

    def __init__(self, vol):
        super().__init__()
        self.vol = vol
        self.r = None
        self._cv = threading.Condition()
        self._job = None
        self._stop = False

    def request(self, job):
        with self._cv:
            self._job = job
            self._cv.notify()

    def stop(self):
        with self._cv:
            self._stop = True
            self._cv.notify()

    def run(self):
        try:
            self.r = render3d.Renderer3D(self.vol, progress=lambda i, n: not self._stop)
            self.prepared.emit(None)
        except InterruptedError:
            return
        except Exception as e:
            self.prepared.emit("%s: %s" % (type(e).__name__, e))
            return
        while True:
            with self._cv:
                while self._job is None and not self._stop:
                    self._cv.wait()
                if self._stop:
                    return
                job, self._job = self._job, None
            try:
                arr = self.r.render(**job["args"])
                self.ready.emit(job["seq"], arr, job["final"])
            except Exception:
                pass


class Canvas(QtWidgets.QWidget):
    rotated = Signal(float, float)
    zoomed = Signal(float)
    adjusted = Signal(float, float)
    reset = Signal()

    def __init__(self):
        super().__init__()
        self.setMinimumSize(320, 320)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.img = None
        self.qimg = None
        self.text = "Preparing 3D data..."
        self.bg = QtGui.QColor(0, 0, 0)
        self._last = None
        self._btn = None

    def set_image(self, arr):
        self.img = np.ascontiguousarray(arr)
        h, w = self.img.shape[:2]
        self.qimg = QtGui.QImage(self.img.data, w, h, 3 * w, QtGui.QImage.Format.Format_RGB888)
        self.update()

    def paintEvent(self, ev):
        p = QtGui.QPainter(self)
        p.fillRect(self.rect(), self.bg)
        if self.qimg is None:
            p.setPen(QtGui.QColor(theme.C["muted"]))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.text)
            return
        side = min(self.width(), self.height())
        r = QtCore.QRectF((self.width() - side) / 2.0, (self.height() - side) / 2.0, side, side)
        p.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform, True)
        p.drawImage(r, self.qimg)

    def mousePressEvent(self, e):
        self._last, self._btn = e.position(), e.button()
        self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseReleaseEvent(self, e):
        self._last = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def mouseMoveEvent(self, e):
        if self._last is None:
            return
        d = e.position() - self._last
        self._last = e.position()
        if self._btn == Qt.MouseButton.LeftButton:
            self.rotated.emit(d.x() * 0.45, d.y() * 0.45)
        else:
            self.adjusted.emit(d.x(), d.y())

    def wheelEvent(self, e):
        self.zoomed.emit(1.12 if e.angleDelta().y() > 0 else 1 / 1.12)

    def mouseDoubleClickEvent(self, e):
        self.reset.emit()


class Volume3DWindow(QtWidgets.QMainWindow):
    def __init__(self, parent, vol, title):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("3D rendering - " + title)
        self.resize(1100, 760)
        self.vol = vol
        self.is_ct = getattr(vol, "modality", "") == "CT"
        self.V = render3d.view_basis("anterior")
        self.zoom = 1.0
        self.seq = 0
        self.ready_ = False
        self.thread_ = RenderThread(vol)
        self.thread_.prepared.connect(self.on_prepared, Qt.ConnectionType.QueuedConnection)
        self.thread_.ready.connect(self.on_ready, Qt.ConnectionType.QueuedConnection)
        self.canvas = Canvas()
        self.canvas.rotated.connect(self.on_rotate)
        self.canvas.zoomed.connect(self.on_zoom)
        self.canvas.adjusted.connect(self.on_adjust)
        self.canvas.reset.connect(self.reset_view)
        self.setCentralWidget(self.canvas)
        self.final_timer = QtCore.QTimer(self)
        self.final_timer.setSingleShot(True)
        self.final_timer.setInterval(220)
        self.final_timer.timeout.connect(lambda: self.render(final=True))
        self.spin = QtCore.QTimer(self)
        self.spin.setInterval(60)
        self.spin.timeout.connect(self.on_spin)
        self.build_panel()
        self.statusBar().showMessage("Drag: rotate   Wheel: zoom   Right-drag: level / opacity   Double-click: reset")
        self.thread_.start()

    # ------------------------------------------------ panel
    def build_panel(self):
        dock = QtWidgets.QDockWidget("3D controls", self)
        dock.setFeatures(QtWidgets.QDockWidget.DockWidgetFeature.NoDockWidgetFeatures)
        w = QtWidgets.QWidget()
        f = QtWidgets.QFormLayout(w)
        f.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        self.cb_mode = QtWidgets.QComboBox()
        for t, k in MODES:
            self.cb_mode.addItem(t, k)
        self.cb_mode.currentIndexChanged.connect(self.on_mode)
        f.addRow("Mode", self.cb_mode)
        self.cb_preset = QtWidgets.QComboBox()
        self.cb_preset.addItems(render3d.presets(self.is_ct))
        self.cb_preset.currentIndexChanged.connect(lambda *_: self.schedule())
        f.addRow("Preset", self.cb_preset)
        lim = 1000 if self.is_ct else 100

        def slider(lo, hi, val):
            s = QtWidgets.QSlider(Qt.Orientation.Horizontal)
            s.setRange(lo, hi)
            s.setValue(val)
            s.valueChanged.connect(lambda *_: self.schedule())
            return s
        self.s_shift = slider(-lim, lim, 0)
        self.s_opac = slider(10, 300, 100)
        self.s_bright = slider(30, 250, 100)
        self.s_clip = slider(0, 90, 0)
        self.s_thr = slider(-lim if self.is_ct else 0, 3000 if self.is_ct else 100, 250 if self.is_ct else 35)
        f.addRow("Level (shift)" if self.is_ct else "Level", self.s_shift)
        f.addRow("Opacity / contrast", self.s_opac)
        f.addRow("Brightness", self.s_bright)
        f.addRow("Cut front %", self.s_clip)
        f.addRow("Surface threshold", self.s_thr)
        self.cb_quality = QtWidgets.QComboBox()
        for t, v in (("Normal", 1.0), ("High", 0.6), ("Fast", 1.8)):
            self.cb_quality.addItem(t, v)
        self.cb_quality.currentIndexChanged.connect(lambda *_: self.schedule())
        f.addRow("Quality", self.cb_quality)
        self.cb_bg = QtWidgets.QComboBox()
        for t, c in BACKGROUNDS:
            self.cb_bg.addItem(t, c)
        self.cb_bg.currentIndexChanged.connect(self.on_bg)
        f.addRow("Background", self.cb_bg)
        grid = QtWidgets.QGridLayout()
        for i, n in enumerate(("Anterior", "Posterior", "Left", "Right", "Superior", "Inferior")):
            b = QtWidgets.QPushButton(n)
            b.clicked.connect(lambda _=False, k=n.lower(): self.set_orientation(k))
            grid.addWidget(b, i // 3, i % 3)
        f.addRow(grid)
        self.chk_spin = QtWidgets.QCheckBox("Auto-rotate")
        self.chk_spin.toggled.connect(lambda on: self.spin.start() if on else self.spin.stop())
        f.addRow(self.chk_spin)
        b1 = QtWidgets.QPushButton("Save image (PNG)...")
        b1.clicked.connect(self.save_png)
        b2 = QtWidgets.QPushButton("Export rotation video (MP4)...")
        b2.clicked.connect(self.save_mp4)
        b3 = QtWidgets.QPushButton("Reset view")
        b3.clicked.connect(self.reset_view)
        for b in (b1, b2, b3):
            f.addRow(b)
        w.setMinimumWidth(270)
        dock.setWidget(w)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
        self.on_mode()

    def on_mode(self, *_):
        m = self.cb_mode.currentData()
        self.cb_preset.setEnabled(m == "vr")
        self.s_thr.setEnabled(m == "surface")
        self.s_clip.setEnabled(True)
        self.schedule()

    def on_bg(self, *_):
        c = self.cb_bg.currentData()
        self.canvas.bg = QtGui.QColor(*c)
        self.schedule()

    # ------------------------------------------------ interaction
    def on_rotate(self, dx, dy):
        self.V = render3d.rotate_view(self.V, dx, dy)
        self.schedule()

    def on_spin(self):
        self.V = render3d.rotate_view(self.V, 4.0, 0.0)
        self.schedule()

    def on_zoom(self, r):
        self.zoom = max(0.3, min(8.0, self.zoom * r))
        self.schedule()

    def on_adjust(self, dx, dy):
        self.s_shift.setValue(self.s_shift.value() + int(dx * (self.s_shift.maximum() / 300.0)))
        self.s_opac.setValue(self.s_opac.value() - int(dy))

    def set_orientation(self, name):
        self.V = render3d.view_basis(name)
        self.schedule()

    def reset_view(self):
        self.V, self.zoom = render3d.view_basis("anterior"), 1.0
        for s, v in ((self.s_shift, 0), (self.s_opac, 100), (self.s_bright, 100), (self.s_clip, 0)):
            s.blockSignals(True)
            s.setValue(v)
            s.blockSignals(False)
        self.schedule()

    # ------------------------------------------------ rendering
    def on_prepared(self, err):
        if err:
            self.canvas.text = "3D data could not be prepared:\n" + err
            self.canvas.update()
            return
        self.ready_ = True
        r = self.thread_.r
        if not self.is_ct:       # threshold slider as % of the data range
            pass
        self.render(final=False)
        self.final_timer.start()

    def schedule(self):
        if not self.ready_:
            return
        self.render(final=False)
        self.final_timer.start()

    def _args(self, size, step, jitter):
        r = self.thread_.r
        mode = self.cb_mode.currentData()
        shift = float(self.s_shift.value())
        opac = self.s_opac.value() / 100.0
        name = self.cb_preset.currentText()
        thr = None
        if not self.is_ct:
            shift = shift / 100.0 * (r.hi - r.lo)
        rgb = alpha = None
        if mode == "vr":
            pts = (render3d.CT_PRESETS if self.is_ct else render3d.GENERIC_PRESETS)[name]
            rgb, alpha = render3d.build_lut(pts, r.lo, r.hi, shift, opac, step, relative=not self.is_ct)
        if mode == "surface":
            t = float(self.s_thr.value())
            hu = t if self.is_ct else r.lo + t / 100.0 * (r.hi - r.lo)
            thr = int(np.clip((hu - r.lo) / (r.hi - r.lo) * (render3d.NB - 1), 1, render3d.NB - 1))
        c, w = r.default_window
        win = (c + shift, w / max(opac, 0.05))
        return dict(V=self.V, mode=mode, size=size, zoom=self.zoom, step=step, clip=self.s_clip.value() / 100.0,
                    rgb_lut=rgb, alpha_lut=alpha, window=win, threshold_bin=thr, background=self.cb_bg.currentData(),
                    jitter=jitter, brightness=self.s_bright.value() / 100.0)

    def render(self, final):
        if not self.ready_:
            return
        q = float(self.cb_quality.currentData())
        side = max(200, min(self.canvas.width(), self.canvas.height()))
        if final:
            size, step, jit = int(min(640, side * (1.0 if q <= 1.0 else 0.8))), q, True
        else:
            size, step, jit = 120, max(2.0, q * 2.0), False
        self.seq += 1
        self.thread_.request({"seq": self.seq, "final": final, "args": self._args(size, step, jit)})

    def on_ready(self, seq, arr, final):
        if seq != self.seq and not final:
            return
        if final and seq != self.seq:
            return
        self.canvas.set_image(arr)

    # ------------------------------------------------ export
    def current_frame(self, size=640):
        return self.thread_.r.render(**self._args(size, float(self.cb_quality.currentData()), True))

    def save_png(self):
        if not self.ready_:
            return
        f, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save 3D image", "3d_view.png", "PNG image (*.png)")
        if not f:
            return
        a = np.ascontiguousarray(self.current_frame(900))
        h, w = a.shape[:2]
        QtGui.QImage(a.data, w, h, 3 * w, QtGui.QImage.Format.Format_RGB888).save(f, "PNG")
        self.statusBar().showMessage("Saved " + f)

    def save_mp4(self):
        if not self.ready_:
            return
        import videoexport
        f, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Export rotation video", "3d_rotation.mp4", "MP4 video (*.mp4)")
        if not f:
            return
        n = 72
        V0 = self.V.copy()
        prog = QtWidgets.QProgressDialog("Rendering rotation video...", "Cancel", 0, n, self)
        prog.setWindowModality(Qt.WindowModality.WindowModal)
        prog.setMinimumDuration(0)

        def frame(i):
            V = render3d.orthonormalize(render3d.rot_axis((0, 1, 0), 360.0 * i / n) @ V0)
            a = self.thread_.r.render(**dict(self._args(480, float(self.cb_quality.currentData()), True), V=V))
            return a

        def progress(i, total):
            prog.setMaximum(total)
            prog.setValue(i)
            QtWidgets.QApplication.processEvents()
            return not prog.wasCanceled()
        try:
            videoexport.write_mp4(f, n, frame, fps=24, quality="High", progress=progress)
            self.statusBar().showMessage("Saved " + f)
        except videoexport.ExportCancelled:
            pass
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, "Export failed", str(e))
        finally:
            prog.close()

    def closeEvent(self, e):
        self.spin.stop()
        self.final_timer.stop()
        self.thread_.stop()
        self.thread_.wait(3000)
        super().closeEvent(e)
