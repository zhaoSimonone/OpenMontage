#!/usr/bin/env python3
"""同刻 paired 抽帧对比（左=原片 / 右=成片），用于自动 timeline 失效时的目视质检。

用法:
  python3 qc_pairs.py --tasks /tmp/tasks.json --id 05 --out-dir /tmp/qc_05 \
      --start 0 --end 8.8 --step 0.4 --name cmp_a
  python3 qc_pairs.py --tasks /tmp/tasks.json --id 05 --out-dir /tmp/qc_05 \
      --start 6.6 --end 7.4 --step 0.1 --name dense_67

- 每格左=原片 t 秒、右=成片 t 秒（同刻），超过源片时长时原片钳到最后有效帧前。
- 输出文件：<out-dir>/<id>/<name>.jpg；中间单帧缓存在 <out-dir>/<id>/pairs_<name>/。
"""
import argparse
import os
import subprocess
import sys

from PIL import Image, ImageDraw


def grab(video, t, path, width):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{t:.3f}", "-i", video,
                    "-frames:v", "1", "-vf", f"scale={width}:-2", "-q:v", "3", path],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", default="/tmp/tasks.json")
    ap.add_argument("--id", required=True)
    ap.add_argument("--out-dir", default="/tmp/qc")
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--end", type=float, default=8.8)
    ap.add_argument("--step", type=float, default=0.4)
    ap.add_argument("--name", default="cmp_a")
    ap.add_argument("--width", type=int, default=220)
    ap.add_argument("--cols", type=int, default=4)
    a = ap.parse_args()

    import json
    d = json.load(open(a.tasks))
    t = next((x for x in d["tasks"] if x["id"] == a.id), None)
    if not t:
        sys.exit(f"id {a.id} not in {a.tasks}")
    root = d.get("root") or ""
    tdir = os.path.join(root, t["rel_dir"]) if not os.path.isabs(t["rel_dir"]) else t["rel_dir"]
    src = os.path.join(tdir, t["video"])
    out = os.path.join(tdir, t.get("output") or f"video-{a.id}-output.mp4")
    if not os.path.exists(out):
        sys.exit(f"missing output: {out}")
    src_dur = float((t.get("src") or {}).get("video_duration") or (t.get("src") or {}).get("format_duration") or 999)
    src_max = max(0.0, src_dur - 0.03)

    work = os.path.join(a.out_dir, a.id, "pairs_" + a.name)
    os.makedirs(work, exist_ok=True)
    times = []
    x = a.start
    while x <= a.end + 1e-6:
        times.append(round(x, 3))
        x += a.step

    ims = []
    for tt in times:
        ps = os.path.join(work, f"s_{tt:.2f}.jpg")
        po = os.path.join(work, f"o_{tt:.2f}.jpg")
        grab(src, min(tt, src_max), ps, a.width)
        grab(out, tt, po, a.width)
        A = Image.open(ps).convert("RGB")
        B = Image.open(po).convert("RGB")
        w = A.size[0] + B.size[0] + 4
        h = max(A.size[1], B.size[1])
        pair = Image.new("RGB", (w, h), (255, 255, 255))
        pair.paste(A, (0, 0))
        pair.paste(B, (A.size[0] + 4, 0))
        dr = ImageDraw.Draw(pair)
        dr.rectangle([0, h - 18, 70, h], fill=(0, 0, 0))
        dr.text((3, h - 15), f"{tt:.2f}", fill=(255, 255, 255))
        ims.append(pair)

    cols = max(1, a.cols)
    w = max(i.size[0] for i in ims)
    h = max(i.size[1] for i in ims)
    rows = (len(ims) + cols - 1) // cols
    sheet = Image.new("RGB", (w * cols + 3 * (cols - 1), h * rows + 3 * (rows - 1)), (20, 20, 20))
    for i, im in enumerate(ims):
        sheet.paste(im, ((i % cols) * (w + 3), (i // cols) * (h + 3)))
    p = os.path.join(a.out_dir, a.id, f"{a.name}.jpg")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    sheet.save(p, quality=86)
    print(p, sheet.size)


if __name__ == "__main__":
    main()
