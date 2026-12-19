#!/usr/bin/env python3
"""重做（重新生成 / redo）前的清理与任务单生成：归档旧提交记录 / 旧评分 / 旧 QC / 旧成片。

背景（1219 批踩坑）：
  - run_batch.py 发现 <results-dir>/<id>.json 已存在会打印 `skip <id>: already submitted` 直接结束；
  - collect_outputs.py 发现任务目录已有 video-<id>-output.mp4（>100KB）不会覆盖下载（新片下不来）；
  - watchdog.py 仅在 <qc-dir>/<id>/metrics.json 不存在时才重跑 QC；
  - 因此重做前必须把旧 json / qc 目录 / 旧成片一起归档，再生成只含待重做 id 的 tasks json。

用法:
  python3 prep_redo.py --tasks /tmp/tasks_1219.json --ids 17 19 --tag redo5 \
      --out /tmp/tasks_1219_redo5.json [--rename-old] [--dry-run]

默认目录：
  --results-dir /tmp/submit_results  --qc-results-dir /tmp/qc_results  --qc-dir /tmp/qc
归档位置（自动推导）：
  <results-dir>_archive/<tag>_<id>/{<id>.json, qc_<id>.json}
  <qc-dir>_archive/<id>_<tag>/
  <results-dir>_archive/videos/video-<id>-output-<tag>.mp4

--rename-old：把旧成片节点改名为「旧版<ID>-<tag>-废弃」（只改元数据不触发生成；需 DREAMINA_PROJECT_ID）。
"""
import argparse
import json
import os
import subprocess
import sys

CLI = os.environ.get("DREAMINA_CLI", "/Users/macbook/.local/bin/dreamina-canvas")
PID = os.environ.get("DREAMINA_PROJECT_ID", "")


def _mv(src, dst, dry):
    if not os.path.exists(src):
        return False
    print(f"  archive {'(dry) ' if dry else ''}{src} -> {dst}")
    if dry:
        return True
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    os.replace(src, dst)
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", required=True, help="原 tasks json（含 root 与全部任务）")
    ap.add_argument("--ids", nargs="+", required=True, help="要重做的任务 id（如 17 19）")
    ap.add_argument("--tag", required=True, help="本轮标记，如 redo4（用于归档目录/文件名/旧节点标题）")
    ap.add_argument("--results-dir", default="/tmp/submit_results")
    ap.add_argument("--qc-results-dir", default="/tmp/qc_results")
    ap.add_argument("--qc-dir", default="/tmp/qc")
    ap.add_argument("--out", required=True, help="生成的待重做 tasks json 路径")
    ap.add_argument("--rename-old", action="store_true", help="旧节点改名为 旧版<ID>-<tag>-废弃")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    d = json.load(open(a.tasks, encoding="utf-8"))
    root = d["root"]
    byid = {t["id"]: t for t in d["tasks"]}
    missing = [i for i in a.ids if i not in byid]
    if missing:
        raise SystemExit(f"tasks json 中没有这些 id: {missing}")

    parent = os.path.dirname(os.path.abspath(a.results_dir))
    arch_root = os.path.join(parent, os.path.basename(a.results_dir.rstrip("/")) + "_archive")
    qc_parent = os.path.dirname(os.path.abspath(a.qc_dir))
    qc_arch_root = os.path.join(qc_parent, os.path.basename(a.qc_dir.rstrip("/")) + "_archive")
    video_arch = os.path.join(arch_root, "videos")

    sel = []
    for tid in a.ids:
        t = dict(byid[tid])
        t["status"] = "pending"   # run_batch 会跳过 status=done 的任务，重做必须置回 pending
        sel.append(t)
        tdir = os.path.join(root, t["rel_dir"])
        sub_arch = os.path.join(arch_root, f"{a.tag}_{tid}")
        print(f"[{tid}] {t['rel_dir']}")
        sub_json = os.path.join(a.results_dir, tid + ".json")
        old = {}
        if os.path.exists(sub_json):
            try:
                old = json.load(open(sub_json, encoding="utf-8"))
            except Exception:
                old = {}
        old_nid = old.get("nodeId")
        _mv(sub_json, os.path.join(sub_arch, tid + ".json"), a.dry_run)
        _mv(os.path.join(a.qc_results_dir, tid + ".json"), os.path.join(sub_arch, f"qc_{tid}.json"), a.dry_run)
        _mv(os.path.join(a.qc_dir, tid), os.path.join(qc_arch_root, f"{tid}_{a.tag}"), a.dry_run)
        _mv(os.path.join(tdir, f"video-{tid}-output.mp4"),
            os.path.join(video_arch, f"video-{tid}-output-{a.tag}.mp4"), a.dry_run)
        if a.rename_old and old_nid:
            new_title = f"旧版{tid}-{a.tag}-废弃"
            print(f"  rename node {old_nid} -> {new_title!r}")
            if not a.dry_run:
                if not PID:
                    print("  warn: 未设置 DREAMINA_PROJECT_ID，跳过改名")
                else:
                    r = subprocess.run([CLI, "node", "edit", "video", "--node-id", old_nid,
                                        "--project-id", PID, "--title", new_title, "--format", "json"],
                                       capture_output=True, text=True)
                    print(f"  rename rc={r.returncode}")
        elif a.rename_old:
            print("  no old nodeId in submit json, skip rename")

    out = dict(d)
    out["tasks"] = sel
    out["count"] = len(sel)
    print(f"write {a.out} ids={a.ids}")
    if not a.dry_run:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
    print("next: nohup python3 scripts/run_batch.py --tasks %s --results-dir %s --log-dir <logdir> "
          "> <logdir>/run_batch_%s.log 2>&1 &" % (a.out, a.results_dir, a.tag))


if __name__ == "__main__":
    main()
