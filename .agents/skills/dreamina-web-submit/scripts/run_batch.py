#!/usr/bin/env python3
"""批量顺序提交：读取 tasks.json，对 pending 任务逐个调用 submit_task.py（网页 GUI）。

用法:
  python3 run_batch.py --tasks /tmp/tasks.json [--results-dir /tmp/submit_results]
                       [--resume-file resume.json] [--only 06 05 ...]

- 已有结果 JSON 或已存在成片的任务自动跳过。
- --resume-file 为 {id: nodeId} 映射，用于续跑已建好的空草稿节点。
- 每完成一个任务写 <results-dir>/<id>.json（含 nodeId/resourceId/creditsAmount/dir）。
- 因「0积分畅用」并发上限为 1，后面的任务会在 submit_task.py 内等待画布 idle 再提交。
"""
import argparse
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", default="/tmp/tasks.json")
    ap.add_argument("--results-dir", default="/tmp/submit_results")
    ap.add_argument("--log-dir", default="/tmp")
    ap.add_argument("--resume-file", default=None)
    ap.add_argument("--only", nargs="*", default=None)
    ap.add_argument("--resume-loose", action="store_true",
                    help="续跑半成品草稿时跳过 compose 提示词归属校验（原样透传给 submit_task.py）")
    a = ap.parse_args()

    os.makedirs(a.results_dir, exist_ok=True)
    d = json.load(open(a.tasks))
    root = d["root"]
    resume = {}
    if a.resume_file and os.path.exists(a.resume_file):
        resume = json.load(open(a.resume_file))

    for t in d["tasks"]:
        tid = t["id"]
        if a.only and tid not in a.only:
            continue
        rp = os.path.join(a.results_dir, tid + ".json")
        if os.path.exists(rp):
            print(f"skip {tid}: already submitted", flush=True)
            continue
        if t.get("status") == "done":
            print(f"skip {tid}: 已有成片，只需质检", flush=True)
            continue
        tdir = os.path.join(root, t["rel_dir"])
        nid = resume.get(tid)
        logp = os.path.join(a.log_dir, f"submit_{tid}.log")
        cmd = [sys.executable, os.path.join(HERE, "submit_task.py"),
               "--dir", tdir, "--prompt", os.path.join(tdir, t["prompt_txt"]),
               "--image", os.path.join(tdir, t["image"]), "--video", os.path.join(tdir, t["video"]),
               "--title", "视频" + tid, "--duration", str(t["duration"]), "--slug", tid]
        if nid:
            cmd += ["--node-id", nid]
            if a.resume_loose:
                cmd += ["--resume-loose"]
        print(f"=== {time.strftime('%H:%M:%S')} submit {tid} node={nid} dur={t['duration']}", flush=True)
        with open(logp, "w") as lf:
            r = subprocess.run(cmd, stdout=lf, stderr=subprocess.STDOUT, text=True)
        txt = open(logp).read()
        res = None
        for line in txt.splitlines():
            if line.startswith("RESULT "):
                res = json.loads(line[7:])
        if r.returncode == 0 and res:
            res["id"] = tid
            res["dir"] = tdir
            json.dump(res, open(rp, "w"), ensure_ascii=False)
            print(f"    OK {tid}: node={res.get('nodeId')} credits={res.get('creditsAmount')}", flush=True)
        else:
            tail = "\n".join(txt.strip().splitlines()[-3:])
            print(f"    FAIL {tid} rc={r.returncode}: {tail}", flush=True)
    print("=== ALL DONE", flush=True)


if __name__ == "__main__":
    main()
