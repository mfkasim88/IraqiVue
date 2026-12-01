"""'Verify image' report: what the file says, what the program computed from it, and a list of things that deserve a look.
Qt-free; works on a pydicom header (or any object with the same attributes)."""
import numpy as np


def _g(ds, name, default=None):
    v = getattr(ds, name, None) if ds is not None else None
    return default if v is None or v == "" else v


def _num(v):
    try:
        return float(v)
    except Exception:
        return None


def _fmt(v, nd=3):
    if isinstance(v, (list, tuple)) or (hasattr(v, "__len__") and not isinstance(v, (str, bytes))):
        return ", ".join(_fmt(x, nd) for x in v)
    f = None if isinstance(v, (str, bytes, bool)) else _num(v)
    if f is not None:
        return ("%d" % f) if abs(f - round(f)) < 1e-9 and abs(f) < 1e12 else ("%.*g" % (nd + 2, f))
    return str(v)


def transfer_syntax(ds):
    fm = getattr(ds, "file_meta", None)
    ts = getattr(fm, "TransferSyntaxUID", None) if fm is not None else None
    if ts is None:
        return "unknown", None
    name = getattr(ts, "name", None) or str(ts)
    comp = getattr(ts, "is_compressed", None)
    return "%s (%s)" % (name, ts), comp


def build_report(ds, info, series=None, idx=0):
    S, W = [], []
    data = info.get("data")
    kind = info.get("kind")
    # ---- file / encoding
    ts_txt, compressed = transfer_syntax(ds)
    rows, cols = _g(ds, "Rows"), _g(ds, "Columns")
    f = [("File", info.get("path") or "(computed view)"),
         ("SOP class", _g(ds, "SOPClassUID", "?")),
         ("Transfer syntax", ts_txt),
         ("Modality / manufacturer", "%s  /  %s %s" % (_g(ds, "Modality", info.get("modality", "?")), _g(ds, "Manufacturer", ""), _g(ds, "ManufacturerModelName", ""))),
         ("Size (columns x rows)", "%s x %s" % (cols, rows)),
         ("Bits allocated / stored / high", "%s / %s / %s" % (_g(ds, "BitsAllocated", "?"), _g(ds, "BitsStored", "?"), _g(ds, "HighBit", "?"))),
         ("Pixel representation", {0: "unsigned", 1: "signed"}.get(_g(ds, "PixelRepresentation"), "?")),
         ("Photometric / samples", "%s / %s" % (_g(ds, "PhotometricInterpretation", "?"), _g(ds, "SamplesPerPixel", "?"))),
         ("Frames (this frame)", "%s (%d)" % (_g(ds, "NumberOfFrames", 1), int(info.get("frame", 0)) + 1))]
    S.append(("File and encoding", f))
    if _g(ds, "LossyImageCompression") == "01":
        W.append("Lossy compression was applied to this image (%s)." % _g(ds, "LossyImageCompressionMethod", "method not stated"))
    if compressed:
        f.append(("Decoded from compressed data", "yes"))
    # ---- pixel values
    p = []
    if data is not None:
        a = np.asarray(data)
        p.append(("Decoded array", "%s  %s" % (tuple(a.shape), a.dtype)))
        if kind == "gray":
            mn, mx = float(a.min()), float(a.max())
            p += [("Value range (after rescale)", "%.4g  to  %.4g %s" % (mn, mx, info.get("unit", ""))),
                  ("Mean / std", "%.4g / %.4g" % (float(a.mean()), float(a.std())))]
            sl, ic = _num(_g(ds, "RescaleSlope")), _num(_g(ds, "RescaleIntercept"))
            p.append(("Rescale slope / intercept", "%s / %s" % (_fmt(sl if sl is not None else 1), _fmt(ic if ic is not None else 0))))
            if sl not in (None, 0.0):
                p.append(("Stored value range (derived)", "%.4g  to  %.4g" % ((mn - (ic or 0)) / sl, (mx - (ic or 0)) / sl)))
            p.append(("Window (file) centre / width", "%s / %s" % (_fmt(_g(ds, "WindowCenter", "-")), _fmt(_g(ds, "WindowWidth", "-")))))
            p.append(("Window (shown) centre / width", "%.0f / %.0f" % (info.get("center", 0), info.get("width", 0))))
            if info.get("mono1"):
                p.append(("MONOCHROME1", "yes - the program inverts the display"))
            if info.get("modality") == "CT":
                if mn < -1500 or mx > 4000:
                    W.append("CT values outside the usual range (%.0f to %.0f HU): check slope/intercept." % (mn, mx))
                if _g(ds, "RescaleIntercept") is None:
                    W.append("No RescaleIntercept in a CT image: values are shown as stored, not as HU.")
            if mn == mx:
                W.append("The image is completely uniform (all pixels = %g)." % mn)
        else:
            p.append(("Colour range", "%d to %d" % (a.min(), a.max())))
    S.append(("Pixel data", p))
    # ---- geometry
    g = []
    sp = info.get("spacing")
    src = "PixelSpacing" if _g(ds, "PixelSpacing") is not None else ("ImagerPixelSpacing" if _g(ds, "ImagerPixelSpacing") is not None else "none")
    g.append(("Pixel spacing (row, col) mm", ("%s  [from %s]" % (_fmt(sp, 4), src)) if sp else "NOT AVAILABLE - measurements are in pixels"))
    if not sp:
        W.append("No pixel spacing: lengths and areas cannot be given in mm.")
    elif src == "ImagerPixelSpacing":
        W.append("Pixel spacing comes from ImagerPixelSpacing (detector plane), not the patient plane: measurements are approximate.")
    if sp and abs(sp[0] - sp[1]) > 0.02 * max(sp):
        W.append("Non-square pixels (%.3f x %.3f mm): the image is stretched to correct this." % (sp[1], sp[0]))
    g += [("Slice thickness / spacing between", "%s / %s mm" % (_fmt(_g(ds, "SliceThickness", "-")), _fmt(_g(ds, "SpacingBetweenSlices", "-")))),
          ("Image orientation (patient)", _fmt(_g(ds, "ImageOrientationPatient", "NOT AVAILABLE"), 4)),
          ("Image position (patient)", _fmt(_g(ds, "ImagePositionPatient", "NOT AVAILABLE"), 4)),
          ("Slice location", _fmt(_g(ds, "SliceLocation", "-")))]
    rd, cd = info.get("rowdir"), info.get("coldir")
    if rd is not None and cd is not None:
        import imaging
        g.append(("Row direction -> / column direction v", "%s  /  %s  (patient axes)" % (imaging.dir_label(np.asarray(rd)), imaging.dir_label(np.asarray(cd)))))
    else:
        W.append("No orientation information: L/R/A/P markers and MPR are unavailable.")
    tilt = _num(_g(ds, "GantryDetectorTilt"))
    if tilt:
        g.append(("Gantry tilt", "%.1f deg" % tilt))
        W.append("Gantry tilt %.1f deg: MPR / 3D re-sample the volume to the patient axes to correct it (needs ImagePositionPatient on every slice)." % tilt)
    S.append(("Geometry", g))
    # ---- series / slice number
    s = []
    if series is not None:
        n = len(series.items)
        s.append(("Slice number in the series", "%d of %d" % (idx + 1, n)))
        s.append(("Instance number (this image)", _fmt(_g(ds, "InstanceNumber", "-"))))
        s.append(("Series", "%s  (#%s)  %s" % (_g(ds, "SeriesDescription", ""), _g(ds, "SeriesNumber", "-"), _g(ds, "SeriesInstanceUID", ""))))
        pa = getattr(series, "pos_arr", None)
        if pa is not None and len(pa) > 2:
            d = np.diff(pa)
            ad = np.abs(d)
            med = float(np.median(ad))
            s.append(("Slice step (min / median / max) mm", "%.3f / %.3f / %.3f" % (ad.min(), med, ad.max())))
            if (ad < 1e-3).any():
                W.append("%d duplicate slice position(s) in the series (overlapping or repeated images)." % int((ad < 1e-3).sum()))
            elif med > 0 and ad.max() > 1.5 * med:
                W.append("Gaps in the series: largest step %.2f mm vs typical %.2f mm (missing slices?)." % (ad.max(), med))
            elif med > 0 and ad.max() - ad.min() > 0.1 * med:
                W.append("Uneven slice spacing (%.3f to %.3f mm)." % (ad.min(), ad.max()))
        elif n > 1:
            W.append("Slices have no position information: they are ordered by instance number only.")
        insts = [r.get("inst") for r in series.items if r.get("inst") is not None]
        if insts and len(set(insts)) < len(insts) and len(series.items) == len(insts) and not any(r.get("frame") for r in series.items):
            W.append("Repeated instance numbers inside the series.")
    S.append(("Slice / series", s))
    return {"sections": S, "warnings": W}


def format_text(rep):
    out = []
    for title, rows in rep["sections"]:
        if not rows:
            continue
        out.append("== %s ==" % title)
        w = max(len(k) for k, _ in rows)
        out += ["%s : %s" % (k.ljust(w), v) for k, v in rows]
        out.append("")
    out.append("== Things to check ==")
    out += ["- " + x for x in rep["warnings"]] or ["Nothing unusual found."]
    return "\n".join(out)
