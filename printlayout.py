"""Page-layout maths for printing (Qt-free, unit-tested)."""
import math


def pick_indices(n, start=0, step=1, count=None):
    """image numbers for a film sheet: start, start+step, ... (< n), at most `count`."""
    step = max(1, int(step))
    idx = list(range(max(0, int(start)), int(n), step))
    return idx[:count] if count else idx


def pages_needed(count, per_page):
    return max(1, int(math.ceil(count / float(max(1, per_page)))))


def grid_cells(x, y, w, h, cols, rows, gap=6.0):
    """cols x rows equal cells inside the box (x, y, w, h) -> list of (x, y, w, h) row by row."""
    cw = (w - gap * (cols - 1)) / float(cols)
    ch = (h - gap * (rows - 1)) / float(rows)
    return [(x + c * (cw + gap), y + r * (ch + gap), cw, ch) for r in range(rows) for c in range(cols)]


def fit_rect(iw, ih, box):
    """largest rectangle with aspect iw:ih centred in box (x, y, w, h)."""
    x, y, w, h = box
    if iw <= 0 or ih <= 0:
        return (x, y, 0.0, 0.0)
    k = min(w / float(iw), h / float(ih))
    return (x + (w - iw * k) / 2.0, y + (h - ih * k) / 2.0, iw * k, ih * k)


def header_lines(hdr, hide_phi=False):
    g = lambda n: "" if hdr is None else str(getattr(hdr, n, "") or "")
    if hide_phi:
        a = "(patient information hidden)"
    else:
        a = "  |  ".join(x for x in (g("PatientName").replace("^", " "), "ID " + g("PatientID") if g("PatientID") else "",
                                    (g("PatientSex") + " " + g("PatientAge")).strip()) if x)
    b = "  |  ".join(x for x in (g("StudyDescription"), g("StudyDate"), g("InstitutionName")) if x)
    return [a, b]
