#!/usr/bin/env python3
"""生成批量审批页（_batch/board.html），可选本地服务把判定写回 job.json。

页面逻辑（改造后）：**agent 出计划 → 你只做批准**。
  1. 「剪辑计划」卡：agent 写好的人话步骤 + 每个判断的依据 + 风险。
  2. 「需你回答」：只有 agent 确实定不了的才出现，每题 2–4 个具体选项，默认选中推荐项。
  3. 「批准执行」/「驳回」：批准后 spec.approved=true，batch_render.py 立刻可跑。
  4. 「高级：原始字段」折叠区：想覆盖 agent 的判断时才展开（类型 / 变体 / 切点 / 区间 / 贴图）。
  5. QA 图：切点候选与密集缩略，点击放大。

两种用法：
  1) 只生成静态页（双击打开即可看；判定用「导出 JSON」下载，再交给 agent 写回）
     $VPY batch_board.py --root <root>
  2) 带写回的服务（推荐）：判定直接写进 _batch/<job>/job.json
     $VPY batch_board.py --root <root> --serve --port 8765
     浏览器打开 http://127.0.0.1:8765/board.html
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from om_batch_common import (  # noqa: E402
    batch_dir, is_skipped, iter_all_jobs, iter_jobs, save_job, skip_reason,
)
from batch_plan import apply_delivery_defaults, to_spec  # noqa: E402

PAGE = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>变装批量审批台</title>
<style>
:root{--bg:#0f1420;--panel:#171d2e;--line:#2a3350;--txt:#e8ecf6;--dim:#94a0bd;--acc:#5b8cff;--ok:#3ecf8e;--warn:#ffb547;--bad:#ff6b6b}
*{box-sizing:border-box}
body{margin:0;font:14px/1.55 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;background:var(--bg);color:var(--txt)}
header{display:flex;gap:10px;align-items:center;flex-wrap:wrap;padding:10px 16px;border-bottom:1px solid var(--line);position:sticky;top:0;background:var(--bg);z-index:5}
header h1{font-size:16px;margin:0;font-weight:600;white-space:nowrap}
header .sp{flex:1 1 auto;min-width:0}
header .small{white-space:nowrap}
button{background:var(--acc);color:#fff;border:0;border-radius:6px;padding:7px 12px;font-size:13px;cursor:pointer;white-space:nowrap}
button.ghost{background:transparent;border:1px solid var(--line);color:var(--txt)}
button.bad{background:transparent;border:1px solid #6b2b2b;color:var(--bad)}
button:disabled{opacity:.45;cursor:not-allowed}
select,input,textarea{background:#0e1322;color:var(--txt);border:1px solid var(--line);border-radius:6px;padding:6px 8px;font:inherit}
main{display:grid;grid-template-columns:minmax(240px,320px) 1fr;min-height:calc(100vh - 53px)}
aside{border-right:1px solid var(--line);overflow:auto;max-height:calc(100vh - 53px);min-width:0}
@media (max-width:820px){
  main{grid-template-columns:1fr}
  aside{border-right:0;border-bottom:1px solid var(--line);max-height:34vh}
  section{max-height:none}
  .imgs figure{max-width:100%}
}
.job{padding:10px 14px;border-bottom:1px solid var(--line);cursor:pointer}
.job:hover{background:#131a2b}
.job.on{background:#1b2440}
.job .n{font-weight:600;word-break:break-word;line-height:1.35}
.job .m{color:var(--dim);font-size:12px;margin-top:4px}
.tag{display:inline-block;padding:1px 6px;border-radius:10px;font-size:11px;border:1px solid var(--line);margin:2px 4px 0 0;white-space:nowrap}
.tag.ok{color:var(--ok);border-color:#1f6b4b}.tag.warn{color:var(--warn);border-color:#6b5320}.tag.bad{color:var(--bad);border-color:#6b2b2b}
.tag.acc{color:var(--acc);border-color:#2b3f6b}
section{padding:16px 20px;overflow:auto;max-height:calc(100vh - 53px);min-width:0}
h2{font-size:17px;margin:0 0 4px;word-break:break-word}
h3{font-size:13px;color:var(--dim);text-transform:uppercase;letter-spacing:.06em;margin:22px 0 8px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:12px 14px;margin-bottom:12px}
.card.plan{border-color:#2b3f6b}
table{width:100%;border-collapse:collapse;table-layout:auto}
td,th{padding:6px 8px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top;word-break:break-word}
th{color:var(--dim);font-weight:500;font-size:12px;white-space:nowrap}
.imgs{display:flex;gap:10px;flex-wrap:wrap}
.imgs figure{margin:0;background:#0b101d;border:1px solid var(--line);border-radius:8px;padding:6px;max-width:340px}
.imgs img{width:100%;display:block;border-radius:4px;cursor:zoom-in}
.imgs figcaption{color:var(--dim);font-size:11px;margin-top:4px;word-break:break-all}
.opt{display:flex;gap:8px;align-items:flex-start;padding:6px 8px;border:1px solid var(--line);border-radius:8px;margin-bottom:6px;cursor:pointer}
.opt:hover{background:#131a2b}
.opt input{margin-top:3px;flex:0 0 auto}
.need{color:var(--warn);font-size:12.5px;margin:3px 0}
.need:before{content:"• "}
.risk{color:#ffb547;font-size:12.5px;margin:3px 0}
.risk:before{content:"⚠ "}
.steps{margin:6px 0 0;padding-left:20px}
.steps li{margin:4px 0}
.dec{border-top:1px solid var(--line);padding:7px 0}
.dec:first-of-type{border-top:0}
.dec .t{color:var(--dim);font-size:12px}
.dec .c{font-weight:600}
.dec .e{color:var(--dim);font-size:12px}
.q{border:1px solid #6b5320;border-radius:10px;padding:10px 12px;margin-bottom:10px;background:#1b1a17}
.q .qt{font-weight:600;margin-bottom:6px}
.row{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:6px 0}
.headline{font-size:15px;font-weight:600;line-height:1.5}
details.adv{border:1px solid var(--line);border-radius:10px;padding:10px 14px;margin-bottom:12px;background:#131a2b}
details.adv summary{cursor:pointer;color:var(--dim);font-size:13px}
#lightbox{position:fixed;inset:0;background:rgba(0,0,0,.88);display:none;align-items:center;justify-content:center;z-index:20;padding:20px}
#lightbox img{max-width:100%;max-height:100%}
#toast{position:fixed;bottom:18px;right:18px;background:#1f6b4b;color:#fff;padding:9px 14px;border-radius:8px;display:none;z-index:30}
#toast.err{background:#6b2b2b}
.small{color:var(--dim);font-size:12px}
</style></head><body>
<header>
  <h1>变装批量审批台</h1>
  <span class="small" id="meta"></span>
  <span class="sp"></span>
  <select id="filter">
    <option value="all">全部任务</option>
    <option value="ready">计划就绪</option>
    <option value="question">需你回答</option>
    <option value="approved">已批准</option>
    <option value="rejected">已驳回</option>
    <option value="noplan">待出计划</option>
    <option value="skipped">已跳过</option>
  </select>
  <button class="ghost" id="export">导出判定 JSON</button>
  <button id="save">写回 job.json</button>
</header>
<main><aside id="list"></aside><section id="detail"></section></main>
<div id="lightbox"><img id="lbimg" alt=""></div>
<div id="toast"></div>
<script>
const DATA = __DATA__;
let SERVE = false;
const KEY = "om-transform-batch-decisions-v2";
let decisions = JSON.parse(localStorage.getItem(KEY) || "{}");
let current = null;

function saveLocal(){ localStorage.setItem(KEY, JSON.stringify(decisions)); }
function toast(msg, err){ const t=document.getElementById("toast"); t.textContent=msg; t.className=err?"err":""; t.style.display="block"; setTimeout(()=>t.style.display="none",3200); }
function esc(s){ return String(s).replace(/[&<>"]/g, c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c])); }
function dOf(id){ if(!decisions[id]) decisions[id]={job_id:id, approve:false, reject:false, notes:"", answers:{}}; return decisions[id]; }
function baseName(p){ return String(p||"").split("/").pop(); }

function questions(j){ return (j.plan&&j.plan.open_questions)||[]; }
function unanswered(j){ const d=dOf(j.job_id); return questions(j).filter(q=>!d.answers[q.id]); }
function state(j){
  const d=dOf(j.job_id);
  if(j.skip) return "skipped";
  if(d.approve) return "approved";
  if(d.reject) return "rejected";
  if(!j.plan) return "noplan";
  return unanswered(j).length ? "question" : "ready";
}
function jobTags(j){
  const out=[], s=state(j), p=j.plan;
  if(s==="skipped"){
    out.push('<span class="tag">已跳过</span>');
    out.push(`<span class="small">${esc((j.skip&&j.skip.reason)||"")}</span>`);
    return out.join("");
  }
  out.push(`<span class="tag">${p?("类型"+p.task_type):(j.task_type?("类型"+j.task_type):"类型待定")}</span>`);
  if(s==="approved") out.push('<span class="tag ok">已批准</span>');
  else if(s==="rejected") out.push('<span class="tag bad">已驳回</span>');
  else if(s==="noplan") out.push('<span class="tag warn">待出计划</span>');
  else if(s==="question") out.push(`<span class="tag warn">需你回答 ${unanswered(j).length}</span>`);
  else out.push('<span class="tag acc">计划就绪</span>');
  if(p&&p.unverified_chain) out.push('<span class="tag warn">链未实跑</span>');
  if(p&&p.stale) out.push('<span class="tag bad">计划已过期</span>');
  if(p&&p.blocked_on) out.push('<span class="tag warn">等试点</span>');
  return out.join("");
}

function renderList(){
  const f=document.getElementById("filter").value;
  const box=document.getElementById("list"); box.innerHTML="";
  const jobs=DATA.jobs.filter(j=>{
    const s=state(j);
    if(f==="all") return true;
    if(f==="ready") return s==="ready";
    if(f==="question") return s==="question";
    if(f==="approved") return s==="approved";
    if(f==="rejected") return s==="rejected";
    if(f==="noplan") return s==="noplan";
    if(f==="skipped") return s==="skipped";
    return true;
  });
  jobs.forEach(j=>{
    const el=document.createElement("div");
    el.className="job"+(current===j.job_id?" on":"");
    el.innerHTML=`<div class="n">${esc(j.folder_name)}</div><div class="m">${jobTags(j)}</div>`;
    el.onclick=()=>{ current=j.job_id; renderList(); renderDetail(); };
    box.appendChild(el);
  });
  const cnt=s=>DATA.jobs.filter(j=>state(j)===s).length;
  document.getElementById("meta").textContent =
    `${DATA.jobs.length} 个任务 · 计划就绪 ${cnt("ready")} · 需回答 ${cnt("question")} · 已批准 ${cnt("approved")} · 待出计划 ${cnt("noplan")}` +
    (cnt("skipped")?` · 已跳过 ${cnt("skipped")}`:"") + ` · 生成 ${DATA.generated_at}`;
}

function setField(job,field,val){ const d=dOf(job); d[field]=val; saveLocal(); if(field==="approve"||field==="reject") renderList(); }
function approveHint(j,pending){
  if(j.skip) return `已跳过：${esc((j.skip&&j.skip.reason)||"")}（要恢复：batch_skip.py --undo）`;
  if(j.plan&&j.plan.blocked_on) return `这个计划还在等「${esc(j.plan.blocked_on)}」，试点完成后才能批准`;
  if(pending) return `还有 ${pending} 题没答，答完才能批准`;
  return "批准后 spec.approved=true，batch_render.py 立刻可执行";
}
function setAnswer(job,qid,val){
  const d=dOf(job); d.answers=d.answers||{}; d.answers[qid]=val; saveLocal(); renderList();
  // 就地更新批准按钮，不整块重渲染（避免图片重载与滚动跳动）
  const j=DATA.jobs.find(x=>x.job_id===job); if(!j) return;
  const pending=unanswered(j).length;
  const b=document.getElementById("approveBtn"); if(b) b.disabled=!!pending||!!j.skip||!!(j.plan&&j.plan.blocked_on);
  const h=document.getElementById("approveHint");
  if(h) h.textContent=approveHint(j,pending);
}
function pickRange(job,key,name,start,end){
  const d=dOf(job); d.ranges=d.ranges||{}; d.ranges[key]={choice:name,start,end}; saveLocal();
}

function planCard(j){
  const p=j.plan, d=dOf(j.job_id), s=state(j);
  let h=`<h3>剪辑计划</h3><div class="card plan">
    <div class="headline">${esc(p.headline)}</div>
    <ol class="steps">${(p.steps_human||[]).map(x=>`<li>${esc(x)}</li>`).join("")}</ol>`;
  if((p.decisions||[]).length){
    h+=`<div style="margin-top:10px">`;
    p.decisions.forEach(x=>{
      h+=`<div class="dec"><div class="t">${esc(x.topic)}</div><div class="c">${esc(x.call)}</div>
        <div class="e">依据：${esc(x.evidence||"—")}　把握：${esc(x.confidence||"—")}</div></div>`;
    });
    h+=`</div>`;
  }
  (p.risks||[]).forEach(r=>{ h+=`<div class="risk">${esc(r)}</div>`; });
  h+=`<div class="small" style="margin-top:8px">计划作者：${esc(p.authored_by||"—")} · ${esc(p.authored_at||"")}</div></div>`;

  const qs=questions(j);
  if(qs.length){
    h+=`<h3>需你回答（${qs.length}）</h3>`;
    qs.forEach(q=>{
      const cur=(d.answers||{})[q.id];
      h+=`<div class="q"><div class="qt">${esc(q.question)}</div>`;
      (q.options||[]).forEach(o=>{
        h+=`<label class="opt"><input type="radio" name="q_${esc(j.job_id)}_${esc(q.id)}" ${cur===o?"checked":""}
          onchange="setAnswer('${esc(j.job_id)}','${esc(q.id)}','${esc(o)}')">
          <span>${esc(o)}${o===q.default?' <span class="tag acc">推荐</span>':""}</span></label>`;
      });
      if(q.why) h+=`<div class="small">${esc(q.why)}</div>`;
      h+=`</div>`;
    });
  }

  const pending=unanswered(j).length;
  const sk=j.skip;
  h+=`<div class="card"><div class="row">
    <button id="approveBtn" ${(pending||j.plan.blocked_on||sk)?"disabled":""} onclick="setField('${esc(j.job_id)}','approve',true);setField('${esc(j.job_id)}','reject',false);renderDetail()">批准执行</button>
    <button class="bad" ${sk?"disabled":""} onclick="setField('${esc(j.job_id)}','reject',true);setField('${esc(j.job_id)}','approve',false);renderDetail()">驳回</button>
    <span class="small" id="approveHint">${approveHint(j,pending)}</span>
  </div>
  <div class="row"><label style="flex:1">备注（驳回时写清要改什么）
    <textarea style="width:100%;height:52px" onchange="setField('${esc(j.job_id)}','notes',this.value)">${esc(d.notes||"")}</textarea></label></div>
  </div>`;
  return h;
}

function rangeOptions(j, path, vname, v){
  const d=dOf(j.job_id);
  d.ranges=d.ranges||{};
  const key=path+"|"+vname;
  const cur=(d.ranges[key]||{}).choice;
  const opts=(v.candidates||[]).map(c=>{
    return `<label class="opt"><input type="radio" name="${esc(key)}" value="${esc(c.name)}" ${cur===c.name?"checked":""}
      onchange="pickRange('${esc(j.job_id)}','${esc(key)}','${esc(c.name)}',${c.start},${c.end})">
      <span><b>${esc(c.name)}</b> 源帧 ${c.start}–${c.end}（${c.start_s}s–${c.end_s}s）</span></label>`;
  }).join("");
  const short=v.shortfall_src_frames?`<div class="need">缺 ${v.shortfall_src_frames} 源帧：不允许变速/定格/加长</div>`:"";
  return `<div class="card"><div class="row"><b>${esc(baseName(path))}</b>
    <span class="tag">${esc(vname)}</span><span class="small">需要输出 ${v.need_out_frames} 帧 → 源 ${v.need_src_frames} 帧（${v.src_fps}fps）</span></div>
    ${short}${opts||'<div class="small">无候选</div>'}</div>`;
}

function advanced(j){
  const d=dOf(j.job_id), a=j.analysis||{}, base=a.base||{};
  const cr=a.clip_ranges||{}, keys=Object.keys(cr);
  let h=`<details class="adv"><summary>高级：原始字段（想覆盖 agent 的判断时展开）</summary>
    <div class="row" style="margin-top:10px"><label>任务类型
      <select onchange="setField('${esc(j.job_id)}','task_type',this.value===''?null:Number(this.value))">
        ${["","1","2","3","4"].map(v=>`<option value="${v}" ${String(d.task_type??j.plan?.task_type??j.task_type??"")===v?"selected":""}>${v?("类型 "+v):"跟计划"}</option>`).join("")}
      </select></label>
      <label>变体
      <select onchange="setField('${esc(j.job_id)}','variant',this.value)">
        ${["","front","back","dual","restore","full"].map(v=>`<option value="${v}" ${(d.variant??"")===v?"selected":""}>${v||"跟计划"}</option>`).join("")}
      </select></label>
      <label>切点 C（帧）
      <input type="number" style="width:110px" value="${d.cut_frame??j.plan?.cut_frame??base.C_candidate??""}"
        onchange="setField('${esc(j.job_id)}','cut_frame',this.value===''?null:Number(this.value))"></label>
      <label><input type="checkbox" ${d.no_overlay?"checked":""}
        onchange="setField('${esc(j.job_id)}','no_overlay',this.checked)"> 替换段无烧录贴图</label>
    </div>`;
  if(keys.length){
    h+=`<div class="small" style="margin:8px 0 4px">取用区间候选</div>`;
    keys.forEach(p=>Object.entries(cr[p]).forEach(([vname,v])=>{ h+=rangeOptions(j,p,vname,v); }));
  }
  h+=`</details>`;
  return h;
}

function renderDetail(){
  const box=document.getElementById("detail");
  const j=DATA.jobs.find(x=>x.job_id===current);
  if(!j){ box.innerHTML='<p class="small">从左侧选择一个任务。</p>'; return; }
  const a=j.analysis||{}, base=a.base||{};
  const orig=j.inputs.find(i=>i.role==="original");
  const oinfo=(a.per_input||{})[orig?orig.path:""]||{};
  const cands=oinfo.cut_candidates||[], peaks=oinfo.strong_peaks||[];

  let h=`<h2>${esc(j.folder_name)}</h2>
    <div class="small">${esc(j.folder)}</div>
    <div class="row" style="margin-top:8px">${jobTags(j)}<span class="small">基准 ${base.fps||"?"}fps / ${base.frames||"?"} 帧</span></div>`;

  if(j.skip){
    h+=`<h3>剪辑计划</h3><div class="card"><div class="need">这个任务已跳过，不参与计划、渲染与验收。</div>
      <div class="small">原因：${esc((j.skip&&j.skip.reason)||"")}　·　标记时间：${esc((j.skip&&j.skip.at)||"")}<br>
      要恢复：<code>batch_skip.py --root &lt;root&gt; --job ${esc(j.job_id)} --undo</code></div></div>`;
  } else {
    h+= j.plan ? planCard(j) : `<h3>剪辑计划</h3><div class="card"><div class="need">agent 还没为这个任务出计划。先跑 batch_plan.py。</div></div>`;
  }

  h+=`<h3>素材</h3><div class="card"><table><tr><th>文件</th><th>角色</th><th>参数</th><th>依据</th></tr>
    ${j.inputs.filter(i=>i.role!=="output").map(i=>{
      const v=i.probe.video||{}, au=i.probe.audio||{};
      return `<tr><td>${esc(baseName(i.path))}</td><td><span class="tag">${esc(i.role)}${i.subrole?"/"+esc(i.subrole):""}</span></td>
      <td class="small">${v.width}×${v.height} · ${v.fps}fps · ${v.frames||"?"} 帧 · 音轨 ${au.sample_rate||"无"}Hz</td>
      <td class="small">${esc(i.role_basis||"")}${i.role_source==="user"?"（人工指定）":""}</td></tr>`;
    }).join("")}</table></div>`;

  h+=`<h3>切点候选（机器只给候选，看图确认）</h3>
    <div class="card">${peaks.length>1?`<div class="need">原片有 ${peaks.length} 个强跳变 ${esc(JSON.stringify(peaks))}：可能是穿插剪辑，必须先列全部分段</div>`:""}
    ${cands.map(c=>`<div class="row"><span class="tag">C=${c.C_candidate}</span><span class="small">${c.time_s}s · 躯干差 ${c.d_torso} · ${c.stable_after_4?"后续稳定":"后续不稳"}${c.flash>0.25?" · 白闪":""}</span></div>`).join("")||'<div class="small">无强候选</div>'}
    <div class="imgs">${(j.qa||[]).map(q=>`<figure><img src="${esc(q)}" alt=""><figcaption>${esc(baseName(q))}</figcaption></figure>`).join("")}</div></div>`;

  const sc=a.scene_consistency||{}, au=a.audio||{};
  h+=`<h3>其他信号</h3><div class="card">
    <div class="small">场景色差：${Object.entries(sc).map(([p,v])=>`${esc(baseName(p))}=${v}`).join("，")||"—"}</div>
    <div class="small">音轨相关：${Object.entries(au.fingerprint_corr||{}).map(([p,v])=>`${esc(baseName(p))}=${v}`).join("，")||"—"}；原片切点处鼓点：${au.original_has_beat_at_cut?"有":"未检出"}</div>
    <div class="small">黑条候选：${Object.entries(a.per_input||{}).filter(([,v])=>(v.black_bar||{}).flagged_frames).map(([p,v])=>`${esc(baseName(p))}=${v.black_bar.flagged_frames} 帧`).join("，")||"—"}</div>
  </div>`;

  h+=`<h3>待确认（${(j.needs_confirm||[]).length}）</h3><div class="card">
    ${(j.needs_confirm||[]).map(n=>`<div class="need">${esc(n)}</div>`).join("")||'<div class="small">无</div>'}</div>`;

  h+=advanced(j);
  box.innerHTML=h;
  box.querySelectorAll("img").forEach(im=>im.onclick=()=>{
    document.getElementById("lbimg").src=im.src; document.getElementById("lightbox").style.display="flex";
  });
}

document.getElementById("lightbox").onclick=()=>document.getElementById("lightbox").style.display="none";
document.getElementById("filter").onchange=renderList;
document.getElementById("export").onclick=()=>{
  const blob=new Blob([JSON.stringify({exported_at:new Date().toISOString(),decisions},null,2)],{type:"application/json"});
  const a=document.createElement("a"); a.href=URL.createObjectURL(blob); a.download="decisions.json"; a.click();
  toast("已导出 decisions.json");
};
document.getElementById("save").onclick=async()=>{
  if(!SERVE){ toast("当前是静态页：请用「导出判定 JSON」，或用 --serve 启动写回服务", true); return; }
  const r=await fetch("/api/decisions",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({decisions})});
  const t=await r.json(); toast(t.ok?`已写回 ${t.updated} 个任务${t.skipped?`，跳过 ${t.skipped} 个`:""}`:`写回失败：${t.error}`, !t.ok);
};
function syncSaveBtn(){
  const b=document.getElementById("save");
  b.disabled=!SERVE;
  b.title=SERVE?"":"静态页无法写回：请用 --serve 启动服务，或改用「导出判定 JSON」";
}
fetch("api/ping").then(r=>r.ok?r.json():null).then(j=>{ SERVE=!!(j&&j.ok); syncSaveBtn(); }).catch(()=>syncSaveBtn());
current = DATA.jobs.length ? DATA.jobs[0].job_id : null;
renderList(); renderDetail();
</script></body></html>
"""


def build_payload(root: Path) -> dict:
    bdir = batch_dir(root)
    jobs = []
    for j in iter_all_jobs(root):
        a = j.get("analysis") or {}
        qa = []
        for v in (a.get("per_input") or {}).values():
            for q in v.get("qa", []):
                try:
                    qa.append(str(Path(q).resolve().relative_to(bdir.resolve())))
                except ValueError:
                    continue
        jobs.append({
            "job_id": j["job_id"],
            "folder": j["folder"],
            "folder_name": j.get("folder_name", j["job_id"]),
            "status": j.get("status"),
            "task_type": j.get("task_type"),
            "task_type_basis": j.get("task_type_basis"),
            "inputs": [
                {"path": i["path"], "role": i["role"], "subrole": i.get("subrole"),
                 "role_basis": i.get("role_basis"), "role_source": i.get("role_source"),
                 "probe": {"video": (i.get("probe") or {}).get("video"),
                           "audio": (i.get("probe") or {}).get("audio")}}
                for i in j.get("inputs", [])
            ],
            "needs_confirm": j.get("needs_confirm", []),
            "skip": j.get("skip") or None,
            "plan": j.get("plan"),
            "spec": j.get("spec"),
            "analysis": {k: a.get(k) for k in ("base", "per_input", "clip_ranges",
                                               "scene_consistency", "audio")},
            "qa": sorted(set(qa)),
        })
    return {"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"), "jobs": jobs}


def write_board(root: Path, serve: bool) -> Path:
    payload = build_payload(root)
    html = PAGE.replace("__DATA__", json.dumps(payload, ensure_ascii=False))
    out = batch_dir(root) / "board.html"
    out.write_text(html, encoding="utf-8")
    return out


def apply_decisions(root: Path, decisions: dict) -> tuple[int, int]:
    """写回判定。返回 (更新数, 跳过数)。

    批准的唯一依据是 job["plan"]：批准 = 把 plan 转成 spec 并置 approved=true。
    plan 不存在、或还有没答的 open_questions → 拒绝批准，只记录判定。
    高级字段（类型/变体/切点/区间/贴图）算「覆盖」，会记进 plan_overrides 并重建 spec，
    但**不会**丢掉 plan 里的 steps / censor（贴图链与遮挡参数）。
    """
    updated = skipped = 0
    for job_id, d in decisions.items():
        try:
            job = json.loads((batch_dir(root) / job_id / "job.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            skipped += 1
            continue
        if is_skipped(job):
            # 已跳过的任务不接受任何判定/批准，避免误批一个素材已失效的任务
            skipped += 1
            continue
        meaningful = any(
            d.get(k) not in (None, "", False, {}, [])
            for k in ("task_type", "variant", "cut_frame", "no_overlay", "approve",
                      "reject", "notes", "ranges", "answers")
        )
        if not meaningful and not job.get("decisions"):
            skipped += 1
            continue
        job["decisions"] = d
        plan = job.get("plan")

        if not plan:
            if d.get("approve"):
                note = "【页面】没有 plan，不能批准：请先让 agent 出计划（batch_plan.py）"
                if note not in job.setdefault("needs_confirm", []):
                    job["needs_confirm"].append(note)
            save_job(root, job)
            updated += 1
            continue

        if plan.get("blocked_on") and d.get("approve"):
            note = f"【页面】批准被拒：计划还在等「{plan['blocked_on']}」，试点完成后由 agent 补 steps"
            if note not in job.setdefault("needs_confirm", []):
                job["needs_confirm"].append(note)
            d["approve"] = False
            job["decisions"] = d

        qs = plan.get("open_questions") or []
        answers = d.get("answers") or {}
        missing = [q["id"] for q in qs if q["id"] not in answers]
        if d.get("approve") and missing:
            note = f"【页面】批准被拒：还有 {len(missing)} 题没答（{', '.join(missing)}）"
            if note not in job.setdefault("needs_confirm", []):
                job["needs_confirm"].append(note)
            d["approve"] = False
            job["decisions"] = d

        # 覆盖项：用户显式改过的字段优先于 plan
        overrides = {k: d[k] for k in ("task_type", "variant", "cut_frame", "no_overlay")
                     if d.get(k) not in (None, "", False)}
        if d.get("ranges"):
            overrides["ranges"] = d["ranges"]
        if overrides:
            job["plan_overrides"] = overrides

        spec = to_spec(plan)
        if overrides:
            if "task_type" in overrides:
                spec["task_type"] = overrides["task_type"]
            if "variant" in overrides:
                spec["variant"] = overrides["variant"]
            if "cut_frame" in overrides:
                spec["cut_frame"] = overrides["cut_frame"]
                spec["cut_frame_source"] = "user"
            # 区间覆盖：只在 splice_plain 且能定位到源时生效
            ranges = overrides.get("ranges") or {}
            if spec.get("recipe") == "splice_plain" and ranges:
                def pick(path, vname):
                    r = ranges.get(f"{path}|{vname}")
                    return (r or {}).get("start")
                for side in ("front", "back"):
                    seg = spec.get(side)
                    if isinstance(seg, dict):
                        st = pick(seg["source"], side)
                        if st is not None:
                            seg["start"] = st
            spec["notes"] = (spec.get("notes") or "") + " [页面覆盖: " + ", ".join(overrides) + "]"
        # 交付字段必须在这里补齐：to_spec() 不带默认交付，漏掉会退回 _batch/<job>/out/
        apply_delivery_defaults(spec, plan, job)
        spec["answers"] = answers
        already = bool((job.get("spec") or {}).get("approved"))
        if already and not d.get("approve") and not d.get("reject"):
            # 页面 localStorage 里的旧判定（只答了题、没点「批准执行」）不能撤销
            # 已经生效的批准：否则点一次「写回 job.json」就会把用户授权的批准抹掉。
            # 要撤销必须显式点「驳回」。
            note = ("【页面】本地判定没有点批准，但该任务已获用户授权批准；保持已批准"
                    "（要撤销请点「驳回」）")
            if note not in job.setdefault("needs_confirm", []):
                job["needs_confirm"].append(note)
            spec["approved"] = True
        else:
            spec["approved"] = bool(d.get("approve")) and not missing
        if d.get("reject") or missing or plan.get("blocked_on"):
            spec["approved"] = False
        if job.get("spec") != spec:
            for key in ("review", "visual", "delivered", "final", "compare"):
                job.pop(key, None)
            job["status"] = "planned"
        job["spec"] = spec
        job["plan_approved"] = spec["approved"]
        if d.get("reject"):
            job["plan_approved"] = False
            job.setdefault("needs_confirm", []).append(
                f"【页面】计划被驳回：{d.get('notes') or '（未写原因）'}")
        if d.get("task_type"):
            job["task_type"] = d["task_type"]
            job["task_type_source"] = "user"
        save_job(root, job)
        updated += 1
    return updated, skipped


def serve(root: Path, port: int) -> None:
    bdir = batch_dir(root).resolve()

    class H(SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=str(bdir), **kw)

        def do_GET(self):  # noqa: N802
            if self.path.startswith("/api/ping"):
                body = json.dumps({"ok": True}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path in ("/", ""):
                self.path = "/board.html"
            super().do_GET()

        def do_POST(self):  # noqa: N802
            if self.path != "/api/decisions":
                self.send_error(404)
                return
            n = int(self.headers.get("Content-Length", 0))
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
                updated, skipped = apply_decisions(root, body.get("decisions") or {})
                write_board(root, serve=True)
                resp = {"ok": True, "updated": updated, "skipped": skipped}
            except Exception as e:  # noqa: BLE001
                resp = {"ok": False, "error": f"{type(e).__name__}: {e}"}
            data = json.dumps(resp, ensure_ascii=False).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):  # 静音
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    print(f"审批台: http://127.0.0.1:{port}/board.html  （Ctrl+C 结束）")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", required=True)
    ap.add_argument("--serve", action="store_true")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()
    root = Path(args.root).expanduser().resolve()
    out = write_board(root, serve=args.serve)
    print(f"审批页: {out}")
    if args.serve:
        serve(root, args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
