#!/usr/bin/env python3
"""纯剪辑拼接（无贴图场景）：前段/后段各取一条源，按帧复制映射，单次编码，音轨复用基准视频。

规则（transform-splice-cover / transform-split 的硬约束）：
  * 帧率不一致只用帧复制重采样：输出帧 k ← 源帧 start + floor(k × fps_src / fps_out)；
    禁止变速、禁止 AI 补帧、禁止定格补尾、禁止加长成片。
  * 成片解码帧数 = 基准视频（base）解码帧数；分辨率/FPS/SAR/音轨以 base 为准。
  * 合成源是源文件直解的 rawvideo yuv420p（YUV 域等比 cover 缩放 + 中心裁切），单次编码。
  * 音轨 -c:a copy 复用 base；保留 base 的视频流 start_time；不使用 -shortest / -t 截音轨。
  * 本脚本不处理烧录贴图/黑条：有贴图时走 extract_overlay_layers_v2 → compose_splice_yuv 链。

可选扩展（默认关闭，不影响既有行为）：
  * --allow-short：后段源不够填满 base 的 POST 槽位时，输出变短（frames_expected =
    C + 后段可用帧数），而不是补帧/定格/变速。用于「前段是生成的变装前、后段是原片
    变装后」而前段比原片短的任务。
  * --a-max-src：前段源最后一个可用帧（含）。超出即报错，防止前段吃进变装后画面。
  * --audio-offset SEC：音轨重定时，从 base 音频的该秒起取（按音频流自身时间轴）。
    采样级裁切无法用 -c:a copy 做到，所以音频重编码一次；视频仍是 copy，成片视频
    只编码过一次；不使用 -shortest，音轨保留自己的自然结尾。

用法:
  $VPY splice_plain.py --base ORIG.mp4 --cut 110 \
      --a GEN_PRE.mp4 --a-start 0 --b ORIG.mp4 --b-start 110 --out final.mp4 --report report.json
  # 后段变体: --a ORIG.mp4 --a-start 0 --b GEN.mp4 --b-start 19
  # 双生成素材: --a GEN_PRE.mp4 --a-start 0 --b GEN_POST.mp4 --b-start 0
  # 输出变短 + 音轨后移: --cut 183 --a GEN.mp4 --a-max-src 145 --b ORIG.mp4 --b-start 245 \
  #     --allow-short --audio-offset 2.0667
"""
from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
import time
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from om_batch_common import FFMPEG, audio_md5, env_with_ffmpeg, probe  # noqa: E402

FRAME_BYTES_PER_PLANE = None


def decoder(path: str, w: int, h: int, fps: float, start: int, flags: str = "bicubic",
            scale_mode: str = "cover", custom_filter: str | None = None):
    """流式产出 yuv420p 帧（bytes: Y + U + V）。从 start 帧开始（select 按解码帧号）。

    flags 默认 bicubic（既有行为）；需要更高质量的放大时由调用方传 lanczos。
    scale_mode: cover（等比放大＋中心裁切，默认）| pad（等比缩放＋黑边补齐，用于原片本身带上下黑边且画幅更长的任务）。
    """
    if scale_mode == "custom":
        if not custom_filter:
            raise ValueError("scale_mode=custom 需要 custom_filter")
        geom = custom_filter
    elif scale_mode == "pad":
        geom = (f"scale={w}:{h}:force_original_aspect_ratio=decrease:out_color_matrix=bt709:"
                f"out_range=tv:flags={flags},pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black")
    elif scale_mode == "cover":
        geom = (f"scale={w}:{h}:force_original_aspect_ratio=increase:out_color_matrix=bt709:"
                f"out_range=tv:flags={flags},crop={w}:{h}")
    else:
        raise ValueError(f"未知 scale_mode: {scale_mode}")
    vf = f"select='gte(n\\,{start})',{geom},setsar=1"
    cmd = [
        FFMPEG, "-v", "error", "-i", path, "-vf", vf, "-fps_mode", "passthrough",
        "-f", "rawvideo", "-pix_fmt", "yuv420p", "-",
    ]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env_with_ffmpeg())
    fsize = w * h * 3 // 2
    try:
        while True:
            buf = p.stdout.read(fsize)
            if len(buf) < fsize:
                break
            yield buf
    finally:
        p.stdout.close()
        p.kill()
        p.wait()


def rgb2yuv(rgb):
    r, g, b = rgb[:, :, 2], rgb[:, :, 1], rgb[:, :, 0]
    Y = 16 + (65.481 * r + 128.553 * g + 24.966 * b) / 255.0
    U = 128 + (-37.797 * r - 74.203 * g + 112.000 * b) / 255.0
    V = 128 + (112.000 * r - 93.786 * g - 18.214 * b) / 255.0
    return Y, U, V


def build_overlay(path, x, y, canvas_wh, out_wh):
    """RGBA sticker cropped sprite -> YUV planes + 4:2:0 block alpha/colour fields."""
    st = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if st is None or st.ndim != 3 or st.shape[2] != 4:
        raise SystemExit(f"overlay 必须是 RGBA PNG: {path}")
    sh, sw = st.shape[:2]
    cw, ch = canvas_wh
    ow, oh = out_wh
    fx, fy = ow / cw, oh / ch
    nw, nh = int(round(sw * fx)), int(round(sh * fy))
    ox, oy = int(round(x * fx)), int(round(y * fy))
    if (nw, nh) != (sw, sh):
        pl = st.astype(np.float32)
        al = pl[:, :, 3] / 255.0
        pre = cv2.resize(pl[:, :, :3] * al[:, :, None], (nw, nh), interpolation=cv2.INTER_LANCZOS4)
        al2 = np.clip(cv2.resize(al, (nw, nh), interpolation=cv2.INTER_LANCZOS4), 0, 1)
        rgb = np.clip(np.where(al2[:, :, None] > 1e-4,
                               pre / np.maximum(al2[:, :, None], 1e-4), 0), 0, 255)
        a = al2
    else:
        rgb = st[:, :, :3].astype(np.float32)
        a = st[:, :, 3].astype(np.float32) / 255.0
    if ox < 0 or oy < 0 or ox + nw > ow or oy + nh > oh:
        raise SystemExit(f"overlay 越界: ({ox},{oy})+{nw}x{nh} 不在 {ow}x{oh}")
    Yp, Up_l, Vp_l = rgb2yuv(rgb)
    CH_, CW_ = oh // 2, ow // 2
    IA = cv2.integral(a.astype(np.float64))
    IUA = cv2.integral((a * Up_l).astype(np.float64))
    IVA = cv2.integral((a * Vp_l).astype(np.float64))
    BR0, BR1 = oy // 2, (oy + nh + 1) // 2
    BC0, BC1 = ox // 2, (ox + nw + 1) // 2
    A4 = np.zeros((BR1 - BR0, BC1 - BC0), np.float32)
    UA4 = np.zeros_like(A4)
    VA4 = np.zeros_like(A4)
    for ri, r in enumerate(range(BR0, BR1)):
        r0 = min(max(2 * r - oy, 0), nh)
        r1 = min(max(2 * r + 2 - oy, 0), nh)
        for ci, c in enumerate(range(BC0, BC1)):
            c0 = min(max(2 * c - ox, 0), nw)
            c1 = min(max(2 * c + 2 - ox, 0), nw)
            if r1 <= r0 or c1 <= c0:
                continue
            A4[ri, ci] = (IA[r1, c1] - IA[r0, c1] - IA[r1, c0] + IA[r0, c0]) / 4.0
            UA4[ri, ci] = (IUA[r1, c1] - IUA[r0, c1] - IUA[r1, c0] + IUA[r0, c0]) / 4.0
            VA4[ri, ci] = (IVA[r1, c1] - IVA[r0, c1] - IVA[r1, c0] + IVA[r0, c0]) / 4.0
    return {"Yp": Yp.astype(np.float32), "a": a.astype(np.float32),
            "A4": A4, "UA4": UA4, "VA4": VA4,
            "rect": (ox, oy, nw, nh),
            "chroma": (BR0, BR1, BC0, BC1)}


def blend_frame(buf, ov, W, H):
    """YUV 域叠加：Y 逐像素 alpha 混合；U/V 按 4:2:0 块 alpha 加权平均。"""
    FS = W * H
    FSH = FS // 4
    arr = np.frombuffer(buf, np.uint8).copy()
    y = arr[:FS].reshape(H, W)
    u = arr[FS:FS + FSH].reshape(H // 2, W // 2)
    v = arr[FS + FSH:FS + 2 * FSH].reshape(H // 2, W // 2)
    ox, oy, nw, nh = ov["rect"]
    ya = y[oy:oy + nh, ox:ox + nw].astype(np.float32)
    y[oy:oy + nh, ox:ox + nw] = np.clip(
        ya + ov["a"] * (ov["Yp"] - ya) + 0.5, 0, 255).astype(np.uint8)
    BR0, BR1, BC0, BC1 = ov["chroma"]
    A4 = ov["A4"]
    ub = u[BR0:BR1, BC0:BC1].astype(np.float32)
    vb = v[BR0:BR1, BC0:BC1].astype(np.float32)
    u[BR0:BR1, BC0:BC1] = np.clip(
        ub * (1.0 - A4) + ov["UA4"] + 0.5, 0, 255).astype(np.uint8)
    v[BR0:BR1, BC0:BC1] = np.clip(
        vb * (1.0 - A4) + ov["VA4"] + 0.5, 0, 255).astype(np.uint8)
    return arr.tobytes()


def encoder(out: Path, w: int, h: int, fps_expr: str, crf: int, preset: str):
    cmd = [
        FFMPEG, "-v", "error", "-y",
        "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
        "-f", "rawvideo", "-framerate", fps_expr, "-pix_fmt", "yuv420p", "-s", f"{w}x{h}", "-i", "-",
        "-c:v", "libx264", "-crf", str(crf), "-preset", preset, "-pix_fmt", "yuv420p",
        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
        "-movflags", "+faststart", str(out),
    ]
    return subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, env=env_with_ffmpeg())


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", required=True, help="基准视频（原片）：决定帧数/FPS/分辨率/音轨")
    ap.add_argument("--cut", required=True, type=int, help="切点帧 C：0..C-1 来自 --a，C..N-1 来自 --b")
    ap.add_argument("--a", required=True, help="前段源")
    ap.add_argument("--a-start", type=int, default=0, help="前段源起始帧")
    ap.add_argument("--b", required=True, help="后段源")
    ap.add_argument("--b-start", type=int, default=0, help="后段源起始帧")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--report", type=Path, help="写 JSON 报告")
    ap.add_argument("--crf", type=int, default=16)
    ap.add_argument("--preset", default="slow")
    ap.add_argument("--allow-short", action="store_true",
                    help="后段源不够填满基准的 POST 槽位时，输出变短（不补帧/不定格/不变速）")
    ap.add_argument("--a-max-src", type=int, default=None,
                    help="前段源最后一个可用帧（含）。超出即报错，防止前段吃进变装后画面")
    ap.add_argument("--audio-offset", type=float, default=None,
                    help="音轨重定时：从基准音频的该秒起取（按音频流自身时间轴）。"
                         "需要重编码音频；不使用 -shortest")
    ap.add_argument("--overlay", type=Path, help="RGBA 贴图 PNG（裁剪块，原生画布坐标）")
    ap.add_argument("--overlay-x", type=int, default=0, help="贴图左上角在画布中的 x")
    ap.add_argument("--overlay-y", type=int, default=0, help="贴图左上角在画布中的 y")
    ap.add_argument("--overlay-canvas", type=int, nargs=2, default=[1016, 1806],
                    metavar=("W", "H"), help="贴图原生画布尺寸")
    ap.add_argument("--overlay-from", type=int, default=0, help="贴图出现首帧（含）")
    ap.add_argument("--overlay-to", type=int, default=None, help="贴图消失首帧（不含）")
    args = ap.parse_args()

    base = probe(args.base, count_frames=True)
    bv = base.get("video") or {}
    if not bv:
        print(f"基准视频无视频流: {args.base}", file=sys.stderr)
        return 2
    W, H, N = bv["width"], bv["height"], bv["frames"]
    base_fps = bv["fps"]
    fps_expr = bv.get("r_frame_rate") or str(base_fps)
    C = args.cut
    if not (0 < C < N):
        print(f"切点 C={C} 必须在 0..{N - 1} 之间", file=sys.stderr)
        return 2

    pa = probe(args.a, count_frames=True).get("video") or {}
    pb = probe(args.b, count_frames=True).get("video") or {}
    if not pa or not pb:
        print("前段/后段源缺少视频流", file=sys.stderr)
        return 2

    args.out.parent.mkdir(parents=True, exist_ok=True)
    tmp_video = args.out.with_suffix(".video-only.mp4")

    need_a = C
    need_b = N - C
    if args.allow_short:
        avail = pb["frames"] - args.b_start
        if avail <= 0:
            print(f"后段素材为空：--b-start={args.b_start} >= {pb['frames']} 帧",
                  file=sys.stderr)
            return 3
        max_out_b = int(math.floor((avail - 1) * base_fps / pb["fps"])) + 1
        if max_out_b < need_b:
            print(f"后段素材只够 {max_out_b}/{need_b} 个输出帧；按 --allow-short "
                  f"输出变短（不补帧、不定格、不变速）")
            need_b = max_out_b
    used_a = int(math.ceil(need_a * pa["fps"] / base_fps))
    used_b = int(math.ceil(need_b * pb["fps"] / base_fps))
    if args.a_max_src is not None:
        last_a = args.a_start + int(math.floor((need_a - 1) * pa["fps"] / base_fps))
        if last_a > args.a_max_src:
            print(f"前段会读到源帧 {last_a}，超过 --a-max-src={args.a_max_src}"
                  f"（前段会吃进变装后画面）", file=sys.stderr)
            return 3
    if args.a_start + used_a > pa["frames"]:
        print(f"前段素材不足：需要源帧 {args.a_start}..{args.a_start + used_a - 1}，"
              f"但只有 {pa['frames']} 帧（禁止变速/定格/加长）", file=sys.stderr)
        return 3
    if args.b_start + used_b > pb["frames"]:
        print(f"后段素材不足：需要源帧 {args.b_start}..{args.b_start + used_b - 1}，"
              f"但只有 {pb['frames']} 帧（禁止变速/定格/加长；"
              f"确实要输出变短请加 --allow-short）", file=sys.stderr)
        return 3

    enc = encoder(tmp_video, W, H, fps_expr, args.crf, args.preset)
    written = 0
    dup_a = dup_b = 0
    ov = None
    ov_from = args.overlay_from
    ov_to = N if args.overlay_to is None else args.overlay_to
    ov_count = 0
    if args.overlay is not None:
        ov = build_overlay(args.overlay, args.overlay_x, args.overlay_y,
                           tuple(args.overlay_canvas), (W, H))

    def feed_segment(src_path, src_fps, start, out_frames, label):
        nonlocal written, dup_a, dup_b, ov_count
        gen = decoder(src_path, W, H, src_fps, start)
        cur_idx = start - 1  # 读到的第一帧就是源帧 start
        cur = None
        for k in range(out_frames):
            want = start + int(math.floor(k * src_fps / base_fps))
            while cur_idx < want:
                nxt = next(gen, None)
                if nxt is None:
                    raise RuntimeError(f"{label} 源在第 {want} 帧耗尽（禁止定格补尾）")
                cur = nxt
                cur_idx += 1
            if cur_idx == want and k > 0 and \
                    start + int(math.floor((k - 1) * src_fps / base_fps)) == want:
                if label == "a":
                    dup_a += 1
                else:
                    dup_b += 1
            data = cur
            if ov is not None and ov_from <= written < ov_to:
                data = blend_frame(cur, ov, W, H)
                ov_count += 1
            enc.stdin.write(data)
            written += 1

    try:
        feed_segment(args.a, pa["fps"], args.a_start, need_a, "a")
        feed_segment(args.b, pb["fps"], args.b_start, need_b, "b")
    except RuntimeError as e:
        enc.stdin.close()
        enc.wait()
        print(str(e), file=sys.stderr)
        return 3
    enc.stdin.close()
    err = enc.stderr.read().decode("utf-8", "ignore")
    if enc.wait() != 0:
        print(f"编码失败: {err[-800:]}", file=sys.stderr)
        return 4

    # 封装：视频流沿用 base 的 start_time，音轨默认直接 copy
    start_time = bv.get("start_time") or 0.0
    mux = [FFMPEG, "-v", "error", "-y"]
    if start_time:
        mux += ["-itsoffset", f"{start_time}"]
    mux += ["-i", str(tmp_video), "-i", args.base, "-map", "0:v", "-map", "1:a?"]
    if args.audio_offset is not None:
        # 音轨重定时：从基准音频的 audio_offset 秒起取（按音频流自身时间轴）。
        # 采样级裁切无法用 -c:a copy 做到，所以音频重编码一次；视频仍是 copy，
        # 成片视频只编码过一次。不使用 -shortest，音轨保留自己的自然结尾。
        mux += ["-c:v", "copy",
                "-af", f"atrim=start={args.audio_offset},asetpts=PTS-STARTPTS",
                "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2"]
    else:
        mux += ["-c", "copy"]
    mux += ["-movflags", "+faststart", str(args.out)]
    r = subprocess.run(mux, capture_output=True, text=True, env=env_with_ffmpeg())
    if r.returncode != 0:
        print(f"封装失败: {r.stderr[-800:]}", file=sys.stderr)
        return 4
    tmp_video.unlink(missing_ok=True)

    out_info = probe(args.out, count_frames=True)
    out_v = out_info.get("video") or {}
    md5_base = audio_md5(args.base)
    md5_out = audio_md5(args.out)
    frames_expected = C + need_b
    report = {
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "base": args.base,
        "cut_frame_C": C,
        "base_frames": N,
        "frames_expected": frames_expected,
        "output_shorter_than_base": frames_expected < N,
        "frames_written": written,
        "frames_out": out_v.get("frames"),
        "fps_out": out_v.get("fps"),
        "size_out": [out_v.get("width"), out_v.get("height")],
        "start_time_base": start_time,
        "start_time_out": out_v.get("start_time"),
        "front": {"source": args.a, "src_fps": pa["fps"], "src_start": args.a_start,
                  "src_end": args.a_start + int(math.floor((need_a - 1) * pa["fps"] / base_fps)),
                  "out_frames": need_a,
                  "duplicated_out_frames": dup_a},
        "back": {"source": args.b, "src_fps": pb["fps"], "src_start": args.b_start,
                 "src_end": args.b_start + int(math.floor((need_b - 1) * pb["fps"] / base_fps)),
                 "out_frames": need_b,
                 "duplicated_out_frames": dup_b},
        "audio_mode": ("retimed_head_trim" if args.audio_offset is not None else "copy"),
        "audio_offset": args.audio_offset,
        "audio_md5_base": md5_base,
        "audio_md5_out": md5_out,
        "audio_md5_equal": bool(md5_base and md5_out and md5_base == md5_out),
        "overlay": (None if ov is None else {
            "file": str(args.overlay),
            "sprite_xy": [args.overlay_x, args.overlay_y],
            "canvas": args.overlay_canvas,
            "from": ov_from,
            "to": ov_to,
            "frames_overlaid": ov_count,
            "rect_out": ov["rect"],
            "yuv_domain": True,
        }),
        "encode": {"codec": "libx264", "crf": args.crf, "preset": args.preset,
                   "pix_fmt": "yuv420p", "single_encode": True},
        "output": str(args.out),
    }
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    audio_ok = (md5_base is None and md5_out is None) or report["audio_md5_equal"]
    ok = (report["frames_out"] == frames_expected
          and (audio_ok or args.audio_offset is not None))
    return 0 if ok else 5


if __name__ == "__main__":
    raise SystemExit(main())
