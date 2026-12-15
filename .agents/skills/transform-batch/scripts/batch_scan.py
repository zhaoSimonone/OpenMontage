#!/usr/bin/env python3
"""批量扫描：成片目录 → 每个文件夹一个 job.json（角色建议 + 任务类型推断）+ 队列表。

只读素材，不改任何视频；产物全部写进 <root>/_batch/<slug>/。
角色与任务类型都是**建议值**，needs_confirm 非空的 job 不得直接渲染。

用法:
  $VPY batch_scan.py --root "/Users/macbook/Desktop/AIGC/1205视频/成片"
  $VPY batch_scan.py --root <root> --include-done        # 也扫 done- 文件夹
  $VPY batch_scan.py --root <root> --force               # 覆盖已有 job.json
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from om_batch_common import (  # noqa: E402
    SCHEMA,
    batch_dir,
    classify_role,
    is_skipped,
    iter_all_jobs,
    iter_jobs,
    job_dir,
    probe,
    save_job,
    slugify,
    subrole_from_name,
    write_queue,
)

TASK_HINT = {
    1: "生成变装前 + 原视频变装后拼接",
    2: "生成变装前 + 生成变装后拼接",
    3: "生成整条底板 + 原片音轨/贴图还原",
}


def infer_task(inputs: list[dict], folder_name: str) -> tuple[int | None, list[str], str]:
    """返回 (task_type 或 None, 候选说明, 依据)。"""
    notes: list[str] = []
    orig = [i for i in inputs if i["role"] == "original"]
    gen = [i for i in inputs if i["role"].startswith("generated")]
    if len(orig) != 1:
        detail = "；".join(
            f"{Path(i['path']).name}（{(i['probe'].get('video') or {}).get('fps')}fps / "
            f"音轨 {((i['probe'].get('audio') or {}).get('sample_rate') or '无')}Hz）"
            for i in orig
        )
        notes.append(f"原片数量 = {len(orig)}（应为 1），任务类型无法确定。候选：{detail}")
        return None, notes, "原片数量异常"
    if not gen:
        notes.append("没有识别到生成素材（24fps/32kHz 指纹），任务类型无法确定")
        return None, notes, "缺少生成素材"

    o = orig[0]
    o_dur = (o["probe"].get("video") or {}).get("duration") or 0.0
    if len(gen) == 1:
        g = gen[0]
        g_dur = (g["probe"].get("video") or {}).get("duration") or 0.0
        ratio = (g_dur / o_dur) if o_dur else 0.0
        if ratio >= 0.85:
            notes.append(
                f"单条生成素材时长 {g_dur:.2f}s ≈ 原片 {o_dur:.2f}s（比值 {ratio:.2f}）："
                "更像类型 3（整条底板）；若实际只替换前段或后段，请改成类型 1"
            )
            return 3, notes, f"时长比 {ratio:.2f} ≥ 0.85"
        notes.append(
            f"单条生成素材时长 {g_dur:.2f}s 明显短于原片 {o_dur:.2f}s（比值 {ratio:.2f}）："
            "更像类型 1（拼接）；若是整条底板被截短过，请改成类型 3"
        )
        return 1, notes, f"时长比 {ratio:.2f} < 0.85"
    if len(gen) == 2:
        subs = {i.get("subrole") for i in gen}
        if subs == {"generated_pre", "generated_post"}:
            return 2, notes, "两条生成素材分别标注变装前/变装后"
        notes.append("两条生成素材但文件名未标变装前/后：需确认哪条接管前段、哪条接管后段")
        return 2, notes, "两条生成素材（前后段归属待确认）"
    notes.append(
        f"生成素材 {len(gen)} 条：超出类型 2 的两条；多出的素材可能是"
        "「只取其中一部分」的来源（类型 4），需确认每条的角色与取用区间"
    )
    return 2, notes, f"生成素材 {len(gen)} 条"


def scan_folder(folder: Path, root: Path, force: bool) -> dict | None:
    slug = slugify(folder.name)
    jdir = job_dir(root, slug)
    existing = None
    if (jdir / "job.json").exists():
        if not force:
            return None
        # --force 重扫时保留人工决定与执行记录，只刷新素材探测与角色建议
        try:
            existing = json.loads((jdir / "job.json").read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            existing = None
    files = sorted(
        [p for p in folder.rglob("*.mp4") if p.is_file() and not p.name.startswith(".")],
        key=lambda p: str(p),
    )
    if not files:
        return None
    inputs = []
    for p in files:
        info = probe(p)
        if info.get("error"):
            inputs.append(
                {"path": str(p), "role": "unknown", "role_basis": "ffprobe 失败",
                 "notes": [info["error"]], "probe": info}
            )
            continue
        role, basis, notes = classify_role(p.name, info)
        sub = subrole_from_name(p.name) if role == "generated" else None
        if role == "generated" and sub is None:
            sub = "generated_full"
        inputs.append(
            {
                "path": str(p),
                "role": role,
                "subrole": sub,
                "role_basis": basis,
                "role_source": "fingerprint",
                "notes": notes,
                "probe": info,
            }
        )

    needs: list[str] = []
    for i in inputs:
        for n in i["notes"]:
            needs.append(f"{Path(i['path']).name}: {n}")
    task_type, tnotes, tbasis = infer_task(inputs, folder.name)
    needs += [f"任务类型: {n}" for n in tnotes]
    if "缺变装前" in folder.name:
        needs.append("文件夹名标注「缺变装前」：需确认前段来源（可能只能用原片或另找素材）")

    job = {
        "schema": SCHEMA,
        "job_id": slug,
        "folder": str(folder),
        "folder_name": folder.name,
        "status": "scanned",
        "task_type": task_type,
        "task_type_basis": tbasis,
        "task_type_source": "inferred",
        "clip_range_needed": False,
        "inputs": inputs,
        "needs_confirm": needs,
        "analysis": None,
        "spec": None,
        "steps": [],
        "outputs": [],
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    if existing:
        for k in ("status", "task_type", "task_type_source", "task_type_basis", "spec", "steps",
                  "outputs", "final", "compare", "delivered", "review", "visual", "render_key", "analysis",
                  "plan", "plan_approved", "plan_overrides", "decisions", "skip"):
            if existing.get(k) not in (None, [], {}):
                job[k] = existing[k]
        # 已分析过的任务保留分析阶段的待确认项（analyze 重跑时会重建，不会累积）
        if existing.get("analysis"):
            job["needs_confirm"] = list(dict.fromkeys(
                [n for n in existing.get("needs_confirm", []) if n.startswith("【分析】")] + needs
            ))
        # 角色/类型被人工改过就不再覆盖
        if existing.get("task_type_source") == "user":
            job["task_type"] = existing.get("task_type")
            job["task_type_basis"] = existing.get("task_type_basis")
        for i in job["inputs"]:
            old = next((x for x in existing.get("inputs", []) if x.get("path") == i["path"]), None)
            if old and old.get("role_source") == "user":
                i["role"], i["role_source"] = old["role"], "user"
                i["subrole"] = old.get("subrole")
    save_job(root, job)
    return job


def duplicate_of(root: Path, folder: Path) -> str | None:
    """done- 目录是否是某个已有任务改名而来（避免 --include-done 建出重复任务）。"""
    name = folder.name
    for j in iter_all_jobs(root):
        fn = j.get("folder_name") or ""
        if fn and fn != name and fn in name:
            return j["job_id"]
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", required=True, type=Path, help="成片根目录")
    ap.add_argument("--include-done", action="store_true", help="也扫描 done- 前缀的文件夹")
    ap.add_argument("--force", action="store_true", help="覆盖已存在的 job.json")
    args = ap.parse_args()

    root: Path = args.root.expanduser().resolve()
    if not root.is_dir():
        print(f"根目录不存在: {root}", file=sys.stderr)
        return 2
    batch_dir(root).mkdir(parents=True, exist_ok=True)

    folders = [p for p in sorted(root.iterdir()) if p.is_dir()]
    scanned, skipped = [], []
    for f in folders:
        if f.name.startswith((".", "_")):
            continue
        if f.name.startswith("done-"):
            if not args.include_done:
                skipped.append(f.name)
                continue
            dup = duplicate_of(root, f)
            if dup:
                skipped.append(f"{f.name}（是已有任务 {dup} 改名后的目录，不重复建任务）")
                continue
        job = scan_folder(f, root, args.force)
        if job is None:
            skipped.append(f.name + "（已有 job.json 或无 mp4）")
        else:
            scanned.append(job)

    # 素材文件夹被改名/移走：标记出来，渲染与交付一律拒绝（绝不往不存在的目录写）
    stale = []
    for j in iter_all_jobs(root):
        if is_skipped(j):
            continue
        if not Path(j.get("folder", "")).is_dir():
            j["folder_missing"] = True
            note = f"【扫描】素材文件夹不存在（可能被改名或移走）：{j.get('folder')}"
            if note not in j.setdefault("needs_confirm", []):
                j["needs_confirm"].append(note)
            save_job(root, j)
            stale.append(j["job_id"])
        elif j.pop("folder_missing", None):
            save_job(root, j)

    q = write_queue(root)
    print(f"扫描完成：新建 {len(scanned)} 个任务，跳过 {len(skipped)} 个")
    for j in scanned:
        print(f"  - {j['job_id']}: 类型={j['task_type']} 待确认={len(j['needs_confirm'])}")
    if stale:
        print(f"⚠ 素材文件夹已不存在的任务（需人工处理，渲染会拒绝）：{stale}")
    print(f"队列: {q}")
    print(f"当前队列任务总数: {len(iter_jobs(root))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
