#!/usr/bin/env python3
"""批次执行进度页生成器（自包含单文件 HTML）。

把 `_batch/` 里的真实状态渲染成一页可交付的进度快照：
  * 每个任务一行：类型 / 状态 / **完成时间** / 做法 / 验收 / 备注
  * 完成时间取「交付成片的文件 mtime」（拿不到时退到最后一个步骤的时间，再退到 job.json 的 mtime）
  * 已上传 AIGC 的任务从 `_batch/uploaded_assets.json` 取 asset id / 标题
  * 手写叙述（决策、踩坑、时间线、关键路径、逐任务补充说明）从
    `_batch/progress_notes.json` 读取；没有这个文件也能跑（自动统计口径）

用法：
  $VPY batch_progress.py --root "$ROOT"                     # 写 $ROOT/执行进度.html
  $VPY batch_progress.py --root "$ROOT" --out /tmp/p.html   # 指定输出
  $VPY batch_progress.py --root "$ROOT" --title "批次标题" --notes "$ROOT/_batch/progress_notes.json"

约束（与本流水线其它脚本一致）：
  * 页面必须自包含：样式内联、不引用任何本地文件、不引外链（要能直接发给别人看）
  * 只读 `_batch/` 与素材文件夹，不改任何任务状态
"""
from __future__ import annotations

import argparse
import json
import os
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent


# ---------------------------------------------------------------- 数据读取

def load_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def fmt_ts(ts: float | None) -> str:
    if not ts:
        return "—"
    return datetime.fromtimestamp(ts).strftime("%m-%d %H:%M")


def fmt_iso(ts: float | None) -> str:
    if not ts:
        return "—"
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")


def job_completed_at(job: dict) -> float | None:
    """完成时间：交付文件的 mtime → 最后一步的时间 → job.json mtime。"""
    times = []
    for p in job.get("delivered") or []:
        try:
            times.append(os.path.getmtime(p))
        except OSError:
            pass
    if times:
        return max(times)
    steps = job.get("steps") or []
    if steps:
        last = max(steps, key=lambda s: s.get("started_at") or "")
        t = last.get("started_at")
        if t:
            for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
                try:
                    return datetime.strptime(t, fmt).timestamp()
                except ValueError:
                    continue
    return None


def collect(root: Path):
    """扫 _batch/*/job.json，按目录名排序返回任务列表。"""
    bdir = root / "_batch"
    jobs = []
    if not bdir.is_dir():
        return jobs
    for jd in sorted(bdir.iterdir()):
        jf = jd / "job.json"
        if not jd.is_dir() or not jf.is_file():
            continue
        job = load_json(jf, {}) or {}
        if not job.get("job_id"):
            continue
        spec = job.get("spec") or {}
        plan = job.get("plan") or {}
        jobs.append({
            "id": job["job_id"],
            "job": job,
            "spec": spec,
            "plan": plan,
            "dir": jd,
            "completed_at": job_completed_at(job) if job.get("delivered") else None,
            "approved": bool(spec.get("approved")),
            "rendered": bool(job.get("final")) or (job.get("status") in ("rendered", "delivered")),
            "delivered": bool(job.get("delivered")),
            "skipped": bool(job.get("skip")),
            "type": spec.get("task_type") or plan.get("task_type") or job.get("task_type") or "待定",
            "variant": spec.get("variant") or plan.get("variant") or "",
            "headline": plan.get("headline") or "",
            "renamed": bool(str(job.get("folder") or "").rsplit("/", 1)[-1].startswith("done-")),
        })
    return jobs


def uploaded_map(root: Path) -> dict:
    data = load_json(root / "_batch" / "uploaded_assets.json", {}) or {}
    out = {}
    for a in data.get("assets") or []:
        if a.get("job_id"):
            out[a["job_id"]] = a
    return out


# ---------------------------------------------------------------- 页面渲染

CSS = """
:root{--bg:#fafafa;--card:#fff;--line:#e6e6ea;--line-soft:#f0f0f3;--text:#14171e;--body:#3a4256;
--muted:#6b7280;--dim:#9aa1ab;--accent:#10b981;--accent-soft:rgba(16,185,129,.10);--warn:#d97706;
--warn-soft:rgba(245,158,11,.13);--idle:#a1a1aa;--idle-soft:rgba(161,161,170,.13);--risk:#e11d48;
--risk-soft:rgba(244,63,94,.09)}
*{box-sizing:border-box}
html,body{margin:0}
body{background:var(--bg);color:var(--text);font-family:'Outfit','PingFang SC','Hiragino Sans GB','Microsoft YaHei',sans-serif;font-size:14px;line-height:1.6;-webkit-font-smoothing:antialiased}
.wrap{max-width:1080px;margin:0 auto;padding:28px 24px 64px}
.mono{font-family:'JetBrains Mono',ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12.5px;overflow-wrap:anywhere}
.sub,.paths li,.kv dd,.lead p{overflow-wrap:anywhere}
header{display:flex;flex-wrap:wrap;gap:12px 24px;align-items:flex-end;justify-content:space-between;padding-bottom:18px;border-bottom:1px solid var(--line)}
h1{font-size:28px;line-weight:600;letter-spacing:-.01em;margin:0;overflow-wrap:anywhere;word-break:break-word}
.sub{color:var(--muted);margin:6px 0 0}
.stamp{color:var(--dim);font-size:12.5px;text-align:right}
.stamp b{color:var(--body);font-weight:500}
.lead{margin:22px 0 0;padding:14px 16px;border:1px solid var(--line);border-radius:14px;background:var(--card);display:flex;gap:12px;align-items:flex-start}
.lead svg{flex:none;margin-top:2px;color:var(--warn)}
.lead p{margin:0;color:var(--body)}
.lead b{color:var(--text);font-weight:600}
section{margin-top:40px}
h2{font-size:20px;font-weight:600;margin:0 0 4px;display:flex;align-items:center;gap:8px}
h2 svg{color:var(--accent)}
.h2note{color:var(--muted);margin:0 0 16px;font-size:13px}
.steps{display:grid;grid-template-columns:repeat(4,1fr);gap:8px}
.step{border:1px solid var(--line);border-radius:12px;padding:12px 14px;background:var(--card)}
.step .dot{width:22px;height:22px;border-radius:999px;display:flex;align-items:center;justify-content:center;margin-bottom:8px}
.step.done .dot{background:var(--accent-soft);color:var(--accent)}
.step.now .dot{background:var(--warn-soft);color:var(--warn)}
.step.wait .dot{background:var(--idle-soft);color:var(--idle)}
.step .t{font-weight:600;margin-bottom:2px}
.step .d{color:var(--muted);font-size:12.5px}
.rail{height:3px;border-radius:999px;background:var(--line-soft);margin-top:14px;overflow:hidden}
.rail i{display:block;height:100%;background:var(--accent)}
.card{border:1px solid var(--line);border-radius:14px;background:var(--card);padding:16px 18px}
.bench{display:grid;grid-template-columns:170px 1fr 84px;gap:12px;align-items:center;padding:7px 0}
.bench-label{color:var(--body);font-size:13px}
.bench-track{height:8px;border-radius:999px;background:var(--line-soft);overflow:hidden}
.bench-fill{height:100%;background:var(--accent);border-radius:999px}
.bench-fill.zero{background:var(--line-soft)}
.bench-val{text-align:right;font-size:13px;font-variant-numeric:tabular-nums;color:var(--body)}
.chips{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:14px}
.chip{border:1px solid var(--line);background:var(--card);border-radius:999px;padding:6px 14px;font:inherit;font-size:13px;color:var(--body);cursor:pointer}
.chip[aria-pressed="true"]{background:var(--text);border-color:var(--text);color:#fff}
table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--line);border-radius:14px;overflow:hidden}
th{font-size:12.5px;color:var(--muted);font-weight:500;text-align:left;padding:10px 12px;border-bottom:1px solid var(--line);white-space:nowrap}
td{padding:12px;border-bottom:1px solid var(--line-soft);vertical-align:top;font-size:13px}
tbody tr:last-child td{border-bottom:none}
td.name{font-weight:600;min-width:104px;max-width:220px;overflow-wrap:anywhere}
td.name .sub2{display:block;color:var(--muted);font-weight:400;font-size:12px;margin-top:2px;white-space:normal}
td.done{color:var(--body);white-space:nowrap;font-variant-numeric:tabular-nums;font-family:'JetBrains Mono',ui-monospace,monospace;font-size:12px}
td.how{color:var(--body);min-width:220px}
td.qa{color:var(--body);min-width:120px;white-space:normal;overflow-wrap:anywhere}
td.note{color:var(--muted);min-width:150px}
/* 任务表内容很长时（做法/验收/备注），表格自己横向滚动，不把整页撑出横向溢出 */
.tablewrap{overflow-x:auto;-webkit-overflow-scrolling:touch}
.tag{display:inline-flex;align-items:center;gap:5px;border-radius:999px;padding:2px 9px;font-size:12px;font-weight:500;white-space:nowrap;margin:0 4px 4px 0}
.tag.ok{background:var(--accent-soft);color:#047857}
.tag.run{background:var(--warn-soft);color:#b45309}
.tag.wait{background:var(--idle-soft);color:#52525b}
.tag.risk{background:var(--risk-soft);color:#be123c}
.ttype{display:inline-block;border:1px solid var(--line);border-radius:6px;padding:1px 7px;font-size:12px;color:var(--body);white-space:nowrap}
.rewritten{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:10px}
.rw-card{border:1px solid var(--line);border-radius:12px;padding:12px 14px;background:var(--card)}
.rw-head{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:8px}
.rw-sub{color:var(--muted);font-size:12px}
.rw-row{display:flex;justify-content:space-between;gap:12px;padding:3px 0;font-size:12.5px;color:var(--body)}
.rw-row span:first-child{color:var(--muted)}
.rw-bar{height:3px;border-radius:999px;background:var(--accent);margin-top:10px}
.kv{margin:0;display:grid;grid-template-columns:150px 1fr;gap:10px 18px}
.kv dt{color:var(--muted);font-size:13px}
.kv dd{margin:0}
.timeline{margin:0;padding-left:20px}
.timeline li{margin:0 0 12px}
.timeline li.wait{color:var(--muted)}
.paths{margin:0;padding-left:18px}
.paths li{margin:0 0 6px}
footer{margin-top:44px;padding-top:16px;border-top:1px solid var(--line);color:var(--dim);font-size:12.5px}
@media (max-width:820px){
 table,tbody{display:block;width:100%}
 .wrap{padding:20px 16px 48px}
 .steps{grid-template-columns:repeat(2,1fr)}
 .bench{grid-template-columns:1fr 60px;gap:6px 10px}
 .bench-track{grid-column:1/-1}
 .kv{grid-template-columns:1fr}
 thead{display:none}
 tbody tr{display:block;border-bottom:1px solid var(--line);padding:12px 14px}
 tbody tr:last-child{border-bottom:none}
 td{border:none;padding:3px 0;display:flex;gap:10px}
 td::before{content:attr(data-label);flex:none;width:74px;color:var(--dim);font-size:12px}
 td.name{font-size:14px;white-space:normal;overflow-wrap:anywhere;min-width:0;max-width:none}
 td.done{white-space:normal}
 td.how,td.qa,td.note{min-width:0}
 /* 备注格里是「标签 + 文字 + <br> + AIGC id」混排：手机端若仍是 flex，三者会被挤成三列，
    长备注会把 AIGC id 压成一字一行。改成整块流式排版，标签行单独一行。 */
 td.note{display:block}
 td.note::before{display:block;width:auto;margin-bottom:2px}
}
"""

SCRIPT = """
(function(){
  var chips=document.querySelectorAll('.chip'),rows=document.querySelectorAll('#jobs tbody tr');
  chips.forEach(function(c){c.addEventListener('click',function(){
    chips.forEach(function(x){x.setAttribute('aria-pressed',String(x===c))});
    var f=c.dataset.filter;
    rows.forEach(function(r){r.style.display=(f==='all'||r.dataset.status===f)?'':'none')});
  })});
})();
"""


def esc(text) -> str:
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def tag(text: str, kind: str = "ok") -> str:
    return f'<span class="tag {kind}">{esc(text)}</span>'


def type_label(job: dict) -> str:
    if job.get("skipped"):
        return "—"
    t = job["type"]
    v = job.get("variant") or ""
    base = {1: "1 前段替换", 2: "2 前后拼接", 3: "3 整条底板", 4: "4 取用素材"}.get(t, str(t))
    if t == 3 and "restore" in v:
        base = "3 整条底板"
    return base


def build_page(root: Path, jobs: list, notes: dict, title: str) -> str:
    up = uploaded_map(root)
    n = len(jobs)
    done = [j for j in jobs if j["rendered"]]
    delivered = [j for j in jobs if j["delivered"]]
    skipped = [j for j in jobs if j.get("skipped")]
    approved = [j for j in jobs if j["approved"]]
    planned = sum(bool(j["plan"]) for j in jobs)
    reviewed = sum((j["job"].get("review") or {}).get("pass") is True for j in jobs)
    up = {j["id"]: up[j["id"]] for j in delivered if j["id"] in up and
          (not j["job"].get("render_key") or
           (j["job"].get("review") or {}).get("sha256") == up[j["id"]].get("sha256"))}
    upl = list(up)
    renamed = sum(1 for j in jobs if j.get("renamed"))
    # 收尾状态看盘上事实：chain/ 里的大件中间产物（底板/LaMa 板/ffv1 取帧片/遮罩）还在就是「待清理」
    heavy = 0
    for j in jobs:
        cdir = j["dir"] / "chain"
        if not cdir.is_dir():
            continue
        for pat in ("base_plate.mp4", "plate_clean.mp4", "src_f*.mkv", "mask_L*.png"):
            heavy += len(list(cdir.glob(pat)))
    cleanup_state = "试验产物已清理" if heavy == 0 else f"试验产物待清理（剩 {heavy} 件）"
    times = [j["completed_at"] for j in jobs if j["completed_at"]]
    batch_done = max(times) if times and len(delivered) + len(skipped) == n else None
    now = time.time()

    jn = notes.get("jobs") or {}
    out = []
    A = out.append

    A('<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">')
    A('<meta name="viewport" content="width=device-width,initial-scale=1">')
    A(f'<title>{esc(title)}</title><style>{CSS}</style></head><body><div class="wrap">')

    # header
    A('<header><div>')
    A(f'<h1>{esc(title)}</h1>')
    A(f'<p class="sub">成片目录 <span class="mono">{esc(root)}</span> · {n} 个任务</p>')
    A('</div><div class="stamp">最后更新<br><b>' + fmt_iso(now) + '</b><br>批次完成时间<br><b>'
      + fmt_iso(batch_done) + '</b></div></header>')

    # lead
    A('<div class="lead"><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
      'stroke-width="2"><circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/></svg><p>')
    A(notes.get("lead") or (
        f'<b>{n} 个任务已渲染 {len(done)} 个、已交付 {len(delivered)} 个、已上传 AIGC {len(upl)} 个。</b>'
        f'页面由 <span class="mono">batch_progress.py</span> 依据 <span class="mono">_batch/</span> 的真实状态生成，'
        f'完成时间取交付成片的文件时间。'))
    A('</p></div>')

    # pipeline
    A('<section><h2>流水线阶段</h2>')
    A(f'<p class="h2note">{esc(notes.get("pipeline_note") or "每个阶段的完成度由 job.json 状态自动统计。")}</p>')
    A('<div class="steps">')
    def stage(name, count, label):
        state = "done" if n and count == n else "now" if count else "wait"
        return {"t": name, "d": f"{count}/{n} {label}", "s": state}

    stages = notes.get("stages") or [
        stage("扫描建队列", n, "个任务"),
        stage("出剪辑计划", planned, "份计划"),
        stage("合并 + 批准", len(approved), "已批准"),
        stage("渲染", len(done), "已渲染"),
        stage("机器验收", reviewed, "通过"),
        stage("目视及交付", len(delivered), "已交付"),
        stage("上传 AIGC", len(upl), "已入库"),
        stage("收尾", renamed, "已标记"),
    ]
    for st in stages:
        s = st.get("s", "done")
        icon = ("<svg width=\"13\" height=\"13\" viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" "
                "stroke-width=\"3\" stroke-linecap=\"round\" stroke-linejoin=\"round\"><path d=\"M20 6 9 17l-5-5\"/></svg>"
                if s == "done" else
                "<svg width=\"13\" height=\"13\" viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" "
                "stroke-width=\"2.4\" stroke-linecap=\"round\" stroke-linejoin=\"round\"><path d=\"M12 6v6l4 2\"/></svg>")
        A(f'<div class="step {s}"><div class="dot">{icon}</div><div class="t">{esc(st.get("t",""))}</div>'
          f'<div class="d">{esc(st.get("d",""))}</div></div>')
    A('</div>')
    pct = int(round(100 * len(upl) / n)) if n else 0
    A(f'<div class="rail"><i style="width:{pct}%"></i></div></section>')

    # benches
    A('<section><h2>阶段完成度</h2>')
    A(f'<p class="h2note">按任务数计（{n} 个任务）。</p><div class="card">')
    benches = notes.get("benches") or [
        ("已渲染成片", len(done), n),
        ("已交付到素材文件夹", len(delivered), n),
        ("已上传 AIGC", len(upl), n),
    ]
    for label, a, b in benches:
        w = int(round(100 * a / b)) if b else 0
        A(f'<div class="bench"><span class="bench-label">{esc(label)}</span>'
          f'<div class="bench-track"><div class="bench-fill" style="width:{w}%"></div></div>'
          f'<span class="bench-val">{a} / {b}</span></div>')
    A('</div></section>')

    # task table
    A('<section><h2>任务清单</h2>')
    A(f'<p class="h2note">{esc(notes.get("table_note") or "完成时间＝该任务交付成片的文件时间。")}</p>')
    A('<div class="chips">'
      f'<button class="chip" data-filter="all" aria-pressed="true">全部（{n}）</button>'
      f'<button class="chip" data-filter="ok" aria-pressed="false">已交付（{len(delivered)}）</button>'
      f'<button class="chip" data-filter="run" aria-pressed="false">未完成（{n - len(delivered) - len(skipped)}）</button>'
      + (f'<button class="chip" data-filter="skip" aria-pressed="false">已跳过（{len(skipped)}）</button>'
         if skipped else '')
      + '</div>')
    A('<div class="tablewrap"><table id="jobs"><thead><tr><th>任务</th><th>类型</th><th>状态</th><th>完成时间</th>'
      '<th>做法</th><th>验收</th><th>备注</th></tr></thead><tbody>')
    for j in jobs:
        over = jn.get(j["id"]) or {}
        if j.get("skipped"):
            st, tags = "skip", tag("已跳过", "wait")
        else:
            st = "ok" if j["delivered"] else "run"
            tags = tag("已交付" if j["delivered"] else ("已渲染" if j["rendered"] else "待渲染"),
                       "ok" if j["delivered"] else ("run" if j["rendered"] else "wait"))
            if j["job"].get("status") == "hold":
                tags = tag("暂缓", "risk")
            elif j["job"].get("status") == "reviewed":
                tags = tag("待交付", "run")
        a = up.get(j["id"])
        if a:
            tags += tag("已上传", "ok")
        how = over.get("how") or j["headline"] or "—"
        qa = over.get("qa") or "—"
        note = over.get("note") or ""
        if a:
            note = (note + "<br>" if note else "") + f'<span class="mono">AIGC {str(a.get("id",""))[:8]}</span>'
        A(f'<tr data-status="{st}">')
        A(f'<td class="name" data-label="任务">{esc(over.get("name") or j["id"])}</td>')
        A(f'<td data-label="类型"><span class="ttype">{esc(type_label(j))}</span></td>')
        A(f'<td data-label="状态">{tags}</td>')
        A(f'<td class="done" data-label="完成时间">{fmt_ts(j["completed_at"])}</td>')
        A(f'<td class="how" data-label="做法">{how}</td>')
        A(f'<td class="qa" data-label="验收">{esc(qa)}</td>')
        A(f'<td class="note" data-label="备注">{note}</td>')
        A('</tr>')
    A('</tbody></table></div></section>')

    # notes-driven sections
    def kv_section(title, items):
        if not items:
            return
        A(f'<section><h2>{esc(title)}</h2><div class="card"><dl class="kv">')
        for dt, dd in items:
            A(f'<dt>{esc(dt)}</dt><dd>{dd}</dd>')
        A('</dl></div></section>')

    if notes.get("rewritten"):
        A('<section><h2>重写任务（已渲染 + 已验收）</h2>')
        A(f'<p class="h2note">{esc(notes.get("rewritten_note") or "")}</p>')
        A('<div class="rewritten">')
        for r in notes["rewritten"]:
            A('<div class="rw-card">')
            A(f'<div class="rw-head"><b>{esc(r.get("name",""))}</b>'
              + (tag(r.get("status", "已交付"), "ok") if r.get("status") else "")
              + (f'<span class="rw-sub">{esc(r["sub"])}</span>' if r.get("sub") else "")
              + '</div>')
            for k, v in (r.get("rows") or []):
                A(f'<div class="rw-row"><span>{esc(k)}</span><span>{esc(v)}</span></div>')
            A('<div class="rw-bar"></div>')
            A('</div>')
        A('</div></section>')

    kv_section("你已拍板的决策", notes.get("decisions"))
    kv_section("本轮修掉的问题", notes.get("problems"))

    if notes.get("timeline"):
        A('<section><h2>接下来会发生什么</h2><ol class="timeline">')
        for item in notes["timeline"]:
            if isinstance(item, dict):
                wait = " wait" if item.get("wait") else ""
                A(f'<li class="{wait.strip()}"><strong>{item.get("t","")}</strong><p>{item.get("d","")}</p></li>')
            else:
                A(f'<li>{esc(item)}</li>')
        A('</ol></section>')

    if notes.get("paths"):
        A('<section><h2>关键路径</h2><ul class="paths">')
        for label, path in notes["paths"]:
            A(f'<li><b>{esc(label)}</b>　<span class="mono">{esc(path)}</span></li>')
        A('</ul></section>')

    A('<footer>本页由 <span class="mono">batch_progress.py</span> 生成的<b>快照</b>，不会自动刷新；'
      f'每次里程碑变化后重跑脚本覆盖同一文件。生成时间 {fmt_iso(now)}（本地时区）；'
      f'批次完成时间 {fmt_iso(batch_done)}。</footer>')
    A('</div><script>' + SCRIPT + '</script></body></html>')
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", required=True, type=Path, help="成片目录（含 _batch/）")
    ap.add_argument("--out", default="", help="输出 HTML 路径（默认 <root>/执行进度.html）")
    ap.add_argument("--title", default="", help="页面标题（默认「<目录名> 变装批次 · 执行进度」）")
    ap.add_argument("--notes", default="", help="叙述文件 JSON（默认 <root>/_batch/progress_notes.json）")
    args = ap.parse_args()

    root = args.root.expanduser().resolve()
    if not (root / "_batch").is_dir():
        print(f"不是批次目录（缺 _batch/）：{root}", file=os.sys.stderr)
        return 2
    notes_path = Path(args.notes).expanduser() if args.notes else (root / "_batch" / "progress_notes.json")
    notes = load_json(notes_path, {}) or {}
    jobs = collect(root)
    if not jobs:
        print(f"_batch/ 下没有任务：{root}", file=os.sys.stderr)
        return 3
    title = args.title or notes.get("title") or f"{root.name} 变装批次 · 执行进度"
    page = build_page(root, jobs, notes, title)
    out = Path(args.out).expanduser() if args.out else (root / "执行进度.html")
    out.write_text(page, encoding="utf-8")
    times = [j["completed_at"] for j in jobs if j["completed_at"]]
    batch_done = max(times) if times and all(j.get("delivered") or j.get("skipped") for j in jobs) else None
    print(f"已生成 {out}（{len(jobs)} 个任务 · 批次完成时间 {fmt_iso(batch_done)}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
