#!/usr/bin/env python3
"""Tall, narrow pink Korean holy-light with a fixed-size decal layer.

Use when the built-in Korean presets are too wide or too short for the target
(centre-only vertical strip) or when a tall narrow lobe makes the built-in
lettering scale up with `ry`. The light is a single tall ellipse derived from
the tracked box; the pink Hangul decal keeps its own fixed independent size.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import cv2
import numpy as np

from blur_censor import finite, parse_pair, probe, run
from korean_holy_light import DEFAULT_TEXT, build_korean_holy_light


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def video_frames(ffprobe: str, path: Path) -> dict:
    result = run([
        ffprobe, "-v", "error", "-select_streams", "v:0", "-count_frames",
        "-show_entries",
        "stream=width,height,r_frame_rate,avg_frame_rate,start_time,nb_frames,nb_read_frames",
        "-of", "json", str(path),
    ])
    stream = json.loads(result.stdout)["streams"][0]
    rate = (stream.get("avg_frame_rate") or stream.get("r_frame_rate") or "30/1").split("/", 1)
    fps = float(rate[0]) / float(rate[1]) if float(rate[1]) > 0 else 30.0
    frames = int(stream.get("nb_read_frames") or stream.get("nb_frames") or 0)
    return {
        "width": int(stream["width"]),
        "height": int(stream["height"]),
        "fps": fps,
        "frames": frames,
        "start_time": finite(stream.get("start_time", 0), "video start"),
    }


def audio_md5(ffmpeg: str, path: Path) -> str | None:
    check = subprocess.run(
        [ffmpeg, "-v", "error", "-i", str(path), "-map", "0:a:0", "-f", "md5", "-"],
        text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    if check.returncode != 0:
        return None
    return check.stdout.strip()


def smooth(t: np.ndarray) -> np.ndarray:
    t = np.clip(t, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def build_decal(rx: int, ry: int, strength: float, text: str) -> np.ndarray:
    _, decal = build_korean_holy_light(rx, ry, strength, text)
    return decal


def apply_effect(frame: np.ndarray, box: tuple[float, float, float, float], params: dict,
                 decal: np.ndarray, flicker: float = 1.0) -> np.ndarray:
    x, y, w, h = box
    cx = x + w / 2.0
    gy = y + h / 2.0 + params["down"]
    ry = h / 2.0 + params["down"]
    rx = params["glow_rx"]
    pad_x = int(rx * 0.45) + 20
    pad_y = int(ry * 0.35) + 20
    W = int(2 * rx + 2 * pad_x)
    H = int(2 * ry + 2 * pad_y)
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    d = np.sqrt(((xx - W / 2.0) / rx) ** 2 + ((yy - H / 2.0) / ry) ** 2)
    alpha = (params["glow_strength"] * smooth((1.08 - d) / 0.30)).astype(np.float32)

    out = frame.astype(np.float32)
    gx0, gy0 = int(round(cx - W / 2.0)), int(round(gy - H / 2.0))
    ax0, ay0 = max(0, -gx0), max(0, -gy0)
    gx0, gy0 = max(0, gx0), max(0, gy0)
    gx1 = min(frame.shape[1], gx0 + W - ax0)
    gy1 = min(frame.shape[0], gy0 + H - ay0)
    if gx1 > gx0 and gy1 > gy0:
        light = alpha[ay0:ay0 + (gy1 - gy0), ax0:ax0 + (gx1 - gx0)]
        weight = np.clip(light * 1.12, 0.0, 1.0)[..., None]
        orig = out[gy0:gy1, gx0:gx1]
        soft = cv2.GaussianBlur(frame, (0, 0), params["glow_sigma"]).astype(np.float32)[gy0:gy1, gx0:gx1]
        reg = orig * (1 - weight) + soft * weight
        reg = reg * (1 - light[..., None]) + 255.0 * light[..., None]
        out[gy0:gy1, gx0:gx1] = reg

    dh, dw = decal.shape[:2]
    dx0 = int(round(cx - dw / 2.0))
    dy0 = int(round(gy + params["decal_dy"] - dh / 2.0))
    ax, ay = max(0, -dx0), max(0, -dy0)
    dx0, dy0 = max(0, dx0), max(0, dy0)
    dx1 = min(frame.shape[1], dx0 + dw - ax)
    dy1 = min(frame.shape[0], dy0 + dh - ay)
    if dx1 > dx0 and dy1 > dy0:
        dd = decal[ay:ay + (dy1 - dy0), ax:ax + (dx1 - dx0)]
        da = dd[..., 3:4].astype(np.float32) / 255.0 * flicker
        drgb = dd[..., :3][..., ::-1].astype(np.float32)
        sub = out[dy0:dy1, dx0:dx1]
        out[dy0:dy1, dx0:dx1] = sub * (1 - da) + drgb * da
    return np.clip(out, 0, 255).astype(np.uint8)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--track-file", type=Path, required=True,
                        help="JSON rows [frame, x, y, w, h], one per processed frame")
    parser.add_argument("--first-frame", type=int, required=True,
                        help="first processed frame, inclusive")
    parser.add_argument("--last-frame", type=int, required=True,
                        help="last processed frame, exclusive")
    parser.add_argument("--glow-rx", type=int, default=65,
                        help="glow ellipse half-width in source pixels (default 65)")
    parser.add_argument("--glow-strength", type=float, default=0.93)
    parser.add_argument("--glow-sigma", type=float, default=13.0)
    parser.add_argument("--down", type=float, default=18.0,
                        help="pixels the glow centre and half-height extend below the tracked box")
    parser.add_argument("--decal-size", default="78,64", metavar="W,H",
                        help="half-width,half-height of the fixed decal layer")
    parser.add_argument("--decal-opacity", type=float, default=0.96)
    parser.add_argument("--decal-dy", type=float, default=0.0)
    parser.add_argument("--sticker-text", default=DEFAULT_TEXT)
    parser.add_argument("--flicker", type=float, default=0.03)
    parser.add_argument("--crf", type=int, default=18)
    parser.add_argument("--preset", default="medium")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--ffprobe", default="ffprobe")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if not args.input.is_file():
        raise ValueError(f"input file not found: {args.input}")
    if args.output.exists():
        raise ValueError("output already exists; choose a new filename")
    if args.output.suffix.lower() != ".mp4":
        raise ValueError("output must be an MP4 file")
    if args.output.resolve() == args.input.resolve():
        raise ValueError("output must differ from the input")
    if args.glow_rx <= 0 or args.glow_sigma <= 0:
        raise ValueError("--glow-rx and --glow-sigma must be positive")
    if not 0.0 <= args.glow_strength <= 1.0 or not 0.0 <= args.decal_opacity <= 1.0:
        raise ValueError("--glow-strength and --decal-opacity must be in [0, 1]")
    decal_rx, decal_ry = parse_pair(args.decal_size, "--decal-size")
    if decal_rx <= 0 or decal_ry <= 0:
        raise ValueError("--decal-size must be positive")
    if args.first_frame < 0 or args.last_frame <= args.first_frame:
        raise ValueError("require 0 <= --first-frame < --last-frame")

    src = video_frames(args.ffprobe, args.input)
    total = src["frames"]
    if args.last_frame > total:
        raise ValueError(f"--last-frame {args.last_frame} exceeds video frame count {total}")
    tracks = json.loads(args.track_file.read_text())
    expected = args.last_frame - args.first_frame
    if len(tracks) != expected:
        raise ValueError(f"track rows {len(tracks)} != interval frames {expected}")
    for row in tracks:
        if len(row) < 5:
            raise ValueError("each track row must be [frame, x, y, w, h]")
        if row[3] <= 0 or row[4] <= 0:
            raise ValueError(f"track box must have positive size: {row}")

    params = {
        "glow_rx": args.glow_rx, "glow_strength": args.glow_strength,
        "glow_sigma": args.glow_sigma, "down": args.down,
        "decal_dy": args.decal_dy,
    }
    decal = build_decal(int(round(decal_rx)), int(round(decal_ry)),
                        args.decal_opacity, args.sticker_text)
    media = probe(args.ffprobe, args.input)
    format_start = finite(media["format"].get("start_time", 0), "format start")
    offset_seconds = src["start_time"] - format_start
    fps = src["fps"]

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".tall-korean-", dir=args.output.parent) as temp_name:
        temp = Path(temp_name)
        src_dir = temp / "src"
        proc_dir = temp / "proc"
        src_dir.mkdir()
        proc_dir.mkdir()
        run([args.ffmpeg, "-v", "error", "-y", "-i", str(args.input),
             "-vf", f"trim=start_frame={args.first_frame}:end_frame={args.last_frame},"
                    "setpts=PTS-STARTPTS", "-fps_mode", "passthrough",
             str(src_dir / "s_%06d.png")])
        srcs = sorted(src_dir.glob("s_*.png"))
        if len(srcs) != expected:
            raise ValueError(f"decoded {len(srcs)} frames, expected {expected}")
        for index, path in enumerate(srcs):
            frame = cv2.imread(str(path))
            box = tuple(float(v) for v in tracks[index][1:5])
            flicker = 1.0 + args.flicker * math.sin(index * 0.35)
            result = apply_effect(frame, box, params, decal, flicker)
            cv2.imwrite(str(proc_dir / f"{index + 1:06d}.png"), result)

        graph = (
            f"[0:v]trim=start_frame=0:end_frame={args.first_frame},setpts=PTS-STARTPTS[c0];"
            f"[1:v]trim=start_frame=0:end_frame={expected},setpts=PTS-STARTPTS[c1];"
            f"[0:v]trim=start_frame={args.last_frame}:end_frame={total},setpts=PTS-STARTPTS[c2];"
            f"[c0][c1][c2]concat=n=3:v=1[v]"
        )
        staged_video = temp / "video.mp4"
        run([args.ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
             "-i", str(args.input), "-framerate", f"{fps:.12g}",
             "-i", str(proc_dir / "%06d.png"),
             "-filter_complex", graph, "-map", "[v]", "-an",
             "-c:v", "libx264", "-preset", args.preset, "-crf", str(args.crf),
             "-pix_fmt", "yuv420p", "-r", f"{fps:.12g}", str(staged_video)])
        staged = temp / "staged.mp4"
        run([args.ffmpeg, "-v", "error", "-itsoffset", f"{offset_seconds:.12g}",
             "-i", str(staged_video), "-i", str(args.input),
             "-map", "0:v", "-map", "1:a?", "-c:v", "copy", "-c:a", "copy",
             "-movflags", "+faststart", str(staged)])
        os.replace(staged, args.output)

    rendered = video_frames(args.ffprobe, args.output)
    if (rendered["width"], rendered["height"]) != (src["width"], src["height"]):
        raise ValueError("rendered size differs from input")
    if rendered["frames"] != total or abs(rendered["fps"] - fps) > 0.01:
        raise ValueError("rendered frame count/fps differs from input")
    if abs(rendered["start_time"] - src["start_time"]) > 0.005:
        raise ValueError("rendered start_time differs from input")
    src_audio = audio_md5(args.ffmpeg, args.input)
    out_audio = audio_md5(args.ffmpeg, args.output)
    if src_audio != out_audio:
        raise ValueError("decoded audio differs from input")

    print(json.dumps({
        "output": str(args.output.resolve()),
        "input": str(args.input.resolve()),
        "sha256": sha256(args.output),
        "inputSha256": sha256(args.input),
        "sizeBytes": args.output.stat().st_size,
        "videoSize": [rendered["width"], rendered["height"]],
        "frames": rendered["frames"],
        "fps": rendered["fps"],
        "startTime": rendered["start_time"],
        "audioMd5": out_audio,
        "intervalFrames": [args.first_frame, args.last_frame],
        "glowRx": args.glow_rx,
        "glowStrength": args.glow_strength,
        "glowSigma": args.glow_sigma,
        "down": args.down,
        "decalSize": [decal_rx, decal_ry],
        "decalDy": args.decal_dy,
        "stickerText": args.sticker_text,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        detail = exc.stderr if isinstance(exc, subprocess.CalledProcessError) else str(exc)
        print(f"error: {detail}", file=sys.stderr)
        raise SystemExit(2)
