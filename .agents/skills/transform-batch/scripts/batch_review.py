#!/usr/bin/env python3
"""批量验收：机器可证伪的项 + 每个任务一张验收卡 + done- 改名候选（只列不改）。

检查项（能出数字的都用数字，不靠"看着还行"）：
  * 解码无错误；帧数 / FPS / 分辨率 / 视频流 start_time 与基准一致；
  * 音轨解码 MD5 与原片或明确指定的参考音轨一致；
  * 依据计划逐帧核对来源，排除声明的遮挡区域，输出全帧图版；
  * 验收卡：首帧 / C-1 / C / C+1 / 中段 / 末帧 拼图，供人批量过目。
本脚本只出验收卡；上传回读后用 batch_mark_done.py 标记文件夹。

用法:
  $VPY batch_review.py --root <root>
  $VPY batch_review.py --root <root> --job <slug>
"""
from __future__ import annotations

import argparse
import json
import shutil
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
from batch_mark_done import sha256
from batch_audit import audit, verify_sticker
from batch_render import fingerprint_ok
from batch_analyze import grab_frames, sheet  # noqa: E402
from batch_timeline import timeline  # noqa: E402


def decode_errors(path: str) -> str:
    p = subprocess.run([FFMPEG, "-v", "error", "-xerror", "-i", path, "-f", "null", "-"],
                       capture_output=True, text=True, env=env_with_ffmpeg())
    return (p.stderr or "").strip()[-500:] or (f"rc={p.returncode}" if p.returncode else "")


def av_gap(info):
    a, v = info.get("audio"), info.get("video")
    if not a or not v:
        return 0.0
    return a["start_time"] + a["duration"] - v["start_time"] - v["duration"]


def pcm_mono(path: str, sr: int = 44100) -> np.ndarray:
    raw = subprocess.check_output(
        [FFMPEG, "-v", "error", "-i", path, "-map", "0:a:0", "-ac", "1", "-ar", str(sr),
         "-f", "s16le", "-"], env=env_with_ffmpeg())
    return np.frombuffer(raw, np.int16).astype(np.float32)


def trimmed_audio_check(base_path: str, final_path: str, offset: float, sr: int = 44100):
    """成片音轨应等于原片音轨从 offset 秒起的尾部（重编码 AAC 一次，内容对齐）。"""
    from scipy.signal import correlate
    base = pcm_mono(base_path, sr)
    fin = pcm_mono(final_path, sr)
    exp = base[int(round(offset * sr)):]
    n = min(len(exp), len(fin))
    if n < sr:
        return False, f"可比较音频过短（{n} 样本）"
    x, y = fin[:n], exp[:n]
    cc = correlate(x - x.mean(), y - y.mean(), mode="full", method="fft")
    lag = int(np.argmax(cc)) - (n - 1)
    xa, ya = (x[lag:], y[:n - lag]) if lag >= 0 else (x[:n + lag], y[-lag:])
    denom = float(np.linalg.norm(xa) * np.linalg.norm(ya))
    corr = float(np.dot(xa, ya) / denom) if denom else 0.0
    lag_ms = lag / sr * 1000
    dur_diff = len(fin) / sr - len(exp) / sr
    ok = corr >= 0.97 and abs(lag_ms) <= 2.0 and abs(dur_diff) <= 0.1
    detail = (f"与 base 自 {offset:.4f}s 起对齐：相关 {corr:.4f}，位移 {lag_ms:+.2f}ms，"
              f"时长差 {dur_diff:+.3f}s（AAC 重编码一次）")
    return ok, detail


def review_job(root: Path, job: dict) -> dict:
    jdir = job_dir(root, job["job_id"])
    final = job.get("final")
    spec = job.get("spec") or {}
    res = {"job_id": job["job_id"], "final": final, "checks": [], "notes": [], "pass": False}
    if job.get("status") not in ("rendered", "delivered", "reviewed", "hold") or not spec.get("approved"):
        raise ValueError("未批准或未完成渲染")
    if not final or not Path(final).exists():
        res["notes"].append("没有可验收的成片（job.final 缺失或文件不存在）")
        raise ValueError(res["notes"][0])

    fin = probe(final, count_frames=True)
    fv, fa = fin.get("video") or {}, fin.get("audio") or {}
    base_path = spec.get("base")
    base = probe(base_path, count_frames=True) if base_path else None
    bv = (base or {}).get("video") or {}

    def check(name: str, ok: bool, detail: str):
        res["checks"].append({"name": name, "ok": bool(ok), "detail": detail})

    err = decode_errors(final)
    check("解码无错误", err == "", err or "无错误")

    expected_frames = sum(len(s[2]) for s in timeline(job, spec))
    if bv:
        check("帧数与计划一致", fv.get("frames") == expected_frames,
              f"成片 {fv.get('frames')} / 计划 {expected_frames}（基准 {bv.get('frames')}）")
        check("FPS 与基准一致", abs((fv.get("fps") or 0) - (bv.get("fps") or 0)) < 0.01,
              f"成片 {fv.get('fps')} / 基准 {bv.get('fps')}")
        want_size = [int(x) for x in (spec.get("output_size") or [bv.get("width"), bv.get("height")])]
        check("分辨率符合计划",
              [fv.get("width"), fv.get("height")] == want_size,
              f"成片 {fv.get('width')}x{fv.get('height')} / 计划 {want_size[0]}x{want_size[1]}"
              f"（基准 {bv.get('width')}x{bv.get('height')}）")
        check("视频流 start_time 与基准一致",
              abs((fv.get("start_time") or 0) - (bv.get("start_time") or 0)) < 0.005,
              f"成片 {fv.get('start_time')} / 基准 {bv.get('start_time')}")

    if not bv or not fv:
        raise ValueError("缺少原片或成片画面")
    if fa and not base.get("audio"):
        raise ValueError("原片无音轨但成片新增了音轨")
    check("输入与渲染计划未变", fingerprint_ok(job, jdir), "核对计划及源文件哈希")
    audio_offset = spec.get("audio_offset")
    mf = audio_md5(final)
    if not fa and not base.get("audio"):
        check("原片无音轨且成片无音轨", mf is None, "基准与成片均无音轨，与原片保持一致")
    elif audio_offset is None:
        reference = spec.get("audio_reference") or base_path
        mb = audio_md5(reference)
        check("音轨解码 MD5", bool(mb and mb == mf), f"基准 {mb} / 成片 {mf}")
        ref_info = base if reference == base_path else probe(reference)
        gap = av_gap(fin) - av_gap(dict(video=bv, audio=ref_info["audio"]))
        check("未新增音画末端偏差", abs(gap) <= .05, f"{gap:.6f}s")
    else:
        check("音轨按偏移对齐原片", *trimmed_audio_check(base_path, final, audio_offset))
        gap = av_gap(fin) - av_gap(base)
        check("未新增音画末端偏差", abs(gap) <= .05, f"{gap:.6f}s")
        back_start = (spec.get("back") or {}).get("start")
        if isinstance(back_start, int):
            t_out = fv["start_time"] + spec["cut_frame"] / fv["fps"] - fa["start_time"]
            t_base = bv["start_time"] + back_start / bv["fps"] - base["audio"]["start_time"]
            diff = t_out + audio_offset - t_base
            check("变装点音画对齐", abs(diff) <= .02, f"偏差 {diff * 1000:+.2f}ms")
    compare = job["compare"]
    pair = probe(compare, count_frames=True)
    pv = pair["video"]
    err = decode_errors(compare)
    check("对比视频完整解码", not err and pv["frames"] == fv["frames"]
          and abs(pv["fps"] - fv["fps"]) < .01
          and abs(pv["start_time"] - fv["start_time"]) < .005
          and abs(av_gap(pair) - av_gap(fin)) <= .05 and audio_md5(compare) == mf,
          err or f"对比 {pv['frames']} 帧")
    stats = audit(job, fv, jdir / "qa")
    res["timeline"] = stats
    check("逐帧来源（排除已声明区域）", not stats["suspect"],
          f"最大通道平均差 {max(stats['mad'])}，异常帧 {stats['suspect'][:20]}")
    res["notes"].append(
        f"逐帧对照 paired 图版（左原片右成片），原片强跳变在成片中未检出 {stats['missing_candidates']}，"
        f"原片未列入造型边界 {stats['undeclared_jumps']}，新增跳变 {stats['extra_candidates']}，声明边界弱变化 {stats['weak_edges']}。逐项核实后才能交付。")
    ov = spec.get("overlay")
    if isinstance(ov, dict) and ov.get("file"):
        o = stats.get("overlay") or {}
        want = [int(ov.get("from", 0)), int(ov.get("to", fv["frames"]))]
        check("贴图叠加时段", o.get("range") == want and o.get("frames") == want[1] - want[0]
              and o.get("min_mad") is not None and o["min_mad"] > 10,
              f"输出帧 {want[0]}..{want[1]-1} 贴图区最小平均差 {o.get('min_mad')}，叠加 {o.get('frames')} 帧")
    if spec.get("variant") == "restore" and not spec.get("restore"):
        raise ValueError("贴图任务缺少 restore")
    for item in spec.get("restore") or []:
        check("贴图还原 --ref", *verify_sticker(item, spec, job, jdir, fv["frames"]))
    res["sha256"], res["compare_sha256"] = sha256(Path(final)), sha256(Path(compare))
    res["notes"].append(f"目视核查候选：大脸 {stats['close_candidates'][:20]}，跳变 {stats['jumps'][:20]}")
    if stats.get("face_free_alert"):
        res["notes"].append(
            "【需人复核】声明为原片不露脸的区间里检出人脸候选"
            f"（Haar 易误报，须逐帧看图确认）：{stats['face_free_alert']}")

    # 验收卡
    n = fv.get("frames") or 0
    C = spec.get("cut_frame")
    if n:
        idxs = [0, n // 2, n - 1]
        if isinstance(C, int) and 0 < C < n:
            idxs = [0, max(0, C - 1), C, min(n - 1, C + 1), n // 2, n - 1]
        for point in sorted(set(stats["cuts"] + stats["look_edges"] + stats["missing_candidates"]
                                + stats["extra_candidates"] + stats["undeclared_jumps"] + [(n+1)//2])):
            idxs.extend(i for i in (point-1, point, point+1) if 0 <= i < n)
        got = grab_frames(final, sorted(set(idxs)), jdir / "qa" / "tmp", "review", scale_h=480)
        check("验收卡完整", len(got) == len(set(idxs)), f"{len(got)} 帧")
        imgs = []
        for i, p in zip(sorted(set(idxs)), got):
            im = cv2.imread(str(p))
            if im is not None:
                imgs.append((i, im))
        card = sheet(imgs, jdir / "qa" / "review_card.jpg", cols=6)
        res["review_card"] = str(card)
        # 保留 qa/tmp 缩略帧作为复核证据：受管环境的批量删除闸门会拦截大批量 unlink/rmtree。

    # 身份泄漏 / 黑条 / 贴图等需要人眼或专项脚本的项，这里只标注未覆盖
    res["notes"].append("身份泄漏帧数、黑条残余、贴图稳定性未在本脚本内判定：需看验收卡与专项 verify 脚本输出")

    res["pass"] = all(c["ok"] for c in res["checks"]) and bool(res["checks"])
    res["reviewed_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    (jdir / "review.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    job["review"] = {k: res[k] for k in ("pass", "sha256", "compare_sha256", "reviewed_at")}
    job["review"]["cut_audit"] = {k: stats[k] for k in (
        "frames", "look_edges", "undeclared_jumps", "missing_candidates", "extra_candidates", "weak_edges", "paired_pages")}
    job["review"]["card"] = res.get("review_card")
    if not res["pass"]:
        job["status"] = "hold"
    elif job.get("status") != "delivered":
        job["status"] = "reviewed"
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
        return 1

    results = []
    for job in todo:
        try:
            results.append(review_job(root, job))
        except Exception as exc:
            job["status"] = "hold"
            job["review"] = {"pass": False, "error": str(exc)}
            save_job(root, job)
            results.append({"job_id": job["job_id"], "checks": [], "notes": [str(exc)], "pass": False})
            print(f"[hold] {job['job_id']}: {exc}", file=sys.stderr)
    # 单项复核也保留其他任务的验收行。
    rows = {r["job_id"]: r for r in results}
    if args.job:
        for job in iter_jobs(root):
            jid = job["job_id"]
            report = job_dir(root, jid) / "review.json"
            if jid not in rows and job.get("review") and report.is_file():
                old = json.loads(report.read_text(encoding="utf-8"))
                if old.get("sha256") == job["review"].get("sha256"):
                    rows[jid] = old
    by_id = {j["job_id"]: j for j in iter_jobs(root)}
    lines = ["# 批量验收", "", f"生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}", "",
             "| 任务 | 机器检查 | 验收卡 | 备注 |", "|---|---|---|---|"]
    rename = []
    for r in rows.values():
        ok = sum(1 for c in r["checks"] if c["ok"])
        bad = [c["name"] for c in r["checks"] if not c["ok"]]
        lines.append(
            f"| {r['job_id']} | {ok}/{len(r['checks'])}"
            + (f"（失败: {'、'.join(bad)}）" if bad else "")
            + f" | {r.get('review_card', '—')} | {'；'.join(r['notes']) or '—'} |"
        )
        job = by_id[r["job_id"]]
        folder = Path(job["folder"])
        if r["pass"] and job.get("status") == "delivered" and not folder.name.startswith("done-"):
            rename.append(f"{folder}  →  done-{folder.name}")
    lines += ["", "## 待收尾候选（上传并回读核验后标记 done-）", ""]
    lines += [f"- {x}" for x in rename] or ["- 无"]
    (root / "_batch" / "review.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    write_queue(root)
    print(f"验收 {len(results)} 个任务，通过 {sum(1 for r in results if r['pass'])} 个")
    print(f"报告: {root / '_batch' / 'review.md'}")
    return int(any(not r["pass"] for r in results))


if __name__ == "__main__":
    raise SystemExit(main())
