#!/usr/bin/env python3
"""批量渲染调度：只执行已批准的 spec，机械步骤可续跑、每步留日志与命令记录。

spec 由 agent 依据分析结果 + 人工确认写入 job.json（见 SKILL.md「spec 契约」）。
未批准（spec.approved != true）的任务一律拒绝执行。

内置配方:
  * splice_plain —— 无贴图的拼接（类型 1/2），参数全部来自 spec；
  * spec.steps   —— 贴图链 / 贴图还原链等需要人工测量参数的步骤，由 agent 写成显式命令；
  * censor       —— palmier-pro 遮挡（圣光 / 精确矩形遮挡 / GIF 贴图 / LaMa 去水印），按 spec.censor 参数化。

用法:
  $VPY batch_render.py --root <root>                 # 渲染所有已批准任务
  $VPY batch_render.py --root <root> --job <slug>
  $VPY batch_render.py --root <root> --dry-run       # 只打印将要执行的命令
"""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
import shlex
import hashlib
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from om_batch_common import (  # noqa: E402
    VPY,
    env_with_ffmpeg,
    is_skipped,
    iter_all_jobs,
    iter_jobs,
    job_dir,
    save_job,
    skip_reason,
    write_queue,
)

from batch_timeline import timeline
from batch_mark_done import sha256

HERE = Path(__file__).resolve().parent
PALMIER_SKILLS = Path("/Users/macbook/Desktop/dev/code/palmier-pro/.agents/skills")

CENSOR_SCRIPTS = {
    "video-holy-light-censor": HERE.parents[1] / "video-holy-light-censor/scripts/blur_censor.py",
    "video-exact-sticker-cover": PALMIER_SKILLS / "video-exact-sticker-cover/scripts/apply_exact_sticker_cover.py",
    "video-overlay-censor": PALMIER_SKILLS / "video-overlay-censor/scripts/apply_overlay.py",
    "video-local-lama-inpaint": PALMIER_SKILLS / "video-local-lama-inpaint/scripts/lama_remove_overlay.py",
}


def fingerprint(job, jdir):
    spec = job["spec"]
    files = {s[1] for s in timeline(job, spec)} | {spec["base"]}
    files.update(spec.get("inputs", []))
    if spec.get("audio_reference"):
        files.add(spec["audio_reference"])
    for entry in spec.get("censor", []):
        track = entry.get("args", {}).get("track_file")
        if track:
            files.add(track)
    ov = spec.get("overlay")
    if isinstance(ov, dict) and ov.get("file"):
        files.add(ov["file"])
    hashes = {name: sha256(jdir / name) for name in files}
    return hashlib.sha256(json.dumps([spec, hashes], sort_keys=True).encode()).hexdigest()


def fingerprint_ok(job, jdir):
    if job.get("render_key") == fingerprint(job, jdir):
        return True
    folder = Path(job.get("folder") or "")
    if not job.get("render_key") or not folder.name.startswith("done-"):
        return False
    old = folder.with_name(folder.name[len("done-"):])
    marked, plain = str(folder), str(old)

    def repl(v):
        if isinstance(v, str):
            if v == marked or v.startswith(marked + "/"):
                return plain + v[len(marked):]
            return v
        if isinstance(v, list):
            return [repl(x) for x in v]
        if isinstance(v, dict):
            return {repl(k): repl(x) for k, x in v.items()}
        return v

    spec = job["spec"]
    files = {s[1] for s in timeline(job, spec)} | {spec["base"]}
    files.update(spec.get("inputs", []))
    if spec.get("audio_reference"):
        files.add(spec["audio_reference"])
    for entry in spec.get("censor", []):
        track = entry.get("args", {}).get("track_file")
        if track:
            files.add(track)
    ov = spec.get("overlay")
    if isinstance(ov, dict) and ov.get("file"):
        files.add(ov["file"])
    hashes = {(repl(name) if isinstance(name, str) and name.startswith(marked + "/") else name):
              sha256(jdir / name) for name in files}
    key = hashlib.sha256(json.dumps([repl(spec), hashes], sort_keys=True).encode()).hexdigest()
    return key == job["render_key"]


def record(job: dict, step: dict) -> None:
    steps = [s for s in job.get("steps", []) if s["id"] != step["id"]]
    steps.append(step)
    job["steps"] = sorted(steps, key=lambda s: s.get("started_at", ""))


def run_step(job: dict, jdir: Path, step_id: str, cmd: list[str], outputs: list[Path],
             dry_run: bool, force: bool, extra_env: dict | None = None) -> bool:
    outputs = [Path(o) for o in outputs]
    previous = next((step for step in job.get("steps", []) if step["id"] == step_id), {})
    paths = [str(o) for o in outputs]
    if any(o.exists() for o in outputs):
        if (not force and previous.get("status") == "done" and previous.get("cmd") == cmd
                and previous.get("fingerprint") == job["render_key"]
                and previous.get("outputs") == paths and all(o.is_file() for o in outputs)
                and previous.get("digests") == [sha256(o) for o in outputs]):
            print(f"   [skip] {step_id}（命令、输入、产物哈希均匹配）")
            return True
        print(f"   [hold] {step_id} 存在未核实或过期产物，请使用新输出名: {paths}")
        return False
    print(f"   [run ] {step_id}: {shlex.join(cmd[:6])} …")
    if dry_run:
        return True
    log = jdir / "logs" / f"{step_id}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    started = time.strftime("%Y-%m-%dT%H:%M:%S")
    env = {**env_with_ffmpeg(), **(extra_env or {})}
    for attempt in range(2):
        p = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=str(jdir))
        if (not p.returncode or attempt or not outputs or any(o.exists() for o in outputs)
                or step_id not in {"compare", "splice_plain", "segments"}
                or "Resource temporarily unavailable" not in p.stderr):
            break
        print(f"   [retry] {step_id} 资源暂不可用，等待后重试一次")
        time.sleep(1)
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(f"\n$ {shlex.join(cmd)}\n[rc={p.returncode}] {started}\n")
        fh.write(p.stdout[-20000:] + "\n" + p.stderr[-20000:] + "\n")
    ok = p.returncode == 0 and all(o.exists() and (o.is_dir() or o.stat().st_size > 0) for o in outputs)
    record(job, {
        "id": step_id,
        "cmd": cmd,
        "attempts": attempt + 1,
        "fingerprint": job["render_key"],
        "digests": [sha256(o) for o in outputs] if ok and all(o.is_file() for o in outputs) else [],
        "env": dict(extra_env or {}),
        "status": "done" if ok else "failed",
        "rc": p.returncode,
        "outputs": [str(o) for o in outputs],
        "log": str(log),
        "started_at": started,
        "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    })
    if not ok:
        print(f"   [FAIL] {step_id} rc={p.returncode}，日志 {log}")
        if p.stderr.strip():
            print("        " + p.stderr.strip().splitlines()[-1][:300])
    return ok


def build_censor_cmd(entry: dict, src: Path, out: Path) -> list[str]:
    skill = entry["skill"]
    script = CENSOR_SCRIPTS.get(skill)
    if script is None or not script.exists():
        raise ValueError(f"未知或缺失的遮挡技能: {skill}（{script}）")
    a = entry.get("args", {})
    cmd = [VPY, str(script), "--input" if skill != "video-local-lama-inpaint" else "--source", str(src)]
    if skill == "video-holy-light-censor":
        from om_batch_common import FFMPEG, FFPROBE
        cmd += ["--output", str(out), "--ffmpeg", FFMPEG, "--ffprobe", FFPROBE]
        for k in ("start", "end", "blur", "core", "smooth", "offset", "band", "search-radius",
                  "track-pad", "zone-width", "zone-height", "reference-frame", "min-area",
                  "hue", "sat", "val", "sigma-min", "sigma-max", "plateau", "milk",
                  "holy-size", "holy-lobes", "sticker-text", "glow", "glow-scale"):
            if k in a:
                cmd += [f"--{k}", str(a[k])]
        for s in a.get("seed", []):
            cmd += ["--seed", str(s)]
        for r in a.get("region", []):
            cmd += ["--region", str(r)]
        for seg in a.get("segment", []):
            cmd += ["--segment", str(seg)]
        if a.get("track_file"):
            cmd += ["--track-file", str(a["track_file"])]
        if a.get("sticker_style"):
            cmd += ["--sticker-style"]
        if a.get("sticker_compact"):
            cmd += ["--sticker-compact"]
        if a.get("sticker_look"):
            cmd += ["--sticker-look", str(a["sticker_look"])]
        if a.get("audio"):
            cmd += ["--audio", str(a["audio"])]
    elif skill == "video-exact-sticker-cover":
        cmd += ["--output", str(out)]
        for r in a.get("rect", []):
            cmd += ["--rect", str(r)]
        for k in ("start", "end", "color", "audio"):
            if k in a:
                cmd += [f"--{k}", str(a[k])]
    elif skill == "video-overlay-censor":
        cmd += ["--output", str(out)]
        if a.get("overlay"):
            cmd += ["--overlay", str(a["overlay"])]
        for k in ("start", "end", "width", "height", "x", "y", "keyframes", "smoothing-sigma", "audio"):
            if k in a:
                cmd += [f"--{k}", str(a[k])]
        if a.get("remove_edge_white"):
            cmd += ["--remove-edge-white"]
    elif skill == "video-local-lama-inpaint":
        cmd += ["--output", str(out)]
        for m in a.get("mask", []):
            cmd += ["--mask", str(m)]
        for k in ("lama-model", "device", "pad", "detail-sigma", "detail-gain", "crf", "preset"):
            if k in a:
                cmd += [f"--{k}", str(a[k])]
    return cmd


def render_job(root: Path, job: dict, dry_run: bool, force: bool) -> bool:
    if dry_run:
        job = deepcopy(job)
    spec = job.get("spec")
    if not spec or spec.get("approved") is not True:
        print(f"== {job['job_id']}: 未批准（spec.approved != true），跳过")
        return False
    jdir = job_dir(root, job["job_id"])
    outdir = jdir / "out"
    if not dry_run:
        outdir.mkdir(parents=True, exist_ok=True)
    if job.get("status") == "delivered":
        print("已交付，改版请逐项合并新计划并使用新文件名")
        return True
    if spec.get("recipe") not in {"steps_only", "splice_plain", "segments"}:
        raise ValueError("未知配方")
    if Path(spec.get("output_name", "final.mp4")).name != spec.get("output_name", "final.mp4"):
        raise ValueError("output_name 只能是文件名")
    job["render_key"] = fingerprint(job, jdir)
    print(f"== {job['job_id']}（类型 {spec.get('task_type')} / {spec.get('variant')}）")
    job["status"] = "rendering"
    for key in ("final", "compare", "review", "visual", "delivered"):
        job.pop(key, None)
    if not dry_run:
        save_job(root, job)

    current: Path | None = None
    ok = True

    # 1) 内置拼接配方
    if spec.get("recipe") == "splice_plain":
        out = outdir / spec.get("output_name", "final.mp4")
        report = outdir / (out.stem + ".report.json")
        cmd = [
            VPY, str(HERE / "splice_plain.py"),
            "--base", spec["base"], "--cut", str(spec["cut_frame"]),
            "--a", spec["front"]["source"], "--a-start", str(spec["front"].get("start", 0)),
            "--b", spec["back"]["source"], "--b-start", str(spec["back"].get("start", 0)),
            "--out", str(out), "--report", str(report),
            "--crf", str(spec.get("crf", 16)), "--preset", spec.get("preset", "slow"),
        ]
        if spec.get("allow_short"):
            cmd += ["--allow-short"]
        if spec.get("a_max_src") is not None:
            cmd += ["--a-max-src", str(spec["a_max_src"])]
        if spec.get("audio_offset") is not None:
            cmd += ["--audio-offset", str(spec["audio_offset"])]
        ov = spec.get("overlay")
        if isinstance(ov, dict) and ov.get("file"):
            ovf = Path(ov["file"])
            if not ovf.is_absolute():
                ovf = jdir / ovf
            cmd += ["--overlay", str(ovf),
                    "--overlay-x", str(ov.get("x", 0)),
                    "--overlay-y", str(ov.get("y", 0)),
                    "--overlay-from", str(ov.get("from", 0))]
            if ov.get("canvas"):
                cmd += ["--overlay-canvas", str(ov["canvas"][0]), str(ov["canvas"][1])]
            if ov.get("to") is not None:
                cmd += ["--overlay-to", str(ov["to"])]
        ok = run_step(job, jdir, "splice_plain", cmd, [out, report], dry_run, force)
        current = out
    elif spec.get("recipe") == "segments":
        current = outdir / spec["output_name"]
        cmd = [VPY, str(HERE / "batch_timeline.py"), "--job-file", str(jdir / "job.json"),
               "--out", str(current)]
        ok = run_step(job, jdir, "segments", cmd, [current], dry_run, force)
    # 2) 显式步骤（贴图链 / 贴图还原链 / 其他）
    for st in spec.get("steps", []):
        if not ok:
            break
        cmd = [str(c) for c in st["cmd"]]
        outs = [Path(o) if Path(o).is_absolute() else (jdir / o) for o in st.get("outputs", [])]
        step_ok = run_step(job, jdir, st["id"], cmd, outs, dry_run, force, st.get("env"))
        ok = ok and step_ok
        if outs and step_ok:
            current = outs[0]
    # 显式指定成片（步骤链的最后一个产物可能是验收报告，不是视频）
    fo = spec.get("final_output")
    if fo:
        current = Path(fo) if Path(fo).is_absolute() else (jdir / fo)

    # 3) 遮挡链（palmier-pro）
    for i, entry in enumerate(spec.get("censor", []), 1):
        if not ok:
            break
        if current is None:
            print("   [FAIL] 遮挡步骤没有上游产物")
            ok = False
            break
        out = outdir / f"{Path(current).stem}_{entry.get('suffix', entry['skill'].replace('video-', ''))}.mp4"
        try:
            cmd = build_censor_cmd(entry, current, out)
        except ValueError as e:
            print(f"   [FAIL] {e}")
            ok = False
            break
        step_ok = run_step(job, jdir, f"censor{i}_{entry['skill']}", cmd, [out], dry_run, force)
        ok = ok and step_ok
        if step_ok:
            current = out

    # 4) 对比视频（左 = 原视频，右 = 成片）——每个任务的固定交付物
    compare_out: Path | None = None
    if ok and current is not None and spec.get("compare", True) and spec.get("base"):
        compare_out = outdir / f"{Path(current).stem}_对比.mp4"
        cmd = [VPY, str(HERE / "batch_compare.py"),
               "--base", str(spec["base"]), "--final", str(current), "--out", str(compare_out)]
        # 成片比基准短或音轨已重定时时，计划用 compare_pair_to=final 让对比视频跟成片走；
        # 不写这个字段就是原来的行为（帧数/音轨跟基准）。
        if spec.get("compare_pair_to") == "final":
            cmd += ["--pair-to", "final"]
        step_ok = run_step(job, jdir, "compare", cmd, [compare_out], dry_run, force)
        ok = ok and step_ok
        if step_ok:
            job["compare"] = str(compare_out)
        else:
            compare_out = None

    if dry_run:
        return ok
    ok = bool(ok and current and current.is_file() and compare_out and compare_out.is_file())
    if ok:
        job["outputs"] = sorted({*(job.get("outputs") or []), str(current)})
        job["final"] = str(current)
        print(f"   [候选] {current}（验收后用 batch_deliver.py 交付）")
    job["status"] = "rendered" if ok else "hold"
    if not ok:
        job.setdefault("needs_confirm", []).append("渲染失败：见 logs/ 与 steps[].status")
    save_job(root, job)
    return ok


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", required=True, type=Path)
    ap.add_argument("--job", action="append", default=[])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true", help="禁用缓存，已有产物仍不得覆盖，请用新文件名")
    args = ap.parse_args()
    root = args.root.expanduser().resolve()

    jobs = iter_jobs(root)
    if args.job:
        all_jobs = {j["job_id"]: j for j in iter_all_jobs(root)}
        for jid in args.job:
            j = all_jobs.get(jid)
            if j is None:
                print(f"!! 未知任务: {jid}", file=sys.stderr)
            elif is_skipped(j):
                print(f"!! {jid} 已跳过（{skip_reason(j)}），不渲染；"
                      f"要恢复先跑 batch_skip.py --root {root} --job {jid} --undo", file=sys.stderr)
        jobs = [j for j in jobs if j["job_id"] in args.job]
    approved = [j for j in jobs if (j.get("spec") or {}).get("approved") is True]
    # 素材文件夹没了（被改名/移走）就绝不渲染：交付会写进不存在的目录
    blocked = []
    for j in approved:
        if j.get("folder_missing") or not Path(j.get("folder", "")).is_dir():
            print(f"!! {j['job_id']}: 素材文件夹不存在（{j.get('folder')}），拒绝渲染。"
                  f"请先确认是否已改名，或用 batch_skip.py 标记跳过。", file=sys.stderr)
            blocked.append(j["job_id"])
    approved = [j for j in approved if j["job_id"] not in blocked]
    if not approved:
        print("没有已批准的任务（需要先写 spec 并把 approved 设为 true）")
        return 1 if blocked or args.job else 0
    results = {}
    for job in approved:
        jid = job["job_id"]
        try:
            results[jid] = render_job(root, job, args.dry_run, args.force)
        except Exception as exc:
            results[jid] = False
            print(f"[hold] {jid}: {exc}", file=sys.stderr)
            if not args.dry_run:
                job["status"] = "hold"
                job.setdefault("needs_confirm", []).append(str(exc))
                save_job(root, job)
    if not args.dry_run:
        write_queue(root)
    bad = [k for k, v in results.items() if not v]
    print(f"完成 {len(results) - len(bad)}/{len(results)}" + (f"，失败: {bad}" if bad else ""))
    return 1 if (bad or blocked) else 0


if __name__ == "__main__":
    raise SystemExit(main())
