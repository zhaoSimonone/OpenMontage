#!/usr/bin/env python3
"""轮询已提交节点，成功后下载成片到任务目录 video-<ID>-output.mp4 并记录 sha256。

用法: python3 collect_outputs.py --tasks /tmp/tasks.json [--results-dir /tmp/submit_results]
"""
import argparse
import glob
import hashlib
import json
import os
import subprocess

CLI = os.environ.get("DREAMINA_CLI", "/Users/macbook/.local/bin/dreamina-canvas")
PID = os.environ.get("DREAMINA_PROJECT_ID", "bdf83319-a36d-47d7-b9cd-3281fbb2aa1c")


def cli(*args):
    r = subprocess.run([CLI, *args, "--format", "json"], capture_output=True, text=True)
    try:
        return json.loads(r.stdout)
    except Exception:
        return None


def node_show(nid):
    d = cli("node", "show", "--project-id", PID, "--node-id", nid)
    try:
        return d["data"]["nodes"][0]["node"]
    except Exception:
        return None


def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", default="/tmp/tasks.json")
    ap.add_argument("--results-dir", default="/tmp/submit_results")
    a = ap.parse_args()
    d = json.load(open(a.tasks))
    root = d["root"]
    byid = {t["id"]: t for t in d["tasks"]}
    for jp in sorted(glob.glob(a.results_dir + "/*.json")):
        r = json.load(open(jp))
        tid = r["id"]
        nid = r.get("nodeId")
        if not nid:
            continue
        t = byid.get(tid)
        tdir = os.path.join(root, t["rel_dir"]) if t else r.get("dir")
        out = os.path.join(tdir, f"video-{tid}-output.mp4")
        if os.path.exists(out) and os.path.getsize(out) > 100000:
            print(f"{tid}: already downloaded ({os.path.getsize(out)//1024}KB)")
            continue
        n = node_show(nid)
        st = (n or {}).get("status")
        res = ((n or {}).get("resources") or [{}])[0]
        if st != "success":
            print(f"{tid}: node {nid} status={st} res_status={res.get('status')}")
            continue
        rid = res.get("resourceId") or r.get("resourceId")
        tmp = f"/tmp/dl_{tid}.mp4"
        p = subprocess.run([CLI, "resource", "download", rid, "--project-id", PID,
                            "--output", tmp, "--format", "json"], capture_output=True, text=True)
        if not os.path.exists(tmp) or os.path.getsize(tmp) < 100000:
            print(f"{tid}: download failed: {p.stdout[-200:]} {p.stderr[-200:]}")
            continue
        os.replace(tmp, out)
        r.update({"resourceId": rid, "sha256": sha256(out), "size": os.path.getsize(out), "downloaded": True})
        json.dump(r, open(jp, "w"), ensure_ascii=False)
        print(f"{tid}: DOWNLOADED {out} {os.path.getsize(out)//1024}KB sha={r['sha256'][:16]}")


if __name__ == "__main__":
    main()
