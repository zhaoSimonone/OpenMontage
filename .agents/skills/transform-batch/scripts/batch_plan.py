#!/usr/bin/env python3
"""计划层：把 agent 写好的剪辑计划（_batch/plans/<slug>.json）校验并合并进 job.json。

设计意图：**agent 出计划，人只做批准**。页面不再要求人填「类型 / 变体 / 切点 / 区间 / 有无贴图」，
这些判断由 agent 看 QA 图后写进 plan，并在 plan.decisions 里留下依据；人只回答
plan.open_questions（每题 2–3 个具体选项 + 推荐项），然后点「批准执行」。

全局策略放在 _batch/policy.json：一条策略管所有任务，避免每个任务重复问同一个问题。
plan 里与策略不一致的地方必须写进 plan.deviations，否则校验失败。

用法:
  写操作必须指定一个 --job
  $VPY batch_plan.py --root <root> --check    # 只校验，不写 job.json
  $VPY batch_plan.py --root <root> --job <slug>
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from om_batch_common import (  # noqa: E402
    batch_dir, is_skipped, iter_all_jobs, probe, save_job, skip_reason,
)

from batch_timeline import timeline

RECIPES = {"splice_plain", "steps_only", "segments"}
VARIANTS = {"front", "back", "dual", "restore", "full"}


def plans_dir(root: Path) -> Path:
    return batch_dir(root) / "plans"


def load_policy(root: Path) -> dict:
    p = batch_dir(root) / "policy.json"
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return {}


def validate(root: Path, job: dict, plan: dict, policy: dict) -> list[str]:
    """返回问题列表；空列表 = 通过。"""
    errs: list[str] = []
    jid = job["job_id"]

    osize = plan.get("output_size")
    if osize is not None:
        if (not isinstance(osize, (list, tuple)) or len(osize) != 2
                or any(type(x) != int or x <= 0 or x % 2 for x in osize)):
            errs.append(f"output_size 必须是两个正偶数 [宽, 高]: {osize}")
    for k in ("headline", "task_type", "steps_human", "decisions"):
        if k not in plan:
            errs.append(f"缺字段 {k}")
    if not isinstance(plan.get("steps_human"), list) or not plan["steps_human"]:
        errs.append("steps_human 必须是非空数组（人话步骤）")
    if not isinstance(plan.get("decisions"), list):
        errs.append("decisions 必须是数组（每个判断要有依据）")

    tt = plan.get("task_type")
    if tt not in (1, 2, 3, 4):
        errs.append(f"task_type 非法: {tt}")
    variant = plan.get("variant")
    if variant is not None and variant not in VARIANTS:
        errs.append(f"variant 非法: {variant}")
    recipe = plan.get("recipe")
    if recipe not in RECIPES:
        errs.append(f"recipe 非法: {recipe}（可选 {sorted(RECIPES)}）")

    inputs = {i["path"]: i for i in job.get("inputs", [])}
    base_path = plan.get("base") or next(
        (i["path"] for i in job.get("inputs", []) if i["role"] == "original"), None)
    if base_path not in inputs:
        errs.append(f"base 不在该任务的素材里: {base_path}")
        return errs
    bv = (inputs[base_path].get("probe") or {}).get("video") or {}
    N, base_fps = bv.get("frames") or 0, bv.get("fps") or 0
    if not N or not base_fps:
        errs.append("base 缺 frames/fps（先跑 batch_analyze.py）")
        return errs

    if plan.get("audio_reference") and recipe != "steps_only":
        errs.append("非原声只能在获得授权的 steps_only 计划中指定")
    if not plan.get("blocked_on"):
        try:
            timeline(job, dict(plan, base=base_path))
        except (ValueError, KeyError, TypeError, AttributeError, ZeroDivisionError) as e:
            errs.append(f"帧映射校验失败: {e}")
        if plan.get("variant") == "restore" and not plan.get("restore"):
            errs.append("贴图还原需给出 restore 底板及区域")

    # blocked_on：这个计划依赖一个还没完成的试点（例如类型 3 的贴图还原链）。
    # 允许此时 steps 为空，但页面会拒绝批准，直到试点完成、agent 补上 steps。
    if plan.get("blocked_on") is not None and not isinstance(plan.get("blocked_on"), str):
        errs.append("blocked_on 必须是字符串（说明在等什么）")
    if not plan.get("blocked_on") and recipe == "steps_only" and not (plan.get("steps") or []):
        errs.append("steps_only 计划必须有 steps；确实还没法写就填 blocked_on 说明在等什么")

    for st in plan.get("steps") or []:
        if not isinstance(st, dict) or "id" not in st or not isinstance(st.get("cmd"), list):
            errs.append(f"steps 条目非法: {st}")
    for c in plan.get("censor") or []:
        if not isinstance(c, dict) or "skill" not in c:
            errs.append(f"censor 条目非法: {c}")

    # 步骤链引用的输入文件（ROI spec、帧映射表等）必须真实存在，否则渲染一定失败
    for rel in plan.get("inputs") or []:
        p = Path(rel) if Path(rel).is_absolute() else (batch_dir(root) / jid / rel)
        if not p.exists():
            errs.append(f"inputs 指向的文件不存在: {rel}（{p}）")

    # 策略一致性：偏离必须显式声明
    dev = plan.get("deviations") or []
    if not isinstance(dev, list):
        errs.append("deviations 必须是数组")
    else:
        for key, pkey in (("overlay_on_replaced_segment", "overlay_action"),
                          ("high_fps_base", "fps_base_action")):
            want = policy.get(key)
            got = plan.get(pkey)
            if want and got and want != got and not any(
                isinstance(d, dict) and d.get("policy") == key for d in dev
            ):
                errs.append(f"偏离全局策略 {key}={want}（plan 为 {got}）但未写进 deviations")

    for q in plan.get("open_questions") or []:
        if not isinstance(q, dict) or "id" not in q or "question" not in q:
            errs.append(f"open_questions 条目非法: {q}")
            continue
        opts = q.get("options")
        if not isinstance(opts, list) or not (2 <= len(opts) <= 4):
            errs.append(f"问题 {q['id']} 必须给 2–4 个具体选项")
        if q.get("default") not in (opts or []):
            errs.append(f"问题 {q['id']} 的 default 必须是 options 之一")

    if plan.get("authored_by") is None:
        errs.append("缺 authored_by（记录写计划的模型，便于审计与计费归因）")
    return errs


def to_spec(plan: dict) -> dict:
    """plan → spec（未批准）。批准的唯一入口是页面的「批准执行」。"""
    spec = {
        "approved": False,
        **{k: plan[k] for k in ("segments", "exclude_frames", "verified_generated", "review_masks",
                                "restore", "audio_reference", "inputs", "original_face_free",
                                "allow_short", "audio_offset", "a_max_src", "overlay",
                                "output_size", "scale_flags", "scale_mode", "custom_filter", "post_looks")
           if k in plan},
        "task_type": plan.get("task_type"),
        "variant": plan.get("variant"),
        "recipe": plan.get("recipe"),
        "base": plan.get("base"),
        "cut_frame": plan.get("cut_frame"),
        "cut_frame_source": plan.get("cut_frame_source", "agent"),
        "front": plan.get("front"),
        "back": plan.get("back"),
        "crf": plan.get("crf", 16),
        "preset": plan.get("preset", "slow"),
        "output_name": plan.get("output_name", "final.mp4"),
        "steps": plan.get("steps") or [],
        "censor": plan.get("censor") or [],
        # 对比视频按哪一侧的帧数/音轨出：base（默认）或 final（成片更短 / 音轨已重定时）
        "compare_pair_to": "final" if (plan.get("audio_reference") or plan.get("audio_offset") is not None
                                       or plan.get("allow_short")) else plan.get("compare_pair_to"),
        "deliver_to_source": plan.get("deliver_to_source"),
        "final_output": plan.get("final_output"),
        "notes": plan.get("notes", ""),
    }
    return {k: v for k, v in spec.items() if v is not None or k in ("steps", "censor")}


def apply_delivery_defaults(spec: dict, plan: dict, job: dict) -> dict:
    """补齐交付字段：成片直接放进该任务的素材文件夹，文件名带「剪辑成片」后缀；
    对比视频沿用素材目录既有约定「对比_原视频_vs_成片_<后缀>」。

    合并计划（merge）与页面批准（batch_board.apply_decisions）都必须走这里：
    两条路径都用 to_spec() 重建 spec，而 to_spec() 只会照抄 plan 里的交付字段
    （计划通常不写），漏掉这一步会让批准后的成片留在 _batch/<job>/out/。
    """
    base_stem = Path(spec.get("base") or "成片").stem
    tag = plan.get("deliver_tag", "剪辑成片")
    spec["deliver_to_source"] = plan.get("deliver_to_source") or job.get("folder")
    spec["deliver_name"] = plan.get("deliver_name") or f"{base_stem}_{tag}.mp4"
    spec["compare_deliver_name"] = plan.get("compare_deliver_name") or f"对比_原视频_vs_成片_{tag}.mp4"
    return spec


def merge(root: Path, job: dict, plan: dict) -> None:
    plan = dict(plan)
    plan.setdefault("base", next(i["path"] for i in job["inputs"] if i["role"] == "original"))
    plan.setdefault("authored_at", time.strftime("%Y-%m-%dT%H:%M:%S"))
    plan["stale"] = False
    job["plan"] = plan
    spec = to_spec(plan)
    apply_delivery_defaults(spec, plan, job)
    job["spec"] = spec
    job["plan_approved"] = False
    for key in ("final", "compare", "review", "visual", "delivered"):
        job.pop(key, None)
    job["status"] = "planned"
    save_job(root, job)


def write_plan_md(root: Path, jobs: list[dict]) -> Path:
    b = batch_dir(root)
    active = [j for j in jobs if not is_skipped(j)]
    skipped = [j for j in jobs if is_skipped(j)]
    lines = ["# 剪辑计划总表", "",
             f"生成 {time.strftime('%Y-%m-%d %H:%M:%S')} · "
             f"{sum(1 for j in active if j.get('plan'))} 个任务有计划 / {len(active)} 个任务", ""]
    lines += ["| 任务 | 类型/变体 | 一句话计划 | 需你回答 | 风险 |", "|---|---|---|---|---|"]
    for j in active:
        p = j.get("plan")
        if not p:
            lines.append(f"| {j['job_id']} | — | **待出计划** | — | — |")
            continue
        q = len(p.get("open_questions") or [])
        r = "；".join(p.get("risks") or []) or "—"
        lines.append(
            f"| {j['job_id']} | {p.get('task_type')}/{p.get('variant') or '—'} | "
            f"{p.get('headline')} | {q} 题 | {r} |"
        )
    if skipped:
        lines += ["", f"## 已跳过（{len(skipped)}，不参与计划与渲染）", ""]
        lines += [f"- `{j['job_id']}`：{skip_reason(j)}" for j in skipped]
    lines.append("")
    for j in active:
        p = j.get("plan")
        if not p:
            continue
        lines += [f"## {j['job_id']}", "", f"**{p.get('headline')}**", ""]
        lines += [f"{i}. {s}" for i, s in enumerate(p.get("steps_human") or [], 1)]
        lines.append("")
        if p.get("decisions"):
            lines.append("判断依据：")
            for d in p["decisions"]:
                lines.append(f"* **{d.get('topic')}** → {d.get('call')}"
                             f"（依据：{d.get('evidence', '—')}；把握：{d.get('confidence', '—')}）")
            lines.append("")
        for q in p.get("open_questions") or []:
            lines.append(f"* ❓ {q['question']}　选项：{' / '.join(q['options'])}"
                         f"　推荐：{q.get('default')}")
        for r in p.get("risks") or []:
            lines.append(f"* ⚠️ {r}")
        lines.append("")
    out = b / "plan.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", required=True)
    ap.add_argument("--job", action="append", default=None)
    ap.add_argument("--check", action="store_true", help="只校验，不写 job.json")
    args = ap.parse_args()
    if not args.check and len(args.job or []) != 1:
        ap.error("合并必须且只能指定一个 --job；整批只读校验请用 --check")
    root = Path(args.root).expanduser().resolve()
    policy = load_policy(root)
    pdir = plans_dir(root)

    jobs = {j["job_id"]: j for j in iter_all_jobs(root)}
    if args.job:
        if set(args.job) - jobs.keys():
            ap.error("指定的任务不存在")
        jobs = {k: v for k, v in jobs.items() if k in args.job}

    ok = bad = 0
    for jid, job in sorted(jobs.items()):
        if is_skipped(job):
            print(f"skip {jid}: 已跳过（{skip_reason(job)}），计划不合并")
            continue
        pf = pdir / f"{jid}.json"
        if not pf.exists():
            bad += 1
            print(f"-- {jid}: 无计划文件")
            continue
        try:
            plan = json.loads(pf.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            print(f"!! {jid}: 计划 JSON 解析失败: {e}", file=sys.stderr)
            bad += 1
            continue
        errs = validate(root, job, plan, policy)
        if errs:
            bad += 1
            print(f"!! {jid}: 计划未通过校验", file=sys.stderr)
            for e in errs:
                print(f"     - {e}", file=sys.stderr)
            continue
        ok += 1
        q = len(plan.get("open_questions") or [])
        print(f"ok {jid}: {plan.get('headline')}" + (f"（需你回答 {q} 题）" if q else ""))
        if not args.check:
            merge(root, job, plan)

    if not args.check:
        md = write_plan_md(root, iter_all_jobs(root))
        print(f"计划总表: {md}")
    print(f"通过 {ok} / 失败 {bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
