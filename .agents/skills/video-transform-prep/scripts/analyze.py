#!/usr/bin/env python3
"""Step 1-3: probe, full-frame feature curve, nearest-reference cut point.

Usage:
  python3 analyze.py SRC.mp4 --work-dir DIR [--ref-frames 30] [--threshold 0.25]

Prints every frame whose L1 distance to the previous frame exceeds the threshold
(not just the top-N: a flash transition can hide the real cut behind larger
camera-jump spikes), then a nearest-reference classification whose first
"sustained POST" frame is the cut point candidate. Writes analysis.json,
feats.npy, contact sheets and reference PNGs into the work dir.
"""
import argparse
import json
import os
import subprocess
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from prep_common import (decode_frames, frame_feature, l1, probe,  # noqa: E402
                         resolve_ffmpeg)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input")
    ap.add_argument("--work-dir", required=True)
    ap.add_argument("--ref-frames", type=int, default=30)
    ap.add_argument("--threshold", type=float, default=0.25)
    ap.add_argument("--ffmpeg")
    a = ap.parse_args()

    ffmpeg = resolve_ffmpeg(a.ffmpeg)
    os.makedirs(a.work_dir, exist_ok=True)
    info = probe(ffmpeg, a.input)
    w, h, fps = info["width"], info["height"], info["fps"]
    print(f"size={w}x{h} fps={fps} duration={info['duration']} audio={info['has_audio']}")

    # Two feature sets, one per purpose. The distance curve uses the compact
    # features so a real cut stands out as an isolated spike; classification adds
    # the thumbnail signature so low-saturation outfits still separate.
    compact, full = [], []
    for arr in decode_frames(ffmpeg, a.input, w, h):
        compact.append(frame_feature(arr, with_thumb=False))
        full.append(frame_feature(arr, with_thumb=True))
    compact = np.stack(compact)
    full = np.stack(full)
    n = len(compact)
    spf = 1.0 / fps
    print(f"decoded frames={n} spf={spf:.5f}")

    dist = [0.0] + [l1(compact[i], compact[i - 1]) for i in range(1, n)]
    above = [(i, dist[i]) for i in range(1, n) if dist[i] > a.threshold]
    print(f"\nALL frames with dist > {a.threshold} ({len(above)} of {n - 1}):")
    for i, d in above:
        print(f"  n={i:4d} t={i * spf:6.3f}s dist={d:.4f}")
    if above:
        top = max(above, key=lambda x: x[1])
        print(f"largest spike: n={top[0]} dist={top[1]:.4f}")
    if len(above) > n * 0.2:
        print("WARNING: a large share of frames exceeds the threshold — the curve is "
              "not discriminating. Check probe width/height and that the features "
              "are not dominated by a high-dimensional component.")

    r = min(a.ref_frames, max(1, n // 4))
    pre = full[:r].mean(axis=0)
    post = full[-r:].mean(axis=0)
    labels = [0 if l1(full[i], pre) <= l1(full[i], post) else 1 for i in range(n)]

    post_start = None
    for i in range(n):
        if all(labels[j] == 1 for j in range(i, min(n, i + 4))):
            post_start = i
            break
    print(f"\nnearest-ref (pre=first{r}, post=last{r}): post_start_frame={post_start}")

    runs = []
    cur, s = labels[0], 0
    for i in range(1, n):
        if labels[i] != cur:
            runs.append((cur, s, i - 1))
            cur, s = labels[i], i
    runs.append((cur, s, n - 1))
    print("label runs (0=PRE-like, 1=POST-like):")
    for lab, s, e in runs:
        print(f"  {lab} frames {s:4d}-{e:4d} (len {e - s + 1}) t={s * spf:.3f}-{e * spf:.3f}s")
    if len(runs) > 2:
        print("WARNING: more than one state change — check for intercutting before cutting.")

    json.dump({
        "path": a.input, "width": w, "height": h, "fps": fps, "frames": n,
        "duration": info["duration"], "has_audio": info["has_audio"],
        "dist": dist, "labels": labels, "post_start_ref": post_start,
    }, open(os.path.join(a.work_dir, "analysis.json"), "w"))
    np.save(os.path.join(a.work_dir, "feats.npy"), compact)

    # Contact sheets. -fps_mode passthrough keeps sheet order == decode order;
    # the default CFR output pads duplicate frames and shifts every sheet index.
    subprocess.run([ffmpeg, "-y", "-v", "error", "-i", a.input,
                    "-vf", "scale=135:240,tile=8x5:padding=2:color=white",
                    "-fps_mode", "passthrough",
                    os.path.join(a.work_dir, "big_%02d.png")], check=False)
    for idx in sorted({0, n - 1, (post_start or 0), max(0, (post_start or 1) - 1)}):
        subprocess.run([ffmpeg, "-y", "-v", "error", "-i", a.input,
                        "-vf", f"select='eq(n\\,{idx})'", "-fps_mode", "passthrough",
                        "-frames:v", "1", os.path.join(a.work_dir, f"n{idx:04d}.png")],
                       check=False)
    print(f"\nwrote analysis.json / feats.npy / big_*.png / n*.png to {a.work_dir}")
    print("Next: confirm the boundary with single-frame reads, then run cut.py.")


if __name__ == "__main__":
    main()
