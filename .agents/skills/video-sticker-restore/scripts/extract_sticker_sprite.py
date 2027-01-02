#!/usr/bin/env python3
"""把原片里烧录的贴图/文字提取成干净的 RGBA 精灵图。

两种模式：
  --mode mask     只做静态判据，输出 LaMa 修复板用的遮罩 PNG + 贴图时间窗
  --mode extract  在已有 LaMa 背景板的前提下，输出 RGBA 精灵图 + QA 预览

依赖：numpy / scipy / opencv-python / Pillow，以及 PATH 上的 ffmpeg/ffprobe。
"""
import argparse, json, os, re, subprocess, sys
import numpy as np
from PIL import Image
from scipy import ndimage


# ----------------------------------------------------------------- helpers
def run(cmd):
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0:
        sys.stderr.write(r.stderr.decode(errors="replace")[:2000] + "\n")
        raise SystemExit(f"command failed: {' '.join(cmd[:6])}")
    return r.stdout


def probe_video(ffprobe, path):
    r = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0",
                        "-show_entries", "stream=width,height,nb_frames,duration,r_frame_rate,start_time",
                        "-of", "json", path], capture_output=True)
    st = json.loads(r.stdout)["streams"][0]
    return (int(st["width"]), int(st["height"]), int(st.get("nb_frames") or 0),
            st.get("r_frame_rate", "0/0"), float(st.get("start_time") or 0.0))


def decode(ffmpeg, path, x, y, w, h, n, scale=1):
    """解码 n 帧 ROI -> (n, h', w', 3) uint8。"""
    vf = f"crop={w}:{h}:{x}:{y}"
    if scale != 1:
        # ffmpeg 7 的表达式解析器不接受 `iw//4` 这种写法，用普通除法（内部截断）
        vf += f",scale=iw/{scale}:ih/{scale}"
    vf += ",format=rgb24"
    # 源视频 start_time != 0 时（1219 批次为 0.1s），默认 CFR 输出会补首帧/丢帧造成
    # 解码帧号错位；按解码帧号逐帧取用必须 passthrough（同 transform-batch 硬规则 4）。
    raw = run([ffmpeg, "-v", "error", "-i", path, "-vf", vf, "-fps_mode", "passthrough",
               "-frames:v", str(n), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])
    if scale != 1:
        w, h = w // scale, h // scale
    k = len(raw) // (w * h * 3)
    if k == 0:
        raise SystemExit("no frames decoded")
    return np.frombuffer(raw, np.uint8)[:k * w * h * 3].reshape(k, h, w, 3)


def chunked_stats(frames, chunk=96):
    """逐块求时间中值与时间标准差，避免一次性 float64 中值爆内存。"""
    n, h, w, _ = frames.shape
    med = np.empty((h, w, 3), np.float32)
    sig = np.empty((h, w), np.float32)
    for y0 in range(0, h, chunk):
        y1 = min(y0 + chunk, h)
        blk = frames[:, y0:y1].astype(np.float32)
        med[y0:y1] = np.median(blk, axis=0)
        sig[y0:y1] = blk.std(axis=0).max(axis=2)
    return med, sig


def stat_cluster_bbox(sig, thr):
    m = ndimage.binary_opening(sig < thr, np.ones((3, 3)))
    lab, n = ndimage.label(m)
    if n == 0:
        return None
    sizes = np.bincount(lab.ravel()); sizes[0] = 0
    big = int(sizes.argmax())
    ys, xs = np.nonzero(lab == big)
    return int(xs.min()), int(ys.min()), int(xs.max() + 1), int(ys.max() + 1), int(sizes[big])


def dilate(mask, k):
    import cv2
    return cv2.dilate(mask.astype(np.uint8), np.ones((k, k), np.uint8)) > 0


def presence_window(frames, core, ref_med, tol=8, thr=0.9):
    """逐帧与参考中值的一致率 -> 贴图在场的帧区间。"""
    agree = []
    for t in range(frames.shape[0]):
        d = np.abs(frames[t].astype(np.float32) - ref_med).max(axis=2)
        agree.append(float((d[core] <= tol).mean()) if core.any() else 0.0)
    agree = np.array(agree)
    on = np.nonzero(agree >= thr)[0]
    return (int(on.min()), int(on.max())) if len(on) else (0, 0), agree


# ----------------------------------------------------------------- 公共前段
def prepare(a):
    """定位 ROI、静态 core、贴图时间窗。返回 (frames, core, roi, last_frame)。"""
    ff, src = a.ffmpeg, a.source
    W, H, total, sfps, start = probe_video(a.ffprobe, src)
    total = total or 600
    if abs(start) > 1e-6:
        num, _, den = sfps.partition("/")
        fps = float(num) / float(den or 1)
        print(f"[warn] 源视频 start_time={start:.4f}s（非 0）：按 CFR 解码会在片头补 "
              f"{round(start*fps)} 个重复帧，**解码帧号 = 容器帧号 + {round(start*fps)}**；"
              f"对外报帧号一律用容器/流索引。")
    if a.region:
        rx, ry, rw, rh = [int(v) for v in a.region]
    else:
        fr = decode(ff, src, 0, 0, W, H, min(a.probe_frames, total), scale=a.probe_scale)
        _, psig = chunked_stats(fr, chunk=64)
        bb = stat_cluster_bbox(psig, a.static_threshold)
        if bb is None:
            raise SystemExit("no static cluster found — the overlay may not be static")
        bx, by, bw, bh, area = bb
        pad = 12 * a.probe_scale
        rx = max(0, bx * a.probe_scale - pad); ry = max(0, by * a.probe_scale - pad)
        rw = min(W, (bx + bw) * a.probe_scale + pad) - rx
        rh = min(H, (by + bh) * a.probe_scale + pad) - ry
        print(f"[auto-roi] 静止簇 bbox={bx*a.probe_scale},{by*a.probe_scale},"
              f"{bw*a.probe_scale},{bh*a.probe_scale} area={area*a.probe_scale**2} -> roi {rx},{ry},{rw},{rh}")
        print("[auto-roi] 自动 ROI 只给候选：静止背景（墙、柜子、静止的毛衣）同样会被选中，"
              "必须目视确认框住的确实是贴图，否则重画 ROI。")
    print(f"[roi] {rx},{ry},{rw},{rh}  源 {W}x{H}")

    n_scan = a.presence_frames or total
    frames = decode(ff, src, rx, ry, rw, rh, n_scan)
    nprobe = min(a.probe_frames, frames.shape[0])
    pmed, psig = chunked_stats(frames[:nprobe], chunk=64)
    psigm = ndimage.median_filter(psig, size=3)
    core = ndimage.binary_closing(psigm < a.static_threshold, np.ones((3, 3)))
    lab, n = ndimage.label(core)
    sizes = np.bincount(lab.ravel()); sizes[0] = 0
    core = np.isin(lab, np.where(sizes >= a.min_area)[0])
    print(f"[core] 静态核心 {int(core.sum())} px / {nprobe} 帧")

    # 存在性判定只用「最静止」的那批像素：静态背景混进 core 会在人物大幅动作帧
    # 造成一致率短暂下探，把时间窗提前截断。
    strict = core & (psigm < a.strict_threshold)
    if strict.sum() < 500:
        strict = core
    (first, last), agree = presence_window(frames, strict, pmed)
    print(f"[presence] 贴图在场帧 {first}..{last}（一致率>=0.9，判定像素 {int(strict.sum())}）；"
          f"窗口内一致率最低 {agree[first:last+1].min():.3f}")
    if a.last_frame is not None:
        last = a.last_frame
    return frames, core, (rx, ry, rw, rh), last


# ----------------------------------------------------------------- mode: mask
def mode_mask(a):
    frames, core, roi, last = prepare(a)
    rx, ry, rw, rh = roi
    W, H, _, _, _ = probe_video(a.ffprobe, a.source)
    canvas = np.zeros((H, W), np.uint8)
    m = dilate(core, 2 * a.mask_dilate + 1)
    canvas[ry:ry + rh, rx:rx + rw] = m.astype(np.uint8) * 255
    Image.fromarray(canvas).save(a.out_mask)
    info = {"roi": list(roi), "last_frame_with_overlay": last,
            "source_size": [W, H], "core_px": int(core.sum())}
    if a.out_info:
        json.dump(info, open(a.out_info, "w"), indent=2)
    print(f"[mask] wrote {a.out_mask}  info={info}")


# ----------------------------------------------------------------- mode: extract
def mode_extract(a):
    import cv2
    ff, src = a.ffmpeg, a.source
    frames, core, roi, last = prepare(a)
    rx, ry, rw, rh = roi
    W, H, _, _, _ = probe_video(a.ffprobe, a.source)
    use = frames[:last + 1]
    med, sig = chunked_stats(use, chunk=64)
    sigm = ndimage.median_filter(sig, size=3)

    if a.plate:
        pw, ph, pn, pfps, _ = probe_video(a.ffprobe, a.plate)
        sw, sh, sn, sfps, _ = probe_video(a.ffprobe, src)
        if pfps != sfps:
            raise SystemExit(
                f"背景板帧率 {pfps} 与源 {sfps} 不一致 —— LaMa 脚本把帧率只设在输入侧，"
                f"封装时回落到 25fps 并丢帧，板与原片错位，抠像会全错。"
                f"重跑 LaMa 时钉死输出帧率/帧数（见 SKILL.md）。")
        if pn and sn and pn != sn:
            print(f"[warn] 背景板 {pn} 帧 vs 源 {sn} 帧（末帧可能缺失）；"
                  f"本流程只用到前 {last+1} 帧则无影响")
        pl = decode(ff, a.plate, rx, ry, rw, rh, last + 1)
        pmed, _ = chunked_stats(pl, chunk=64)
        del pl
        diff = np.abs(med - pmed).max(axis=2)
        print("[extract] 背景判据 = LaMa 板时间中值")
    else:
        print("[extract] WARNING: 无 --plate，只能靠时间静止判据，背景误判风险高")
        diff = np.zeros_like(sigm)

    # 双判据：与背景差异大 AND 时间静止
    core = (diff > a.diff_threshold) & (sigm < a.static_threshold)
    core = ndimage.binary_closing(core, np.ones((3, 3)))
    lab, nl = ndimage.label(core)
    sizes = np.bincount(lab.ravel()); sizes[0] = 0
    core = np.isin(lab, np.where(sizes >= a.min_area)[0])
    print(f"[extract] core px = {int(core.sum())}")

    # 边缘带：最近不透明贴图像素作前景色，可见背景作背景色，投影式反解 alpha
    band = dilate(core, 2 * a.band + 1) & ~core
    if a.plate:
        # 有背景板时直接用板的时间中值当背景估计。原来的 inpaint 会把「洞边界上的
        # 半透明贴图边缘」当成背景扩散进去，反解出的 alpha 偏 0，贴图斜边被啃成锯齿
        # （实测 |alpha-理想| 均值 0.286 -> 0.096）。无板路径保持原样。
        bbg = pmed.copy()
    else:
        bbg = cv2.inpaint(np.clip(med, 0, 255).astype(np.uint8),
                          core.astype(np.uint8), 10, cv2.INPAINT_TELEA).astype(np.float32)
    _, idx = ndimage.distance_transform_edt(~core, return_indices=True)
    snear = med[idx[0], idx[1]]
    num = ((med - bbg) * (snear - bbg)).sum(axis=2)
    den = ((snear - bbg) ** 2).sum(axis=2)
    a_unmix = np.where(den > 400.0, num / np.maximum(den, 1e-6), 0.0)
    alpha = np.zeros((rh, rw), np.float32)
    alpha[core] = 1.0
    alpha[band] = np.clip(a_unmix[band], 0.0, 1.0)
    alpha = ndimage.median_filter(alpha, size=3)
    alpha = cv2.GaussianBlur(alpha, (3, 3), 0.6)
    rgb = med.copy()
    rgb[band] = snear[band]          # 纯前景色，不要用合成色
    rgb = np.clip(rgb, 0, 255)

    fr_full = np.zeros((H, W, 3), np.uint8); fr_full[ry:ry + rh, rx:rx + rw] = rgb.astype(np.uint8)
    al_full = np.zeros((H, W), np.uint8);   al_full[ry:ry + rh, rx:rx + rw] = (alpha * 255).astype(np.uint8)
    Image.fromarray(np.dstack([fr_full, al_full])).save(a.out_sprite)
    print(f"[extract] sprite {a.out_sprite}  alpha>0 px = {int((al_full > 5).sum())}")

    if a.out_qa:
        os.makedirs(a.out_qa, exist_ok=True)
        yy, xx = np.mgrid[0:H, 0:W]
        ckb = (((xx // 16) + (yy // 16)) % 2 * 36 + 72).astype(np.float32)
        af = al_full[..., None] / 255.0
        ck = (fr_full.astype(np.float32) * af + ckb[..., None] * (1 - af)).astype(np.uint8)
        Image.fromarray(ck[ry:ry + rh, rx:rx + rw]).save(os.path.join(a.out_qa, "sprite_checker.png"))
        Image.fromarray(np.dstack([al_full] * 3)).save(os.path.join(a.out_qa, "alpha.png"))
        print(f"[extract] QA -> {a.out_qa}")


def main():
    p = argparse.ArgumentParser(description="提取原片烧录贴图/文字为干净 RGBA 精灵")
    p.add_argument("--mode", choices=["mask", "extract"], required=True)
    p.add_argument("--source", required=True, help="原片（贴图烧录在画面里）")
    p.add_argument("--plate", help="LaMa 去贴图后的背景板视频（extract 模式强烈建议提供）")
    p.add_argument("--region", help="贴图 ROI X,Y,W,H（留空=自动探测）")
    p.add_argument("--probe-frames", type=int, default=60, help="静态判据用的前 N 帧")
    p.add_argument("--probe-scale", type=int, default=4, help="自动探测 ROI 时的降采样倍率")
    p.add_argument("--presence-frames", type=int, default=0, help="扫描贴图时间窗的帧数（0=全片）")
    p.add_argument("--last-frame", type=int, help="强制指定贴图存在的最后一帧（含）")
    p.add_argument("--diff-threshold", type=float, default=25.0, help="与背景的颜色差阈值")
    p.add_argument("--static-threshold", type=float, default=6.0, help="时间标准差阈值（判静止）")
    p.add_argument("--strict-threshold", type=float, default=1.5, help="存在性判定用的最静止阈值")
    p.add_argument("--band", type=int, default=7, help="边缘反解带半径（像素，kernel=2r+1）")
    p.add_argument("--min-area", type=int, default=400, help="连通域最小面积")
    p.add_argument("--mask-dilate", type=int, default=5, help="LaMa 遮罩膨胀半径")
    p.add_argument("--out-mask", default="mask_sticker.png")
    p.add_argument("--out-sprite", default="sprite.png")
    p.add_argument("--out-qa", default="")
    p.add_argument("--out-info", default="")
    p.add_argument("--ffmpeg", default="ffmpeg")
    p.add_argument("--ffprobe", default="ffprobe")
    a = p.parse_args()
    if a.region:
        a.region = [int(v) for v in a.region.split(",")]
    (mode_mask if a.mode == "mask" else mode_extract)(a)


if __name__ == "__main__":
    main()
