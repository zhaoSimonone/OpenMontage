"""Independent decoded frame comparison. Visual evidence is never a render input."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np

from batch_analyze import sheet
from batch_timeline import timeline
from om_batch_common import FFMPEG, FFPROBE, env_with_ffmpeg


def thumbnails(path, w, h):
    # Same aspect crop as the production decoder, independent frame selection.
    vf = (f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=bicubic,"
          f"crop={w}:{h},scale=90:160:flags=area,format=bgr24")
    data = subprocess.check_output([FFMPEG, "-v", "error", "-xerror", "-i", path,
                                    "-vf", vf, "-fps_mode", "passthrough", "-an",
                                    "-f", "rawvideo", "-"], env=env_with_ffmpeg())
    return np.frombuffer(data, np.uint8).reshape(-1, 160, 90, 3)


def audit(job, v, qa):
    spec = job["spec"]
    spans = timeline(job, spec)
    w, h = v["width"], v["height"]
    actual = thumbnails(job["final"], w, h)
    n = len(actual)
    if sum(len(idx) for _, _, idx in spans) != n:
        raise ValueError("解码帧数与计划不同")
    masks = list(spec.get("review_masks") or [])
    for item in spec.get("restore") or []:
        masks.append([item.get("first", 0), item["last"] + 1, *item["region"]])
    for first, end, x, y, rw, rh in masks:
        if not (0 <= first < end <= n and 0 <= x < x+rw <= w and 0 <= y < y+rh <= h):
            raise ValueError("遮挡/贴图核对区域越界")
    scores = []
    sources = {}
    for pos, path, indices in spans:
        if path not in sources:
            sources[path] = thumbnails(path, w, h)
        for k, idx in enumerate(indices, pos):
            keep = np.ones((160, 90), bool)
            for first, end, x, y, rw, rh in masks:
                if first <= k < end:
                    keep[y*160//h:((y+rh)*160+h-1)//h, x*90//w:((x+rw)*90+w-1)//w] = False
            if keep.mean() < .4:
                raise ValueError(f"f{k} 可核对区域过小")
            delta = cv2.absdiff(actual[k], sources[path][idx])
            scores.append(round(float(delta[keep].mean()), 3))
    gray = [cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) for f in actual]
    # A frame may be a flash or a planned cut. Flag it for inspection, never auto-approve faces.
    jumps = [i for i in range(1, n) if cv2.absdiff(gray[i], gray[i-1]).mean() > 18]
    close = []
    if hasattr(cv2, "data"):
        detector = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        if not detector.empty():
            for i, frame in enumerate(gray):
                if len(detector.detectMultiScale(frame, 1.1, 3, minSize=(47, 47))):
                    close.append(i)
    qa.mkdir(parents=True, exist_ok=True)
    pages = []
    for i in range(0, n, 60):
        page = qa / f"all_{i:05d}.jpg"
        sheet(list(enumerate(actual[i:i+60], i)), page, cols=10, tile_w=108)
        pages.append(str(page))
    return dict(mad=scores, suspect=[i for i, m in enumerate(scores) if m > 5],
                cuts=[p for p, _, _ in spans[1:]], jumps=jumps, close_candidates=close,
                pages=pages, frames=n)


def verify_sticker(item, spec, job, jdir, frames):
    verify = Path(__file__).resolve().parents[2] / "video-sticker-restore/scripts/verify_restore.py"
    cmd = [sys.executable, str(verify), "--base", str(jdir / item["base"]),
           "--final", job["final"], "--ref", spec["base"], "--expect-frames", str(frames),
           "--overlay-first-frame", str(item.get("first", 0)), "--max-decode-frames", str(frames),
           "--region", ",".join(map(str, item["region"])), "--overlay-last-frame", str(item["last"]),
           "--ffmpeg", FFMPEG, "--ffprobe", FFPROBE]
    result = subprocess.run(cmd, cwd=jdir, capture_output=True, text=True, env=env_with_ffmpeg())
    detail = result.stdout + result.stderr
    return result.returncode == 0 and "WARN" not in detail, detail[-1500:]
