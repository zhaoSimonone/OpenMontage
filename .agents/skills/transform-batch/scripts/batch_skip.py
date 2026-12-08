#!/usr/bin/env python3
"""把任务标记为「跳过」或恢复：跳过的不参与分析 / 计划 / 渲染 / 验收。

典型场景：某个任务已经在别的会话剪完了、或者素材文件夹被改名/移走。
跳过是**人工决定**，所以留痕（原因 + 时间 + 操作者），并且随时可以 --undo 恢复。
跳过的任务在审批页显示为「已跳过」，在 queue.md / plan.md / approve.md 里单独列出，
不会被静默删掉。

用法:
  $VPY batch_skip.py --root <root> --job <slug> --reason "已在其他会话剪完"
  $VPY batch_skip.py --root <root> --job <slug> --undo
  $VPY batch_skip.py --root <root> --list
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from om_batch_common import (  # noqa: E402
    batch_dir, is_skipped, iter_all_jobs, load_job, save_job, skip_reason, write_queue,
)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", required=True, type=Path)
    ap.add_argument("--job", action="append", default=[], help="任务 job_id（可重复）")
    ap.add_argument("--reason", default="", help="跳过原因（必填，除非 --undo / --list）")
    ap.add_argument("--by", default="user", help="操作者标记，默认 user")
    ap.add_argument("--undo", action="store_true", help="恢复被跳过的任务")
    ap.add_argument("--list", action="store_true", help="列出当前已跳过的任务")
    args = ap.parse_args()
    root = args.root.expanduser().resolve()
    if not batch_dir(root).is_dir():
        print(f"没有 _batch 目录: {root}", file=sys.stderr)
        return 2

    if args.list:
        jobs = [j for j in iter_all_jobs(root) if is_skipped(j)]
        if not jobs:
            print("当前没有已跳过的任务")
        for j in jobs:
            print(f"- {j['job_id']}: {skip_reason(j)}")
        return 0

    if not args.job:
        print("需要 --job <slug>（或 --list）", file=sys.stderr)
        return 2
    if not args.undo and not args.reason.strip():
        print("跳过必须写 --reason（留痕用，避免以后不知道为什么少了一个任务）", file=sys.stderr)
        return 2

    rc = 0
    for jid in args.job:
        try:
            job = load_job(root, jid)
        except (OSError, ValueError):
            print(f"!! 未知任务: {jid}", file=sys.stderr)
            rc = 1
            continue
        if args.undo:
            if not is_skipped(job):
                print(f"-- {jid}: 本来就没跳过")
                continue
            job.pop("skip", None)
            save_job(root, job)
            print(f"ok {jid}: 已恢复，重新进入队列")
            continue
        if is_skipped(job):
            print(f"-- {jid}: 已经跳过（{skip_reason(job)}）")
            continue
        job["skip"] = {
            "reason": args.reason.strip(),
            "by": args.by,
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        # 跳过的任务不允许留着「已批准」状态，否则以后 --undo 会突然可渲染
        spec = job.get("spec") or {}
        if spec.get("approved"):
            spec["approved"] = False
            job["spec"] = spec
        job["plan_approved"] = False
        save_job(root, job)
        print(f"ok {jid}: 已跳过（{job['skip']['reason']}）")

    write_queue(root)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
