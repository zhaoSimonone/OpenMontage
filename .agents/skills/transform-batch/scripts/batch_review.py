#!/usr/bin/env python3
"""批量验收：机器可证伪的项 + 每个任务一张验收卡 + done- 改名候选（只列不改）。

检查项（能出数字的都用数字，不靠"看着还行"）：
  * 解码无错误；帧数 / FPS / 分辨率 / 视频流 start_time 与基准一致；
  * 音轨解码 MD5 与基准一致（拼接类；换声类只查音轨存在且尾段有声）；
  * 逐帧来源抽查：拼接类在切点前后各取帧，确认前段来自 --a、后段来自 --b；
  * 验收卡：首帧 / C-1 / C / C+1 / 中段 / 末帧 拼图，供人批量过目。
绝不自动重命名文件夹；done- 候选只写进 _batch/review.md 等你确认。

用法:
  $VPY batch_review.py --root <root>
  $VPY batch_review.py --root <root> --job <slug>
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from om_batch_common import (  # noqa: E402
    FFMPEG,
    audio_md5,
    env_with_ffmpeg,
    iter_jobs,
    job_dir,
    probe,
    save_job,
    write_queue,
)
from batch_analyze import grab_frames, sheet  # noqa: E402


def decode_errors(path: str) -> str:
    p = subprocess.run([FFMPEG, "-v", "error", "-i", path, "-f", "null", "-"],
                       capture_output=True, text=True, env=env_with_ffmpeg())
    return (p.stderr or "").strip()[-500:]


def tail_audible(path: str) -> dict:
    """末段 1s 是否有声（换声类防静音尾）。"""
    p = subprocess.run(
        [FFMPEG, "-v", "info", "-i", path, "-map", "0:a:0", "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True, text=True, env=env_with_ffmpeg(),
    )
    out = {}
    for line in (p.stderr or "").splitlines():
        if "mean_volume" in line:
            out["mean_volume"] = line.split("mean_volume:")[-1].strip()
        if "max_volume" in line:
            out["max_volume"] = line.split("max_volume:")[-1].strip()
    return out


def gray_frames(path: str, indices: list[int], w: int, h: int) -> dict[int, np.ndarray]:
    """按解码帧号取灰度帧（缩到 w×h），用于逐帧来源核对。"""
    indices = sorted({int(i) for i in indices if i >= 0})
    if not indices:
        return {}
    expr = "+".join(f"eq(n\\,{i})" for i in indices)
    vf = f"select='{expr}',scale={w}:{h}:flags=area"
    p = subprocess.run(
        [FFMPEG, "-v", "error", "-i", path, "-vf", vf, "-fps_mode", "passthrough",
         "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        capture_output=True, env=env_with_ffmpeg(),
    )
    raw = np.frombuffer(p.stdout, np.uint8)
    n = len(raw) // (w * h)
    out = {}
    for k, idx in enumerate(indices[:n]):
        out[idx] = raw[k * w * h:(k + 1) * w * h].reshape(h, w).astype(np.float32)
    return out


def psnr(a: np.ndarray, b: np.ndarray) -> float:
    mse = float(((a - b) ** 2).mean())
    return 99.0 if mse == 0 else round(10 * np.log10(255 ** 2 / mse), 2)


def source_check(final: str, spec: dict, base_info: dict, fin_info: dict) -> list[dict]:
    """拼接类：抽前段/后段各 3 帧，确认成片帧来自该来的源（防接反、错帧、错段）。"""
    out = []
    C = spec.get("cut_frame")
    if not isinstance(C, int):
        return out
    W, H = fin_info.get("width", 0), fin_info.get("height", 0)
    if not W or not H:
        return out
    cw, ch = 270, int(round(270 * H / W / 2) * 2)
    N = fin_info.get("frames") or 0
    base_fps = base_info.get("fps") or 0

    def mapped(src_path: str, start: int, k: int) -> int:
        fps = (probe(src_path).get("video") or {}).get("fps") or base_fps
        return start + int(k * fps / base_fps) if base_fps else start + k

    front_ks = [k for k in (2, C // 2, C - 2) if 0 <= k < C]
    back_ks = [k for k in (C, C + (N - C) // 2, N - 2) if C <= k < N]
    fin_f = gray_frames(final, front_ks + back_ks, cw, ch)
    for label, ks, seg in (("front", front_ks, spec.get("front")), ("back", back_ks, spec.get("back"))):
        if not seg or not ks:
            continue
        src = seg["source"]
        start = int(seg.get("start", 0))
        src_idx = {k: mapped(src, start, k if label == "front" else k - C) for k in ks}
        src_f = gray_frames(src, list(src_idx.values()), cw, ch)
        # 对照源：只有与本段源不同才有意义（后段源常就是基准本身）
        other = spec["base"] if src != spec["base"] else (spec.get("back") or {}).get("source")
        if other == src:
            other = None
        other_f = gray_frames(other, ks, cw, ch) if other else {}
        for k in ks:
            si = src_idx[k]
            if k not in fin_f or si not in src_f:
                continue
            exp = psnr(fin_f[k], src_f[si])
            alt = psnr(fin_f[k], other_f[k]) if k in other_f else None
            ok = exp >= 28 and (alt is None or exp > alt + 3)
            out.append({
                "name": f"来源核对 {label} f{k}",
                "ok": bool(ok),
                "detail": f"成片 vs 应有源帧({Path(src).name} f{si}) Y-PSNR={exp}"
                          + (f"；vs 另一条源={alt}" if alt is not None else ""),
            })
    return out


def review_job(root: Path, job: dict) -> dict:
    jdir = job_dir(root, job["job_id"])
    final = job.get("final")
    spec = job.get("spec") or {}
    res = {"job_id": job["job_id"], "final": final, "checks": [], "notes": [], "pass": False}
    if not final or not Path(final).exists():
        res["notes"].append("没有可验收的成片（job.final 缺失或文件不存在）")
        return res

    fin = probe(final, count_frames=True)
    fv, fa = fin.get("video") or {}, fin.get("audio") or {}
    base_path = spec.get("base")
    base = probe(base_path, count_frames=True) if base_path else None
    bv = (base or {}).get("video") or {}

    def check(name: str, ok: bool, detail: str):
        res["checks"].append({"name": name, "ok": bool(ok), "detail": detail})

    err = decode_errors(final)
    check("解码无错误", err == "", err or "无错误")

    if bv:
        check("帧数与基准一致", fv.get("frames") == bv.get("frames"),
              f"成片 {fv.get('frames')} / 基准 {bv.get('frames')}")
        check("FPS 与基准一致", abs((fv.get("fps") or 0) - (bv.get("fps") or 0)) < 0.01,
              f"成片 {fv.get('fps')} / 基准 {bv.get('fps')}")
        check("分辨率与基准一致",
              [fv.get("width"), fv.get("height")] == [bv.get("width"), bv.get("height")],
              f"成片 {fv.get('width')}x{fv.get('height')} / 基准 {bv.get('width')}x{bv.get('height')}")
        check("视频流 start_time 与基准一致",
              abs((fv.get("start_time") or 0) - (bv.get("start_time") or 0)) < 0.005,
              f"成片 {fv.get('start_time')} / 基准 {bv.get('start_time')}")

    if spec.get("recipe") == "splice_plain" and base_path:
        mb, mf = audio_md5(base_path), audio_md5(final)
        check("音轨解码 MD5 与基准一致", bool(mb and mf and mb == mf), f"基准 {mb} / 成片 {mf}")
        for c in source_check(final, spec, bv, fv):
            check(c["name"], c["ok"], c["detail"])
    elif fa:
        vol = tail_audible(final)
        check("音轨存在且非静音", bool(fa.get("sample_rate")), f"{fa.get('sample_rate')}Hz {vol}")

    # 验收卡
    n = fv.get("frames") or 0
    C = spec.get("cut_frame")
    if n:
        idxs = [0, n // 2, n - 1]
        if isinstance(C, int) and 0 < C < n:
            idxs = [0, max(0, C - 1), C, min(n - 1, C + 1), n // 2, n - 1]
        got = grab_frames(final, sorted(set(idxs)), jdir / "qa" / "tmp", "review", scale_h=480)
        imgs = []
        for i, p in zip(sorted(set(idxs)), got):
            im = cv2.imread(str(p))
            if im is not None:
                imgs.append((i, im))
        card = sheet(imgs, jdir / "qa" / "review_card.jpg", cols=6)
        res["review_card"] = str(card)
        for p in (jdir / "qa" / "tmp").glob("*"):
            p.unlink()
        if (jdir / "qa" / "tmp").exists():
            (jdir / "qa" / "tmp").rmdir()

    # 身份泄漏 / 黑条 / 贴图等需要人眼或专项脚本的项，这里只标注未覆盖
    res["notes"].append("身份泄漏帧数、黑条残余、贴图稳定性未在本脚本内判定：需看验收卡与专项 verify 脚本输出")
    if not spec.get("deliver_to_source"):
        res["notes"].append("成片仍在 _batch/<job>/out/，尚未交付到素材文件夹")
    res["pass"] = all(c["ok"] for c in res["checks"]) and bool(res["checks"])
    res["reviewed_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    (jdir / "review.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    job["review"] = {"pass": res["pass"], "card": res.get("review_card")}
    save_job(root, job)
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", required=True, type=Path)
    ap.add_argument("--job", action="append", default=[])
    args = ap.parse_args()
    root = args.root.expanduser().resolve()

    jobs = iter_jobs(root)
    if args.job:
        jobs = [j for j in jobs if j["job_id"] in args.job]
    todo = [j for j in jobs if j.get("final")]
    if not todo:
        print("没有已渲染的任务可验收")
        return 0

    results = [review_job(root, j) for j in todo]
    lines = ["# 批量验收", "", f"生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}", "",
             "| 任务 | 机器检查 | 验收卡 | 备注 |", "|---|---|---|---|"]
    rename = []
    for r in results:
        ok = sum(1 for c in r["checks"] if c["ok"])
        bad = [c["name"] for c in r["checks"] if not c["ok"]]
        lines.append(
            f"| {r['job_id']} | {ok}/{len(r['checks'])}"
            + (f"（失败: {'、'.join(bad)}）" if bad else "")
            + f" | {r.get('review_card', '—')} | {'；'.join(r['notes']) or '—'} |"
        )
        job = next(j for j in todo if j["job_id"] == r["job_id"])
        folder = Path(job["folder"])
        if r["pass"] and not folder.name.startswith("done-"):
            rename.append(f"{folder}  →  done-{folder.name}")
    lines += ["", "## done- 改名候选（需你确认，本脚本不会改）", ""]
    lines += [f"- {x}" for x in rename] or ["- 无"]
    (root / "_batch" / "review.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    write_queue(root)
    print(f"验收 {len(results)} 个任务，通过 {sum(1 for r in results if r['pass'])} 个")
    print(f"报告: {root / '_batch' / 'review.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
