#!/usr/bin/env python3
"""Mute a video: drop the audio track with the video stream copied bit-exact.

Usage:
  python3 mute.py SRC.mp4 --output OUT.mp4 [--verify]

The video stream is stream-copied, never re-encoded, so the muted file is
pixel-identical to the source. --verify compares the video-stream MD5 of input
and output and fails if they differ.
"""
import argparse
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from prep_common import resolve_ffmpeg  # noqa: E402


def video_md5(ffmpeg, path):
    r = subprocess.run([ffmpeg, "-v", "error", "-i", path, "-map", "0:v:0",
                        "-c", "copy", "-f", "md5", "-"],
                       capture_output=True, text=True)
    return r.stdout.strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input")
    ap.add_argument("--output", required=True)
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--ffmpeg")
    a = ap.parse_args()

    ffmpeg = resolve_ffmpeg(a.ffmpeg)
    if os.path.exists(a.output):
        raise SystemExit(f"refusing to overwrite existing output: {a.output}")

    subprocess.run([ffmpeg, "-y", "-v", "error", "-i", a.input,
                    "-map", "0:v:0", "-c:v", "copy", "-an",
                    "-movflags", "+faststart", a.output], check=True)
    print(f"wrote {a.output} (video stream copied, audio dropped)")

    if a.verify:
        src_md5 = video_md5(ffmpeg, a.input)
        out_md5 = video_md5(ffmpeg, a.output)
        print(f"video md5 src={src_md5} out={out_md5}")
        if src_md5 != out_md5:
            print("FAIL: video stream changed — not a lossless mute")
            sys.exit(1)
        print("PASS: video stream identical, muted losslessly")


if __name__ == "__main__":
    main()
