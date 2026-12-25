"""Independent decoded frame comparison. Visual evidence is never a render input."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np

from batch_analyze import sheet
from batch_timeline import reference_start, timeline
from om_batch_common import FFMPEG, FFPROBE, env_with_ffmpeg


def thumbnails(path, w, h):
    # Same aspect crop as the production decoder, independent frame selection.
    vf = (f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=bicubic,"
          f"crop={w}:{h},scale=90:160:flags=area,format=bgr24")
    data = subprocess.check_output([FFMPEG, "-v", "error", "-xerror", "-i", path,
                                    "-vf", vf, "-fps_mode", "passthrough", "-an",
                                    "-f", "rawvideo", "-"], env=env_with_ffmpeg())
    return np.frombuffer(data, np.uint8).reshape(-1, 160, 90, 3)


def compare_cuts(original, actual, looks):
    """不合并相邻峰值，单帧闪切的两个边界都要保留。"""
    if len(original) != len(actual):
        raise ValueError("原片对照缺帧")

    def jumps(frames):
        gray = [cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) for f in frames]
        return {i for i in range(1, len(gray)) if cv2.absdiff(gray[i], gray[i-1]).mean() > 18}

    expected = {k for look in looks for k in (look["first"], look["last"] + 1)
                if 0 < k < len(actual)}
    before, after = jumps(original), jumps(actual)
    return dict(original_jumps=sorted(before), jumps=sorted(after), look_edges=sorted(expected),
                missing_candidates=sorted(before - after), extra_candidates=sorted(after - before),
                weak_edges=sorted(expected - after), undeclared_jumps=sorted(before - expected))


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
    ov = spec.get("overlay")
    ov_info = None
    if isinstance(ov, dict) and ov.get("file"):
        jdir = Path(job["final"]).resolve().parents[1]
        sprite = cv2.imread(str(jdir / ov["file"]), cv2.IMREAD_UNCHANGED)
        if sprite is None or sprite.ndim != 3 or sprite.shape[2] != 4:
            raise ValueError("贴图 PNG 缺失或不是 RGBA")
        sh, sw = sprite.shape[:2]
        ox, oy = int(ov.get("x", 0)), int(ov.get("y", 0))
        of, ot = int(ov.get("from", 0)), int(ov.get("to", n))
        masks.append([of, ot, ox, oy, sw, sh])
        ov_info = dict(range=[of, ot], rect=[ox, oy, sw, sh], mad=[])
    for first, end, x, y, rw, rh in masks:
        if not (0 <= first < end <= n and 0 <= x < x+rw <= w and 0 <= y < y+rh <= h):
            raise ValueError("遮挡/贴图核对区域越界")
    scores = []
    base = spec["base"]
    video = next(i["probe"]["video"] for i in job["inputs"] if i["path"] == base)
    offset = reference_start(spec, video)
    sources = {base: thumbnails(base, w, h)}
    original = sources[base][offset:offset+n]
    comparison = compare_cuts(original, actual, spec["post_looks"])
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
            if ov_info and ov_info["range"][0] <= k < ov_info["range"][1]:
                ox, oy, sw, sh = ov_info["rect"]
                ty0, ty1 = oy*160//h, ((oy+sh)*160+h-1)//h
                tx0, tx1 = ox*90//w, ((ox+sw)*90+w-1)//w
                ov_info["mad"].append(round(float(delta[ty0:ty1, tx0:tx1].mean()), 3))
    gray = [cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) for f in actual]
    close = []
    if hasattr(cv2, "data"):
        detector = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        if not detector.empty():
            for i, frame in enumerate(gray):
                if len(detector.detectMultiScale(frame, 1.1, 3, minSize=(47, 47))):
                    close.append(i)
    # 声明为「原片不露脸」的前半段原片片段：检出的人脸候选必须交人复核。
    # Haar 误检率高（实测会把裙子/阴影判成人脸），所以只警告不拦截。
    face_free_alert = []
    for item in spec.get("original_face_free") or []:
        hits = [i for i in close if item["first"] <= i <= item["last"]]
        if hits:
            face_free_alert.append({"range": [item["first"], item["last"]], "frames": hits})
    qa.mkdir(parents=True, exist_ok=True)
    pages, paired = [], []
    for i in range(0, n, 60):
        page = qa / f"all_{i:05d}.jpg"
        sheet(list(enumerate(actual[i:i+60], i)), page, cols=10, tile_w=108)
        pages.append(str(page))
        pair = qa / f"paired_{i:05d}.jpg"
        sheet([(k, np.hstack((original[k], actual[k]))) for k in range(i, min(i+60, n))],
              pair, cols=5, tile_w=216)
        if not pair.is_file() or not pair.stat().st_size:
            raise ValueError(f"原片对照图写入失败: {pair}")
        paired.append(str(pair))
    overlay_stats = None
    if ov_info is not None:
        mads = ov_info["mad"]
        overlay_stats = {**ov_info, "frames": len(mads),
                         "min_mad": min(mads) if mads else None,
                         "mean_mad": round(float(np.mean(mads)), 3) if mads else None}
    return dict(mad=scores, suspect=[i for i, m in enumerate(scores) if m > 5],
                cuts=[p for p, _, _ in spans[1:]], close_candidates=close,
                **comparison, reference_start=offset, paired_pages=paired,
                face_free_alert=face_free_alert, pages=pages, frames=n, overlay=overlay_stats)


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
