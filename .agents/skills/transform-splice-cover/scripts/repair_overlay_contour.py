#!/usr/bin/env python3
"""静态贴图轮廓完整性修复（见 SKILL.md §4.8）。

背景：静态贴图在画面边缘被裁断时，背景泛洪会从边框灌进贴图部件内部，把它判成背景；
另外「只保留最大连通域」会整块丢掉与主体断开的部件。本脚本做**定向回收**：

  core = largest(stable & ~bg & R<=18)
  并入所有「面积 >= min_area 且距已验证主体 <= max_dist 且触及画面边框」的 stable&bg 连通块

不做全局形态学闭运算——7x7 闭运算会让整圈轮廓外扩约 3px，产生一圈自身颜色的晕圈。

用法：
  python3 repair_overlay_contour.py \
      --median layers/median.npy --stable layers/stable.npy --trange layers/trange.npy \
      --bg qa/bg_flood.png --core qa/sticker_core2.png \
      --out qa/sticker_core3.png --judge-map qa/judge_map.png

输出：修复后的 core 掩膜 PNG、判据地图 PNG，并在 stdout 打印回收明细与距离表。
"""
import argparse
import os

import cv2
import numpy as np


def largest_component(mask):
    n, lab, st, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), 8)
    if n <= 1:
        return np.zeros_like(mask, np.uint8)
    big = 1 + int(np.argmax(st[1:, 4]))
    return (lab == big).astype(np.uint8)


def touches_border(bbox, W, H):
    x, y, w, h = bbox
    return x <= 0 or y <= 0 or (x + w) >= W or (y + h) >= H


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--median", required=True, help="时间中值 npy (H,W,3) BGR float")
    ap.add_argument("--stable", required=True, help="稳定掩膜 npy (H,W)")
    ap.add_argument("--trange", required=True, help="时域极差 npy (H,W)")
    ap.add_argument("--bg", required=True, help="背景泛洪掩膜 png (0/255)")
    ap.add_argument("--core", required=True, help="待修复的 core 掩膜 png (0/255)")
    ap.add_argument("--out", required=True, help="修复后 core 掩膜 png")
    ap.add_argument("--judge-map", default=None, help="判据地图 png（红/绿/橙/灰/黑）")
    ap.add_argument("--min-area", type=int, default=300)
    ap.add_argument("--max-dist", type=float, default=3.0)
    ap.add_argument("--require-border", type=int, default=1)
    args = ap.parse_args()

    stable = np.load(args.stable)
    R = np.load(args.trange)
    bg = cv2.imread(args.bg, 0)
    core = (cv2.imread(args.core, 0) > 0).astype(np.uint8)
    H, W = stable.shape
    print(f"[core] 输入 core = {int(core.sum())} px  ({W}x{H})")

    leak = ((stable > 0) & (bg > 0)).astype(np.uint8)
    n, lab, st, _ = cv2.connectedComponentsWithStats(leak, 8)

    d = cv2.distanceTransform((core == 0).astype(np.uint8), cv2.DIST_L2, 5)
    rec = 0
    for i in range(1, n):
        m = (lab == i)
        a = int(st[i, 4])
        if a < args.min_area:
            continue
        dd = float(d[m > 0].min())
        border = touches_border(st[i, :4], W, H)
        if dd > args.max_dist:
            continue
        if args.require_border and not border:
            continue
        core |= m.astype(np.uint8)
        d = cv2.distanceTransform((core == 0).astype(np.uint8), cv2.DIST_L2, 5)
        rec += a
        print(f"  回收 comp{i}: area={a:7d} 距core={dd:.1f}px 触边={border} "
              f"bbox={tuple(int(v) for v in st[i, :4])}")
    print(f"[core] 修复后 = {int(core.sum())} px（回收 {rec}）")

    ys, xs = np.nonzero(core)
    print(f"  bbox=({xs.min()},{ys.min()})-({xs.max()},{ys.max()})")
    print(f"  建议裁剪框 native=({max(0, xs.min()-6)},{max(0, ys.min()-6)})-"
          f"({min(W, xs.max()+7)},{min(H, ys.max()+7)})")

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    cv2.imwrite(args.out, core * 255)

    if args.judge_map:
        st_b = stable > 0
        b_b = bg > 0
        vis = np.zeros((H, W, 3), np.uint8)
        vis[st_b & b_b] = (0, 0, 255)                      # 稳定却被判背景（漏进来的）
        vis[st_b & ~b_b & (R <= 18)] = (0, 255, 0)         # 正常
        vis[st_b & ~b_b & (R > 18)] = (255, 160, 0)        # 被时域极差误伤
        vis[~st_b] = (60, 60, 60)                          # 真的在动
        vis[core > 0] = (0, 0, 0)                          # 已在 core 内
        cv2.imwrite(args.judge_map, vis)
        print(f"  判据地图 -> {args.judge_map}")


if __name__ == "__main__":
    main()
