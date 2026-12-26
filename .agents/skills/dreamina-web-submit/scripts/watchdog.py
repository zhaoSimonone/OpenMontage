#!/usr/bin/env python3
"""批处理看门狗：轮询已提交节点 → success 自动下载 → 跑 QC 指标 → 评分有变化就校验并刷新 HTML 报告。

用法（后台常驻）:
  nohup python3 scripts/watchdog.py --tasks /tmp/tasks.json \
      --submit-results-dir /tmp/submit_results --qc-dir /tmp/qc \
      --qc-results-dir /tmp/qc_results > /tmp/watchdog.log 2>&1 &
单轮自检（不常驻）:
  python3 scripts/watchdog.py --tasks /tmp/tasks.json --once

每轮（默认 40s）：
  1. collect_outputs.py：对结果 JSON 中 node=success 且本地尚无成片的任务执行 resource download，
     落到 <任务目录>/video-<ID>-output.mp4 并回写 sha256/size；
  2. 若已有成片但 <qc-dir>/<ID>/metrics.json 不存在 → run_qc.py --only <ID>；
  3. 若 <qc-results-dir>/*.json 有新增/修改 → validate_results.py 校验 + make_report.py 刷新 <task_root>/qc-report.html。

评分 JSON（<qc-results-dir>/<ID>.json）仍由模型/人工按 references/qc-rubric.md 写入；本脚本只负责发现变化、
校验字段与自动汇总。节点 failed（如 20115）不会下载，需人工在 qc-results 记「生成失败」。
"""
import argparse
import glob
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))


def _run(script, *args, timeout=180):
    cmd = [sys.executable, os.path.join(HERE, script), *args]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        class R:
            stdout = ""
            stderr = f"{script} timeout after {timeout}s"
        return R()


def _sig(results_dir):
    sig = []
    for p in sorted(glob.glob(os.path.join(results_dir, "*.json"))):
        try:
            sig.append((os.path.basename(p), os.path.getmtime(p), os.path.getsize(p)))
        except OSError:
            pass
    return tuple(sig)


def one_pass(a, state):
    now = lambda: time.strftime("%H:%M:%S")
    # 1) 下载已成功的成片
    r = _run("collect_outputs.py", "--tasks", a.tasks, "--results-dir", a.submit_results_dir)
    for line in (r.stdout or "").splitlines():
        if "DOWNLOADED" in line or "download failed" in line:
            print(now(), line, flush=True)
        elif "status=failed" in line:
            tid = line.split(":", 1)[0].strip()
            if tid not in state.setdefault("failed_seen", set()):
                state["failed_seen"].add(tid)
                print(now(), f"FAILED {tid}: {line} → 不自动重试；请在 {a.qc_results_dir}/{tid}.json 记「生成失败」等用户决策", flush=True)
    if r.stderr and r.stderr.strip():
        print(now(), "collect stderr:", r.stderr.strip()[-200:], flush=True)

    # 2) 新到成片 → 跑 QC 指标/拼图
    for jp in sorted(glob.glob(os.path.join(a.submit_results_dir, "*.json"))):
        try:
            rj = json.load(open(jp, encoding="utf-8"))
        except Exception:
            continue
        tid = rj.get("id")
        tdir = rj.get("dir")
        if not tid or not tdir:
            continue
        out = os.path.join(tdir, f"video-{tid}-output.mp4")
        if os.path.exists(out) and not os.path.exists(os.path.join(a.qc_dir, tid, "metrics.json")):
            print(now(), f"run qc {tid}", flush=True)
            _run("run_qc.py", "--tasks", a.tasks, "--only", tid, "--qc-dir", a.qc_dir)

    # 3) 评分 JSON 变化 → 校验 + 刷新报告
    sig = _sig(a.qc_results_dir)
    if sig and sig != state.get("report_sig"):
        vr = _run("validate_results.py", "--results-dir", a.qc_results_dir, "--qc-dir", a.qc_dir, "--quiet")
        for line in (vr.stderr or "").splitlines():
            if line.strip():
                print(now(), line.strip(), flush=True)
        rr = _run("make_report.py", "--results-dir", a.qc_results_dir,
                  "--qc-dir", a.qc_dir, "--root", a.root)
        msg = (rr.stdout or "").strip().splitlines()[-1] if (rr.stdout or "").strip() else (rr.stderr or "")[-200:]
        if rr.returncode == 0:
            print(now(), "REPORT updated:", msg, flush=True)
            state["report_sig"] = sig
        else:
            print(now(), "REPORT failed:", msg, flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", default="/tmp/tasks.json")
    ap.add_argument("--submit-results-dir", default="/tmp/submit_results")
    ap.add_argument("--qc-dir", default="/tmp/qc")
    ap.add_argument("--qc-results-dir", default="/tmp/qc_results")
    ap.add_argument("--interval", type=int, default=40)
    ap.add_argument("--once", action="store_true", help="只跑一轮后退出")
    a = ap.parse_args()
    d = json.load(open(a.tasks, encoding="utf-8"))
    a.root = d["root"]
    state = {}
    while True:
        try:
            one_pass(a, state)
        except Exception as e:  # 看门狗自身不退出
            print(time.strftime("%H:%M:%S"), "ERR", repr(e), flush=True)
        if a.once:
            break
        time.sleep(a.interval)


if __name__ == "__main__":
    main()
