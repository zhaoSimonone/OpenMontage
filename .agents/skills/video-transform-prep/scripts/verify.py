#!/usr/bin/env python3
"""Step 6: frame-count reconcile + 100% nearest-reference classify + PSNR.

Usage:
  python3 verify.py SRC.mp4 --pre PRE.mp4 --post POST.mp4 \
      --cut-frame 106 --total-frames 243 [--work-dir DIR]

Every frame of both outputs is classified against PRE/POST references taken from
the source itself, so a mis-cut or a stray transition frame shows up as a
violation. Also checks that output frame 0 aligns with source frame 0 (a
non-zero offset means analysis frame numbers were shifted) and that no extra
compression generation crept in (PSNR >= 40 dB vs the source decode).
"""
import argparse
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from prep_common import (decode_frames, frame_feature, l1, probe,  # noqa: E402
                         resolve_ffmpeg)


def psnr(a, b):
    a = a.astype(np.float32)
    b = b.astype(np.float32)
    mse = ((a - b) ** 2).mean()
    return 99.0 if mse < 1e-9 else float(10 * np.log10(255 * 255 / mse))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("source")
    ap.add_argument("--pre", required=True)
    ap.add_argument("--post", required=True)
    ap.add_argument("--cut-frame", type=int, required=True)
    ap.add_argument("--total-frames", type=int, required=True)
    ap.add_argument("--ref-frames", type=int, default=100)
    ap.add_argument("--ffmpeg")
    a = ap.parse_args()

    ffmpeg = resolve_ffmpeg(a.ffmpeg)
    info = probe(ffmpeg, a.source)
    w, h, P, total = info["width"], info["height"], a.cut_frame, a.total_frames
    r = min(a.ref_frames, P, total - P)

    src_pre = [f for f in decode_frames(ffmpeg, a.source, w, h, f"select='lt(n\\,{P})'")]
    src_post = [f for f in decode_frames(ffmpeg, a.source, w, h, f"select='gte(n\\,{P})'")]
    pre_ref = np.stack([frame_feature(f) for f in src_pre[:r]]).mean(axis=0)
    post_ref = np.stack([frame_feature(f) for f in src_post[-r:]]).mean(axis=0)

    pre_arr = list(decode_frames(ffmpeg, a.pre, w, h))
    post_arr = list(decode_frames(ffmpeg, a.post, w, h))
    npre, npost = len(pre_arr), len(post_arr)
    pre_f = np.stack([frame_feature(f) for f in pre_arr])
    post_f = np.stack([frame_feature(f) for f in post_arr])

    pre_viol = [i for i in range(npre) if l1(pre_f[i], post_ref) < l1(pre_f[i], pre_ref)]
    post_viol = [i for i in range(npost) if l1(post_f[i], pre_ref) < l1(post_f[i], post_ref)]
    counts_ok = (npre == P and npost == total - P)

    # frame-offset check: output PRE[0] must match source frame 0
    cand = [l1(pre_f[0], frame_feature(f)) for f in src_pre[:8]]
    offset = int(np.argmin(cand))

    scores = [psnr(pre_arr[i], src_pre[i]) for i in range(min(npre, len(src_pre)))]
    scores += [psnr(post_arr[i], src_post[i]) for i in range(min(npost, len(src_post)))]
    min_psnr = min(scores) if scores else 0.0

    print(f"frames: pre={npre} (expect {P}), post={npost} (expect {total - P}), "
          f"sum={npre + npost} (expect {total})")
    print(f"classification violations: pre={len(pre_viol)} {pre_viol[:20]}, "
          f"post={len(post_viol)} {post_viol[:20]}")
    print(f"frame-offset check: PRE[0] best matches source frame {offset} (expect 0)")
    print(f"PSNR vs source decode: min={min_psnr:.2f} mean={np.mean(scores):.2f} dB "
          f"(expect min>=40)")

    ok = counts_ok and not pre_viol and not post_viol and offset == 0 and min_psnr >= 40
    print(f"FINAL PASS={ok}")
    if not ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
