"""Qt renderer for icon_specs.ICONS (crisp at any DPI, two colours: normal / checked)."""
from PySide6 import QtCore, QtGui
from PySide6.QtCore import Qt, QPointF, QRectF

from icon_specs import ICONS

NORMAL, ACTIVE = "#b4c0d0", "#19c8ff"


def _draw(p, prim, filled_color):
    kind = prim[0]
    if kind == "dash":
        pen = QtGui.QPen(p.pen())
        pen.setStyle(Qt.PenStyle.DashLine)
        pen.setDashPattern([2.4, 2.0])
        p.save()
        p.setPen(pen)
        _draw(p, prim[1], filled_color)
        p.restore()
        return
    if kind == "line":
        p.drawLine(QPointF(prim[1], prim[2]), QPointF(prim[3], prim[4]))
    elif kind in ("poly",):
        pts = [QPointF(x, y) for x, y in prim[1]]
        p.setBrush(QtGui.QBrush(filled_color) if prim[3] else Qt.BrushStyle.NoBrush)
        (p.drawPolygon if prim[2] else p.drawPolyline)(pts)
        p.setBrush(Qt.BrushStyle.NoBrush)
    elif kind == "circle":
        p.setBrush(QtGui.QBrush(filled_color) if prim[4] else Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(prim[1], prim[2]), prim[3], prim[3])
        p.setBrush(Qt.BrushStyle.NoBrush)
    elif kind == "ellipse":
        p.drawEllipse(QPointF(prim[1], prim[2]), prim[3], prim[4])
    elif kind == "rect":
        p.drawRoundedRect(QRectF(prim[1], prim[2], prim[3], prim[4]), 2.5, 2.5)
    elif kind in ("arc", "pie"):
        cx, cy, r, a0, span = prim[1:6]
        rect = QRectF(cx - r, cy - r, 2 * r, 2 * r)
        if kind == "arc":
            p.drawArc(rect, int(a0 * 16), int(span * 16))
        else:
            p.setBrush(QtGui.QBrush(filled_color))
            p.drawPie(rect, int(a0 * 16), int(span * 16))
            p.setBrush(Qt.BrushStyle.NoBrush)


def _pixmap(name, color, size, dpr):
    pm = QtGui.QPixmap(int(size * dpr), int(size * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)
    p = QtGui.QPainter(pm)
    p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
    p.scale(size / 28.0, size / 28.0)
    col = QtGui.QColor(color)
    pen = QtGui.QPen(col, 1.9)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    for prim in ICONS[name]:
        _draw(p, prim, col)
    p.end()
    return pm


_cache = {}


def make_icon(name, size=26):
    """QIcon with a grey 'off' and a cyan 'on' (checked) version. Never raises."""
    key = (name, size)
    if key in _cache:
        return _cache[key]
    icon = QtGui.QIcon()
    try:
        for dpr in (1.0, 2.0):
            icon.addPixmap(_pixmap(name, NORMAL, size, dpr), QtGui.QIcon.Mode.Normal, QtGui.QIcon.State.Off)
            icon.addPixmap(_pixmap(name, ACTIVE, size, dpr), QtGui.QIcon.Mode.Normal, QtGui.QIcon.State.On)
            icon.addPixmap(_pixmap(name, "#ffffff", size, dpr), QtGui.QIcon.Mode.Active, QtGui.QIcon.State.Off)
            icon.addPixmap(_pixmap(name, "#ffffff", size, dpr), QtGui.QIcon.Mode.Active, QtGui.QIcon.State.On)
    except Exception:
        icon = QtGui.QIcon()
    _cache[key] = icon
    return icon
