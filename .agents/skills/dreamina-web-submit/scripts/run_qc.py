#!/usr/bin/env python3
"""对已有成片的任务批量运行 qc_video.py 生成指标与对比图。

用法: python3 run_qc.py --tasks /tmp/tasks.json [--qc-dir /tmp/qc] [--only 10 12 ...]
       [--skip-existing]
"""
import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", default="/tmp/tasks.json")
    ap.add_argument("--qc-dir", default="/tmp/qc")
    ap.add_argument("--only", nargs="*", default=None)
    ap.add_argument("--skip-existing", action="store_true")
    a = ap.parse_args()
    d = json.load(open(a.tasks))
    root = d["root"]
    for t in d["tasks"]:
        tid = t["id"]
        if a.only and tid not in a.only:
            continue
        tdir = os.path.join(root, t["rel_dir"])
        out = os.path.join(tdir, f"video-{tid}-output.mp4")
        if not os.path.exists(out):
            outs = t.get("outputs") or []
            out = os.path.join(tdir, outs[0]) if outs else None
        if not out or not os.path.exists(out):
            print(f"{tid}: no output video, skip")
            continue
        od = os.path.join(a.qc_dir, tid)
        if a.skip_existing and os.path.exists(os.path.join(od, "metrics.json")):
            print(f"{tid}: qc exists, skip")
            continue
        os.makedirs(od, exist_ok=True)
        cmd = [sys.executable, os.path.join(HERE, "qc_video.py"), "--task-dir", tdir,
               "--id", tid, "--out-dir", od, "--out-file", out]
        r = subprocess.run(cmd, capture_output=True, text=True)
        print(f"{tid}: rc={r.returncode} {r.stdout.strip()[-300:]}{r.stderr.strip()[-200:]}")


if __name__ == "__main__":
    main()
