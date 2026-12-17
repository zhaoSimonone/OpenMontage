#!/usr/bin/env python3
"""Step 5: frame-exact cut into PRE/POST segments, re-encoded.

Usage:
  python3 cut.py SRC.mp4 --cut-frame 106 --total-frames 243 --fps 24 \
      --pre-name "变装前_白毛衣_106帧.mp4" --post-name "变装后_黑粉和风_137帧.mp4" \
      --out-dir DIR [--audio copy|aac|none]

The trailing fps filter is required: select + setpts alone leaves the last frame
with a zero-duration stts delta, so the container reports the right nb_frames but
decoders emit one frame fewer. Re-encoding with -c copy is never used; every cut
goes through select/trim so the boundary is frame-exact.
"""
import argparse
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from prep_common import resolve_ffmpeg  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input")
    ap.add_argument("--cut-frame", type=int, required=True,
                    help="post_start_frame: first frame of the POST segment")
    ap.add_argument("--total-frames", type=int, required=True)
    ap.add_argument("--fps", type=float, required=True)
    ap.add_argument("--pre-name", required=True)
    ap.add_argument("--post-name", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--audio", choices=("copy", "aac", "none"), default="aac")
    ap.add_argument("--crf", type=int, default=16)
    ap.add_argument("--ffmpeg")
    a = ap.parse_args()

    ffmpeg = resolve_ffmpeg(a.ffmpeg)
    os.makedirs(a.out_dir, exist_ok=True)
    P, fps, total = a.cut_frame, a.fps, a.total_frames
    if not 0 < P < total:
        raise SystemExit(f"cut-frame {P} must be inside (0, {total})")

    mid = (P - 0.5) / fps
    pre_dur, post_dur = P / fps, (total - P) / fps
    pre = os.path.join(a.out_dir, a.pre_name)
    post = os.path.join(a.out_dir, a.post_name)

    audio_args = []
    if a.audio == "none":
        audio_args = ["-an"]
    elif a.audio == "copy":
        audio_args = ["-c:a", "copy"]
    else:
        audio_args = ["-c:a", "aac", "-b:a", "160k"]

    common = ["-c:v", "libx264", "-crf", str(a.crf), "-preset", "slow",
              "-pix_fmt", "yuv420p", "-movflags", "+faststart"] + audio_args

    # PRE = frames [0, P)
    subprocess.run([ffmpeg, "-y", "-v", "error", "-i", a.input,
                    "-vf", f"select='lt(n\\,{P})',setpts=N/({fps:g}*TB),fps={fps:g}",
                    "-af", f"atrim=end={mid:.6f},asetpts=PTS-STARTPTS",
                    *common, "-t", f"{pre_dur:.6f}", pre], check=True)

    # POST = frames [P, end)
    subprocess.run([ffmpeg, "-y", "-v", "error", "-i", a.input,
                    "-vf", f"select='gte(n\\,{P})',setpts=N/({fps:g}*TB),fps={fps:g}",
                    "-af", f"atrim=start={mid:.6f},asetpts=PTS-STARTPTS",
                    *common, "-t", f"{post_dur:.6f}", post], check=True)

    print(f"PRE : {pre}  frames=0-{P - 1} ({P}f, {pre_dur:.4f}s)")
    print(f"POST: {post}  frames={P}-{total - 1} ({total - P}f, {post_dur:.4f}s)")
    print(f"audio={a.audio}  expect sum={total}f, {pre_dur + post_dur:.4f}s")
    print("Next: run verify.py on the two outputs.")


if __name__ == "__main__":
    main()
