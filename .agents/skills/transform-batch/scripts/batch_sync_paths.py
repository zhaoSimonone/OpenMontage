#!/usr/bin/env python3
"""把记录里失效的绝对路径同步到「改名后的真实路径」。

覆盖三种改名：
1. 目录被标了 `done-` 前缀（`folder` / `inputs` / `delivered` 全部要跟着换）；
2. 素材文件被外部批量清洗过文件名（`（）()…：　 ` → `_`、连续 `_` 合并、`_.` → `.`、去掉结尾 `_`）；
3. 两者同时发生。

只改 job.json 的 `folder` / `inputs` / `plan` / `spec` / `delivered`、`plans/<job>.json`
以及 `_batch/upload_manifest.json` / `_batch/uploaded_assets.json` 里的绝对路径。
**不改 `job.steps[].cmd`** —— 那是执行记录（当时真实跑过的命令），属于 provenance。

`analysis` 子树里「以路径为键」的字典（`per_input` / `clip_ranges` / `audio.fingerprint_corr`）
不在本脚本范围内：键改了以后 `batch_board` / `batch_report` 才查得到分析数据，
但键必须和 `inputs[].path` 一一配对，用 `batch_rekey_analysis.py` 处理。

用法:
  $VPY batch_sync_paths.py --root <root>            # dry-run，只打印映射
  $VPY batch_sync_paths.py --root <root> --apply    # 写盘
  $VPY batch_sync_paths.py --root <root> --job <slug> --apply   # 只处理指定任务
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from om_batch_common import batch_dir, iter_all_jobs, save_job  # noqa: E402

# 外部批量改名实测用到的清洗字符集
BAD_CHARS = "（）()…：　 "
# 只同步这些顶层字段；steps 明确排除（provenance）
SYNC_FIELDS = ("folder", "inputs", "plan", "spec", "delivered")


def sanitize(name: str) -> str:
    out = "".join("_" if ch in BAD_CHARS else ch for ch in name)
    out = re.sub(r"_+", "_", out)
    out = re.sub(r"_\.", ".", out)
    return out[:-1] if out.endswith("_") else out


def resolve(path: str, size_hint):
    """返回 (新路径, 方法)；不需要改返回 (None, '已存在')；解析不了返回 (None, 原因)。"""
    p = Path(path)
    if p.exists():
        return None, "已存在"
    parent = p.parent
    if not parent.is_dir():
        cand = parent.parent / ("done-" + parent.name)
        if cand.is_dir():
            parent = cand
        else:
            return None, "上级目录不存在: %s" % parent
    direct = parent / p.name
    if direct.exists():
        return str(direct), "上级目录已加 done-"
    sibling = parent / ("done-" + p.name)
    if sibling.exists():
        return str(sibling), "自身加 done-"
    san = parent / sanitize(p.name)
    if san.exists():
        return str(san), "文件名清洗"
    if size_hint:
        hits = [q for q in parent.iterdir() if q.is_file() and q.stat().st_size == size_hint]
        if len(hits) == 1:
            return str(hits[0]), "按字节数匹配"
        if len(hits) > 1:
            return None, "按字节数匹配到 %d 个候选" % len(hits)
    return None, "找不到对应文件"


def is_candidate(text, bases) -> bool:
    """只把「位于本批次根目录（或其上级）之下、且当前已不存在」的绝对路径当候选。

    早期版本用 `startswith("/Users/")` 判断，换到别的用户或别的挂载点就静默什么都不做；
    同时也避免把 `/usr/bin/...` 这类无关的系统路径拉进来（它们一旦缺失会被当成未解析而挡住写盘）。
    """
    if not isinstance(text, str) or not text.startswith("/") or text.endswith("/"):
        return False
    if Path(text).exists():
        return False
    p = Path(text)
    for base in bases:
        try:
            p.relative_to(base)
            return True
        except ValueError:
            continue
    return False


def walk_strings(node, out, bases):
    if isinstance(node, str):
        if is_candidate(node, bases):
            out.append(node)
    elif isinstance(node, dict):
        for v in node.values():
            walk_strings(v, out, bases)
    elif isinstance(node, list):
        for v in node:
            walk_strings(v, out, bases)


def apply_to(node, mapping):
    """把 node 子树里等于旧路径的字符串换成新路径。

    返回 (新节点, 替换处数)。**顶层是字符串时也要处理** —— `job["folder"]` 就是纯字符串，
    早期版本只遍历 dict/list，漏掉了它。
    """
    if isinstance(node, str):
        if node in mapping:
            return mapping[node], 1
        return node, 0
    if isinstance(node, dict):
        n = 0
        for k, v in list(node.items()):
            nv, c = apply_to(v, mapping)
            if c:
                node[k] = nv
                n += c
        return node, n
    if isinstance(node, list):
        n = 0
        for i, v in enumerate(node):
            nv, c = apply_to(v, mapping)
            if c:
                node[i] = nv
                n += c
        return node, n
    return node, 0


def collect_size_hints(root) -> dict:
    """按字节数匹配的线索：job.inputs 的 probe.size_bytes + 上传回执里的 sizeBytes。"""
    hints = {}
    for job in iter_all_jobs(root):
        for i in job.get("inputs", []) or []:
            sz = (i.get("probe") or {}).get("size_bytes")
            if sz:
                hints[i["path"]] = sz
    receipt = batch_dir(root) / "uploaded_assets.json"
    if receipt.exists():
        try:
            data = json.loads(receipt.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        for item in (data.get("assets") or []):
            p, sz = item.get("path"), item.get("sizeBytes")
            if p and sz:
                hints.setdefault(p, sz)
    return hints


def sync_manifests(root, bases, size_hints, apply: bool):
    """上传清单 / 上传回执里的绝对路径也要跟着改名走，否则回执指向不存在的文件。"""
    fixed = missed = 0
    for name in ("upload_manifest.json", "uploaded_assets.json"):
        f = batch_dir(root) / name
        if not f.exists():
            continue
        data = json.loads(f.read_text(encoding="utf-8"))
        targets = []
        walk_strings(data, targets, bases)
        if not targets:
            continue
        mapping, misses = {}, []
        for t in sorted(set(targets)):
            new, how = resolve(t, size_hints.get(t))
            if new:
                mapping[t] = new
                print("   [%s] %s" % (how, Path(t).name))
                print("        -> %s" % Path(new).name)
            else:
                misses.append((t, how))
        if misses:
            for t, how in misses:
                print("   [未解析] %s（%s）" % (Path(t).name, how))
            print("== %s !! 存在未解析路径，本文件不写盘" % name)
            missed += len(misses)
            continue
        data, n = apply_to(data, mapping)
        if n:
            print("== %s 替换 %d 处%s" % (name, n, "（已写盘）" if apply else "（dry-run）"))
            if apply:
                f.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")
            fixed += n
    return fixed, missed


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", required=True, type=Path)
    ap.add_argument("--job", action="append", default=[], help="只处理指定 job_id（可重复）")
    ap.add_argument("--apply", action="store_true", help="写盘；默认只打印映射")
    args = ap.parse_args()
    raw = args.root.expanduser()
    if not raw.is_absolute():
        raw = Path.cwd() / raw
    root = raw.resolve()
    if not batch_dir(root).is_dir():
        print("没有 _batch 目录: %s" % root, file=sys.stderr)
        return 2
    # 记录里的路径可能是「原样」写法，而 --root 会被 resolve()（例如 /tmp → /private/tmp）。
    # 两套基准都认，否则符号链接的根目录会让候选判定全部落空。
    bases = (root, root.parent, raw, raw.parent)

    total_fix = total_miss = 0
    for job in iter_all_jobs(root):
        jid = job["job_id"]
        if args.job and jid not in args.job:
            continue
        plan_file = batch_dir(root) / "plans" / ("%s.json" % jid)
        plan_disk = json.loads(plan_file.read_text(encoding="utf-8")) if plan_file.exists() else None

        size_hints = {}
        for i in job.get("inputs", []):
            sz = (i.get("probe") or {}).get("size_bytes")
            if sz:
                size_hints[i["path"]] = sz

        targets = set()
        for field in SYNC_FIELDS:
            if job.get(field) is not None:
                tmp = []
                walk_strings(job[field], tmp, bases)
                targets.update(tmp)
        if plan_disk is not None:
            tmp = []
            walk_strings(plan_disk, tmp, bases)
            targets.update(tmp)

        mapping, methods, misses = {}, {}, []
        for t in sorted(targets):
            new, how = resolve(t, size_hints.get(t))
            if new:
                mapping[t] = new
                methods[t] = how
            elif how != "已存在":
                misses.append((t, how))

        n = 0
        for field in SYNC_FIELDS:
            if job.get(field) is not None:
                job[field], c = apply_to(job[field], mapping)
                n += c
        if plan_disk is not None:
            plan_disk, c = apply_to(plan_disk, mapping)
            n += c

        print("== %s" % jid)
        for old, new in mapping.items():
            print("   [%s] %s" % (methods[old], Path(old).name))
            print("        -> %s" % Path(new).name)
        for t, how in misses:
            print("   [未解析] %s（%s）" % (Path(t).name, how))
        print("   替换 %d 处%s" % (n, "（已写盘）" if args.apply else "（dry-run）"))

        total_fix += n
        total_miss += len(misses)
        if misses:
            print("   !! 存在未解析路径，本任务不写盘")
            continue
        if args.apply and n:
            save_job(root, job)
            if plan_disk is not None:
                plan_file.write_text(json.dumps(plan_disk, ensure_ascii=False, indent=2) + "\n",
                                     encoding="utf-8")

    print("\n合计：替换 %d 处，未解析 %d 处" % (total_fix, total_miss))
    mf, mm = sync_manifests(root, bases, collect_size_hints(root), args.apply)
    if mf or mm:
        print("清单/回执：替换 %d 处，未解析 %d 处" % (mf, mm))
        total_fix += mf
        total_miss += mm
    print("\n总计：替换 %d 处，未解析 %d 处" % (total_fix, total_miss))
    return 1 if total_miss else 0


if __name__ == "__main__":
    raise SystemExit(main())
