#!/usr/bin/env python3
"""校验 /tmp/qc_results/*.json（逐任务质检结论）的字段、分项加总与处置建议一致性。

用法:
  python3 validate_results.py --results-dir /tmp/qc_results [--qc-dir /tmp/qc] [--quiet]

检查项：
  1. 必填字段：id, folder, status, conclusion, recommendation；
  2. status ∈ {已存在, 已生成, 生成失败, 待处理}；生成失败时允许 scores 为空；
  3. 已出片（已存在/已生成）必须有 scores：各子项不超过满分，维度分 = 子项之和（±0.05），
     total = 五个维度之和（±0.05）且 ≤100；
  4. recommendation 与总分档位一致：≥85 通过；75–84 有条件通过；60–74 返工；<60 重新生成；
  5. issues 为列表（可为空），无则空列表；
  6. （给了 --qc-dir 时）blue 硬门槛：metrics.json 的 blue_gate.warn=true（4fps 蓝发均值<0.06 或
     出现 >=0.5s 低蓝窗口）却给了 total>=85，且结果 JSON 没有 blue_gate_review 复核记录 → WARN。
     19 号 2026-12-26 误评 97 的教训：必须打开 dense_*.jpg 全片复核并写明 blue_gate_review。

退出码：0 = 通过（可能有 warning）；1 = 有 error。make_report.py 也会调用同一校验并打印告警，不阻断出报告。
"""
import argparse
import glob
import json
import os
import sys

DIMS = [("A", 25), ("B", 25), ("C", 20), ("D", 20), ("E", 10)]
SUBS = {
    "A": [("A1", 10), ("A2", 8), ("A3", 7)],
    "B": [("B1", 8), ("B2", 6), ("B3", 7), ("B4", 4)],
    "C": [("C1", 8), ("C2", 8), ("C3", 4)],
    "D": [("D1", 10), ("D2", 5), ("D3", 5)],
    "E": [("E1", 4), ("E2", 3), ("E3", 3)],
}
STATUSES = ("已存在", "已生成", "生成失败", "待处理")
RECS = ("通过", "有条件通过", "返工", "重新生成", "待用户决策")


def rec_key(rec):
    """把 recommendation（可能带括号备注）归一到 5 个标准处置建议之一。"""
    s = str(rec or "").strip()
    for k in sorted(RECS, key=len, reverse=True):
        if s.startswith(k):
            return k
    return s


def expected_rec(total):
    if total >= 85:
        return "通过"
    if total >= 75:
        return "有条件通过"
    if total >= 60:
        return "返工"
    return "重新生成"


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _blue_gate_warning(r, qc_dir):
    """blue_gate.warn 但给了 ≥85 且无 blue_gate_review → 返回 warning 文案。"""
    if not qc_dir:
        return None
    if r.get("status") not in ("已存在", "已生成"):
        return None
    sc = r.get("scores") or {}
    tv = sc.get("total", r.get("total"))
    if not _num(tv) or tv < 85:
        return None
    mp = os.path.join(qc_dir, str(r.get("id")), "metrics.json")
    if not os.path.exists(mp):
        return None
    try:
        with open(mp, encoding="utf-8") as f:
            m = json.load(f)
    except Exception:
        return None
    gate = m.get("blue_gate") or {}
    if not gate.get("warn"):
        return None
    if r.get("blue_gate_review"):
        return None
    return (f"{r.get('id')}: blue_gate.warn（{'; '.join(gate.get('reasons') or [])}）却给了 total={tv}≥85，"
            f"且结果缺少 blue_gate_review —— 必须打开 dense_*.jpg 全片复核并写入复核记录后才可给通过")


def validate_one(r, qc_dir=None):
    """返回 (errors, warnings) 字符串列表。"""
    errs, warns = [], []
    rid = r.get("id") or "(无 id)"
    for k in ("id", "folder", "status", "conclusion", "recommendation"):
        if not r.get(k):
            errs.append(f"{rid}: 缺少必填字段 {k}")
    status = r.get("status")
    if status not in STATUSES:
        errs.append(f"{rid}: status={status!r} 不在 {STATUSES}")
    if status in ("已存在", "已生成"):
        sc = r.get("scores")
        if not isinstance(sc, dict) or not sc:
            errs.append(f"{rid}: 已出片任务缺少 scores")
        else:
            total_sum = 0.0
            for d, dmax in DIMS:
                subs = SUBS[d]
                for k, mx in subs:
                    v = sc.get(k)
                    if not _num(v):
                        errs.append(f"{rid}: scores.{k} 缺失或非数字")
                    elif v < 0 or v > mx:
                        errs.append(f"{rid}: scores.{k}={v} 超出 0..{mx}")
                dv = sc.get(d)
                if not _num(dv):
                    errs.append(f"{rid}: scores.{d} 维度分缺失或非数字")
                else:
                    if dv < 0 or dv > dmax:
                        errs.append(f"{rid}: scores.{d}={dv} 超出 0..{dmax}")
                    sub_sum = sum(sc.get(k, 0) for k, _ in subs if _num(sc.get(k)))
                    if _num(dv) and abs(dv - sub_sum) > 0.05:
                        warns.append(f"{rid}: scores.{d}={dv} ≠ 子项之和 {sub_sum}")
                    total_sum += dv
            tv = sc.get("total", r.get("total"))
            if not _num(tv):
                errs.append(f"{rid}: scores.total 缺失或非数字")
            else:
                if abs(tv - total_sum) > 0.05:
                    warns.append(f"{rid}: scores.total={tv} ≠ 维度之和 {total_sum}")
                if tv > 100:
                    errs.append(f"{rid}: scores.total={tv} 超过 100")
                exp = expected_rec(tv)
                got = rec_key(r.get("recommendation"))
                if got != exp and got != "待用户决策":
                    warns.append(f"{rid}: 总分 {tv} 对应「{exp}」，但 recommendation={r.get('recommendation')!r}")
    elif status == "生成失败":
        if r.get("scores"):
            warns.append(f"{rid}: 生成失败任务不应有 scores（当前有）")
        if rec_key(r.get("recommendation")) not in ("待用户决策",):
            warns.append(f"{rid}: 生成失败任务 recommendation 通常为「待用户决策」，当前={r.get('recommendation')!r}")
    if status == "待处理" and r.get("scores"):
        warns.append(f"{rid}: 待处理任务不应有 scores")
    if "issues" in r and not isinstance(r["issues"], list):
        errs.append(f"{rid}: issues 应为列表")
    if status in ("已存在", "已生成"):
        for k in ("video_file", "visual_quality", "motion_consistency", "prompt_execution"):
            if not r.get(k):
                warns.append(f"{rid}: 建议补全字段 {k}")
        gw = _blue_gate_warning(r, qc_dir)
        if gw:
            warns.append(gw)
    return errs, warns


def validate_results(results, qc_dir=None):
    """results: list[dict] -> (errors, warnings)；qc_dir 给了则同时检查 blue_gate 复核记录。"""
    errs, warns, seen = [], [], {}
    for r in results:
        e, w = validate_one(r, qc_dir=qc_dir)
        errs += e
        warns += w
        rid = r.get("id")
        if rid in seen:
            errs.append(f"重复 id: {rid}")
        seen[rid] = True
    return errs, warns


def load_results(results_dir):
    out = []
    for p in sorted(glob.glob(os.path.join(results_dir, "*.json"))):
        with open(p, encoding="utf-8") as f:
            out.append(json.load(f))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results-dir", default="/tmp/qc_results")
    ap.add_argument("--qc-dir", default=None, help="提供后检查 blue_gate 复核记录（有 metrics.json 时）")
    ap.add_argument("--quiet", action="store_true", help="只打印问题，不打印 OK 汇总")
    a = ap.parse_args()
    if not os.path.isdir(a.results_dir):
        print(f"[validate] 结果目录不存在: {a.results_dir}", file=sys.stderr)
        sys.exit(1)
    results = load_results(a.results_dir)
    errs, warns = validate_results(results, qc_dir=a.qc_dir)
    for w in warns:
        print(f"[validate][WARN] {w}", file=sys.stderr)
    for e in errs:
        print(f"[validate][ERROR] {e}", file=sys.stderr)
    if not a.quiet:
        print(f"[validate] {len(results)} tasks, {len(errs)} errors, {len(warns)} warnings")
    sys.exit(1 if errs else 0)


if __name__ == "__main__":
    main()
