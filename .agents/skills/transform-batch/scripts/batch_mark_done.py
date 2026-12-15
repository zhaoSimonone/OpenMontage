#!/usr/bin/env python3
"""将通过 AIGC 回读的交付文件夹标为 done-，同步实时路径；默认预览。"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from om_batch_common import batch_dir, iter_all_jobs, job_dir, write_queue


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, data):
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    Path(f.name).replace(path)


def remap_paths(node, directories):
    if isinstance(node, str):
        for source, target in directories.items():
            if node == source or node.startswith(source + "/"):
                return target + node[len(source):]
        return node
    if isinstance(node, dict):
        return {remap_paths(k, directories): remap_paths(v, directories) for k, v in node.items()}
    if isinstance(node, list):
        return [remap_paths(v, directories) for v in node]
    return node


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def eligible(root, job, receipt):
    folder = Path(job["folder"])
    if folder.parent != root or folder.is_symlink():
        raise ValueError("素材文件夹不是批次根目录下的普通目录")
    old = root / folder.name.removeprefix("done-")
    marked = old.with_name("done-" + old.name)
    if old.exists() and marked.exists():
        raise ValueError("原目录和 done- 目录同时存在")
    physical = marked if marked.is_dir() else old
    if physical.is_symlink() or not physical.is_dir():
        raise ValueError("素材目录不存在或是符号链接")
    delivered = [Path(p) for p in job.get("delivered", [])]
    if len(delivered) != 2 or any(p.parent not in (old, marked) for p in delivered):
        raise ValueError("缺少同一素材目录下的成片和对比记录")
    final, comparison = (physical / p.name for p in delivered)
    if final.is_symlink() or comparison.is_symlink() or not final.is_file() or not comparison.is_file():
        raise ValueError("成片或对比文件不存在或是符号链接")
    if not comparison.name.startswith("对比") or final.name.startswith("对比"):
        raise ValueError("交付记录的成片与对比顺序不符")
    if (not receipt.get("id") or receipt.get("folder") != "我的创作"
            or Path(receipt.get("path", "")) not in (old / final.name, marked / final.name)
            or receipt.get("sizeBytes") != final.stat().st_size
            or receipt.get("sha256") != sha256(final)):
        raise ValueError("当前成片与已核验的 AIGC 回执不符")
    if job.get("render_key"):
        review = job.get("review") or {}
        if (job.get("status") != "delivered" or review.get("pass") is not True
                or review.get("sha256") != receipt["sha256"]
                or (job.get("visual") or {}).get("sha256") != receipt["sha256"]
                or review.get("compare_sha256") != sha256(comparison)):
            raise ValueError("成片或对比视频未通过本版验收")
    return old, marked


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--job", help="仅标记本次核验的任务")
    parser.add_argument("--apply", action="store_true", help="执行标记；默认只查验")
    args = parser.parse_args()
    root = args.root.expanduser().resolve()
    batch = batch_dir(root)
    receipt_file = batch / "uploaded_assets.json"
    if not receipt_file.is_file():
        parser.error("缺少回读核验记录 uploaded_assets.json")
    receipt = read_json(receipt_file)
    assets = {a["job_id"]: a for a in receipt["assets"]}
    jobs = iter_all_jobs(root)
    directories, failures = {}, 0
    for job in jobs:
        jid = job["job_id"]
        if args.job and args.job != jid:
            continue
        if jid not in assets or job.get("skip") or job.get("status") == "hold":
            print(f"[跳过] {jid}：无可用回执或任务仍暂缓")
            continue
        try:
            old, marked = eligible(root, job, assets[jid])
            if args.apply and old.is_dir():
                old.rename(marked)
            directories[str(old)] = str(marked)
            print(f"[{'已标记' if args.apply else '可标记'}] {marked.name}")
        except (OSError, ValueError) as error:
            failures += 1
            print(f"[暂缓] {jid}：{error}")

    if args.apply and directories:
        for job in jobs:
            # 顶层步骤是实际运行历史，保留当时的命令与路径。
            updated = {k: v if k == "steps" else remap_paths(v, directories) for k, v in job.items()}
            if updated != job:
                write_json(job_dir(root, job["job_id"]) / "job.json", updated)
        files = [*batch.glob("plans/*.json"), receipt_file, batch / "upload_manifest.json",
                 batch / "upload_preflight.json", batch / "preflight.json"]
        for path in files:
            if path.is_file():
                previous = read_json(path)
                updated = remap_paths(previous, directories)
                if updated != previous:
                    write_json(path, updated)
        write_queue(root)
    print(f"满足标记条件 {len(directories)} 个，暂缓 {failures} 个")
    return int(bool(failures) or bool(args.job and not directories))


if __name__ == "__main__":
    raise SystemExit(main())
