#!/usr/bin/env python3
"""把逐任务质检 JSON（/tmp/qc_results/*.json）汇总为任务根目录下的 HTML 报告。

用法:
  python3 make_report.py --results-dir <dir> --qc-dir <dir> --root <task_root> [--out <task_root>/qc-report.html]

每个结果 JSON 结构（见 references/qc-rubric.md）:
  id, folder, video_file, status(已存在/已生成/生成失败/待处理), scores{A1..E3,A..E,total},
  visual_quality, motion_consistency, prompt_execution, issues[], conclusion, recommendation,
  duration_target, duration_actual, node_id, resource_id, sha256
"""
import argparse
import datetime
import glob
import html
import json
import os
import re
import shutil
import sys

DIMS = [("A", "身份/发型妆造", 25), ("B", "服装/身体/动作/场景", 25),
        ("C", "时序与时长", 20), ("D", "提示词执行", 20), ("E", "画质与稳定性", 10)]
SUBS = {
    "A": [("A1", "蓝发还原", 10), ("A2", "脸部身份", 8), ("A3", "妆造配饰", 7)],
    "B": [("B1", "服装还原", 8), ("B2", "身体与遮挡", 6), ("B3", "动作同步", 7), ("B4", "场景与镜头", 4)],
    "C": [("C1", "时长准确", 8), ("C2", "帧映射连续", 8), ("C3", "结尾处理", 4)],
    "D": [("D1", "核心指令", 10), ("D2", "负向约束", 5), ("D3", "细节指令", 5)],
    "E": [("E1", "清晰度/画质", 4), ("E2", "稳定性", 3), ("E3", "画面完整", 3)],
}


def esc(s):
    return html.escape(str(s if s is not None else ""))


def natural_key(s):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", str(s))]


REC_KEYS = ("有条件通过", "重新生成", "待用户决策", "通过", "返工")


def rec_key(rec):
    """归一处置建议：允许带备注（如「通过（建议备注：…）」），按前缀识别标准档位。"""
    s = str(rec or "").strip()
    for k in REC_KEYS:
        if s.startswith(k):
            return k
    return s


def badge(rec):
    cls = {"通过": "ok", "有条件通过": "warn", "返工": "mid", "重新生成": "bad", "待用户决策": "warn"}.get(rec_key(rec), "warn")
    return f'<span class="badge {cls}">{esc(rec)}</span>'


def expected_rec_key(total):
    """按总分档位推断处置建议（与 references/qc-rubric.md 一致）。"""
    try:
        t = float(total)
    except (TypeError, ValueError):
        return ""
    if t >= 85:
        return "通过"
    if t >= 75:
        return "有条件通过"
    if t >= 60:
        return "返工"
    return "重新生成"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--results-dir", required=True)
    ap.add_argument("--qc-dir", default="/tmp/qc")
    ap.add_argument("--root", required=True)
    ap.add_argument("--out", default=None)
    ap.add_argument("--title", default="即梦蓝色头发变装批次 · 质检报告")
    a = ap.parse_args()
    out_path = a.out or os.path.join(a.root, "qc-report.html")
    art_root = os.path.join(a.root, "qc-artifacts")
    os.makedirs(art_root, exist_ok=True)

    results = []
    for p in sorted(glob.glob(os.path.join(a.results_dir, "*.json"))):
        with open(p, encoding="utf-8") as f:
            results.append(json.load(f))
    results.sort(key=lambda r: natural_key(r.get("id", "")))

    # 轻量校验（字段/分项加总/建议档位）：只打印告警，不阻断出报告
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from validate_results import validate_results
        errs, warns = validate_results(results, qc_dir=a.qc_dir)
        for w in warns:
            print(f"[validate][WARN] {w}", file=sys.stderr)
        for e in errs:
            print(f"[validate][ERROR] {e}", file=sys.stderr)
    except Exception as ex:  # 校验器不可用不影响出报告
        print(f"[validate] skipped: {ex}", file=sys.stderr)

    # 拷贝质检图到任务根目录（HTML 可用相对路径）
    for r in results:
        src = os.path.join(a.qc_dir, str(r.get("id")))
        dst = os.path.join(art_root, str(r.get("id")))
        if os.path.isdir(src):
            os.makedirs(dst, exist_ok=True)
            for n in ("sheet_cmp.jpg", "sheet_out.jpg", "heads.jpg", "corners.jpg", "metrics.json"):
                sp = os.path.join(src, n)
                if os.path.exists(sp):
                    shutil.copy(sp, os.path.join(dst, n))

    n = len(results)
    done = [r for r in results if r.get("status") in ("已存在", "已生成")]
    passed = [r for r in results if rec_key(r.get("recommendation")) in ("通过", "有条件通过")]
    avg = sum((r.get("scores", {}).get("total", 0)) for r in results) / n if n else 0
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")

    H = []
    H.append("<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>")
    H.append(f"<title>{esc(a.title)}</title>")
    H.append("""<style>
body{font-family:-apple-system,'PingFang SC','Microsoft YaHei',sans-serif;margin:0;background:#f5f6f8;color:#1c2330;line-height:1.55}
.wrap{max-width:1320px;margin:0 auto;padding:28px 22px 60px}
h1{font-size:24px;margin:0 0 6px} h2{font-size:18px;margin:34px 0 10px;border-left:4px solid #3b6ef5;padding-left:10px}
.sub{color:#5a6475;font-size:13px}
.cards{display:flex;gap:14px;flex-wrap:wrap;margin:18px 0 6px}
.card{background:#fff;border-radius:10px;padding:14px 18px;min-width:150px;box-shadow:0 1px 3px rgba(0,0,0,.06)}
.card .k{font-size:12px;color:#6b7585} .card .v{font-size:24px;font-weight:700}
table{border-collapse:collapse;width:100%;background:#fff;border-radius:10px;overflow:hidden;box-shadow:0 1px 3px rgba(0,0,0,.06);font-size:13px}
th,td{padding:9px 10px;border-bottom:1px solid #edf0f4;text-align:left;vertical-align:top}
th{background:#2b3a55;color:#fff;font-weight:600;white-space:nowrap;position:sticky;top:0}
tr:nth-child(even) td{background:#fafbfd}
.badge{display:inline-block;padding:2px 9px;border-radius:99px;font-size:12px;font-weight:600;white-space:nowrap}
.ok{background:#e3f7ea;color:#146c36}.warn{background:#fff4d8;color:#8a5a00}.mid{background:#ffe8d9;color:#9a4700}.bad{background:#fde3e3;color:#a41d1d}
.score{font-weight:700;font-size:15px}
.tblwrap{overflow-x:auto;border-radius:10px}
.detail{background:#fff;border-radius:12px;padding:18px 20px;margin:16px 0;box-shadow:0 1px 3px rgba(0,0,0,.06)}
.detail h3{margin:0 0 4px;font-size:16px}
.meta{color:#6b7585;font-size:12px;margin-bottom:10px}
.dgrid{display:flex;gap:18px;flex-wrap:wrap}
.dcol{flex:1 1 360px;min-width:300px}
.small td,.small th{padding:5px 8px;font-size:12px;box-shadow:none}
.imgs{display:flex;gap:10px;flex-wrap:wrap;margin-top:10px}
.imgs figure{margin:0;flex:1 1 300px} .imgs img{max-width:100%;border-radius:8px;border:1px solid #e3e7ee}
figcaption{font-size:11px;color:#6b7585;margin-top:3px}
ul{margin:4px 0 0 18px;padding:0} code{background:#eef1f6;padding:1px 5px;border-radius:4px;font-size:12px}
.rubric{font-size:12.5px} .rubric td,.rubric th{padding:6px 8px}
.note{font-size:12px;color:#6b7585;margin-top:8px}
</style></head><body><div class='wrap'>""")
    H.append(f"<h1>{esc(a.title)}</h1><div class='sub'>任务根目录：{esc(a.root)} ｜ 生成时间：{now} ｜ 评分口径：100 分制（见 references/qc-rubric.md）；质检不评价音频，AI生成水印不扣分</div>")
    H.append("<div class='cards'>")
    H.append(f"<div class='card'><div class='k'>任务总数</div><div class='v'>{n}</div></div>")
    H.append(f"<div class='card'><div class='k'>已出片</div><div class='v'>{len(done)}</div></div>")
    H.append(f"<div class='card'><div class='k'>建议通过（含条件通过）</div><div class='v'>{len(passed)}</div></div>")
    H.append(f"<div class='card'><div class='k'>平均分</div><div class='v'>{avg:.1f}</div></div>")
    H.append("</div>")

    # ---------- 总览表 ----------
    H.append("<h2>一、汇总总表</h2><div class='tblwrap'><table><thead><tr>"
             "<th>任务文件夹</th><th>视频文件</th><th>视频状态</th><th>综合评分</th><th>画面质量评价</th>"
             "<th>动作与一致性评价</th><th>提示词执行情况</th><th>瑕疵或异常说明</th><th>最终质检结论</th><th>是否建议通过</th>"
             "</tr></thead><tbody>")
    for r in results:
        sc = r.get("scores", {})
        issues = "；".join(r.get("issues", [])) or "无"
        H.append("<tr>"
                 f"<td><b>{esc(r.get('folder'))}</b><div class='sub'>{esc(r.get('id'))}</div></td>"
                 f"<td>{esc(r.get('video_file') or '—')}</td>"
                 f"<td>{esc(r.get('status'))}</td>"
                 f"<td><span class='score'>{esc(sc.get('total', r.get('total', '—')))}</span><div class='sub'>"
                 + " / ".join(f"{d}:{esc(sc.get(d, '—'))}" for d, _, _ in DIMS) + "</div></td>"
                 f"<td>{esc(r.get('visual_quality'))}</td>"
                 f"<td>{esc(r.get('motion_consistency'))}</td>"
                 f"<td>{esc(r.get('prompt_execution'))}</td>"
                 f"<td>{esc(issues)}</td>"
                 f"<td>{esc(r.get('conclusion'))}</td>"
                 f"<td>{badge(r.get('recommendation'))}</td>"
                 "</tr>")
    H.append("</tbody></table></div>")

    # ---------- 逐任务详情 ----------
    H.append("<h2>二、逐任务质检明细</h2>")
    for r in results:
        sc = r.get("scores", {})
        H.append("<div class='detail'>")
        tot = sc.get("total")
        sbadge = ""
        if tot is not None and tot != "":
            scls = {"通过": "ok", "有条件通过": "warn", "返工": "mid", "重新生成": "bad"}.get(
                expected_rec_key(tot), "warn")
            sbadge = f"<span class='badge {scls}' style='margin-left:6px'>{esc(tot)} 分</span>"
        else:
            sbadge = "<span class='badge warn' style='margin-left:6px'>无评分</span>"
        H.append(f"<h3>{esc(r.get('id'))} · {esc(r.get('folder'))} {sbadge} {badge(r.get('recommendation'))}</h3>")
        meta = [f"视频：{esc(r.get('video_file'))}", f"状态：{esc(r.get('status'))}"]
        if r.get("duration_target") is not None:
            meta.append(f"时长：成片 {esc(r.get('duration_actual'))}s / 目标 {esc(r.get('duration_target'))}s")
        if r.get("node_id"):
            meta.append(f"节点：{esc(r.get('node_id'))}")
        if r.get("resource_id"):
            meta.append(f"资源：{esc(r.get('resource_id'))}")
        if r.get("sha256"):
            meta.append(f"sha256：{esc(str(r.get('sha256'))[:16])}…")
        H.append("<div class='meta'>" + " ｜ ".join(meta) + "</div>")
        H.append("<div class='dgrid'><div class='dcol'>")
        H.append("<table class='small rubric'><thead><tr><th>维度</th><th>得分</th><th>满分</th><th>子项</th></tr></thead><tbody>")
        for d, name, mx in DIMS:
            subs = "，".join(f"{esc(sn)}={esc(sc.get(k, '—'))}" for k, sn, _ in SUBS[d])
            H.append(f"<tr><td><b>{esc(name)}</b></td><td>{esc(sc.get(d, '—'))}</td><td>{mx}</td><td>{subs}</td></tr>")
        H.append("</tbody></table>")
        H.append("</div><div class='dcol'>")
        H.append(f"<p><b>画面质量评价：</b>{esc(r.get('visual_quality'))}</p>")
        H.append(f"<p><b>动作与一致性评价：</b>{esc(r.get('motion_consistency'))}</p>")
        H.append(f"<p><b>提示词执行情况：</b>{esc(r.get('prompt_execution'))}</p>")
        iss = r.get("issues", [])
        H.append("<p><b>瑕疵或异常说明：</b></p>" + ("<ul>" + "".join(f"<li>{esc(i)}</li>" for i in iss) + "</ul>" if iss else "<p>无</p>"))
        H.append(f"<p><b>最终质检结论：</b>{esc(r.get('conclusion'))} <b style='margin-left:8px'>处置建议：</b>{badge(r.get('recommendation'))}</p>")
        H.append("</div></div>")
        rel = f"qc-artifacts/{esc(r.get('id'))}"
        if os.path.isdir(os.path.join(art_root, str(r.get("id")))):
            H.append("<div class='imgs'>")
            for fn, cap in (("sheet_cmp.jpg", "成片 vs 原片（按时间映射）"), ("sheet_out.jpg", "成片接触表"),
                            ("heads.jpg", "头部/发型裁剪"), ("corners.jpg", "四角/底部（水印检查）")):
                if os.path.exists(os.path.join(art_root, str(r.get("id")), fn)):
                    H.append(f"<figure><a href='{rel}/{fn}' target='_blank'><img src='{rel}/{fn}' loading='lazy'></a><figcaption>{cap}</figcaption></figure>")
            H.append("</div>")
        H.append("</div>")

    # ---------- 评分标准 ----------
    H.append("<h2>三、评分标准（全批统一）</h2><div class='tblwrap'><table class='rubric'><thead><tr><th>一级维度</th><th>满分</th><th>子项（满分）</th><th>观测点</th></tr></thead><tbody>")
    obs = {
        "A": "蓝发是否稳定还原、脸部身份一致、妆造配饰符合参考",
        "B": "服装款式颜色正确、身体比例与遮挡处理自然、逐拍动作同步、场景镜头一致",
        "C": "成片时长=ceil(原时长)±0.3s、2fps 映射连续单调无跳段/倒放、强切点保留、结尾补充自然",
        "D": "逐条核对提示词核心约束与负向约束、细节指令；未新增人物/文字/水印/物件",
        "E": "清晰度/噪点/闪烁/伪影、全片稳定性、无黑帧异常屏",
    }
    for d, name, mx in DIMS:
        subs = "；".join(f"{sn} {k} {m}" for k, sn, m in SUBS[d])
        H.append(f"<tr><td><b>{esc(name)}（{d}）</b></td><td>{mx}</td><td>{esc(subs)}</td><td>{esc(obs[d])}</td></tr>")
    H.append("</tbody></table></div>")
    H.append("<p class='note'>处置建议：≥85 通过；75–84 有条件通过（可用，附瑕疵）；60–74 返工（局部修补/重剪）；&lt;60 或命中致命项（蓝发失效、换脸崩坏、服装错误、时长偏差&gt;1s、时间轴断裂/循环、核心动作未执行）→ 重新生成。质检不评价音频；成片自带「AI生成」水印为预期，不扣分。</p>")
    H.append("</div></body></html>")

    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(H))
    print(f"wrote {out_path} ({len(results)} tasks)")


if __name__ == "__main__":
    main()
