IRAQIVUE  -  DICOM Viewer (RadiAnt-style)  -  by Dr.Mohammad Fouad
=================================================================
BUILD
1. Install 64-bit Python 3.10-3.12 from python.org (keep the "py launcher" option ticked).
2. Double-click build.bat (a few minutes the first time; needs internet for pip).
3. Result: dist\IraqiVue.exe  - one file, no installer. It is large (Qt + video encoder inside).
   run_from_source.bat starts the program without building (handy for testing).

If something goes wrong while the program runs, it shows an error window and writes the details to
  %TEMP%\IraqiVue_error.log   - send me that file.

USING IT
- File > Open files / Open folder (a DICOM CD: open its folder or select DICOMDIR), or drag & drop.
- Left panel: Patient > Study > Series with thumbnails. Double-click or DRAG a series into any viewport.
- Top toolbar: open, layout (1x1 ... 3x4), cine + speed, synchronize / link, invert, auto W/L, reset,
  full screen, window presets, MPR and MP4 video.  Second toolbar: the mouse tools.
- Mouse: left = tool, right = window/level, middle = pan, wheel = scroll, Ctrl+wheel = zoom.
- Tools: W/L, zoom, pan, scroll, magnifier, length, angle, ellipse & rectangle ROI (area/mean/SD/min/max),
  pixel probe, text; Select/Move + Delete to edit measurements.
- Keys: Space cine, I invert, R reset, F fit, [ ] rotate, H/V flip, A auto W/L, Ctrl+1..7 CT presets,
  O overlay, T tags, M MPR, F11 full screen.

EXPORT
- View as PNG/JPG, copy to clipboard, series as PNG files, animated GIF, anonymized DICOM copy.
- NEW  MP4 video (File > Export series as MP4 video, Ctrl+Shift+E, or the "MP4 video" button):
  H.264, choose speed and quality, optional image counter, optional back-and-forth playback.
  Uses the current window/level and invert. Pictures only - no patient information in the video.
  Works for CT/MR stacks, multi-frame cine (ultrasound, angio) and colour images.

MPR WINDOW (M)
- Axial / coronal / sagittal with linked crosshair, slab thickness with Average / MIP / MinIP.
- Double-click any view to expand it to the whole window (Esc = back), F11 = full screen,
  keys 1/2/3 = single plane, 4 = 2x2, 5 = three in a row.
- Export panel: opens at the side whenever a single view is selected (double-click a view, keys 1/2/3, or the
  View box) and closes when you return to the multi-view layout; the "Export panel" toolbar button shows it any time.
  It offers: save image, copy, save whole window, PNG files / GIF / MP4 for this view or all three planes,
  and hide patient information.
- Export menu (toolbar): the same options, plus snapshots, PNG series, GIF, and MP4 video of the active plane or all three planes
  (coronal / sagittal are exported with correct physical proportions; slab/MIP settings are honoured).

HIGH-RESOLUTION IMAGES (v2.1)
- Large images (mammography, CR/DR, digital pathology crops: 20-40 megapixels, 16-bit) are drawn from an image pyramid:
  only the part that is on screen is windowed and painted, so zoom, pan, window/level and the magnifier stay smooth
  and cost the same whatever the image size. Zooming in always shows the full original pixels.
- 16-bit unsigned images (0..65535) are kept as they are (no float copy), so a 30 MP image needs ~60 MB instead of ~240 MB.
- The decoded-image cache is limited by MEMORY (25% of RAM, 0.5-4 GB), not by image count. Override with the environment
  variable IRAQIVUE_CACHE_MB (e.g. set IRAQIVUE_CACHE_MB=1500).
- Multi-frame files (tomosynthesis, cine): uncompressed files read one frame at a time instead of decoding every frame.
- MPR on very large series: if the volume would not fit in memory (35% of RAM, max 3 GB; override IRAQIVUE_VOLUME_MB) the
  in-plane resolution is reduced by the smallest whole factor that fits, with a warning; slice spacing stays correct.
- Compressed files (JPEG 2000, JPEG-LS, lossless JPEG) need the pylibjpeg packages from requirements.txt; decoding a 30 MP
  JPEG 2000 image can take 1-3 s per image.

MPR ROTATE 180 / MIRROR (v2.8)
- Two toolbar buttons in the MPR window: "Rotate 180" and "Mirror". Both are ON by default (together they equal a vertical flip).
  They apply to the three views, snapshots, PNG/GIF series and MP4 videos. Click a button to switch it off; the choice is remembered.

MPR ACCURACY (v2.6, tilt alignment v2.7)
- Coronal and sagittal images are interpolated between the slices, so their pixels are square and not blocky (the crosshair,
  clicks and measurements use the same geometry; lengths are in true mm).
- Tilted acquisitions (gantry tilt, oblique scans): the volume is re-sampled onto the PATIENT axes, so axial / coronal / sagittal
  are true anatomical planes and structures are no longer slanted (a note appears in the MPR info panel). Scans that are already
  aligned (within 1 degree) are left untouched.
- The volume is built from each slice's real ImagePositionPatient: uneven slice spacing is corrected by interpolation, and a
  gantry-tilted stack is un-sheared (a note about it appears in the MPR info panel). Duplicate slice positions stop the MPR with a message.
- Not included: oblique (free-angle) planes and curved MPR.

PRINTING, VERIFY, GO TO IMAGE (v2.5)
- File > Print: Active image (full resolution, with patient header and W/L), Film sheet (choose columns x rows, first image,
  every n-th image; many pages), Screen as displayed. A preview opens first; in its Print window pick a PDF printer to save a PDF.
  "Hide patient information" (View menu) also hides it on prints. Shortcuts: Ctrl+P / Ctrl+Shift+P.
- Tools > Verify image / DICOM report (Ctrl+Shift+I): transfer syntax, bits, rescale slope/intercept, value range, windows, pixel
  spacing and its source, orientation, slice number, slice step/gaps/duplicates, and a list of warnings (lossy compression,
  gantry tilt, missing spacing, uneven slices ...). Copy it or save it as a text file to compare with other viewers.
- Slice number: every viewport shows "12 / 150" beside its scroll bar; Tools > Go to image number (Ctrl+G).

3D RENDERING (v2.4)   toolbar "3D" / Series > 3D rendering / key D (also a "3D" button inside the MPR window)
- Needs a CT/MR series with position information (same requirement as MPR). Works on the CPU, no graphics card needed.
- Modes: Volume rendering (presets: Bone, Skin & soft tissue, Muscle & bone, Vessels (CT angio), Lungs & airways, X-ray look),
  Shaded surface (threshold slider), MIP, MinIP.
- Mouse: drag = rotate, wheel = zoom, right-drag = level/opacity, double-click = reset. Buttons for Anterior/Posterior/Left/Right/
  Superior/Inferior views, auto-rotate, "Cut front" slider, background colour, Save PNG, Export rotation video (MP4).
- While you move it shows a fast preview, then a full-quality picture a moment after you stop.
SLICE SCROLL BAR (v2.4): every viewport has a scroll bar on its right edge (shown when the series has more than one image).

ZOOM QUALITY (v2.3)   View > Zoom interpolation
- Zooming in re-samples the visible part of the ORIGINAL pixels (never a downsized copy), so detail is kept at any zoom.
- Enhanced (default): Lanczos + a light detail boost. Smooth: bicubic (no sharpening). Exact pixels: classic blocky pixels, for
  checking real pixel values. The choice is remembered. Measurements and Hounsfield values always use the real pixel data.

COMPRESSED FILES (v2.3)   just drop / open them
- Open files / Open folder / drag & drop accept .zip .7z .rar .tar .tgz .tar.gz .tar.bz2 .tar.xz .gz .bz2 .xz .zst .iso .cab
  (detected by content, so a wrong or missing extension is fine). Archives inside archives (up to 3 levels) and archives inside
  folders are opened too. Password-protected archives ask for the password.
- zip, tar, gz, bz2, xz work out of the box. 7z uses the bundled py7zr; rar, iso, cab, zst and AES-encrypted zip need the free
  7-Zip (https://www.7-zip.org) or WinRAR installed (Windows' own tar.exe is also tried). The program finds them automatically.
- Files are extracted to %LOCALAPPDATA%\IraqiVue\extracted and removed when you close the program.

PACS (v2.2)   menu PACS / toolbar "PACS" / Ctrl+Alt+P
- Query / Retrieve: search a PACS by patient name (wildcards), ID, accession, modality, description and date range; select a
  study to see its series; "Download & open" fetches the study (or only the selected series) and opens it in the viewer.
- Servers & settings: add your PACS (name, AE title, IP/host, port). Retrieve with C-GET (simplest, needs nothing on the PACS side)
  or C-MOVE (the PACS must list this program: AE title + this PC's IP + the port set under "My port"). "Test" = C-ECHO.
- Send active series to PACS (C-STORE) and "Receive images (listen)": this program can also act as a storage server so a PACS or
  modality can push images to it; "Open received" shows them.
- Downloaded images are kept in %LOCALAPPDATA%\IraqiVue\pacs_cache (button "Clear downloaded images"). Tick "Delete downloaded
  images when the program closes" in the settings for shared computers.
- Settings are stored in %APPDATA%\IraqiVue\pacs.json.
- Windows Firewall: C-MOVE and the receiver need an inbound rule for the chosen port (default 11112); C-GET does not.
- DICOM network traffic is NOT encrypted (no TLS): use a trusted hospital network or VPN.
- First test with a free Orthanc server (https://www.orthanc-server.com): set AE ORTHANC, port 4242, add this program under
  DicomModalities, upload a few studies, then search and download them here.
- Not included: patient-root queries, worklist (MWL), TLS, DICOMweb (WADO-RS/QIDO-RS).

NEW (About window now shows version 1.2)
- MPR menu / toolbar drop-down (like RadiAnt): '3D MPR' (F2) opens the 3-view window; Coronal (Ctrl+Alt+1), Sagittal (Ctrl+Alt+2) and
  Axial (Ctrl+Alt+3) show that plane of the active series right in the active viewport (scroll as usual). The volume is built once.
- Transform menu / toolbar drop-down: Rotate 90 CCW (Ctrl+[), Rotate 90 CW (Ctrl+]), Rotate 180, Flip horizontal (Ctrl+Shift+[),
  Flip vertical (Ctrl+Shift+]), Clear transformations (Ctrl+Shift+\). The old keys [ ] H V still work.
- CD / DVD (File > Open CD / DVD drive..., Ctrl+Shift+D): finds the drive, reads the DICOMDIR (any upper/lower case, ISO ";1" names),
  and copies only the listed images to %LOCALAPPDATA%\IraqiVue\disc_cache first (one sequential read, so slow or scratched discs
  work much better), retrying unreadable sectors. Unreadable files are listed; the rest still opens. Without a DICOMDIR every
  file on the disc is read. The copy is deleted when you close the program. Untick "Copy disc to computer..." to read directly.
  All image reads (also from folders / network drives) are retried a few times on I/O errors.
- Metal artifact reduction (View > Metal artifact reduction...): CT slices with metal (> threshold HU) are corrected by sinogram
  inpainting (Fast = linear, Strong = normalized / NMAR-style), optionally also for MPR / 3D volumes. It is an image-based
  approximation (no raw data), for viewing only; "MAR applied" is shown on corrected images. Do not measure next to metal on it.
- White balance (View > White balance...): colour images only (ultrasound, endoscopy, photos, secondary capture): auto gray-world,
  auto white patch, click a neutral point, or temperature / tint sliders. Display only; grayscale images use window / level.
- MPR: new "Link" toggle: coronal and sagittal views share zoom and vertical position (same head-foot level).
- Import (File > Import DICOM files... Ctrl+I, or Import DICOM folder...): pick files of any name (from a CD, USB, network); they are
  copied (with retries) to %LOCALAPPDATA%\IraqiVue\imported and opened. Opening a CD drive with 'Open folder' now also copies first.
  A scan error is shown instead of leaving the progress window open.
- Menus, toolbar and text are smaller and tighter; the series panel is narrower and the window opens almost full-screen.
- Speed: DICOM headers are scanned and MPR slices are read / decoded by several threads at once (up to 8); disc copy uses larger reads.

LIMITS: no 3D volume rendering, no DICOM SR/SEG/RT objects, no gantry-tilt
correction; MPR needs a regular single-orientation CT/MR stack.
NOT a medical device - not for diagnostic use.
