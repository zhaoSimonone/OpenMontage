#!/usr/bin/env python3
"""Extract burned-in overlay layers (v2) -- transform-splice-cover skill.

v1 (``extract_overlay_layers.py``) covers a saturated-fill title, a
stability-gated graphic layer and a saturated-fill counter.  Real reels also
contain:

  * static stickers that live in a SHORT window and then disappear -- v1 takes
    the temporal median over the whole PRE segment, so a sticker that is only
    on screen for the first N frames gets averaged away;
  * WHITE text with a DARK stroke -- v1 selects the fill by saturation and
    therefore finds nothing on white text;
  * a separate COLOURED sticker (flag emoji) sitting next to that text;
  * an OPAQUE hard-edged RECTANGULAR sticker (illustration card);
  * WHITE countdown digits with a dark stroke whose value changes mid-shot;
  * an ANIMATED sticker (a rotating badge) next to the text -- it has to be
    extracted per frame, because a temporal median blends its animation
    phases into a ghost.

v2 handles all of those.  Every mechanism the skill flags as "easy to get
wrong" is reused verbatim from v1: the temporal MEDIAN (never the mean), the
projection-style sub-pixel matte ``a = (M-B).(P-B)/|P-B|^2``, edge colour
taken from the nearest ALPHA-CORE pixel (never ``M/a``), hole filling after
closing, dark elements selected on VALUE only, and 1:1 native-pixel
checkerboard previews.

usage: extract_overlay_layers_v2.py <reel> <outdir> <C> <spec.json>

spec.json::

    {
      "pre_end": 180,                 # last frame of the static-overlay window
      "layers": [
        {"name": "cluster", "type": "opaque_rect",
         "box":  [306, 1288, 774, 1910]},
        {"name": "title",   "type": "white_text",
         "roi":  [175, 1195, 915, 1285], "tol": 8, "stable_frac": 0.8,
         # "geometric" replaces the 15 px ring + temporal-stability stroke
         # rule (which breaks on a moving background and fills the letter
         # counters with opaque black).  "temporal" keeps the old behaviour.
         "stroke_mode": "geometric", "stroke_v": 40, "stroke_radius": 2,
         "exclude_boxes": [[128, 814, 174, 862]],   # owned by the emoji
         "pad": 4},                                  # keep the matte band
        {"name": "emoji",   "type": "animated_sticker",
         "boxes": [[128, 814, 174, 862]], "window": [0, 179]},
        {"name": "digit",   "type": "white_digit",
         "roi":  [450, 1430, 640, 1560], "window": [180, 251], "white_v": 235}
      ]
    }
"""
import json
import os
import subprocess
import sys

import cv2
import numpy as np

REEL, ROOT, C = sys.argv[1], sys.argv[2], int(sys.argv[3])
SPEC = json.load(open(sys.argv[4]))
FFPROBE = os.environ.get("OM_FFPROBE", "/opt/homebrew/bin/ffprobe")
LAY, QA = f"{ROOT}/layers", f"{ROOT}/qa"
os.makedirs(f"{LAY}/digit", exist_ok=True)
os.makedirs(QA, exist_ok=True)

# ---------------------------------------------------------------- helpers
# reused verbatim from extract_overlay_layers.py (v1)
def nearest_field(mask, img):
    """Colour of the nearest True pixel of `mask`, for every pixel."""
    mask = mask.astype(bool)
    if mask.sum() == 0:
        return np.zeros(img.shape, np.float32)
    inv = (mask == 0).astype(np.uint8)
    _, labels = cv2.distanceTransformWithLabels(inv, cv2.DIST_L2, 5,
                                                labelType=cv2.DIST_LABEL_PIXEL)
    lut = np.zeros((int(labels.max()) + 1, 3), np.float32)
    lut[labels[mask]] = img[mask].astype(np.float32)
    return lut[labels]


def fill_holes(mask):
    m = mask.astype(np.uint8)
    ff = m.copy()
    h2 = np.zeros((m.shape[0] + 2, m.shape[1] + 2), np.uint8)
    cv2.floodFill(ff, h2, (0, 0), 1)
    return (m | (1 - ff)).astype(np.uint8)


def enclosed_holes(mask, min_area=20):
    """Holes fully enclosed by `mask` -- the counters of a/o/p.

    They are genuine holes in the graphic: the background shows through
    them.  Filling them would paste the original scene into the plate, and
    a blanket flood-fill would also destroy the enclosed part of a glyph
    (skill 4.2, pitfall 11).
    """
    m = mask.astype(np.uint8)
    h, w = m.shape
    inv = (1 - m).astype(np.uint8)
    n, lab, st, _ = cv2.connectedComponentsWithStats(inv, 4)
    out = np.zeros_like(m)
    for j in range(1, n):
        x, y, ww, hh, a = st[j]
        if a >= min_area and x > 0 and y > 0 and x + ww < w and y + hh < h:
            out[lab == j] = 1
    return out


def fill_small_holes(mask, max_area):
    """Fill only *small* enclosed holes (pinholes left by the threshold).

    A blanket flood-fill is wrong for lettering: the counters of "a", "o" and
    "p" are enclosed holes too, and filling them would paste the original
    scene (hair, wall) into the plate as opaque pixels.
    """
    m = mask.astype(np.uint8)
    h, w = m.shape
    inv = (1 - m).astype(np.uint8)
    n, lab, st, _ = cv2.connectedComponentsWithStats(inv, 4)
    out = m.copy()
    for j in range(1, n):
        x, y, ww, hh, a = st[j]
        if a <= max_area and x > 0 and y > 0 and x + ww < w and y + hh < h:
            out[lab == j] = 1
    return out


def checker(rgb, a, cell=24):
    yy, xx = np.indices(a.shape[:2])
    chk = np.where(((yy // cell) + (xx // cell)) % 2 == 0, 200, 120).astype(np.float32)
    chk = np.dstack([chk, chk, chk])
    aa = a[..., None] if a.ndim == 2 else a
    if aa.max() > 1.5:
        aa = aa / 255.0
    return (rgb.astype(np.float32) * aa + chk * (1 - aa)).astype(np.uint8)


def bbox_of(mask):
    ys, xs = np.nonzero(mask > 0)
    if len(ys) == 0:
        return None
    return [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1]


def projection_alpha(M, P, B, band):
    """Least-squares coverage  a = (M-B).(P-B) / |P-B|^2, masked to `band`."""
    num = ((M - B) * (P - B)).sum(axis=2)
    den = ((P - B) ** 2).sum(axis=2)
    a = np.where(den > 12.0, num / np.maximum(den, 1e-6), 0.0).astype(np.float32)
    return np.clip(a, 0.0, 1.0) * band


def edge_colour(M, P, a):
    """Core pixels keep M (they are opaque); partial-alpha pixels take the
    nearest core colour P.  Never M/a -- that amplifies h264 noise."""
    col = M.astype(np.float32).copy()
    m = (a > 0.0) & (a <= 0.985)
    if m.any():
        col[m] = P[m].astype(np.float32)
    return col


def save_layer(name, rgb, alpha, bbox, qa_name=None, pre_cropped=False):
    if pre_cropped:
        sub, sa = rgb, alpha
        x0, y0, x1, y1 = bbox
    else:
        x0, y0, x1, y1 = bbox
        sub, sa = rgb[y0:y1, x0:x1], alpha[y0:y1, x0:x1]
    rgba = np.dstack([np.clip(sub, 0, 255).astype(np.uint8),
                      np.clip(sa, 0, 255).astype(np.uint8)])
    cv2.imwrite(f"{LAY}/{name}.png", rgba)
    cv2.imwrite(f"{QA}/{qa_name or name}_checker.png", checker(sub, sa))  # 1:1 native
    cv2.imwrite(f"{QA}/{qa_name or name}_alpha.png", np.clip(sa, 0, 255).astype(np.uint8))
    print(f"  saved {name}.png bbox={bbox} {x1-x0}x{y1-y0} alpha>0={int((sa>0).sum())}")
    return list(bbox)


def temporal_median(frames, box, strip=96):
    """Temporal MEDIAN of `frames` inside `box` -- never the mean (the mean
    averages away the 1 px sub-pixel wobble of a burned-in graphic)."""
    x0, y0, x1, y1 = box
    out = np.zeros((y1 - y0, x1 - x0, 3), np.uint8)
    for a in range(y0, y1, strip):
        b = min(y1, a + strip)
        blk = np.stack([f[a:b, x0:x1] for f in frames])
        out[a - y0:b - y0] = np.median(blk, axis=0).astype(np.uint8)
        del blk
    return out


def stability(frames, box, tols, strip=96):
    """`stable[t]` = fraction of frames whose pixel sits within median +/- t.

    The robust criterion from the skill: a fixed per-pixel std threshold
    throws away real glyph pixels, because h264 gives a burned-in graphic a
    different bitrate every frame.
    """
    x0, y0, x1, y1 = box
    h, w = y1 - y0, x1 - x0
    n = len(frames)
    within = {t: np.zeros((h, w), np.int32) for t in tols}
    for a in range(y0, y1, strip):
        b = min(y1, a + strip)
        blk = np.stack([f[a:b, x0:x1] for f in frames])
        dev = None
        for ch in range(3):
            med = np.median(blk[:, :, :, ch], axis=0).astype(np.uint8)
            d = np.abs(blk[:, :, :, ch].astype(np.int16) - med[None].astype(np.int16))
            dev = d if dev is None else np.maximum(dev, d)
        for t in tols:
            # 逐条带累加到对应行；原来直接加到整块 (h, w) 上，ROI 高于 strip(96)
            # 时第一条带就会形状不匹配而崩（white_text 的 temporal 描边模式）
            within[t][a - y0:b - y0] += (dev <= t).sum(axis=0)
        del blk, dev
    return {t: (within[t] >= 0.80 * n) for t in tols}


def matte(M, core, P=None, B=None, far_erode=3, band_dilate=3):
    """Build (colour, alpha) for one plate from a binary core mask.

    The core is opaque (alpha = 1).  A one-to-three pixel transition band
    around it gets the proper sub-pixel matte; the colour there comes from
    the nearest CORE pixel, never from `M / alpha` (that amplifies h264 noise
    into a stipple)."""
    core = core.astype(np.uint8)
    if P is None:
        P = nearest_field(core, M)
    if B is None:
        far = (cv2.erode((1 - core).astype(np.uint8),
                         np.ones((far_erode, far_erode), np.uint8)) > 0)
        B = nearest_field(far, M)
    band = ((cv2.dilate(core, np.ones((band_dilate, band_dilate), np.uint8))
             & (1 - core)).astype(np.float32))
    a = np.where(core > 0, 1.0, projection_alpha(M, P, B, band)).astype(np.float32)
    return edge_colour(M, P, a), a


# ---------------------------------------------------------------- decode
cap = cv2.VideoCapture(REEL)
frames = []
while len(frames) < C:
    ok, f = cap.read()
    if not ok:
        break
    frames.append(f)
cap.release()
N = len(frames)

_ALL_FRAMES = None


def all_frames():
    """The WHOLE reel, decoded on demand.

    Only a layer that has to look past the cut point pays for it -- today that
    is ``static_art``, which separates a burned-in illustration from a static
    wall by looking at what the same spot does after the cut: either the PRE
    median against the POST median, or (with ``post_moving``) whether the spot
    is moving at all after the cut."""
    global _ALL_FRAMES
    if _ALL_FRAMES is None:
        cap2 = cv2.VideoCapture(REEL)
        out = []
        while True:
            ok, f = cap2.read()
            if not ok:
                break
            out.append(f)
        cap2.release()
        _ALL_FRAMES = out
    return _ALL_FRAMES


def fill_enclosed(mask):
    """Fill every hole fully enclosed by `mask` (flood from the border)."""
    m = mask.astype(np.uint8)
    seed = None
    for y, x in ((0, 0), (0, m.shape[1] - 1), (m.shape[0] - 1, 0),
                 (m.shape[0] - 1, m.shape[1] - 1)):
        if m[y, x] == 0:
            seed = (x, y)
            break
    if seed is None:
        return m                      # nothing to fill from: the mask covers the ROI
    ff = m.copy()
    cv2.floodFill(ff, np.zeros((m.shape[0] + 2, m.shape[1] + 2), np.uint8), seed, 1)
    return ((m == 1) | (ff == 0)).astype(np.uint8)
H, W = frames[0].shape[:2]
print(f"PRE {N} frames {W}x{H}")

PRE_END = int(SPEC.get("pre_end", C))
PRE_FRAMES = frames[:PRE_END]
print(f"static-overlay window: frames 0..{PRE_END-1} ({len(PRE_FRAMES)} frames)")

plates = []          # ordered list of {"name","file","bbox"}
ANIM = []            # per-frame animated layers -> layers/anim_meta.json
# The output frame rate must come from the reel, not from a hard-coded 30.
# A 60 fps reel encoded at 30 fps halves the duration and desynchronises the
# whole timeline.
_r = subprocess.run(
    [FFPROBE, "-v", "error", "-select_streams", "v:0",
     "-show_entries", "stream=r_frame_rate", "-of", "csv=p=0", REEL],
    capture_output=True, text=True).stdout.strip()
_num, _den = _r.split("/")
FPS = float(_num) / float(_den)
geom = {"C": C, "W": W, "H": H, "FPS": FPS, "N_PRE": N,
        "PRE_END": PRE_END, "PLATES": plates}
print(f"reel fps: {FPS}")

for spec in SPEC["layers"]:
    name = spec["name"]
    kind = spec["type"]
    print(f"\n--- layer {name} ({kind}) ---")

    # ============================================================ opaque rect
    if kind == "opaque_rect":
        x0, y0, x1, y1 = spec["box"]
        # Per-layer ANALYSIS window.  A reel can carry several layers with
        # different lifetimes (a card that is on screen f23..f172 next to a
        # title that is only on screen f24..f158).  The global PRE window then
        # averages each layer together with frames where the other layer (or
        # its morph-in) dominates, so every layer gets its own window here.
        # Default [0, PRE_END-1] keeps the old behaviour.
        w0, w1 = spec.get("window", [0, PRE_END - 1])
        win = frames[max(0, w0):min(PRE_END, w1 + 1)]
        med = temporal_median(win, (x0, y0, x1, y1))
        # a hard-edged opaque sticker must be *constant* in the window; prove it
        worst = 0
        for k in (0, len(win) // 2, len(win) - 1):
            d = np.abs(win[k][y0:y1, x0:x1].astype(np.int16)
                       - med.astype(np.int16)).max()
            worst = max(worst, int(d))
        a = np.full((y1 - y0, x1 - x0), 255, np.uint8)
        bb = save_layer(name, med, a, (x0, y0, x1, y1), pre_cropped=True)
        print(f"  window constancy: max|diff| vs median = {worst} "
              f"(edge column dominates; interior is static)")
        geom.setdefault("RECT_CONSTANCY", {})[name] = worst
        plates.append({"name": name, "file": f"{name}.png", "bbox": bb,
                       "from": spec.get("from", 0),
                       "to": spec.get("to", PRE_END - 1), "z": spec.get("z", 0)})

    # ============================================================ white text
    elif kind == "white_text":
        tx0, ty0, tx1, ty1 = spec["roi"]
        box = (tx0, ty0, tx1, ty1)
        # per-layer analysis window (see opaque_rect above); default = PRE
        w0, w1 = spec.get("window", [0, PRE_END - 1])
        win = frames[max(0, w0):min(PRE_END, w1 + 1)]
        med = temporal_median(win, box)
        hsv = cv2.cvtColor(med, cv2.COLOR_BGR2HSV)
        V = hsv[:, :, 2].astype(np.int16)
        S = hsv[:, :, 1].astype(np.int16)
        Hh = hsv[:, :, 0].astype(np.int16)
        tol = int(spec.get("tol", 8))
        stroke_mode = spec.get("stroke_mode", "temporal")
        # -- region owned by ANOTHER layer (e.g. an animated sticker that sits
        #    next to the text).  None of it may leak into this plate.
        excl = np.zeros((ty1 - ty0, tx1 - tx0), np.uint8)
        for bx0, by0, bx1, by1 in spec.get("exclude_boxes", []):
            # clamp to the ROI: a box that starts ABOVE the ROI would slice
            # with a negative index and silently exclude NOTHING
            xa, xb = max(0, bx0 - tx0), min(tx1 - tx0, bx1 - tx0)
            ya, yb = max(0, by0 - ty0), min(ty1 - ty0, by1 - ty0)
            if xb > xa and yb > ya:
                excl[ya:yb, xa:xb] = 1

        # -- white glyph bodies: white components in the median that look like
        #    glyphs.  A moving white garment is NOT in the median (it averages
        #    out), so this is far cleaner than a brightness threshold.
        white_v = int(spec.get("white_v", 238))
        white = (((V > white_v) & (S < 60)) & (excl == 0)).astype(np.uint8)
        n, l, st, _ = cv2.connectedComponentsWithStats(
            cv2.morphologyEx(white, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8)), 8)
        letters = np.zeros_like(white)
        # 字形尺寸上限：默认 70x90 是按「白字小标题」定的；大号标题（字高 ~100px）
        # 会被全部丢掉（实测 0 个字形）。可用 max_glyph_h / max_glyph_w 放宽。
        # 面积下限同理默认 40，可用 min_glyph_area 放宽。
        min_area = int(spec.get("min_glyph_area", 40))
        max_h = int(spec.get("max_glyph_h", 70))
        max_w = int(spec.get("max_glyph_w", 90))
        for j in range(1, n):
            x, y, w, h, area = st[j]
            if area >= min_area and h <= max_h and w <= max_w:
                letters[l == j] = 1
        letters = fill_small_holes(letters, int(spec.get("max_hole", 12)))
        letters[excl > 0] = 0
        print(f"  white glyph comps kept: {int(letters.sum())} px")

        # -- coloured sticker next to the text: saturated colour signature
        #
        # `red_v` (default 60) is the value floor.  A pure-red glyph sits at
        # V ~= 255, while a red-haired subject photographed under the same
        # light sits at V ~= 70-90 -- at the default floor the HAIR is swept
        # into the plate as a "sticker".  Raising the floor to ~150 keeps the
        # glyph and drops the hair; measured on one reel: 4 comps / 1268 px
        # at V>150 vs 6 comps / 2820 px (two of them hair) at V>60.
        red_v = int(spec.get("red_v", 60))
        # A sticker next to the text is not always red (a green heart, a blue
        # flag).  `hue_ranges` overrides the red rule with explicit hue bands;
        # the default keeps the original red-only behaviour.
        sat_min = int(spec.get("sat_min", 130))
        bands = [] if spec.get("no_sticker") else (
            spec.get("hue_ranges") or [[0, 12], [168, 180]])
        hm = np.zeros_like(Hh, bool)
        for lo, hi in bands:
            hm |= (Hh >= lo) & (Hh <= hi)
        red = ((hm & (S > sat_min) & (V > red_v)) & (excl == 0)).astype(np.uint8)
        n2, l2, st2, _ = cv2.connectedComponentsWithStats(
            cv2.morphologyEx(red, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8)), 8)
        colour = np.zeros_like(red)
        for j in range(1, n2):
            if st2[j, 4] >= int(spec.get("min_red_area", 300)):
                colour[l2 == j] = 1
        if colour.sum():
            ys, xs = np.nonzero(colour)
            ey0, ey1 = int(ys.min()), int(ys.max()) + 1
            ex0, ex1 = int(xs.min()), int(xs.max()) + 1
            # the white artwork inside the coloured sticker belongs to it too
            inner = np.zeros_like(colour)
            inner[ey0:ey1, ex0:ex1] = white[ey0:ey1, ex0:ex1]
            colour = colour | inner
            print(f"  coloured sticker: {int(colour.sum())} px "
                  f"bbox native x{ex0+tx0}..{ex1+tx0} y{ey0+ty0}..{ey1+ty0}")
        else:
            print("  no coloured sticker found")

        # -- dark stroke.
        #
        #    LEGACY ("temporal"): dark AND next to a glyph AND temporally
        #    stable.  A fixed value threshold cannot separate the stroke from
        #    the black hair behind the text; temporal stability can.
        #
        #    "geometric": the stroke is a hard black band that hugs the glyph
        #    body (~2 px).  The legacy rule is wrong on a moving scene: its
        #    15 px ring reaches far into the background, the stability gate
        #    then throws away the outer, anti-aliased half of the REAL
        #    stroke, and `glyph_edge` -- which has no gate at all -- drags
        #    the dark letter COUNTERS in as opaque black blobs.  Measured on
        #    one reel: 886 counter px, every single one of them inside the
        #    15 px ring, 738 of them darker than V=120 -- those become black
        #    holes inside the letters and the caption reads as "blurry".
        #
        #    The geometric rule: everything very dark within `stroke_radius`
        #    px of the white glyph body is stroke, and the counters (holes
        #    enclosed by the glyph union) are NEVER opaque -- they are real
        #    holes in the graphic, so the new background shows through.
        if stroke_mode == "geometric":
            counters = enclosed_holes(letters, int(spec.get("counter_min", 20)))
            stroke_v = int(spec.get("stroke_v", 40))
            radius = int(spec.get("stroke_radius", 2))
            ring = cv2.dilate(letters, np.ones((2 * radius + 1,) * 2, np.uint8))
            base = (letters == 0) & (counters == 0) & (excl == 0)
            stroke = ((V < stroke_v) & (ring > 0) & base).astype(np.uint8)
            stroke = cv2.morphologyEx(stroke, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
            # the white glyph's own antialiased ring: the transition from the
            # white body to the black stroke, still part of the graphic
            glyph_edge = ((cv2.dilate(letters, np.ones((3, 3), np.uint8)) > 0)
                          & base & (V < 235)).astype(np.uint8)
            print(f"  dark stroke (geometric): {int(stroke.sum())} px "
                  f"(V<{stroke_v}, within {radius} px of a glyph); "
                  f"counters excluded {int(counters.sum())} px")
        else:
            stable = stability(win, box, [tol])[tol]
            outline_v = int(spec.get("outline_v", 120))
            # 环宽默认 15px（细描边够用）。大号黑字（笔画宽 40–60px）用 15px 环
            # 只会抠到笔画外沿，字身被漏成空心；可用 stroke_ring 放宽。
            ring_px = int(spec.get("stroke_ring", 15))
            ring = cv2.dilate(letters, np.ones((ring_px, ring_px), np.uint8))
            stroke = ((V < outline_v) & (ring > 0) & stable).astype(np.uint8)
            stroke = cv2.morphologyEx(stroke, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
            n3, l3, st3, _ = cv2.connectedComponentsWithStats(stroke, 8)
            keep = np.zeros_like(stroke)
            for j in range(1, n3):
                if st3[j, 4] >= 30:
                    keep[l3 == j] = 1
            stroke = keep
            print(f"  dark stroke: {int(stroke.sum())} px, {n3-1} comps "
                  f"(value<{outline_v}, next to a glyph, temporally stable)")

            # -- the white glyph's own antialiased ring sits between the glyph
            #    and the stroke: it is part of the opaque graphic, not a
            #    transition against the far background.
            stroke_near = cv2.dilate(stroke, np.ones((7, 7), np.uint8))
            glyph_edge = ((cv2.dilate(letters, np.ones((7, 7), np.uint8))
                           & stroke_near) & (V < 235)).astype(np.uint8)

        core = (letters | stroke | glyph_edge | colour).astype(np.uint8)
        core = cv2.morphologyEx(core, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
        # NOT fill_holes(): the counters of a/o/p are legitimate holes.
        print(f"  core: {int(core.sum())} px")

        # plates: the coloured sticker first (it owns its own outer matte),
        # then the text as ONE plate -- the white body and its dark stroke are
        # both opaque and their mutual transition is already in the median.
        big = cv2.dilate(core, np.ones((3, 3), np.uint8))
        far = (cv2.erode((1 - big).astype(np.uint8), np.ones((3, 3), np.uint8)) > 0)
        if far.sum() < 50:                       # letters are close together
            far = (cv2.erode((1 - big).astype(np.uint8), np.ones((1, 1), np.uint8)) > 0)
        B = nearest_field(far, med.astype(np.float32))
        P = nearest_field(core, med.astype(np.float32))
        col, a = matte(med.astype(np.float32), core, P=P, B=B,
                       far_erode=1, band_dilate=3)
        cbb = bbox_of(core)
        if cbb is None:
            raise SystemExit(f"layer {name}: empty core")
        # The sub-pixel matte lives in a 3 px band AROUND the core.  Cropping
        # the plate to the core box cuts that band in half and leaves a hard
        # 1 px edge where the alpha is still > 0 -- `pad` widens the crop so
        # the transition band survives.  Default 0 keeps the old behaviour.
        pad = int(spec.get("pad", 0))
        if pad:
            cbb = [max(0, cbb[0] - pad), max(0, cbb[1] - pad),
                   min(med.shape[1], cbb[2] + pad), min(med.shape[0], cbb[3] + pad)]
        # the plate lives inside the band; the bbox is reported in native
        # (full-frame) coordinates so compose/verify can place it directly
        bb = save_layer(name, col[cbb[1]:cbb[3], cbb[0]:cbb[2]],
                        a[cbb[1]:cbb[3], cbb[0]:cbb[2]] * 255,
                        (tx0 + cbb[0], ty0 + cbb[1], tx0 + cbb[2], ty0 + cbb[3]),
                        pre_cropped=True)
        plates.append({"name": name, "file": f"{name}.png", "bbox": bb,
                       "from": spec.get("from", 0),
                       "to": spec.get("to", PRE_END - 1), "z": spec.get("z", 0)})
        # keep the legacy keys so older verify scripts still work
        geom["TITLE_FILL_BBOX"] = bb
        geom.setdefault("TITLE_STROKE_BBOX", bb)

    # ============================================================ animated sticker
    elif kind == "animated_sticker":
        # A burned-in sticker that ANIMATES (a rotating badge, a pulsing
        # heart, ...).  The temporal median over the static window blends its
        # animation phases into a ghost, so such a sticker has to be
        # extracted PER FRAME -- exactly like the countdown digits.
        #
        # The box of every sticker is FIXED (given in the spec): the plate is
        # never tracked, translated or rescaled from frame to frame, only
        # its pixels change.
        boxes = spec["boxes"]
        w0, w1 = spec.get("window", [0, PRE_END - 1])
        red_s = int(spec.get("red_s", spec.get("sat_min", 130)))
        red_v = int(spec.get("red_v", 60))
        red_h = int(spec.get("red_h", 12))
        # A sticker is not always red -- a green heart, a blue flag.  When the
        # spec gives explicit `hue_ranges` (OpenCV hue 0..180), use them
        # instead of the red band; the default keeps red-only behaviour.
        hue_ranges = spec.get("hue_ranges")
        os.makedirs(f"{LAY}/{name}", exist_ok=True)
        full = [[] for _ in range(C)]
        areas = []
        for t in range(max(0, w0), min(w1, C - 1) + 1):
            fr = frames[t]
            for bi, (bx0, by0, bx1, by1) in enumerate(boxes):
                sub = fr[by0:by1, bx0:bx1]
                if sub.size == 0:
                    continue
                sh = cv2.cvtColor(sub, cv2.COLOR_BGR2HSV)
                hm = np.zeros(sh[:, :, 0].shape, bool)
                if hue_ranges:
                    for lo, hi in hue_ranges:
                        hm |= (sh[:, :, 0] >= lo) & (sh[:, :, 0] <= hi)
                else:
                    hm = (sh[:, :, 0] < red_h) | (sh[:, :, 0] > 180 - red_h)
                r = (hm & (sh[:, :, 1] > red_s) & (sh[:, :, 2] > red_v)).astype(np.uint8)
                cnts, _ = cv2.findContours(r, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
                if not cnts:
                    continue
                c = max(cnts, key=cv2.contourArea)
                if cv2.contourArea(c) < 100:
                    continue
                # the silhouette of a sticker is convex (a ball, a badge):
                # the convex hull of its saturated core is its outline, so a
                # shaded rim that drops out of the colour mask still lands
                # inside the opaque region
                hull = np.zeros_like(r)
                cv2.fillConvexPoly(hull, cv2.convexHull(c), 1)
                core = hull.astype(np.uint8)
                M = sub.astype(np.float32)
                far = (cv2.erode((1 - core).astype(np.uint8),
                                 np.ones((3, 3), np.uint8)) > 0)
                B = nearest_field(far, M)
                P = nearest_field(core, M)
                band = ((cv2.dilate(core, np.ones((3, 3), np.uint8))
                         & (1 - core)).astype(np.float32))
                a = np.where(core > 0, 1.0, projection_alpha(M, P, B, band)).astype(np.float32)
                col = edge_colour(M, P, a)
                rgba = np.dstack([np.clip(col, 0, 255).astype(np.uint8),
                                  np.clip(a * 255, 0, 255).astype(np.uint8)])
                cv2.imwrite(f"{LAY}/{name}/{name}_{t:04d}_{bi}.png", rgba)
                full[t].append([bx0, by0, bx1, by1])
                areas.append(int(core.sum()))
        if areas:
            print(f"  animated sticker: {len(areas)} sticker-plates over frames "
                  f"{w0}..{min(w1, C - 1)}, {len(boxes)} fixed box(es), "
                  f"core area min={min(areas)} max={max(areas)}")
        ANIM.append({"name": name, "dir": name, "from": w0, "to": w1,
                     "z": spec.get("z", 0), "boxes": full})

    # ============================================================ white digit
    elif kind == "white_digit":
        dx0, dy0, dx1, dy1 = spec["roi"]
        w0, w1 = spec["window"]
        white_v = int(spec.get("white_v", 235))
        roi = (dx0, dy0, dx1, dy1)
        Wt = np.zeros((w1 - w0 + 1, dy1 - dy0, dx1 - dx0), np.uint8)
        for k in range(w0, w1 + 1):
            r = frames[k][dy0:dy1, dx0:dx1]
            hsv = cv2.cvtColor(r, cv2.COLOR_BGR2HSV)
            Wt[k - w0] = ((hsv[:, :, 2] > white_v) & (hsv[:, :, 1] < 70)).astype(np.uint8)

        # -- glyph discovery: union of sliding-window per-pixel medians.  A
        #    pixel that is white in every frame of a segment has median 1; the
        #    skin that flashes past has median 0 and drops out.
        half = 5
        Gu = np.zeros_like(Wt[0])
        for t in range(len(Wt)):
            a, b = max(0, t - half), min(len(Wt), t + half + 1)
            Gu |= (np.median(Wt[a:b], axis=0) > 0.5).astype(np.uint8)
        Gu = cv2.morphologyEx(Gu, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
        n, l, st, _ = cv2.connectedComponentsWithStats(Gu, 8)
        # A counter can be a MULTI-COMPONENT glyph set: "3" followed by three
        # separate bullets is four white components, and keeping only the
        # largest one silently drops the bullets.  `glyph_min_area` keeps every
        # component at or above that area; the default (0) keeps the old
        # "largest component only" behaviour.
        gmin = int(spec.get("glyph_min_area", 0))
        if gmin > 0:
            keep = np.zeros_like(Gu)
            for j in range(1, n):
                if st[j, 4] >= gmin:
                    keep[l == j] = 1
            Gu = keep
        else:
            big = 1 + int(np.argmax(st[1:, 4]))
            Gu = (l == big).astype(np.uint8)
        R = cv2.dilate(Gu, np.ones((9, 9), np.uint8)) > 0

        # -- value changes: XOR of consecutive white masks restricted to the
        #    glyph region.  Background motion outside the glyph is ignored.
        #    The threshold is a magic number in the original: it was measured
        #    on a reel whose digit swap moved ~900 px, but a narrower glyph
        #    swaps far fewer pixels (measured 382 px for "3.." -> "2..") and a
        #    fixed 400 would silently merge two DIFFERENT digits into one
        #    segment -- the median of "3" and "2" is neither of them.  The
        #    threshold is therefore spec-configurable; the default keeps the
        #    previous behaviour.
        change_thresh = int(spec.get("change_thresh", 400))
        changes = []
        for i in range(1, len(Wt)):
            x = int((np.abs(Wt[i].astype(int) - Wt[i - 1].astype(int)) * R).sum())
            if x > change_thresh:
                changes.append(w0 + i)
        bounds = [w0] + changes + [w1 + 1]
        windows = [[bounds[i], bounds[i + 1] - 1] for i in range(len(bounds) - 1)]
        print(f"  digit windows: {windows}")

        boxes, present = [], []
        for a, b in windows:
            G = (np.median(Wt[a - w0:b - w0 + 1], axis=0) > 0.5).astype(np.uint8)
            ys, xs = np.nonzero(G)
            if len(ys) < 150:
                # One placeholder PER FRAME, not per window: boxes/present are
                # indexed by (t - w0) below, so a single placeholder for an
                # empty window shifts every later window and can run past the
                # end of the list (IndexError at the final mapping loop).
                for _ in range(a, b + 1):
                    boxes.append(None)
                    present.append(False)
                continue
            gx0, gx1 = int(xs.min()), int(xs.max()) + 1
            gy0, gy1 = int(ys.min()), int(ys.max()) + 1
            bb = [dx0 + gx0, dy0 + gy0, dx0 + gx1, dy0 + gy1]
            # the dark stroke around the glyph.
            #
            # The v2 original used  (V < 120) & dilate(G, 15x15): a wide ring
            # with a high value ceiling.  When the counter is printed on dark
            # clothing -- a countdown sitting on black shorts -- that rule
            # sweeps the SHORTS into the plate: measured on such a reel the
            # extracted plate was 67.9% opaque and 33.1% of it (901 px) was
            # shorts-coloured, i.e. a piece of the original person's clothing.
            #
            # The stroke is a thin band hugging the glyph and it is burned in.
            # Measured radial profile around the glyph (distance in px from the
            # white core):
            #     1..2  median V 112   antialiased glyph edge
            #     2..3  median V   2   <- the stroke
            #     3..4  median V   8   <- the stroke
            #     4..6  median V  27   <- the shorts
            #     6..9  median V  32   <- the shorts
            # so a tight radius plus a low value ceiling separates them.
            seg_frames = frames[a:b + 1]
            med = temporal_median(seg_frames, roi)
            hsv = cv2.cvtColor(med, cv2.COLOR_BGR2HSV)
            V = hsv[:, :, 2].astype(np.int16)
            stroke_v = int(spec.get("stroke_v", 20))
            stroke_dilate = int(spec.get("stroke_dilate", 7))
            ring = cv2.dilate(G, np.ones((stroke_dilate, stroke_dilate), np.uint8)) > 0
            outline = ((V < stroke_v) & ring).astype(np.uint8)
            stroke_near = cv2.dilate(outline, np.ones((7, 7), np.uint8))
            glyph_edge = ((cv2.dilate(G, np.ones((7, 7), np.uint8)) & stroke_near)
                          & (V < 235)).astype(np.uint8)
            # NOT fill_holes(): the counter of a "0"/"8" is a legitimate hole,
            # and a blanket flood-fill would freeze the scene inside it
            # (skill 4.2, pitfall 11).  Only pinholes are closed.
            core = fill_small_holes(
                cv2.morphologyEx(G | outline | glyph_edge,
                                 cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8)),
                int(spec.get("max_hole", 12)))
            # The crop must include the WHOLE dark stroke: the stroke of a
            # heavy countdown is ~8 px wide, and a hard-coded pad of 4 cut its
            # outer half, leaving a thin ring.  Spec-configurable, default 4.
            pad = int(spec.get("pad", 4))
            bx0 = max(dx0, bb[0] - pad)
            by0 = max(dy0, bb[1] - pad)
            bx1 = min(dx1, bb[2] + pad)
            by1 = min(dy1, bb[3] + pad)
            sub = med[by0 - dy0:by1 - dy0, bx0 - dx0:bx1 - dx0].astype(np.float32)
            subcore = core[by0 - dy0:by1 - dy0, bx0 - dx0:bx1 - dx0]
            P = nearest_field(subcore, sub)
            far = (cv2.erode((1 - subcore).astype(np.uint8),
                             np.ones((3, 3), np.uint8)) > 0)
            B = nearest_field(far, sub)
            band = ((cv2.dilate(subcore, np.ones((3, 3), np.uint8))
                     & (1 - subcore)).astype(np.float32))
            a_d = np.where(subcore > 0, 1.0,
                           projection_alpha(sub, P, B, band)).astype(np.float32)
            rgba = np.dstack([np.clip(edge_colour(sub, P, a_d), 0, 255).astype(np.uint8),
                              np.clip(a_d * 255, 0, 255).astype(np.uint8)])
            for t in range(a, b + 1):
                cv2.imwrite(f"{LAY}/digit/d{t:04d}.png", rgba)
                boxes.append([bx0, by0, bx1, by1])
                present.append(True)
            print(f"  segment f{a}..f{b}: glyph {int(G.sum())}px core {int(core.sum())}px "
                  f"bbox {[dx0+gx0, dy0+gy0, dx0+gx1, dy0+gy1]}")
        # frames outside the windows have no digit
        full_boxes = [None] * C
        full_present = [False] * C
        if len(present) != w1 - w0 + 1:
            print(f"  [warn] digit 索引长度 {len(present)} != 窗口长度 {w1 - w0 + 1}，"
                  f"按实际长度裁剪映射")
        for t in range(C):
            idx = t - w0
            if 0 <= idx < len(present) and present[idx]:
                full_boxes[t] = boxes[idx]
                full_present[t] = True
        json.dump({"boxes": full_boxes, "present": full_present,
                   "windows": windows, "fill_bgr": [255.0, 255.0, 255.0]},
                  open(f"{LAY}/digit_meta.json", "w"))
        geom["DIGIT_ROI"] = [dx0, dy0, dx1, dy1]
        geom["DIGIT_WINDOWS"] = windows
        # the digit is composited per frame, it is not a fixed plate
        geom["DIGIT_DYNAMIC"] = True

    # ============================================================ colour text
    elif kind == "color_text":
        # A caption whose SHAPE never moves but whose FILL colour pulses
        # (orange -> yellow -> orange, ~3 s period on the reels seen so far).
        #
        # A static plate cannot represent it: the temporal median blends the
        # phases into a colour that never appears on screen, and picking one
        # frame freezes the animation.  So the ALPHA comes from the median (the
        # shape is static) and the COLOUR is taken from every frame -- the
        # plate is written per frame and composited through anim_meta.json.
        #
        # The glyph mask is the AND over the whole window of "bright fill OR
        # white outline".  A moving garment is bright in some frames and not in
        # others, so it never survives the AND; the caption does.
        tx0, ty0, tx1, ty1 = spec["roi"]
        box = (tx0, ty0, tx1, ty1)
        w0, w1 = spec.get("window", [0, PRE_END - 1])
        w0, w1 = max(0, w0), min(PRE_END - 1, w1)
        win = frames[w0:w1 + 1]
        v_min = int(spec.get("v_min", 225))
        s_min = int(spec.get("s_min", 80))
        h_lo, h_hi = spec.get("hue", [6, 42])
        white_v = int(spec.get("white_v", 238))
        white_s = int(spec.get("white_s", 60))
        acc = np.ones((ty1 - ty0, tx1 - tx0), bool)
        for fr in win:
            hsv = cv2.cvtColor(fr[ty0:ty1, tx0:tx1], cv2.COLOR_BGR2HSV)
            Hh = hsv[:, :, 0].astype(np.int16)
            S = hsv[:, :, 1].astype(np.int16)
            V = hsv[:, :, 2].astype(np.int16)
            acc &= (V > v_min) & (((S > s_min) & (Hh >= h_lo) & (Hh <= h_hi))
                                  | ((V > white_v) & (S < white_s)))
        excl = np.zeros((ty1 - ty0, tx1 - tx0), np.uint8)
        for bx0, by0, bx1, by1 in spec.get("exclude_boxes", []):
            xa, xb = max(0, bx0 - tx0), min(tx1 - tx0, bx1 - tx0)
            ya, yb = max(0, by0 - ty0), min(ty1 - ty0, by1 - ty0)
            if xb > xa and yb > ya:
                excl[ya:yb, xa:xb] = 1
        acc &= (excl == 0)
        n, l, st, _ = cv2.connectedComponentsWithStats(
            cv2.morphologyEx(acc.astype(np.uint8), cv2.MORPH_CLOSE,
                             np.ones((3, 3), np.uint8)), 8)
        letters = np.zeros(acc.shape, np.uint8)
        min_area = int(spec.get("min_glyph_area", 200))
        for j in range(1, n):
            if st[j, 4] >= min_area:
                letters[l == j] = 1
        # Pinholes only: the counters of a/o/p/e are real holes in the graphic.
        letters = fill_small_holes(letters, int(spec.get("max_hole", 200)))
        letters[excl > 0] = 0
        if not letters.sum():
            raise SystemExit(f"layer {name}: empty core")
        med = temporal_median(win, box)
        core = cv2.morphologyEx(letters, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
        big = cv2.dilate(core, np.ones((3, 3), np.uint8))
        far = (cv2.erode((1 - big).astype(np.uint8), np.ones((3, 3), np.uint8)) > 0)
        if far.sum() < 50:
            far = (cv2.erode((1 - big).astype(np.uint8), np.ones((1, 1), np.uint8)) > 0)
        B = nearest_field(far, med.astype(np.float32))
        P = nearest_field(core, med.astype(np.float32))
        _col, a = matte(med.astype(np.float32), core, P=P, B=B,
                        far_erode=1, band_dilate=3)
        cbb = bbox_of(core)
        pad = int(spec.get("pad", 4))
        cbb = [max(0, cbb[0] - pad), max(0, cbb[1] - pad),
               min(med.shape[1], cbb[2] + pad), min(med.shape[0], cbb[3] + pad)]
        bb = [tx0 + cbb[0], ty0 + cbb[1], tx0 + cbb[2], ty0 + cbb[3]]
        os.makedirs(f"{LAY}/{name}", exist_ok=True)
        full = [[] for _ in range(C)]
        for t in range(w0, w1 + 1):
            sub = frames[t][ty0:ty1, tx0:tx1].astype(np.float32)
            Pt = nearest_field(core, sub)
            col = edge_colour(sub, Pt, a)
            rgba = np.dstack([
                np.clip(col[cbb[1]:cbb[3], cbb[0]:cbb[2]], 0, 255).astype(np.uint8),
                np.clip(a[cbb[1]:cbb[3], cbb[0]:cbb[2]] * 255, 0, 255).astype(np.uint8)])
            cv2.imwrite(f"{LAY}/{name}/{name}_{t:04d}_0.png", rgba)
            full[t].append(bb)
        ANIM.append({"name": name, "dir": name, "from": w0, "to": w1,
                     "z": spec.get("z", 0), "boxes": full})
        print(f"  colour text: core {int(core.sum())} px, {w1 - w0 + 1} per-frame "
              f"plates, bbox {bb}")

    # ============================================================ colour digit
    elif kind == "color_digit":
        # Countdown digits whose FILL and OUTLINE both pulse in colour, and
        # which can VANISH for a few frames between two values.
        #
        # white_digit cannot see them (its mask is hard-coded to low-saturation
        # white) and it writes ONE plate per window, so a window that contains
        # a gap would paste a digit on frames that never had one.  Here the
        # plate is built PER FRAME: presence, shape and colour all come from the
        # frame itself; only the outline SHAPE is pooled over the segment, so a
        # dark garment sliding past cannot be mistaken for the outline.
        dx0, dy0, dx1, dy1 = spec["roi"]
        roi = (dx0, dy0, dx1, dy1)
        w0, w1 = spec.get("window", [0, PRE_END - 1])
        w0, w1 = max(0, w0), min(C - 1, w1)
        col = spec.get("color", {})
        v_min = int(col.get("v_min", 230))
        s_min = int(col.get("s_min", 100))
        h_lo, h_hi = col.get("hue", [8, 40])
        min_px = int(spec.get("min_glyph_px", 400))
        out_v = int(spec.get("outline_v", 120))
        out_s = int(spec.get("outline_s", 120))
        out_r = int(spec.get("outline_radius", 8))
        out_frac = float(spec.get("outline_frac", 0.5))

        fills, present_t = [], []
        for t in range(w0, w1 + 1):
            hsv = cv2.cvtColor(frames[t][dy0:dy1, dx0:dx1], cv2.COLOR_BGR2HSV)
            Hh = hsv[:, :, 0].astype(np.int16)
            S = hsv[:, :, 1].astype(np.int16)
            V = hsv[:, :, 2].astype(np.int16)
            f = ((V > v_min) & (S > s_min) & (Hh >= h_lo) & (Hh <= h_hi)).astype(np.uint8)
            f = cv2.morphologyEx(f, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
            nn, ll, ss, _ = cv2.connectedComponentsWithStats(f, 8)
            g = np.zeros_like(f)
            for j in range(1, nn):
                if ss[j, 4] >= min_px:
                    g[ll == j] = 1
            fills.append(g)
            present_t.append(bool(g.sum()))
        # segments of consecutive present frames
        segs, start = [], None
        for i, p in enumerate(present_t):
            if p and start is None:
                start = i
            if (not p) and start is not None:
                segs.append((w0 + start, w0 + i - 1))
                start = None
        if start is not None:
            segs.append((w0 + start, w0 + len(present_t) - 1))
        print(f"  digit segments: {segs}")

        full_boxes = [None] * C
        full_present = [False] * C
        for a, b in segs:
            G = (np.median(np.stack(fills[a - w0:b - w0 + 1]), axis=0) > 0.5).astype(np.uint8)
            ring = ((cv2.dilate(G, np.ones((2 * out_r + 1,) * 2, np.uint8)) > 0)
                    & (G == 0))
            dark = np.zeros(G.shape, np.float32)
            for t in range(a, b + 1):
                hsv = cv2.cvtColor(frames[t][dy0:dy1, dx0:dx1], cv2.COLOR_BGR2HSV)
                S = hsv[:, :, 1].astype(np.int16)
                V = hsv[:, :, 2].astype(np.int16)
                dark += ((V < out_v) & (S < out_s)).astype(np.float32)
            outline = ((ring > 0) & (dark >= out_frac * (b - a + 1))).astype(np.uint8)
            outline = cv2.morphologyEx(outline, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
            core = fill_small_holes(
                cv2.morphologyEx(G | outline, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8)),
                int(spec.get("max_hole", 12)))
            ys, xs = np.nonzero(core)
            if len(ys) == 0:
                continue
            pad = int(spec.get("pad", 4))
            bx0 = max(dx0, dx0 + int(xs.min()) - pad)
            by0 = max(dy0, dy0 + int(ys.min()) - pad)
            bx1 = min(dx1, dx0 + int(xs.max()) + 1 + pad)
            by1 = min(dy1, dy0 + int(ys.max()) + 1 + pad)
            sub_core = core[by0 - dy0:by1 - dy0, bx0 - dx0:bx1 - dx0]
            for t in range(a, b + 1):
                sub = frames[t][by0:by1, bx0:bx1].astype(np.float32)
                P = nearest_field(sub_core, sub)
                far = (cv2.erode((1 - sub_core).astype(np.uint8),
                                 np.ones((3, 3), np.uint8)) > 0)
                B = nearest_field(far, sub)
                band = ((cv2.dilate(sub_core, np.ones((3, 3), np.uint8))
                         & (1 - sub_core)).astype(np.float32))
                a_d = np.where(sub_core > 0, 1.0,
                               projection_alpha(sub, P, B, band)).astype(np.float32)
                rgba = np.dstack([np.clip(edge_colour(sub, P, a_d), 0, 255).astype(np.uint8),
                                  np.clip(a_d * 255, 0, 255).astype(np.uint8)])
                cv2.imwrite(f"{LAY}/digit/d{t:04d}.png", rgba)
                full_boxes[t] = [bx0, by0, bx1, by1]
                full_present[t] = True
            print(f"  segment f{a}..f{b}: glyph {int(G.sum())}px outline "
                  f"{int(outline.sum())}px core {int(core.sum())}px bbox "
                  f"{[bx0, by0, bx1, by1]}")
        json.dump({"boxes": full_boxes, "present": full_present,
                   "windows": [list(s) for s in segs], "fill_bgr": [255.0, 255.0, 255.0]},
                  open(f"{LAY}/digit_meta.json", "w"))
        geom["DIGIT_ROI"] = [dx0, dy0, dx1, dy1]
        geom["DIGIT_WINDOWS"] = [list(s) for s in segs]
        geom["DIGIT_DYNAMIC"] = True

    # ============================================================ static art
    elif kind == "static_art":
        # A large, hard-edged, OPAQUE illustration burned over the subject.
        #
        # opaque_rect would paste the subject's pixels with it (the original
        # person is underneath), and the four colour-based layer types cannot
        # see it.  What separates the art from the scene is TIME: the art is
        # frozen for the whole PRE window, and it is GONE after the cut.  A
        # static wall is frozen too -- but it looks the same before and after
        # the cut.  So:
        #
        #     art = stable inside PRE  AND  PRE median != POST median
        #
        # The remaining false positives are the parts of the static background
        # that the subject covers only on one side of the cut (a door strip);
        # `exclude_boxes` removes those explicitly.
        #
        # `post_moving: true` switches the second half of the test from "PRE
        # median != POST median" to "this spot is MOVING after the cut".  Use it
        # when the reel's own POST section wears a same-coloured costume (a
        # witch hat in both halves, say): the median test then reads the hat as
        # background and bites holes out of it.  A wall stays frozen after the
        # cut, so it is still excluded.
        ax0, ay0, ax1, ay1 = spec["roi"]
        w0, w1 = spec.get("window", [0, PRE_END - 1])
        w0, w1 = max(0, w0), min(PRE_END - 1, w1)
        allf = all_frames()
        pw = spec.get("post_window", [PRE_END, len(allf) - 1])
        p0, p1 = max(0, int(pw[0])), min(len(allf) - 1, int(pw[1]))
        if p1 < p0:
            raise SystemExit(f"layer {name}: post_window {pw} has no frames")
        pre = np.stack([frames[t][ay0:ay1, ax0:ax1] for t in range(w0, w1 + 1)]).astype(np.int16)
        post = np.stack([allf[t][ay0:ay1, ax0:ax1] for t in range(p0, p1 + 1)]).astype(np.int16)
        mpre = np.median(pre, axis=0)
        mpost = np.median(post, axis=0)
        dev = np.abs(pre - mpre.astype(np.int16)).max(axis=3)
        stable = (dev <= int(spec.get("stable_tol", 30))).mean(axis=0) >= float(spec.get("stable_frac", 0.90))
        if spec.get("post_moving"):
            prange = (post.max(axis=0) - post.min(axis=0)).max(axis=2)
            m = (stable & (prange > int(spec.get("post_tol", 14)))).astype(np.uint8)
            how = f"POST range > {int(spec.get('post_tol', 14))}"
        else:
            diff = np.abs(mpre - mpost).max(axis=2)
            m = (stable & (diff > int(spec.get("diff_tol", 45)))).astype(np.uint8)
            how = f"PRE/POST median diff > {int(spec.get('diff_tol', 45))}"
        # A static wall is only excluded where it looks the SAME before and
        # after the cut.  Where the subject covers it on one side only (the
        # bottom-right corner of a reel whose subject steps aside), the
        # difference test lets the wall through.  `bg_like` drops bright,
        # unsaturated pixels -- the art's own white areas are interior, so
        # `fill_enclosed` below puts them back; a wall touching the ROI border
        # is not enclosed and stays out.
        bg = spec.get("bg_like")
        if bg:
            hsv_pre = cv2.cvtColor(mpre.astype(np.uint8), cv2.COLOR_BGR2HSV)
            wall = ((hsv_pre[:, :, 2].astype(np.int16) > int(bg.get("v_min", 170)))
                    & (hsv_pre[:, :, 1].astype(np.int16) < int(bg.get("s_max", 45))))
            m[wall] = 0
        for bx0, by0, bx1, by1 in spec.get("exclude_boxes", []):
            xa, xb = max(0, bx0 - ax0), min(ax1 - ax0, bx1 - ax0)
            ya, yb = max(0, by0 - ay0), min(ay1 - ay0, by1 - ay0)
            if xb > xa and yb > ya:
                m[ya:yb, xa:xb] = 0
        m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        k = int(spec.get("close", 11))
        m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((k, k), np.uint8))
        if spec.get("fill_holes", True):
            m = fill_enclosed(m)
        n, l, st, _ = cv2.connectedComponentsWithStats(m, 8)
        min_area = int(spec.get("min_area", 20000))
        core = np.zeros_like(m)
        for j in range(1, n):
            if st[j, 4] >= min_area:
                core[l == j] = 1
        if not core.sum():
            raise SystemExit(f"layer {name}: empty core")
        med = mpre.astype(np.uint8)
        big = cv2.dilate(core, np.ones((3, 3), np.uint8))
        far = (cv2.erode((1 - big).astype(np.uint8), np.ones((3, 3), np.uint8)) > 0)
        B = nearest_field(far, med.astype(np.float32))
        P = nearest_field(core, med.astype(np.float32))
        col, a = matte(med.astype(np.float32), core, P=P, B=B,
                       far_erode=1, band_dilate=3)
        cbb = bbox_of(core)
        pad = int(spec.get("pad", 4))
        cbb = [max(0, cbb[0] - pad), max(0, cbb[1] - pad),
               min(med.shape[1], cbb[2] + pad), min(med.shape[0], cbb[3] + pad)]
        bb = save_layer(name, col[cbb[1]:cbb[3], cbb[0]:cbb[2]],
                        a[cbb[1]:cbb[3], cbb[0]:cbb[2]] * 255,
                        (ax0 + cbb[0], ay0 + cbb[1], ax0 + cbb[2], ay0 + cbb[3]),
                        pre_cropped=True)
        plates.append({"name": name, "file": f"{name}.png", "bbox": bb,
                       "from": spec.get("from", 0),
                       "to": spec.get("to", PRE_END - 1), "z": spec.get("z", 0)})
        print(f"  static art: core {int(core.sum())} px "
              f"(stable {stable.mean() * 100:.1f}% of ROI, {how}, "
              f"POST window f{p0}..f{p1})")

    else:
        raise SystemExit(f"unknown layer type {kind}")

json.dump(geom, open(f"{LAY}/overlay_geom.json", "w"), indent=2)
# compose_splice_yuv.py 无条件读 digit_meta.json；没有倒计时层时也要给一个空表，
# 否则任何不含 white_digit 的 spec 都会让合成器 FileNotFoundError。
if not os.path.exists(f"{LAY}/digit_meta.json"):
    json.dump({"boxes": [None] * C, "present": [False] * C, "windows": [],
               "fill_bgr": [255.0, 255.0, 255.0]},
              open(f"{LAY}/digit_meta.json", "w"))
if ANIM:
    json.dump({"layers": ANIM}, open(f"{LAY}/anim_meta.json", "w"))
print("\nplates:", json.dumps(plates, indent=2))
print("done")
