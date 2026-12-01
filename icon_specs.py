"""Toolbar icons as data (28x28 grid).  Rendered with QPainter in the app (icons.py) and with
Pillow in preview_icons.py, so the shapes can be checked without Qt.

primitives:  ("line", x1,y1,x2,y2)   ("poly", [(x,y),...], closed, filled)   ("circle", cx,cy,r, filled)
             ("ellipse", cx,cy,rx,ry)   ("rect", x,y,w,h)   ("arc", cx,cy,r, start_deg, span_deg)
             ("pie", cx,cy,r, start_deg, span_deg)   (Qt convention: 0 deg = 3 o'clock, positive = counter-clockwise)
             ("dash", primitive)  draws the wrapped primitive with a dashed pen
"""
import math

_v = (14, 14)


def _chev(x, y, dx, dy):
    """small arrow head pointing in (dx,dy) with tip at (x,y)"""
    if dx == 0:
        return ("poly", [(x - 3, y - 3 * dy), (x, y), (x + 3, y - 3 * dy)], False, False)
    return ("poly", [(x - 3 * dx, y - 3), (x, y), (x - 3 * dx, y + 3)], False, False)


ICONS = {
    "wl": [("circle", 14, 14, 9, False), ("pie", 14, 14, 9, 90, -180)],
    "zoom": [("circle", 12, 12, 7.5, False), ("line", 17.5, 17.5, 24, 24), ("line", 9, 12, 15, 12), ("line", 12, 9, 12, 15)],
    "pan": [("line", 14, 4, 14, 24), ("line", 4, 14, 24, 14), _chev(14, 4, 0, -1), _chev(14, 24, 0, 1),
            _chev(4, 14, -1, 0), _chev(24, 14, 1, 0)],
    "scroll": [("line", 4, 7, 17, 7), ("line", 4, 14, 17, 14), ("line", 4, 21, 17, 21),
               ("line", 23, 5, 23, 23), ("poly", [(20.5, 8), (23, 5), (25.5, 8)], False, False),
               ("poly", [(20.5, 20), (23, 23), (25.5, 20)], False, False)],
    "mag": [("circle", 12, 12, 8, False), ("circle", 12, 12, 3, False), ("line", 18, 18, 24.5, 24.5)],
    "len": [("line", 4, 14, 24, 14), ("line", 4, 8, 4, 20), ("line", 24, 8, 24, 20), ("line", 9, 11, 9, 14),
            ("line", 14, 10, 14, 14), ("line", 19, 11, 19, 14)],
    "angle": [("line", 5, 22, 24, 22), ("line", 5, 22, 20, 6), ("arc", 5, 22, 9, 0, 48.5)],
    "ell": [("dash", ("ellipse", 14, 14, 10, 6.5))],
    "rect": [("dash", ("rect", 5, 7, 18, 14))],
    "probe": [("line", 14, 4, 14, 11), ("line", 14, 17, 14, 24), ("line", 4, 14, 11, 14), ("line", 17, 14, 24, 14),
              ("circle", 14, 14, 1.6, True)],
    "text": [("line", 6, 7, 22, 7), ("line", 14, 7, 14, 22), ("line", 10.5, 22, 17.5, 22), ("line", 6, 7, 6, 10), ("line", 22, 7, 22, 10)],
    "sel": [("poly", [(8, 4), (8, 21), (12.5, 17), (15.5, 24), (18.5, 22.5), (15.5, 16), (21, 16)], True, False)],
    "files": [("poly", [(7, 4), (16.5, 4), (22, 9.5), (22, 24), (7, 24)], True, False),
              ("poly", [(16.5, 4), (16.5, 9.5), (22, 9.5)], False, False), ("line", 11, 15, 18, 15), ("line", 11, 19, 18, 19)],
    "folder": [("poly", [(4, 8), (11, 8), (13.5, 11), (24, 11), (24, 22), (4, 22)], True, False)],
    "layout": [("rect", 4.5, 4.5, 8.5, 8.5), ("rect", 15, 4.5, 8.5, 8.5), ("rect", 4.5, 15, 8.5, 8.5), ("rect", 15, 15, 8.5, 8.5)],
    "play": [("poly", [(9, 5.5), (9, 22.5), (22.5, 14)], True, True)],
    "sync": [("line", 5, 10, 23, 10), _chev(23, 10, 1, 0), ("line", 23, 18, 5, 18), _chev(5, 18, -1, 0)],
    "link": [("circle", 10, 14, 6, False), ("circle", 18, 14, 6, False)],
    "invert": [("rect", 4.5, 4.5, 13, 13), ("poly", [(10.5, 10.5), (23.5, 10.5), (23.5, 23.5), (10.5, 23.5)], True, True)],
    "reset": [("arc", 14, 14, 8.5, 70, 280), ("poly", [(17, 3.5), (23.5, 6.5), (17.5, 11.5)], True, True)],
    "rot180": [("arc", 14, 14, 9, 40, 280), ("poly", [(20, 3.5), (23.5, 8.5), (17, 9.5)], True, True), ("line", 11, 12, 14, 10), ("line", 14, 10, 14, 18)],
    "mirror": [("dash", ("line", 14, 3.5, 14, 24.5)), ("poly", [(11.5, 8), (4, 20), (11.5, 20)], True, False), ("poly", [(16.5, 8), (24, 20), (16.5, 20)], True, True)],
    "cube": [("poly", [(14, 3.5), (23.5, 9), (23.5, 19), (14, 24.5), (4.5, 19), (4.5, 9)], True, False), ("line", 14, 14, 14, 24.5), ("line", 14, 14, 4.5, 9), ("line", 14, 14, 23.5, 9)],
    "mpr": [("rect", 4.5, 4.5, 19, 19), ("line", 14, 4.5, 14, 23.5), ("line", 4.5, 14, 23.5, 14)],
    "film": [("rect", 5, 4.5, 18, 19), ("line", 9.5, 4.5, 9.5, 23.5), ("line", 18.5, 4.5, 18.5, 23.5),
             ("line", 5, 9.5, 9.5, 9.5), ("line", 5, 14, 9.5, 14), ("line", 5, 18.5, 9.5, 18.5),
             ("line", 18.5, 9.5, 23, 9.5), ("line", 18.5, 14, 23, 14), ("line", 18.5, 18.5, 23, 18.5)],
    "export": [("poly", [(5, 15), (5, 23), (23, 23), (23, 15)], False, False), ("line", 14, 4.5, 14, 17),
               ("poly", [(9.5, 9), (14, 4.5), (18.5, 9)], False, False)],
    "full": [("poly", [(5, 11), (5, 5), (11, 5)], False, False), ("poly", [(17, 5), (23, 5), (23, 11)], False, False),
             ("poly", [(23, 17), (23, 23), (17, 23)], False, False), ("poly", [(11, 23), (5, 23), (5, 17)], False, False)],
    "auto": [("line", 4, 14, 24, 14), ("poly", [(8, 9), (4, 14), (8, 19)], False, False), ("poly", [(20, 9), (24, 14), (20, 19)], False, False),
             ("line", 14, 8, 14, 20)],
    "pacs": [("rect", 5, 4.5, 18, 6), ("rect", 5, 12.5, 18, 6), ("circle", 9, 7.5, 1.1, True), ("circle", 9, 15.5, 1.1, True),
             ("line", 14, 18.5, 14, 22), ("line", 8, 23, 20, 23), ("line", 11, 23, 11, 20.5), ("line", 17, 23, 17, 20.5)],
}
