"""Read-only source inventory and potential conflicts; no automatic role overrides."""
from __future__ import annotations

import argparse
from collections import defaultdict
from pathlib import Path

from batch_mark_done import sha256, write_json
from om_batch_common import batch_dir, iter_jobs


def inventory(jobs):
    by_hash = defaultdict(list)
    rows = []
    for job in jobs:
        items = job["inputs"]
        orig = [i for i in items if i["role"] == "original"]
        gen = [i for i in items if i["role"].startswith("generated")]
        notes = []
        for item in items:
            p = Path(item["path"])
            if item["role"] == "output":
                continue
            if p.is_file():
                by_hash[sha256(p)].append((job["job_id"], str(p)))
            else:
                notes.append(f"素材缺失 {p.name}")
            if item["role"] in ("derived", "unknown"):
                notes.append(f"待核实来源 {p.name}，回源看图后再确定角色")
        if len(orig) != 1 or not gen:
            notes.append("原片或生成素材身份待核对")
        elif not orig[0]["probe"].get("audio"):
            notes.append("缺基准音轨，不可自行借用其他任务音频")
        else:
            v = orig[0]["probe"]["video"]
            if v.get("frames") and v.get("fps"):
                capacity = sum(int((s["probe"]["video"].get("frames") or 0) * v["fps"]
                                   / s["probe"]["video"]["fps"] + .999999) for s in gen)
                if capacity < (v["frames"] + 1)//2:
                    notes.append("全部生成片时长仍不足前半段，检查可用片段与回用授权")
        rows.append(dict(job_id=job["job_id"], notes=notes))
    shared = {k: v for k, v in by_hash.items() if len(v) > 1}
    return {"jobs": rows, "shared_sources": shared}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    args = parser.parse_args()
    data = inventory(iter_jobs(args.root))
    path = batch_dir(args.root) / "preflight.json"
    write_json(path, data)
    print(f"{len(data['jobs'])} 个任务，{len(data['shared_sources'])} 组相同文件。详见 {path}")
