#!/usr/bin/env python3
"""批量分析（无副作用，可并行）：切点候选 / 片段区间候选 / 黑条候选 / 角色音频交叉验证 / QA 图。

规则沿用 transform-splice-cover 与 transform-split 的既有教训：
  * 场景分数只出候选，不定切点；候选必须由人看 QA 图确认；
  * 分析窗口覆盖全片（不变速、不截断），检测窗口越过切点 ≥16 帧；
  * 分析帧只用于看，成片组装绝不复用这里的 JPG/PNG；
  * 帧边界一律用解码帧号（select 滤镜按 n 取帧），不用 -ss。

用法:
  $VPY batch_analyze.py --root <root>                # 分析所有 scanned 任务
  $VPY batch_analyze.py --root <root> --job <slug>   # 只分析一个
  $VPY batch_analyze.py --root <root> --force        # 重跑已分析的任务
"""
from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from om_batch_common import (  # noqa: E402
    FFMPEG,
    env_with_ffmpeg,
    iter_jobs,
    job_dir,
    load_job,
    probe,
    save_job,
    write_queue,
)

THUMB_H = 480  # 分析用降采样高度（只用于特征与拼图）


# ---------------------------------------------------------------- 解码
def iter_frames(path: str, height: int = THUMB_H):
    """按解码顺序流式产出降采样 BGR 帧（不落盘、不驻留内存）。"""
    info = probe(path)
    v = info.get("video") or {}
    w, h = v.get("width", 0), v.get("height", 0)
    if not w or not h:
        return
    sw = int(round(w * height / h / 2) * 2)
    cmd = [
        FFMPEG, "-v", "error", "-i", path,
        "-vf", f"scale={sw}:{height}:flags=area",
        "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "bgr24", "-",
    ]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env_with_ffmpeg())
    size = sw * height * 3
    try:
        while True:
            buf = p.stdout.read(size)
            if len(buf) < size:
                break
            yield np.frombuffer(buf, np.uint8).reshape(height, sw, 3)
    finally:
        p.stdout.close()
        p.wait()


def grab_frames(path: str, indices: list[int], outdir: Path, prefix: str,
                scale_h: int | None = None, full_ext: str = "png") -> list[Path]:
    """按解码帧号取帧（select=eq(n,...)），写 JPG/PNG。scale_h=None → 原生分辨率。"""
    indices = sorted({int(i) for i in indices if i >= 0})
    if not indices:
        return []
    outdir.mkdir(parents=True, exist_ok=True)
    expr = "+".join(f"eq(n\\,{i})" for i in indices)
    vf = f"select='{expr}'"
    if scale_h:
        vf += f",scale=-2:{scale_h}"
    ext = full_ext if scale_h is None else "jpg"
    pattern = outdir / f"{prefix}_%03d.{ext}"
    cmd = [
        FFMPEG, "-v", "error", "-y", "-i", path, "-vf", vf,
        "-fps_mode", "passthrough", "-vsync", "0", str(pattern),
    ]
    subprocess.run(cmd, capture_output=True, env=env_with_ffmpeg())
    outs = sorted(outdir.glob(f"{prefix}_*.{ext}"))
    # ffmpeg 按输出序号命名；按顺序映射回帧号
    mapping = []
    for idx, f in zip(indices, outs):
        target = outdir / f"{prefix}_f{idx:05d}.{ext}"
        if f != target:
            f.rename(target)
        mapping.append(target)
    return mapping


def sheet(frames: list[tuple[int, np.ndarray]], path: Path, cols: int = 6, tile_w: int = 270) -> Path:
    """拼图；标签只用 ASCII 帧号（避免系统字体缺中日韩字形）。"""
    if not frames:
        return path
    tiles = []
    for n, f in frames:
        h, w = f.shape[:2]
        th = int(round(h * tile_w / w))
        s = cv2.resize(f, (tile_w, th), interpolation=cv2.INTER_AREA)
        band = np.zeros((30, tile_w, 3), np.uint8)
        cv2.putText(band, f"f{n}", (6, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 255), 2, cv2.LINE_AA)
        tiles.append(np.vstack([band, s]))
    rows = []
    for r in range(0, len(tiles), cols):
        chunk = tiles[r:r + cols]
        while len(chunk) < cols:
            chunk.append(np.zeros_like(tiles[0]))
        rows.append(np.hstack(chunk))
    path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(path), np.vstack(rows), [cv2.IMWRITE_JPEG_QUALITY, 90])
    return path


# ---------------------------------------------------------------- 特征
def frame_features(f: np.ndarray) -> dict:
    h, w = f.shape[:2]
    hsv = cv2.cvtColor(f, cv2.COLOR_BGR2HSV)
    out = {}
    for name, (x0, y0, x1, y1) in {
        "torso": (int(0.28 * w), int(0.36 * h), int(0.72 * w), int(0.58 * h)),
        "head": (int(0.30 * w), int(0.06 * h), int(0.70 * w), int(0.30 * h)),
    }.items():
        r = hsv[y0:y1, x0:x1]
        v = r[:, :, 2].astype(np.float32)
        s = r[:, :, 1].astype(np.float32)
        out[f"{name}_V"] = float(v.mean())
        out[f"{name}_S"] = float(s.mean())
        out[f"{name}_dark"] = float((v < 60).mean())
    g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
    out["flash"] = float((g > 235).mean())
    # 黑条候选：下半幅的近黑实心横带
    bottom = f[int(0.55 * h):, :]
    near_black = (bottom.max(axis=2) < 32)
    row_frac = near_black.mean(axis=1)
    rows = np.where(row_frac >= 0.70)[0]
    band_h = 0
    band_x = None
    if len(rows) >= max(4, int(0.08 * h)):
        band_h = int(len(rows))
        cols = np.where(near_black[rows[0]:rows[-1] + 1].mean(axis=0) >= 0.70)[0]
        if len(cols) >= 0.5 * w:
            band_x = (int(cols[0]), int(cols[-1]))
    out["band_rows"] = band_h
    out["band_x"] = band_x
    out["band_y0"] = int(rows[0]) + int(0.55 * h) if band_h else None
    out["band_y1"] = int(rows[-1]) + int(0.55 * h) if band_h else None
    # 场景一致性用：上沿左右两角的平均色（贴图/标题常在这两处，需人眼复核）
    out["bg_tl"] = [float(x) for x in f[: int(0.12 * h), : int(0.15 * w)].reshape(-1, 3).mean(axis=0)]
    out["bg_tr"] = [float(x) for x in f[: int(0.12 * h), int(0.85 * w):].reshape(-1, 3).mean(axis=0)]
    return out


def analyze_video(path: str, qa_dir: Path, label: str, full_ext: str = "jpg") -> dict:
    """一次流式解码拿到全部特征 + 候选 + QA 图。"""
    feats, d_full, d_torso = [], [], []
    prev = None
    for f in iter_frames(path):
        feats.append(frame_features(f))
        if prev is None:
            d_full.append(0.0)
            d_torso.append(0.0)
        else:
            a = prev.astype(np.int16)
            b = f.astype(np.int16)
            h, w = f.shape[:2]
            d_full.append(float(np.abs(a - b).mean()))
            ta = a[int(0.36 * h):int(0.58 * h), int(0.28 * w):int(0.72 * w)]
            tb = b[int(0.36 * h):int(0.58 * h), int(0.28 * w):int(0.72 * w)]
            d_torso.append(float(np.abs(ta - tb).mean()))
        prev = f
    n = len(feats)
    if n == 0:
        return {"error": "解码失败或无视频流", "path": path}

    dt = np.array(d_torso)
    order = [int(i) for i in np.argsort(-dt) if dt[i] > 0]
    peak = float(dt[order[0]]) if order else 0.0
    strong, seen = [], []
    for i in order:
        if any(abs(i - s) < 12 for s in seen):
            continue
        if dt[i] >= 0.5 * peak and dt[i] >= 8:
            strong.append(i)
            seen.append(i)
        if len(strong) >= 8:
            break
    strong.sort()

    cands = []
    for i in strong[:3]:
        tail = dt[i + 1:i + 5]
        stable = bool(len(tail) and float(tail.max()) < 0.5 * dt[i])
        cands.append(
            {
                "C_candidate": int(i),  # 跳变发生在 i-1 → i；i 是第一个 POST 帧
                "time_s": round(i / max(1e-6, (probe(path).get("video") or {}).get("fps", 0) or 1), 3),
                "d_torso": round(float(dt[i]), 2),
                "d_full": round(float(d_full[i]), 2),
                "flash": round(feats[i]["flash"], 3),
                "stable_after_4": stable,
            }
        )
    second = float(dt[order[1]]) if len(order) > 1 else 0.0
    flashes = [int(i) for i in range(n) if feats[i]["flash"] > 0.25]

    # 黑条候选统计
    flagged = [i for i in range(n) if feats[i]["band_rows"]]
    black = {"flagged_frames": len(flagged), "first": flagged[0] if flagged else None,
             "last": flagged[-1] if flagged else None, "bbox_mid": None, "note": ""}
    if flagged:
        mid = flagged[len(flagged) // 2]
        fm = feats[mid]
        v = probe(path).get("video") or {}
        sy = v.get("height", 0) / THUMB_H
        sx = v.get("width", 0) / max(1, int(round(v.get("width", 0) * THUMB_H / max(1, v.get("height", 1)) / 2) * 2))
        black["bbox_mid"] = {
            "frame": int(mid),
            "x0": int(fm["band_x"][0] * sx) if fm["band_x"] else None,
            "x1": int(fm["band_x"][1] * sx) if fm["band_x"] else None,
            "y0": int(fm["band_y0"] * sy) if fm["band_y0"] is not None else None,
            "y1": int(fm["band_y1"] * sy) if fm["band_y1"] is not None else None,
        }
        black["note"] = "候选：自然黑衣/夜景暗部/地面也会命中，必须逐帧目视确认"

    # QA 图
    qa = []
    step = max(6, n // 60)
    dense_idx = list(range(0, n, step))
    dense = grab_frames(path, dense_idx, qa_dir / "tmp", f"{label}_dense", scale_h=THUMB_H)
    if dense:
        imgs = []
        for idx, p in zip(dense_idx, dense):
            im = cv2.imread(str(p))
            if im is not None:
                imgs.append((idx, im))
        qa.append(str(sheet(imgs, qa_dir / f"{label}_dense.jpg", cols=8, tile_w=200)))
    for rank, c in enumerate(cands, 1):
        lo, hi = max(0, c["C_candidate"] - 8), min(n - 1, c["C_candidate"] + 8)
        idxs = list(range(lo, hi + 1))
        got = grab_frames(path, idxs, qa_dir / "tmp", f"{label}_c{rank}", scale_h=THUMB_H)
        imgs = []
        for idx, p in zip(idxs, got):
            im = cv2.imread(str(p))
            if im is not None:
                imgs.append((idx, im))
        qa.append(str(sheet(imgs, qa_dir / f"{label}_cand{rank}_f{c['C_candidate']}.jpg", cols=6)))
    full = grab_frames(path, [0, n // 2, n - 1], qa_dir, f"{label}_full", full_ext=full_ext)
    qa += [str(p) for p in full]
    for p in (qa_dir / "tmp").glob("*"):
        p.unlink()
    if (qa_dir / "tmp").exists():
        (qa_dir / "tmp").rmdir()

    return {
        "path": path,
        "frames_decoded": n,
        "peak_d_torso": round(peak, 2),
        "second_peak_d_torso": round(second, 2),
        "peak_ratio": round(peak / second, 2) if second else None,
        "cut_candidates": cands,
        "strong_peaks": strong,
        "flash_frames": flashes[:60],
        "black_bar": black,
        "bg_tl": [f["bg_tl"] for f in feats],
        "bg_tr": [f["bg_tr"] for f in feats],
        "qa": qa,
    }


# ---------------------------------------------------------------- 音频交叉验证
def audio_mono(path: str, sr: int = 44100) -> np.ndarray | None:
    p = subprocess.run(
        [FFMPEG, "-v", "error", "-i", path, "-map", "0:a:0", "-ac", "2", "-ar", str(sr), "-f", "f32le", "-"],
        capture_output=True, env=env_with_ffmpeg(),
    )
    if p.returncode != 0 or not p.stdout:
        return None
    return np.frombuffer(p.stdout, np.float32).reshape(-1, 2).mean(axis=1)


def low_onsets(x: np.ndarray, sr: int = 44100) -> list[float]:
    from scipy.signal import butter, sosfilt

    sos = butter(4, [25, 140], btype="bandpass", fs=sr, output="sos")
    low = sosfilt(sos, x)
    hop = int(sr * 0.01)
    n = len(low) // hop
    if n < 8:
        return []
    le = np.sqrt((low[:n * hop].reshape(n, hop) ** 2).mean(axis=1))
    d = 20 * np.log10(le + 1e-12)
    out = []
    for i in range(4, n - 2):
        if d[i - 4:i].max() < -42 and d[i] > -28:
            t = i * 0.01
            if not out or t - out[-1] > 0.2:
                out.append(round(t, 3))
    return out


def band_fingerprint(x: np.ndarray, sr: int = 44100) -> np.ndarray:
    from scipy.signal import stft

    hop = 441
    f, _, Z = stft(x, fs=sr, nperseg=2048, noverlap=2048 - hop)
    S = np.abs(Z)
    bands = [(30, 150), (150, 400), (400, 1500), (1500, 5000), (5000, 12000)]
    return np.stack([np.log10(S[(f >= a) & (f < b)].sum(axis=0) + 1e-6) for a, b in bands])


def audio_crosscheck(original: str, generated: list[str], cut_time: float | None) -> dict:
    """移植 detect_roles.py 的 B/C 判据：原片切点处有低频鼓点、生成片没有；两条音轨频谱互相关低。"""
    res = {"original_onsets_near_cut": [], "fingerprint_corr": {}}
    xo = audio_mono(original)
    if xo is None:
        return {"error": "原片无音轨"}
    ons = low_onsets(xo)
    if cut_time is not None:
        res["original_onsets_near_cut"] = [t for t in ons if abs(t - cut_time) <= 0.35]
    res["original_has_beat_at_cut"] = bool(res["original_onsets_near_cut"])
    fo = band_fingerprint(xo)
    for g in generated:
        xg = audio_mono(g)
        if xg is None:
            res["fingerprint_corr"][g] = None
            continue
        fg = band_fingerprint(xg)
        m = min(fo.shape[1], fg.shape[1])
        if m < 10:
            res["fingerprint_corr"][g] = None
            continue
        a = fo[:, :m].ravel()
        b = fg[:, :m].ravel()
        a = a - a.mean()
        b = b - b.mean()
        denom = float(np.sqrt((a ** 2).sum() * (b ** 2).sum()))
        res["fingerprint_corr"][g] = round(float((a * b).sum() / denom), 3) if denom else None
    return res


# ---------------------------------------------------------------- 片段区间候选
def clip_range_candidates(src_frames: int, src_fps: float, need_frames: int, base_fps: float,
                          src_cut: int | None, variant: str) -> dict:
    """按帧复制映射（输出帧 k ← 源帧 start + floor(k × fps_src / fps_out)）推算取用区间。"""
    need_src = int(math.ceil(need_frames * src_fps / base_fps)) if base_fps else need_frames
    out = {
        "variant": variant,
        "need_out_frames": need_frames,
        "need_src_frames": need_src,
        "src_frames": src_frames,
        "src_fps": src_fps,
        "candidates": [],
    }
    if need_src > src_frames:
        out["shortfall_src_frames"] = need_src - src_frames
        out["conflict"] = "素材不够覆盖所需区间，且不允许变速/定格/加长成片"
        return out
    if need_src == src_frames:
        out["candidates"].append({"name": "full", "start": 0, "end": src_frames - 1})
        return out
    out["candidates"].append({"name": "head", "start": 0, "end": need_src - 1})
    out["candidates"].append({"name": "tail", "start": src_frames - need_src, "end": src_frames - 1})
    if src_cut is not None:
        if variant == "front":
            s = src_cut - need_src
            if s >= 0:
                out["candidates"].append({"name": "cut_aligned", "start": s, "end": src_cut - 1})
        else:
            s = src_cut
            if s + need_src - 1 <= src_frames - 1:
                out["candidates"].append({"name": "cut_aligned", "start": s, "end": s + need_src - 1})
    for c in out["candidates"]:
        c["start_s"] = round(c["start"] / src_fps, 3) if src_fps else None
        c["end_s"] = round((c["end"] + 1) / src_fps, 3) if src_fps else None
    # 帧复制重采样产生的重复帧数：输出帧数 − 实际用到的不同源帧数
    out["duplicated_out_frames"] = max(0, need_frames - need_src)
    return out


# ---------------------------------------------------------------- 主流程
def analyze_job(root: Path, job: dict) -> dict:
    jdir = job_dir(root, job["job_id"])
    qa_dir = jdir / "qa"
    qa_dir.mkdir(parents=True, exist_ok=True)

    per_input = {}
    for i in job["inputs"]:
        role = i["role"]
        if role not in ("original", "generated", "derived", "unknown"):
            continue
        label = ("orig" if role == "original" else f"in{job['inputs'].index(i)}")
        per_input[i["path"]] = analyze_video(
            i["path"], qa_dir, label, full_ext="png" if role == "original" else "jpg"
        )

    orig = next((i for i in job["inputs"] if i["role"] == "original"), None)
    gens = [i for i in job["inputs"] if i["role"].startswith("generated")]
    # 重建待确认项：保留扫描阶段的条目，丢弃本脚本历史写入的条目（含早期未加前缀的版本）
    legacy = (
        "个强跳变", "强切点候选", "内没有明显变装切点", "取用区间候选", "素材缺",
        "检出黑条候选", "音轨频谱相关", "背景平均色差", "任务类型待定", "分析失败",
    )
    needs = [
        n for n in job.get("needs_confirm", [])
        if not n.startswith("【分析】") and not any(p in n for p in legacy)
    ]
    def add(msg: str):
        item = f"【分析】{msg}"
        if item not in needs:
            needs.append(item)


    analysis: dict = {"per_input": per_input, "clip_ranges": {}, "audio": None}
    if orig:
        ov = orig["probe"].get("video") or {}
        base_fps = ov.get("fps") or 0
        base_n = per_input.get(orig["path"], {}).get("frames_decoded") or ov.get("frames") or 0
        cands = per_input.get(orig["path"], {}).get("cut_candidates", [])
        if not cands:
            add("原片未检出强切点候选：需人工逐帧确认变装/身份切点，或确认本片无切点")
        elif len(per_input[orig["path"]]["strong_peaks"]) > 1:
            add(
                f"原片有 {len(per_input[orig['path']]['strong_peaks'])} 个强跳变"
                f"（{per_input[orig['path']]['strong_peaks']}）：可能是穿插剪辑（前后往返），"
                "必须先列全部分段再剪，不能只切一次"
            )
        C = cands[0]["C_candidate"] if cands else None
        analysis["base"] = {"fps": base_fps, "frames": base_n, "C_candidate": C}

        tt = job.get("task_type")
        if tt is None:
            add("任务类型待定：确认类型后才能推算取用区间与帧映射")
        for g in gens:
            gv = g["probe"].get("video") or {}
            g_n = per_input.get(g["path"], {}).get("frames_decoded") or gv.get("frames") or 0
            g_fps = gv.get("fps") or 0
            g_cut = None
            ginfo = per_input.get(g["path"], {})
            gc = ginfo.get("cut_candidates", [])
            # 只有生成素材自己存在明显切点（峰值比 ≥1.5）才提 cut_aligned 候选，
            # 否则那些弱跳变只是动作变化，误导区间选择
            if gc and (ginfo.get("peak_ratio") or 0) >= 1.5:
                g_cut = gc[0]["C_candidate"]
            elif gc:
                add(
                    f"{Path(g['path']).name} 内没有明显变装切点（峰值比 {ginfo.get('peak_ratio')}）："
                    "不要按切点对齐，取用区间只在 head/tail 里选"
                )
            if not g_fps or not base_fps or not base_n:
                continue
            if tt == 1 and C is not None:
                analysis["clip_ranges"][g["path"]] = {
                    "front": clip_range_candidates(g_n, g_fps, C, base_fps, g_cut, "front"),
                    "back": clip_range_candidates(g_n, g_fps, base_n - C, base_fps, g_cut, "back"),
                }
            elif tt == 2 and C is not None:
                analysis["clip_ranges"][g["path"]] = {
                    "front": clip_range_candidates(g_n, g_fps, C, base_fps, g_cut, "front"),
                    "back": clip_range_candidates(g_n, g_fps, base_n - C, base_fps, g_cut, "back"),
                }
            elif tt == 3:
                analysis["clip_ranges"][g["path"]] = {
                    "full": clip_range_candidates(g_n, g_fps, g_n, base_fps, g_cut, "front"),
                    "match_original": clip_range_candidates(
                        g_n, g_fps, int(round(base_n * g_fps / base_fps)), base_fps, g_cut, "front"
                    ),
                }
            for v in analysis["clip_ranges"].get(g["path"], {}).values():
                if v.get("shortfall_src_frames"):
                    add(
                        f"{Path(g['path']).name} [{v['variant']}] 素材缺 {v['shortfall_src_frames']} 源帧："
                        "不允许变速/定格，需换素材或改区间"
                    )
                elif len(v["candidates"]) > 1:
                    add(
                        f"{Path(g['path']).name} [{v['variant']}] 有 {len(v['candidates'])} 个取用区间候选"
                        f"（{'/'.join(c['name'] for c in v['candidates'])}）：需选定"
                    )
            # 场景一致性：原片前段 vs 生成素材在上沿两角的平均色差（仅候选，需人眼复核）
            if C is not None and tt in (1, 2):
                oinfo = per_input.get(orig["path"], {})
                ginfo = per_input.get(g["path"], {})
                if oinfo.get("bg_tl") and ginfo.get("bg_tl"):
                    o_idx = [i for i in range(max(0, C - 16), max(1, C - 3)) if i < len(oinfo["bg_tl"])]
                    g_idx = [int(i * g_fps / base_fps) for i in o_idx if int(i * g_fps / base_fps) < len(ginfo["bg_tl"])]
                    if o_idx and g_idx and len(o_idx) == len(g_idx):
                        diffs = []
                        for key in ("bg_tl", "bg_tr"):
                            o_med = np.median(np.array([oinfo[key][i] for i in o_idx]), axis=0)
                            g_med = np.median(np.array([ginfo[key][i] for i in g_idx]), axis=0)
                            diffs.append(float(np.abs(o_med - g_med).mean()))
                        sc = round(max(diffs), 1)
                        analysis.setdefault("scene_consistency", {})[g["path"]] = sc
                        if sc > 12:
                            add(
                                f"{Path(g['path']).name} 与原片上沿背景平均色差 {sc}（0-255）："
                                "可能是不同场景/机位，卡点处背景会突变，需确认是否可接受"
                            )
        analysis["audio"] = audio_crosscheck(
            orig["path"], [g["path"] for g in gens],
            (C / base_fps) if (C is not None and base_fps) else None,
        )
        if analysis["audio"].get("fingerprint_corr"):
            for p, c in analysis["audio"]["fingerprint_corr"].items():
                if c is not None and c > 0.7:
                    add(f"{Path(p).name} 与原片音轨频谱相关 {c}：两条可能共用同一首曲子，角色指纹失效，需人眼判定")
        for g in gens:
            bb = per_input.get(g["path"], {}).get("black_bar") or {}
            if bb.get("flagged_frames"):
                add(
                    f"{Path(g['path']).name} 检出黑条候选 {bb['flagged_frames']} 帧"
                    f"（f{bb['first']}..f{bb['last']}）：需目视确认是烧录遮挡还是自然黑衣/暗部"
                )

    job["analysis"] = analysis
    # 类型 4 标记：任一生成素材存在多个取用区间候选或缺帧冲突
    job["clip_range_needed"] = any(
        len(v.get("candidates", [])) > 1 or v.get("shortfall_src_frames")
        for variants in analysis.get("clip_ranges", {}).values() for v in variants.values()
    )
    job["needs_confirm"] = needs
    job["status"] = "analyzed"
    # 分析重跑后，已有计划可能与新候选不一致：标记过期，页面会提示重新生成
    if job.get("plan"):
        job["plan"]["stale"] = True
        note = "【分析】分析已重跑，计划需重新生成（batch_plan.py）"
        if note not in needs:
            job["needs_confirm"].append(note)
    save_job(root, job)
    return job


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", required=True, type=Path)
    ap.add_argument("--job", action="append", default=[], help="只分析指定 job_id（可重复）")
    ap.add_argument("--force", action="store_true", help="重跑已分析的任务")
    args = ap.parse_args()
    root = args.root.expanduser().resolve()

    jobs = iter_jobs(root)
    if args.job:
        jobs = [j for j in jobs if j["job_id"] in args.job]
    todo = [j for j in jobs if args.force or j.get("status") == "scanned"]
    if not todo:
        print("没有待分析的任务（用 --force 重跑）")
        return 0
    for j in todo:
        print(f"== 分析 {j['job_id']} …", flush=True)
        try:
            analyze_job(root, j)
        except Exception as e:  # 单个任务失败不阻塞其余任务
            j["status"] = "blocked"
            j.setdefault("needs_confirm", []).append(f"分析失败: {type(e).__name__}: {e}")
            save_job(root, j)
            print(f"   失败: {e}", file=sys.stderr)
    q = write_queue(root)
    print(f"队列已更新: {q}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
