#!/usr/bin/env python3
"""通用视频质检（变装/重生成视频 vs 原参考视频）：指标 + 对比图。

用法:
  python3 qc_video.py --task-dir <任务目录> --id 10 --out-dir /tmp/qc/10
输出:
  <out-dir>/metrics.json  机器指标（时长、帧映射、切点、蓝发占比、冻结/清晰度/亮度…）
  <out-dir>/sheet_out.jpg 成片接触表
  <out-dir>/sheet_cmp.jpg 成片/原片（按映射时间）左右对比接触表
  <out-dir>/heads.jpg     成片头部裁剪（检查发色/妆造/换脸）
  <out-dir>/corners.jpg   成片四角/底部裁剪（检查 AI生成 水印、异常叠层）
  <out-dir>/dense_XX-YYs.jpg 4fps 全片密集抽帧（每张 6s，8x3 格；蓝发/原片残留复核用）
  metrics.json 的 blue_gate：4fps 蓝发占比硬门槛（mean<0.06 或出现 >=0.5s 低蓝窗口 → warn=true，
  评分前必须打开 dense_*.jpg 复核并在 qc_results 里写 blue_gate_review；见 qc-rubric §15）
质检口径：不评价音频（音轨仅记录存在性，不卡点）。
"""
import argparse
import glob
import json
import math
import os
import subprocess
import sys

import numpy as np
from PIL import Image, ImageDraw


def run(cmd):
    return subprocess.run(cmd, capture_output=True)


def probe(path):
    r = run(["ffprobe", "-v", "error", "-show_entries",
             "format=duration,size,bit_rate:stream=codec_type,codec_name,width,height,r_frame_rate,avg_frame_rate,nb_frames,duration",
             "-of", "json", path])
    j = json.loads(r.stdout or "{}")
    v = next((s for s in j.get("streams", []) if s.get("codec_type") == "video"), {})
    a = next((s for s in j.get("streams", []) if s.get("codec_type") == "audio"), None)
    fps = v.get("avg_frame_rate") or v.get("r_frame_rate") or "0/1"
    try:
        num, den = fps.split("/")
        fps_f = float(num) / float(den) if float(den) else 0.0
    except Exception:
        fps_f = 0.0
    fmt = j.get("format", {})
    return {
        "duration": float(fmt.get("duration", 0) or v.get("duration", 0) or 0),
        "video_duration": float(v.get("duration", 0) or 0),
        "width": v.get("width"), "height": v.get("height"),
        "fps": round(fps_f, 3), "nb_frames": int(v.get("nb_frames", 0) or 0),
        "codec": v.get("codec_name"), "has_audio": bool(a),
        "size": int(fmt.get("size", 0) or 0), "bit_rate": int(fmt.get("bit_rate", 0) or 0),
    }


def raw(path, fps, w, h, pix_fmt, channels):
    r = run(["ffmpeg", "-v", "error", "-i", path, "-vf", f"fps={fps},scale={w}:{h},format={pix_fmt}",
             "-f", "rawvideo", "-"])
    a = np.frombuffer(r.stdout, dtype=np.uint8).astype(np.float32)
    n = len(a) // (w * h * channels)
    return a[: n * w * h * channels].reshape(n, w * h * channels)


def norm_rows(x):
    x = x.astype(np.float64, copy=True)
    x = x - x.mean(axis=1, keepdims=True)
    n = np.linalg.norm(x, axis=1, keepdims=True)
    n[n < 1e-6] = 1.0
    out = x / n
    out[~np.isfinite(out)] = 0.0
    return out


def frame_at(path, t, w=None):
    r = run(["ffmpeg", "-v", "error", "-ss", f"{max(0.0, t):.3f}", "-i", path, "-frames:v", "1",
             "-f", "image2pipe", "-vcodec", "png", "-"])
    if not r.stdout:
        return None
    import io
    im = Image.open(io.BytesIO(r.stdout)).convert("RGB")
    if w and im.width > w:
        im = im.resize((w, int(im.height * w / im.width)), Image.LANCZOS)
    return im


def contact_sheet(imgs, cols, labels=None, pad=4, bg=(18, 18, 18)):
    if not imgs:
        return None
    w, h = imgs[0].size
    rows = math.ceil(len(imgs) / cols)
    lab_h = 18 if labels else 0
    sheet = Image.new("RGB", (cols * w + (cols + 1) * pad, rows * (h + lab_h) + (rows + 1) * pad), bg)
    d = ImageDraw.Draw(sheet)
    for i, im in enumerate(imgs):
        r, c = divmod(i, cols)
        x = pad + c * (w + pad)
        y = pad + r * (h + lab_h + pad)
        sheet.paste(im, (x, y))
        if labels:
            d.text((x + 2, y + h + 2), labels[i], fill=(230, 230, 230))
    return sheet


def sharpness(path, times):
    vals = []
    im = None
    for t in times:
        fr = frame_at(path, t, 360)
        if fr is None:
            continue
        g = np.asarray(fr.convert("L"), dtype=np.float32)
        lap = (g[:-2, 1:-1] + g[2:, 1:-1] + g[1:-1, :-2] + g[1:-1, 2:] - 4 * g[1:-1, 1:-1])
        vals.append(float(lap.var()))
    return vals


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--task-dir", required=True)
    ap.add_argument("--id", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--out-file", default=None)
    ap.add_argument("--src-file", default=None)
    ap.add_argument("--target-duration", type=int, default=None)
    a = ap.parse_args()
    os.makedirs(a.out_dir, exist_ok=True)
    td = a.task_dir
    out_file = a.out_file or next(iter(sorted(glob.glob(os.path.join(td, "*output*.mp4")))), None)
    src_file = a.src_file or os.path.join(td, "视频1.mp4")
    if not out_file or not os.path.exists(out_file):
        print(json.dumps({"error": "no output mp4", "task_dir": td}, ensure_ascii=False))
        sys.exit(2)
    if not os.path.exists(src_file):
        src_file = None

    P_out = probe(out_file)
    P_src = probe(src_file) if src_file else None
    target = a.target_duration
    if target is None and P_src:
        target = math.ceil(P_src["duration"] - 1e-6)
    M = {"id": a.id, "task_dir": td, "out_file": os.path.basename(out_file),
         "src_file": os.path.basename(src_file) if src_file else None,
         "target_duration": target, "out": P_out, "src": P_src}
    if target:
        M["duration_ok"] = abs(P_out["duration"] - target) <= 0.25
        M["duration_delta"] = round(P_out["duration"] - target, 3)

    # ---------- 采样/映射 ----------
    out_dur = P_out["duration"]
    n_samp = max(2, int(math.floor(out_dur * 2)))
    times = [min(i / 2.0 + 0.01, max(0.0, out_dur - 0.05)) for i in range(n_samp)]
    TL = {"samples": []}
    if src_file:
        of = raw(out_file, 2, 36, 64, "gray", 1)
        sf = raw(src_file, 2, 36, 64, "gray", 1)
        on, sn = norm_rows(of), norm_rows(sf)
        with np.errstate(all="ignore"):
            sim = sn @ on.T  # src x out
        lag, good, best_js, corrs = [], [], [], []
        for i in range(on.shape[0]):
            j = int(np.argmax(sim[:, i]))
            c = float(sim[j, i])
            ot, st = i / 2.0, j / 2.0
            TL["samples"].append({"out_t": round(ot, 2), "src_t": round(st, 2), "corr": round(c, 2)})
            best_js.append(j)
            corrs.append(c)
            if c >= 0.75:
                good.append((ot, st, c))
                lag.append(ot - st)
        TL["mean_corr"] = round(float(np.mean(corrs)), 3)
        TL["good_frac"] = round(len(good) / max(1, len(corrs)), 3)
        TL["median_lag"] = round(float(np.median(lag)), 2) if lag else None
        # 非单调/跳变：src_t 倒退或单步跳跃 > 0.6s
        jumps = []
        for k in range(1, len(best_js)):
            d = best_js[k] - best_js[k - 1]
            if d < 0 or d > 2:
                jumps.append({"out_t": round(k / 2.0, 2), "src_from": round((k - 1) / 2.0, 2),
                              "src_to": round(k / 2.0, 2), "step": d})
        TL["jumps"] = jumps
        src_dur = P_src["duration"]
        covered = len({j for j, c in zip(best_js, corrs) if c >= 0.6})
        TL["src_covered_samples"] = covered
        TL["src_total_samples"] = int(sf.shape[0])
        TL["covered_frac"] = round(covered / max(1, int(sf.shape[0])), 3)
        TL["tail_beyond_src"] = round(max(0.0, out_dur - src_dur), 2)
    M["timeline"] = TL

    # ---------- 切点/冻结（30fps 低分辨率） ----------
    ff = raw(out_file, 30, 16, 28, "rgb24", 3)
    d = np.abs(np.diff(ff, axis=0)).mean(axis=1) if ff.shape[0] > 1 else np.array([])
    cuts = {"out_peaks": []}
    if d.size:
        med = float(np.median(d))
        cuts["median_diff"] = round(med, 3)
        cuts["freeze_frac"] = round(float((d < 0.12).mean()), 3)
        order = np.argsort(d)[-25:][::-1]
        peaks = sorted((round((i + 1) / 30.0, 3), round(float(d[i]), 1)) for i in order
                       if d[i] > max(3.0 * med, 8.0))
        cuts["out_peaks"] = peaks
    if src_file:
        fs = raw(src_file, 30, 16, 28, "rgb24", 3)
        ds = np.abs(np.diff(fs, axis=0)).mean(axis=1) if fs.shape[0] > 1 else np.array([])
        if ds.size:
            meds = float(np.median(ds))
            cuts["src_median_diff"] = round(meds, 3)
            cuts["src_freeze_frac"] = round(float((ds < 0.12).mean()), 3)
            order = np.argsort(ds)[-25:][::-1]
            sp = sorted((round((i + 1) / 30.0, 3), round(float(ds[i]), 1)) for i in order
                        if ds[i] > max(3.0 * meds, 8.0))
            cuts["src_peaks"] = sp
            # 强切点(>=1.6x显著)是否在成片对应位置附近出现
            strong = [(t, v) for t, v in sp if v >= max(18.0, 2.0 * meds)]
            miss = []
            for t, v in strong:
                mapped_t = t + (float(np.median(lag)) if lag else 0.0)
                if not any(abs(pt - mapped_t) <= 0.45 or abs(pt - t) <= 0.45 for pt, _ in peaks):
                    miss.append({"src_t": t, "strength": v, "mapped_out_t": round(mapped_t, 2)})
            cuts["strong_src_cuts"] = strong
            cuts["missing_strong_cuts"] = miss
    M["cuts"] = cuts

    # ---------- 蓝发占比（90x160 RGB, 2fps） ----------
    rf = raw(out_file, 2, 90, 160, "rgb24", 3).reshape(-1, 160, 90, 3)
    blue = []
    for i, fr in enumerate(rf):
        r, g, b = fr[..., 0], fr[..., 1], fr[..., 2]
        mx, mn = fr.max(axis=-1), fr.min(axis=-1)
        m = (b > r * 1.15) & (b > g * 1.05) & ((mx - mn) > 15)
        blue.append({"t": round(i / 2.0, 2), "blue": round(float(m.mean()), 4),
                     "lum": round(float(fr.mean()), 1)})
    if blue:
        half = len(blue) // 2
        M["blue"] = {
            "samples": blue,
            "first_half_mean": round(float(np.mean([x["blue"] for x in blue[:half]])), 4),
            "second_half_mean": round(float(np.mean([x["blue"] for x in blue[half:]])), 4),
            "min": min(x["blue"] for x in blue), "max": max(x["blue"] for x in blue),
            "lum_mean": round(float(np.mean([x["lum"] for x in blue])), 1),
            "lum_min": min(x["lum"] for x in blue), "lum_max": max(x["lum"] for x in blue),
            "note": "blue 为蓝色像素占比，青蓝背景/蓝衣会抬高基线，需结合图片目检判断发色",
        }
    if src_file:
        rs = raw(src_file, 2, 90, 160, "rgb24", 3).reshape(-1, 160, 90, 3)
        sb = []
        for i, fr in enumerate(rs):
            r, g, b = fr[..., 0], fr[..., 1], fr[..., 2]
            mx, mn = fr.max(axis=-1), fr.min(axis=-1)
            sb.append(float(((b > r * 1.15) & (b > g * 1.05) & ((mx - mn) > 15)).mean()))
        M["src_blue_mean"] = round(float(np.mean(sb)), 4) if sb else None

    # ---------- 蓝发硬门槛：4fps 全片密集采样（2026-12-26 19 号误评教训） ----------
    # 2fps 的 blue 均值可能被蓝紫发/背景/灯光抬高或掩盖短暂原片段；再按 4fps 逐帧算 blue 占比，
    # 只要 mean<0.06 或存在连续 >=0.5s 的 blue<0.02 窗口 → blue_gate.warn=True，
    # 评分前必须打开 dense_*.jpg 密集抽帧目检并在结果 JSON 写 blue_gate_review。
    rg = raw(out_file, 4, 60, 106, "rgb24", 3).reshape(-1, 106, 60, 3)
    gser = []
    for fr in rg:
        r_, g_, b_ = fr[..., 0], fr[..., 1], fr[..., 2]
        mx_, mn_ = fr.max(axis=-1), fr.min(axis=-1)
        gser.append(float(((b_ > r_ * 1.15) & (b_ > g_ * 1.05) & ((mx_ - mn_) > 15)).mean()))
    if gser:
        gmean = float(np.mean(gser))
        low = [i for i, v in enumerate(gser) if v < 0.02]
        low_runs = []
        if low:
            st_ = pr_ = low[0]
            for i in low[1:]:
                if i == pr_ + 1:
                    pr_ = i
                else:
                    if (pr_ - st_ + 1) / 4.0 >= 0.5:
                        low_runs.append([round(st_ / 4.0, 2), round((pr_ + 1) / 4.0, 2)])
                    st_ = pr_ = i
            if (pr_ - st_ + 1) / 4.0 >= 0.5:
                low_runs.append([round(st_ / 4.0, 2), round((pr_ + 1) / 4.0, 2)])
        reasons = []
        if gmean < 0.06:
            reasons.append(f"blue 4fps 均值 {gmean:.3f} < 0.06")
        if low_runs:
            reasons.append(f"连续低蓝窗口(>=0.5s) {low_runs}")
        M["blue_gate"] = {
            "fps": 4, "mean": round(gmean, 4), "min": round(min(gser), 4), "max": round(max(gser), 4),
            "low_windows": low_runs, "warn": bool(reasons),
            "thresholds": {"mean_min": 0.06, "low": 0.02, "window_s": 0.5},
            "reasons": reasons,
            "action": "warn=true 时：必须打开 dense_*.jpg 全片密集复核，并在 qc_results 写 blue_gate_review",
        }
    # 密集抽帧图：4fps，每张 6s（8x3 格），最多 12 张（72s）
    dense_names = []
    nseg = min(12, int(math.ceil(out_dur / 6.0))) if out_dur and out_dur > 0 else 0
    for k in range(nseg):
        nm = f"dense_{int(k * 6):02d}-{int(k * 6 + 6):02d}s.jpg"
        pth = os.path.join(a.out_dir, nm)
        run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(k * 6), "-t", "6", "-i", out_file,
             "-vf", "fps=4,scale=170:-1,tile=8x3", "-frames:v", "1", pth])
        if os.path.exists(pth):
            dense_names.append(nm)
    if dense_names:
        M["dense"] = {"fps": 4, "sheet_seconds": 6, "sheets": dense_names}

    # ---------- 清晰度 ----------
    sh = sharpness(out_file, [out_dur * f for f in (0.15, 0.35, 0.55, 0.75, 0.9)])
    if sh:
        M["sharpness"] = {"mean": round(float(np.mean(sh)), 1), "min": round(float(np.min(sh)), 1)}

    # ---------- 图像产物 ----------
    idxs = [int(round(i * (n_samp - 1) / 7)) for i in range(8)] if n_samp >= 8 else list(range(n_samp))
    idxs = sorted(set(idxs))
    out_imgs, src_imgs, labels = [], [], []
    for i in idxs:
        t = times[i]
        fo = frame_at(out_file, t, 230)
        if fo is None:
            continue
        out_imgs.append(fo)
        labels.append(f"out {t:.2f}s")
        if src_file:
            st = TL["samples"][i]["src_t"] if i < len(TL["samples"]) else t
            fs_ = frame_at(src_file, st, 230)
            if fs_ is not None:
                src_imgs.append(fs_)
    so = contact_sheet(out_imgs, 4, labels)
    if so:
        so.save(os.path.join(a.out_dir, "sheet_out.jpg"), quality=88)
    if src_file and src_imgs:
        # 左右对比：每对(out, src) 横排
        W = out_imgs[0].width
        H = out_imgs[0].height
        pair_imgs, pair_lab = [], []
        for k in range(min(len(out_imgs), len(src_imgs))):
            pair = Image.new("RGB", (W * 2 + 2, H), (255, 255, 255))
            pair.paste(out_imgs[k], (0, 0))
            pair.paste(src_imgs[k], (W + 2, 0))
            pair_imgs.append(pair)
            pair_lab.append(f"out vs src  {labels[k]}")
        sc = contact_sheet(pair_imgs, 2, pair_lab)
        if sc:
            sc.save(os.path.join(a.out_dir, "sheet_cmp.jpg"), quality=86)

    # 头部裁剪（上 42%）与四角（水印）
    heads, corners = [], []
    for i in idxs:
        fo = frame_at(out_file, times[i], 360)
        if fo is None:
            continue
        w, h = fo.size
        hd = fo.crop((int(w * 0.15), 0, int(w * 0.85), int(h * 0.42)))
        heads.append(hd.resize((200, int(hd.height * 200 / hd.width)), Image.LANCZOS))
    if heads:
        contact_sheet(heads, 4, [f"head {times[i]:.2f}s" for i in idxs[:len(heads)]]).save(
            os.path.join(a.out_dir, "heads.jpg"), quality=88)
    fo = frame_at(out_file, out_dur * 0.6, 360)
    if fo is not None:
        w, h = fo.size
        cw, ch = int(w * 0.42), int(h * 0.14)
        cr = [fo.crop((0, 0, cw, ch)), fo.crop((w - cw, 0, w, ch)),
              fo.crop((0, h - ch, cw, h)), fo.crop((w - cw, h - ch, w, h)),
              fo.crop((int(w * 0.25), h - ch, int(w * 0.75), h))]
        Wm = max(c.width for c in cr)
        strip = Image.new("RGB", (Wm * 2 + 12, (ch + 4) * 3), (40, 40, 40))
        pos = [(0, 0), (Wm + 8, 0), (0, ch + 4), (Wm + 8, ch + 4), (0, (ch + 4) * 2)]
        for p, c in zip(pos, cr):
            strip.paste(c, p)
        strip = strip.resize((strip.width * 2, strip.height * 2), Image.LANCZOS)
        strip.save(os.path.join(a.out_dir, "corners.jpg"), quality=90)

    with open(os.path.join(a.out_dir, "metrics.json"), "w", encoding="utf-8") as f:
        json.dump(M, f, ensure_ascii=False, indent=1)
    print(json.dumps({k: M[k] for k in ("id", "out_file", "target_duration", "duration_ok", "duration_delta") if k in M},
                     ensure_ascii=False))
    print("timeline:", {k: TL.get(k) for k in ("mean_corr", "good_frac", "median_lag", "covered_frac", "tail_beyond_src")})
    print("jumps:", TL.get("jumps"))
    print("cuts:", {k: cuts.get(k) for k in ("out_peaks", "missing_strong_cuts", "freeze_frac", "src_freeze_frac")})
    print("blue:", {k: M.get("blue", {}).get(k) for k in ("first_half_mean", "second_half_mean", "min", "max")},
          "src:", M.get("src_blue_mean"))
    if M.get("blue_gate"):
        _g = M["blue_gate"]
        print("blue_gate:", {"warn": _g.get("warn"), "mean": _g.get("mean"),
                             "low_windows": _g.get("low_windows"), "reasons": _g.get("reasons")})
    print("sharpness:", M.get("sharpness"))


if __name__ == "__main__":
    main()
