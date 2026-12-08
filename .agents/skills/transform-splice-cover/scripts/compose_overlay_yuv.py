#!/usr/bin/env python3
"""YUV 域把一张 RGBA 贴图叠到背景视频上（见 SKILL.md §6.12）。

要点（每条都是踩过坑固化下来的）：
  * 全程 YUV：背景解码即取 yuv420p 平面，只编码一次；绝不走 RGB 往返
    （RGB 往返会让背景色度被降采样两次、贴图细部被背景色吃掉）。
  * 色度按 4:2:0 栅格做**精确重叠加权平均**：
        A₄  = Σ_block(a)/4 ,  UA₄ = Σ_block(a·U_st)/4 ,  C = U_bg·(1−A₄) + UA₄
    逐像素混合色度是错的——色度只有半分辨率。
  * 贴图缩放前先预乘 alpha，缩放后再除回，避免边缘串出黑/白边。
  * 落位按整帧比例映射（源画幅 → 输出画幅），保持与原片构图同构。
  * 色度块边界按**画布栅格**算，不能按贴图自身宽高算（贴图宽高常为奇数，
    直接切会广播不上：ValueError: operands could not be broadcast (523,499) (524,500)）。
  * rawvideo 管道必须显式声明色彩属性（§6.10），否则 limited-range 被当 full-range 拉伸。

用法：
  python3 compose_overlay_yuv.py \
      --bg <背景视频.mp4> --sticker <贴图RGBA.png> \
      --src-wh 1008 1792 --native-box 0 815 957 1792 \
      --out-wh 1088 1920 --fps 24 --from 0 --to 114 \
      --out <成片_无音.mp4> [--baseline <无贴图基线.mp4>] [--audio <音轨源.mp4>]
"""
import argparse
import os
import subprocess
import sys

import cv2
import numpy as np

FF = os.environ.get("FFMPEG", "ffmpeg")


def rgb2yuv(rgb):
    """BT.709 limited range：Y 16..235，U/V 16..240（中心 128）。"""
    r, g, b = rgb[:, :, 2], rgb[:, :, 1], rgb[:, :, 0]
    Y = 16 + (65.481 * r + 128.553 * g + 24.966 * b) / 255.0
    U = 128 + (-37.797 * r - 74.203 * g + 112.000 * b) / 255.0
    V = 128 + (112.000 * r - 93.786 * g - 18.214 * b) / 255.0
    return Y, U, V


def decode_raw_yuv(path, w, h, cache=None):
    """解码成 yuv420p 原始平面（可缓存为 .yuv，避免重复解码）。"""
    cache = cache or (os.path.splitext(path)[0] + ".yuv")
    if not os.path.exists(cache):
        subprocess.run([FF, "-y", "-hide_banner", "-loglevel", "error", "-i", path,
                        "-f", "rawvideo", "-pix_fmt", "yuv420p", cache], check=True)
    return cache


def encode_yuv(raw_path, out_path, w, h, fps, crf=16, preset="slow"):
    subprocess.run([FF, "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", f"{w}x{h}", "-r", str(fps),
                    "-color_range", "tv", "-colorspace", "bt709",
                    "-color_primaries", "bt709", "-color_trc", "bt709", "-i", raw_path,
                    "-c:v", "libx264", "-crf", str(crf), "-preset", preset, "-pix_fmt", "yuv420p",
                    "-color_range", "tv", "-colorspace", "bt709",
                    "-color_primaries", "bt709", "-color_trc", "bt709",
                    "-r", str(fps), "-movflags", "+faststart", out_path], check=True)


def build_placement(sticker, src_wh, native_box, out_wh):
    """按整帧比例映射落位；返回 (rgb, alpha, ox, oy)。"""
    sw, sh = src_wh
    ow, oh = out_wh
    sx0, sy0, sx1, sy1 = native_box
    fx, fy = ow / sw, oh / sh
    nw, nh = int(round((sx1 - sx0) * fx)), int(round((sy1 - sy0) * fy))
    ox, oy = int(round(sx0 * fx)), int(round(sy0 * fy))

    pl = sticker.astype(np.float32)
    al = pl[:, :, 3] / 255.0
    pre = cv2.resize(pl[:, :, :3] * al[:, :, None], (nw, nh), interpolation=cv2.INTER_LANCZOS4)
    al2 = np.clip(cv2.resize(al, (nw, nh), interpolation=cv2.INTER_LANCZOS4), 0, 1)
    rgb = np.clip(np.where(al2[:, :, None] > 1e-4,
                           pre / np.maximum(al2[:, :, None], 1e-4), 0), 0, 255)
    print(f"[落位] 贴图 {nw}x{nh} @ ({ox},{oy})  源画幅 {sw}x{sh} -> 输出 {ow}x{oh}")
    return rgb, al2, ox, oy


def chroma_block_fields(alpha_out, Up_l, Vp_l, ox, oy, out_wh):
    """按 4:2:0 栅格求块内 alpha 与 alpha 加权色度均值。"""
    nh, nw = alpha_out.shape
    OW_W, OH_H = out_wh
    CH_, CW_ = OH_H // 2, OW_W // 2
    IA = cv2.integral(alpha_out.astype(np.float64))
    IUA = cv2.integral((alpha_out * Up_l).astype(np.float64))
    IVA = cv2.integral((alpha_out * Vp_l).astype(np.float64))

    cr = np.arange(CH_)[:, None]
    cc = np.arange(CW_)[None, :]
    r0 = np.clip(2 * cr, oy, oy + nh)
    r1 = np.clip(2 * cr + 2, oy, oy + nh)
    c0 = np.clip(2 * cc, ox, ox + nw)
    c1 = np.clip(2 * cc + 2, ox, ox + nw)
    # 画布坐标 -> 贴图局部坐标（积分图是局部尺寸）
    lr0 = np.clip(r0 - oy, 0, nh)
    lr1 = np.clip(r1 - oy, 0, nh)
    lc0 = np.clip(c0 - ox, 0, nw)
    lc1 = np.clip(c1 - ox, 0, nw)
    A4 = (IA[lr1, lc1] - IA[lr0, lc1] - IA[lr1, lc0] + IA[lr0, lc0]) / 4.0
    UA4 = (IUA[lr1, lc1] - IUA[lr0, lc1] - IUA[lr1, lc0] + IUA[lr0, lc0]) / 4.0
    VA4 = (IVA[lr1, lc1] - IVA[lr0, lc1] - IVA[lr1, lc0] + IVA[lr0, lc0]) / 4.0
    # 色度块在画布上的切片范围（按栅格算，不是按贴图宽高）
    BR0, BR1 = oy // 2, (oy + nh + 1) // 2
    BC0, BC1 = ox // 2, (ox + nw + 1) // 2
    print(f"[色度] 块切片 行[{BR0},{BR1}) 列[{BC0},{BC1})  形状 {BR1-BR0}x{BC1-BC0}")
    return A4, UA4, VA4, (BR0, BR1, BC0, BC1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bg", required=True, help="背景视频")
    ap.add_argument("--sticker", required=True, help="RGBA 贴图 png（原生分辨率的裁剪块）")
    ap.add_argument("--src-wh", type=int, nargs=2, required=True, help="源画幅 W H")
    ap.add_argument("--native-box", type=int, nargs=4, required=True,
                    help="贴图在源画幅中的裁剪框 sx0 sy0 sx1 sy1")
    ap.add_argument("--out-wh", type=int, nargs=2, required=True, help="输出画幅 W H")
    ap.add_argument("--fps", type=float, default=24)
    ap.add_argument("--from", dest="frm", type=int, default=0, help="贴图出现的首帧")
    ap.add_argument("--to", dest="to", type=int, default=10 ** 9, help="贴图消失的首帧（不含）")
    ap.add_argument("--out", required=True)
    ap.add_argument("--baseline", default=None, help="同时输出无贴图基线（用于背景零污染验收）")
    ap.add_argument("--audio", default=None, help="要复用/混入的音轨源（-c:a copy）")
    ap.add_argument("--crf", type=int, default=16)
    args = ap.parse_args()

    ow, oh = args.out_wh
    FS = ow * oh
    FSH = FS // 4

    sticker = cv2.imread(args.sticker, cv2.IMREAD_UNCHANGED)
    if sticker is None or sticker.shape[2] != 4:
        sys.exit("贴图必须是 RGBA png")
    rgb, alpha_out, ox, oy = build_placement(sticker, args.src_wh, args.native_box, args.out_wh)
    Yp, Up_l, Vp_l = rgb2yuv(rgb)
    A4, UA4, VA4, (BR0, BR1, BC0, BC1) = chroma_block_fields(alpha_out, Up_l, Vp_l, ox, oy, args.out_wh)

    raw = decode_raw_yuv(args.bg, ow, oh)
    nframes = os.path.getsize(raw) // (FS * 3 // 2)
    print(f"[背景] {nframes} 帧 {ow}x{oh}")

    out_raw = os.path.splitext(args.out)[0] + ".yuv"
    base_raw = os.path.splitext(args.out)[0] + "_nostic.yuv"
    with open(raw, "rb") as fh, open(out_raw, "wb") as fo, open(base_raw, "wb") as fb:
        for i in range(nframes):
            d = fh.read(FS * 3 // 2)
            fb.write(d)
            Y = np.frombuffer(d[:FS], np.uint8).reshape(oh, ow).astype(np.float32)
            U = np.frombuffer(d[FS:FS + FSH], np.uint8).reshape(oh // 2, ow // 2).astype(np.float32)
            V = np.frombuffer(d[FS + FSH:], np.uint8).reshape(oh // 2, ow // 2).astype(np.float32)
            if args.frm <= i < args.to:
                Ya = Y[oy:oy + alpha_out.shape[0], ox:ox + alpha_out.shape[1]]
                Y[oy:oy + alpha_out.shape[0], ox:ox + alpha_out.shape[1]] = \
                    Ya + alpha_out * (Yp - Ya)
                Ub = U[BR0:BR1, BC0:BC1]
                Vb = V[BR0:BR1, BC0:BC1]
                U[BR0:BR1, BC0:BC1] = Ub * (1.0 - A4[BR0:BR1, BC0:BC1]) + UA4[BR0:BR1, BC0:BC1]
                V[BR0:BR1, BC0:BC1] = Vb * (1.0 - A4[BR0:BR1, BC0:BC1]) + VA4[BR0:BR1, BC0:BC1]
            fo.write(Y.astype(np.uint8).tobytes())
            fo.write(U.astype(np.uint8).tobytes())
            fo.write(V.astype(np.uint8).tobytes())

    tmp = os.path.splitext(args.out)[0] + "_v.mp4"
    encode_yuv(out_raw, tmp, ow, oh, args.fps, args.crf)
    if args.baseline:
        tmpb = os.path.splitext(args.baseline)[0] + "_v.mp4"
        encode_yuv(base_raw, tmpb, ow, oh, args.fps, args.crf)
        subprocess.run([FF, "-y", "-hide_banner", "-loglevel", "error", "-i", tmpb,
                        "-c:v", "copy", "-movflags", "+faststart", args.baseline], check=True)
        print(f"无贴图基线 -> {args.baseline}")
    if args.audio:
        subprocess.run([FF, "-y", "-hide_banner", "-loglevel", "error",
                        "-i", tmp, "-i", args.audio, "-map", "0:v:0", "-map", "1:a:0",
                        "-c:v", "copy", "-c:a", "copy", "-movflags", "+faststart", args.out],
                       check=True)
    else:
        subprocess.run([FF, "-y", "-hide_banner", "-loglevel", "error", "-i", tmp,
                        "-c:v", "copy", "-movflags", "+faststart", args.out], check=True)
    os.remove(tmp)
    print(f"成片 -> {args.out}")


if __name__ == "__main__":
    main()
