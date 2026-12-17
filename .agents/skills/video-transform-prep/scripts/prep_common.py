#!/usr/bin/env python3
"""Shared helpers for video-transform-prep: ffmpeg discovery, probing, features.

Import from analyze.py / cut.py / verify.py. Analysis-only helpers live here so
the three entry points never drift apart.
"""
import os
import shutil
import subprocess

import numpy as np

# Known-good binaries from earlier runs on this machine. Tried in order, then PATH.
_FFMPEG_CANDIDATES = [
    "/Users/macbook/Library/Python/3.9/lib/python/site-packages/imageio_ffmpeg/binaries/ffmpeg-macos-aarch64-v7.1",
    "/opt/homebrew/bin/ffmpeg",
    "/usr/local/bin/ffmpeg",
]
_FFPROBE_CANDIDATES = [
    "/Users/macbook/Desktop/dev/code/palmier-pro/outputs/sticker-tools/ffprobe",
    "/opt/homebrew/bin/ffprobe",
    "/usr/local/bin/ffprobe",
]


def resolve_binary(explicit, env_name, candidates, fallback):
    """Return a usable binary path: explicit arg > env var > known paths > PATH."""
    if explicit:
        return explicit
    env = os.environ.get(env_name)
    if env and os.path.exists(env):
        return env
    for c in candidates:
        if os.path.exists(c):
            return c
    found = shutil.which(fallback)
    return found or fallback


def resolve_ffmpeg(explicit=None):
    return resolve_binary(explicit, "FFMPEG", _FFMPEG_CANDIDATES, "ffmpeg")


def resolve_ffprobe(explicit=None):
    return resolve_binary(explicit, "FFPROBE", _FFPROBE_CANDIDATES, "ffprobe")


def probe(ffmpeg, path):
    """Parse width/height/fps/duration/has_audio from the ffmpeg banner."""
    err = subprocess.run([ffmpeg, "-hide_banner", "-i", path],
                         capture_output=True, text=True).stderr
    info = {"width": None, "height": None, "fps": None,
            "duration": None, "has_audio": False}
    for line in err.splitlines():
        s = line.strip()
        if "Audio:" in s:
            info["has_audio"] = True
        if "Duration:" in s and info["duration"] is None:
            info["duration"] = s.split("Duration:")[1].split(",")[0].strip()
        if "Video:" in s and info["width"] is None:
            for tok in s.split(","):
                tok = tok.strip()
                if "x" in tok:
                    wh = tok.split()[0]
                    parts = wh.split("x")
                    if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                        info["width"], info["height"] = int(parts[0]), int(parts[1])
                        break
            for tok in s.split(","):
                tok = tok.strip()
                if tok.endswith("fps"):
                    try:
                        info["fps"] = float(tok.split()[0])
                    except ValueError:
                        pass
    if info["width"] is None or info["height"] is None or info["fps"] is None:
        raise SystemExit(f"probe failed for {path}:\n{err}")
    return info


def decode_frames(ffmpeg, path, width, height, select=None):
    """Yield RGB frames in decode order (frame index == decode index).

    Uses -fps_mode passthrough so no duplicate frames are padded at the head;
    a padded head shifts every frame number and moves the cut point.
    """
    cmd = [ffmpeg, "-v", "error", "-i", path, "-fps_mode", "passthrough",
           "-map", "0:v:0"]
    if select:
        cmd += ["-vf", select]
    cmd += ["-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    fsize = width * height * 3
    try:
        while True:
            buf = p.stdout.read(fsize)
            if len(buf) < fsize:
                break
            yield np.frombuffer(buf, dtype=np.uint8).reshape(height, width, 3)
    finally:
        p.stdout.close()
        p.wait()


def count_frames(ffmpeg, path, width, height):
    return sum(1 for _ in decode_frames(ffmpeg, path, width, height))


def rgb_to_hsv(arr):
    a = arr.astype(np.float32) / 255.0
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    mx = a.max(axis=2)
    mn = a.min(axis=2)
    d = mx - mn
    s = np.where(mx > 1e-6, d / np.maximum(mx, 1e-6), 0.0)
    safe = np.maximum(d, 1e-6)
    h = np.zeros_like(mx)
    isr = (mx == r)
    isg = (mx == g) & ~isr
    isb = (mx == b) & ~isr & ~isg
    h = np.where(isr, ((g - b) / safe) % 6.0, h)
    h = np.where(isg, (b - r) / safe + 2.0, h)
    h = np.where(isb, (r - g) / safe + 4.0, h)
    return (h * 60.0) % 360.0, s, mx


def _hue_hist(h, s, v, bins=12):
    m = (s > 0.25) & (v > 0.2)
    if m.sum() == 0:
        return np.zeros(bins, dtype=np.float32)
    idx = np.minimum((h[m] / (360.0 / bins)).astype(np.int32), bins - 1)
    hist = np.bincount(idx, minlength=bins).astype(np.float32)
    return hist / hist.sum()


def frame_feature(arr, with_thumb=False):
    """Body-band hue hist + sat/bright/dark fractions + full-frame hue.

    The body band (42-85% height, 20-80% width) keeps the background from
    dominating. Pass with_thumb=True to append a 36x64 RGB thumbnail signature,
    which separates low-saturation pairs such as a white dress vs a white sheet
    where hue and saturation alone both fail.

    Keep with_thumb=False for frame-to-frame distance curves: the thumbnail is
    6912 dimensions at weight 2.0, so it swamps the L1 distance and pushes every
    frame above the spike threshold, making the curve useless for locating a cut.
    Use with_thumb=True for nearest-reference classification only.
    """
    import cv2

    h, w, _ = arr.shape
    y0, y1 = int(h * 0.42), int(h * 0.85)
    x0, x1 = int(w * 0.20), int(w * 0.80)
    body = arr[y0:y1, x0:x1]
    hb, sb, vb = rgb_to_hsv(body)
    hf, sf, vf = rgb_to_hsv(arr)
    parts = [
        _hue_hist(hb, sb, vb),
        [float((sb > 0.25).mean()), float((vb > 0.75).mean()), float((vb < 0.25).mean())],
        _hue_hist(hf, sf, vf) * 0.5,
    ]
    if with_thumb:
        thumb = cv2.resize(arr, (36, 64), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0
        parts.append(thumb.reshape(-1) * 2.0)
    return np.concatenate(parts).astype(np.float32)


def l1(a, b):
    return float(np.abs(a - b).sum())
