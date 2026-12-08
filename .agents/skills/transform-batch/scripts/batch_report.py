#!/usr/bin/env python3
"""生成「一次批完」的审批总表：_batch/approve.md。

每个任务一行：类型 / 角色 / 建议切点 / 取用区间候选 / 硬冲突 / 待确认项 / QA 图路径。
这是给人看的决策表；机器不替你选。写完 spec 后把 approved 设为 true 再渲染。

用法:
  $VPY batch_report.py --root <root>
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from om_batch_common import (  # noqa: E402
    batch_dir, is_skipped, iter_all_jobs, iter_jobs, skip_reason, write_queue,
)

TASK_NAME = {1: "1 拼接(生成前段+原片后段)", 2: "2 拼接(生成前后两段)", 3: "3 整条底板+原声/贴图"}


def cell(items: list[str], limit: int = 4) -> str:
    if not items:
        return "—"
    out = items[:limit]
    if len(items) > limit:
        out.append(f"…共{len(items)}条")
    return "<br>".join(x.replace("|", "\\|") for x in out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", required=True, type=Path)
    args = ap.parse_args()
    root = args.root.expanduser().resolve()
    jobs = iter_jobs(root)

    lines = [
        "# 批量审批总表",
        "",
        f"根目录：`{root}`　任务数：{len(jobs)}",
        "",
        "批准方式：确认下表后，把决定写进 `_batch/<任务>/job.json` 的 `spec` 并设 `approved: true`，再跑 `batch_render.py`。",
        "本表不替你做决定：切点、贴图盘点、冲突取舍都要人确认。",
        "",
    ]
    for j in jobs:
        a = j.get("analysis") or {}
        base = a.get("base") or {}
        per = a.get("per_input") or {}
        orig = next((i for i in j["inputs"] if i["role"] == "original"), None)
        oinfo = per.get(orig["path"], {}) if orig else {}
        cands = oinfo.get("cut_candidates", [])
        cand_s = [
            f"C={c['C_candidate']}（{c['time_s']}s, d={c['d_torso']}, "
            f"{'稳定' if c['stable_after_4'] else '后续不稳'}{', 白闪' if c['flash'] > 0.25 else ''}）"
            for c in cands
        ]
        peaks = oinfo.get("strong_peaks", [])
        cr = a.get("clip_ranges") or {}
        ranges, conflicts = [], []
        for path, variants in cr.items():
            name = Path(path).name
            for vname, v in variants.items():
                if v.get("shortfall_src_frames"):
                    conflicts.append(f"{name}[{vname}] 缺 {v['shortfall_src_frames']} 源帧")
                elif len(v.get("candidates", [])) > 1:
                    ranges.append(
                        f"{name}[{vname}] "
                        + " / ".join(f"{c['name']}:{c['start']}–{c['end']}" for c in v["candidates"])
                    )
                elif v.get("candidates"):
                    c = v["candidates"][0]
                    ranges.append(f"{name}[{vname}] {c['name']}:{c['start']}–{c['end']}")
        sc = a.get("scene_consistency") or {}
        scene = [f"{Path(p).name}: 色差 {v}" for p, v in sc.items()]
        black = [
            f"{Path(p).name}: {v['black_bar']['flagged_frames']} 帧"
            for p, v in per.items() if v.get("black_bar", {}).get("flagged_frames")
        ]
        audio = a.get("audio") or {}
        corr = [f"{Path(p).name}: {c}" for p, c in (audio.get("fingerprint_corr") or {}).items()]

        lines += [
            f"## {j['job_id']}",
            "",
            f"* 状态：`{j.get('status')}`　类型：{TASK_NAME.get(j.get('task_type'), '待定')}"
            f"（依据：{j.get('task_type_basis')}）　基准帧率/帧数：{base.get('fps')}fps / {base.get('frames')}",
            f"* 素材：" + "；".join(
                f"{Path(i['path']).name} → `{i['role']}`"
                + (f"/{i['subrole']}" if i.get("subrole") else "")
                for i in j["inputs"] if i["role"] != "output"
            ),
            f"* 切点候选：{cell(cand_s)}　强跳变：{peaks or '—'}"
            + ("　⚠️ 可能是穿插剪辑" if len(peaks) > 1 else ""),
            f"* 取用区间候选：{cell(ranges, 6)}",
            f"* 硬冲突：{cell(conflicts)}",
            f"* 场景色差：{cell(scene)}　黑条候选：{cell(black)}　音轨相关：{cell(corr)}",
            f"* 待确认（{len(j.get('needs_confirm', []))}）：",
        ]
        for n in j.get("needs_confirm", []):
            lines.append(f"  * {n}")
        qa = sorted({q for v in per.values() for q in v.get("qa", [])})
        if qa:
            lines.append("* QA 图：" + "、".join(f"`{Path(q).relative_to(root)}`" for q in qa[:8]))
        lines.append("")

    skipped = [j for j in iter_all_jobs(root) if is_skipped(j)]
    if skipped:
        lines += [f"## 已跳过（{len(skipped)}，不参与计划与渲染）", ""]
        lines += [f"- `{j['job_id']}`：{skip_reason(j)}" for j in skipped]
        lines.append("")

    out = batch_dir(root) / "approve.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    write_queue(root)
    print(f"审批总表: {out}（{len(jobs)} 个任务）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
