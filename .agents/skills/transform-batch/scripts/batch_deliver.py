#!/usr/bin/env python3
"""Release one approved, reviewed pair after visual inspection. Never overwrite."""
from __future__ import annotations

import argparse
import os
import re
from pathlib import Path
import shutil
import tempfile

from batch_mark_done import sha256
from batch_render import fingerprint_ok
from om_batch_common import is_skipped, iter_all_jobs, job_dir, save_job, write_queue


def deliver(root, job, expected, notes, *, cut_notes=None):
    review = job.get("review") or {}
    spec = job["spec"]
    if (is_skipped(job) or job.get("status") not in ("reviewed", "delivered")
            or spec.get("approved") is not True or review.get("pass") is not True):
        raise ValueError("任务未通过批准和机器验收")
    if not notes.strip() or expected != review["sha256"]:
        raise ValueError("目视记录为空或不是本次验收的成片")
    audit = review.get("cut_audit") or {}
    if not audit.get("paired_pages") or not cut_notes or not cut_notes.strip():
        raise ValueError("缺少原片逐帧对照验收或 --cut-notes 卡点复核记录")
    candidates = set(audit["missing_candidates"] + audit["extra_candidates"]
                     + audit["weak_edges"] + audit["undeclared_jumps"])
    recorded = {int(x) for x in re.findall(r"f([0-9]+)", cut_notes)}
    if candidates - recorded:
        raise ValueError(f"请在 --cut-notes 中逐项记录疑点帧 f编号 及判定依据: {sorted(candidates-recorded)}")
    workspace = job_dir(root, job["job_id"])
    if not fingerprint_ok(job, workspace):
        raise ValueError("输入或计划已变更")
    folder = Path(job["folder"])
    if (folder.parent != root or folder.is_symlink() or not folder.is_dir()
            or Path(spec["deliver_to_source"]) != folder):
        raise ValueError("只允许交付到本任务素材目录")
    pairs = [(Path(job["final"]), folder / spec["deliver_name"], expected),
             (Path(job["compare"]), folder / spec["compare_deliver_name"], review["compare_sha256"])]
    if pairs[0][1].name.startswith("对比") or not pairs[1][1].name.startswith("对比"):
        raise ValueError("成片与对比视频命名不合规")
    for src, dest, digest in pairs:
        if (dest.parent != folder or dest.suffix.lower() != ".mp4" or dest.is_symlink()
                or src.is_symlink() or workspace.resolve() not in src.resolve().parents
                or sha256(src) != digest or (dest.exists() and sha256(dest) != digest)):
            raise ValueError(f"路径、内容或同名文件冲突: {dest}")
    with tempfile.TemporaryDirectory(dir=folder, prefix=".delivery-") as tmp:
        staged = []
        for src, dest, digest in pairs:
            if not dest.exists():
                path = Path(tmp) / dest.name
                shutil.copy2(src, path)
                if sha256(path) != digest:
                    raise ValueError("复制后文件校验失败")
                staged.append((path, dest))
        linked = []
        try:
            for path, dest in staged:
                os.link(path, dest)
                linked.append((path, dest))
        except OSError:
            for path, dest in linked:
                if dest.exists() and path.samefile(dest):
                    dest.unlink()
            raise
    job["visual"] = {"sha256": expected, "notes": notes, "cut_notes": cut_notes,
                     "original_cuts_checked": True, "blue_returns_checked": True,
                     "post_looks": spec["post_looks"],
                     "no_closeups": True, "seams_and_overlays_checked": True}
    job["status"] = "delivered"
    job["delivered"] = [str(dest) for _, dest, _ in pairs]
    save_job(root, job)
    write_queue(root)
    try:
        from helm_register import register_artifact
        delivered_main = job["delivered"][0]
        reg = register_artifact(
            delivered_main, task_id=job["job_id"], project=str(root),
            external={"batch_root": str(root), "job_id": job["job_id"], "delivery": Path(delivered_main).name},
            note="transform-batch delivered",
        )
        if reg and reg.get("artifact"):
            job["helm_artifact"] = {"id": reg["artifact"].get("id"), "version": reg["artifact"].get("current_version"), "channel": "deliver"}
            save_job(root, job)
    except Exception:
        pass
    return job["delivered"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--job", required=True)
    parser.add_argument("--visual-sha256", required=True, help="已逐帧目视复核的成片哈希")
    parser.add_argument("--notes", required=True, help="记录全片蓝发回切、无大头、接缝、贴图和对比片检查")
    parser.add_argument("--cut-notes", required=True,
                        help="逐帧对照原片，确认闪切完整、回切蓝发。逐项注明疑点帧如 f193 及核实依据")
    parser.add_argument("--visual-pass", required=True, action="store_true",
                        help="已目视确认以上项目全部通过")
    args = parser.parse_args()
    root = args.root.resolve()
    job = next((j for j in iter_all_jobs(root) if j["job_id"] == args.job), None)
    if not job:
        parser.error("未找到任务")
    try:
        for path in deliver(root, job, args.visual_sha256, args.notes, cut_notes=args.cut_notes):
            print(path)
    except (ValueError, KeyError, OSError) as e:
        parser.error(str(e))


if __name__ == "__main__":
    main()
