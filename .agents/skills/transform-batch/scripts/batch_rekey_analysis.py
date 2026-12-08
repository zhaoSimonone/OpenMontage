#!/usr/bin/env python3
"""把 `analysis` 子树里「以绝对路径为键 / 值」的旧路径改成 `inputs[].path` 的现路径。

为什么需要：`batch_board.py` 与 `batch_report.py` 都按 `per_input[inputs[i].path]` 取值。
素材目录被标 `done-`、或文件名被外部批量清洗之后，`inputs[].path` 会跟着变（见
`batch_sync_paths.py`），但 `analysis.per_input` / `clip_ranges` / `audio.fingerprint_corr`
的键不会自动跟着变 —— 键不匹配时查表静默返回空，看板和报告里的切点候选、强峰、
场景色差会全变成「—」，**不会报错**。

配对规则（按「路径键字典」逐个配，必须一一对应，否则该任务不写盘）：
1. 字典里不在 `inputs` 中的键，先按 basename 完全相同配对；
2. 剩下没配上的，在该字典尚未被占用的 input 里找候选，候选数必须恰为 1；
3. 条目内部残留的 `path` 值（以及其它失效绝对路径）用同一映射替换；映射里没有的，
   按 basename 在 inputs 里唯一命中才替换，否则记为未解析。

不依赖路径前缀（早期版本写死 `/Users/`，换用户或换挂载点就静默不工作）。
不改 `job.steps[].cmd`（provenance）。

用法:
  $VPY batch_rekey_analysis.py --root <root>            # dry-run
  $VPY batch_rekey_analysis.py --root <root> --apply    # 写盘
  $VPY batch_rekey_analysis.py --root <root> --job <slug> --apply
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from om_batch_common import batch_dir, iter_all_jobs, save_job  # noqa: E402


def is_abs_path(text) -> bool:
    return isinstance(text, str) and text.startswith("/") and not text.endswith("/")


def path_keyed_dicts(node, out):
    """收集所有「键全是绝对路径」的字典。"""
    if isinstance(node, dict):
        if node and all(is_abs_path(k) for k in node):
            out.append(node)
        for v in node.values():
            path_keyed_dicts(v, out)
    elif isinstance(node, list):
        for v in node:
            path_keyed_dicts(v, out)


def stale_strings(node, out, inputs_set):
    """收集子树里失效且不在 inputs 中的绝对路径字符串（值侧）。"""
    if isinstance(node, str):
        if is_abs_path(node) and node not in inputs_set and not Path(node).exists():
            out.append(node)
    elif isinstance(node, dict):
        for k, v in node.items():
            if is_abs_path(k) and k not in inputs_set and not Path(k).exists():
                out.append(k)
            stale_strings(v, out, inputs_set)
    elif isinstance(node, list):
        for v in node:
            stale_strings(v, out, inputs_set)


def replace_values(node, mapping):
    """把子树里等于旧路径的字符串值换成新路径，返回替换处数。"""
    n = 0
    if isinstance(node, dict):
        for k, v in list(node.items()):
            if isinstance(v, str) and v in mapping:
                node[k] = mapping[v]
                n += 1
            else:
                n += replace_values(v, mapping)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            if isinstance(v, str) and v in mapping:
                node[i] = mapping[v]
                n += 1
            else:
                n += replace_values(v, mapping)
    return n


def rename_keys(d, mapping):
    """按映射改字典键，保持原插入顺序；目标键已存在则视为冲突。"""
    n = 0
    for old in [k for k in d if k in mapping]:
        new = mapping[old]
        if new in d:
            raise SystemExit("冲突：目标键已存在 %s" % new)
        items = [(new if k == old else k, v) for k, v in d.items()]
        d.clear()
        d.update(items)
        n += 1
    return n


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", required=True, type=Path)
    ap.add_argument("--job", action="append", default=[], help="只处理指定 job_id（可重复）")
    ap.add_argument("--apply", action="store_true", help="写盘；默认只打印映射")
    args = ap.parse_args()
    root = args.root.expanduser().resolve()
    if not batch_dir(root).is_dir():
        print("没有 _batch 目录: %s" % root, file=sys.stderr)
        return 2

    total_keys = total_values = total_miss = 0
    for job in iter_all_jobs(root):
        jid = job["job_id"]
        if args.job and jid not in args.job:
            continue
        analysis = job.get("analysis")
        if not analysis:
            print("== %s\n   无 analysis，跳过" % jid)
            continue

        inputs = [i["path"] for i in job.get("inputs", [])]
        inputs_set = set(inputs)
        mapping, unresolved = {}, []

        dicts = []
        path_keyed_dicts(analysis, dicts)
        for d in dicts:
            # 已经被别的字典配过对的键/输入不再参与，避免同一个 input 被两个键抢走
            missing = [k for k in d if k not in inputs_set and k not in mapping]
            if not missing:
                continue
            claimed = set(mapping.values())
            free = [p for p in inputs if p not in d and p not in claimed]
            used = set()
            for k in missing:  # 第一轮：basename 完全相同
                cands = [p for p in free if Path(p).name == Path(k).name and p not in used]
                if len(cands) == 1:
                    mapping[k] = cands[0]
                    used.add(cands[0])
            for k in missing:  # 第二轮：剩余候选必须唯一
                if k in mapping:
                    continue
                cands = [p for p in free if p not in used]
                if len(cands) == 1:
                    mapping[k] = cands[0]
                    used.add(cands[0])
                else:
                    unresolved.append(k)

        # 值侧：映射里没有的失效路径，按 basename 在 inputs 里唯一命中才替换
        leftover = []
        stale_strings(analysis, leftover, inputs_set)
        for s in sorted(set(leftover)):
            if s in mapping:
                continue
            cands = [p for p in inputs if Path(p).name == Path(s).name]
            if len(cands) == 1:
                mapping[s] = cands[0]
            else:
                unresolved.append(s)

        n_keys = 0
        for d in dicts:
            n_keys += rename_keys(d, mapping)
        n_values = replace_values(analysis, mapping)

        print("== %s" % jid)
        for old, new in mapping.items():
            print("   %s\n     -> %s" % (Path(old).name, Path(new).name))
        for k in sorted(set(unresolved)):
            print("   [未解析] %s（候选不唯一或无对应 input）" % Path(k).name)
        print("   重写键 %d 处、值 %d 处%s" % (
            n_keys, n_values, "（已写盘）" if args.apply else "（dry-run）"))

        total_keys += n_keys
        total_values += n_values
        total_miss += len(set(unresolved))
        if unresolved:
            print("   !! 存在未解析路径，本任务不写盘")
            continue
        if args.apply and (n_keys or n_values):
            save_job(root, job)

    print("\n合计：重写键 %d 处、值 %d 处，未解析 %d 处" % (total_keys, total_values, total_miss))
    return 1 if total_miss else 0


if __name__ == "__main__":
    raise SystemExit(main())
