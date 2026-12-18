#!/usr/bin/env python3
"""扫描任务根目录 → 任务清单 JSON。

用法: python3 scan_tasks.py <task_root> [out.json]

任务结构兼容两种：
  <root>/<NN-名称>/{video-NN-jimeng-prompt.txt, 图片1.png, 视频1.mp4, video-NN-output.mp4}
  <root>/<NN-名称>/{A,B}/{video-NNA-jimeng-prompt.txt, 图片1.png, 视频1.mp4, ...}
"""
import json
import math
import os
import re
import subprocess
import sys


def probe(path):
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "format=duration:stream=codec_type,width,height,r_frame_rate,nb_frames,duration",
         "-of", "json", path], capture_output=True, text=True)
    j = json.loads(r.stdout or "{}")
    v = next((s for s in j.get("streams", []) if s.get("codec_type") == "video"), {})
    out = {
        "format_duration": float(j.get("format", {}).get("duration", 0) or 0),
        "width": v.get("width"), "height": v.get("height"),
        "fps": v.get("r_frame_rate"), "nb_frames": int(v.get("nb_frames", 0) or 0),
        "video_duration": float(v.get("duration", 0) or 0),
    }
    return out


def kind_of(folder):
    names = os.listdir(folder)
    if any(n.endswith("-prompt.txt") or n == "prompt.txt" for n in names):
        return "task"
    return "group"


def scan_task(tp, rel):
    names = sorted(os.listdir(tp))
    txts = [n for n in names if n.endswith(".txt") and "prompt" in n.lower()]
    img = next((n for n in names if n == "图片1.png" or n.lower().endswith((".png", ".jpg"))), None)
    vid = next((n for n in names if n == "视频1.mp4" or (n.endswith(".mp4") and "output" not in n)), None)
    outs = sorted(n for n in names if "output" in n.lower() and n.endswith(".mp4"))
    prompt_path = os.path.join(tp, txts[0]) if txts else None
    prompt = open(prompt_path, encoding="utf-8").read() if prompt_path else ""
    m = re.match(r"video-([0-9A-Za-z]+)-", txts[0]) if txts else None
    tid = m.group(1) if m else os.path.basename(tp)
    # A/B 子任务：若在 <NN-名称>/A 或 /B 下而提示词文件名仍为 video-NN-...，补上子目录后缀（如 05A/05B）
    parts = [x for x in rel.replace("\\", "/").split("/") if x]
    if len(parts) > 1 and parts[-1] in ("A", "B") and not tid.endswith(parts[-1]):
        tid += parts[-1]
    gen = re.findall(r"生成(\d+(?:\.\d+)?)秒", prompt)
    task = {
        "id": tid,
        "rel_dir": rel,
        "prompt_txt": os.path.basename(prompt_path) if prompt_path else None,
        "image": img, "video": vid,
        "outputs": outs,
        "mentions": re.findall(r"@(视频\d+|图片\d+)", prompt),
        "gen_seconds_in_prompt": [int(float(g)) for g in gen][:1],
        "prompt_chars": len(prompt.strip()),
    }
    if vid:
        task["src"] = probe(os.path.join(tp, vid))
        task["src"]["ceil_seconds"] = math.ceil(task["src"]["video_duration"]) if task["src"]["video_duration"] else None
    if outs:
        task["out"] = probe(os.path.join(tp, outs[0]))
    return task


SKIP_DIRS = {"qc-artifacts", "outputs"}


def is_task_dir(p):
    names = os.listdir(p)
    return any(n.endswith("-prompt.txt") or n == "prompt.txt" for n in names)


def main():
    root = sys.argv[1]
    out = sys.argv[2] if len(sys.argv) > 2 else None
    tasks = []
    for d in sorted(os.listdir(root)):
        p = os.path.join(root, d)
        if not os.path.isdir(p) or d.startswith(".") or d in SKIP_DIRS:
            continue
        if is_task_dir(p):
            tasks.append(scan_task(p, d))
        else:
            for s in sorted(os.listdir(p)):
                sp = os.path.join(p, s)
                if os.path.isdir(sp) and is_task_dir(sp):
                    tasks.append(scan_task(sp, os.path.join(d, s)))
    for t in tasks:
        # 期望生成时长：优先按提示词中的「生成N秒」（整数秒），否则 ceil 原视频时长
        if t["gen_seconds_in_prompt"]:
            t["duration"] = t["gen_seconds_in_prompt"][0]
        elif t.get("src"):
            t["duration"] = t["src"]["ceil_seconds"]
        else:
            t["duration"] = None
        t["status"] = "done" if t["outputs"] else "pending"
    res = {"root": root, "count": len(tasks), "tasks": tasks}
    s = json.dumps(res, ensure_ascii=False, indent=2)
    if out:
        os.makedirs(os.path.dirname(out), exist_ok=True) if os.path.dirname(out) else None
        open(out, "w", encoding="utf-8").write(s)
    print(s)


if __name__ == "__main__":
    main()
