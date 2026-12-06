#!/usr/bin/env python3
"""生成「成片总览」页（<root>/成片总览.html）。

每个已交付任务一行：任务文件夹 / 成片 / 左右对比视频，全部可点击播放，
方便统一浏览并一眼看出每个视频属于哪个素材文件夹。

页面只用相对路径，所以：
  * 双击 HTML 就能看（file://）；
  * 或者用任意静态服务器托管 <root> 后访问（见 --serve）。

用法：
  $VPY batch_gallery.py --root <root>
  $VPY batch_gallery.py --root <root> --serve --port 8766

默认不列出素材文件夹带 done- 前缀的任务（人工标记「已完成且已提交」），
需要时用 --show-done 恢复；--exclude <job_id> 可再隐藏指定任务（可重复）。
"""
from __future__ import annotations

import argparse
import html
import os
import sys
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
from om_batch_common import iter_all_jobs  # noqa: E402

PAGE_NAME = "成片总览.html"


def rel_url(from_dir: Path, target: Path) -> str:
    """相对路径 → URL（逐段 quote，中文文件名也能直接用）。"""
    rel = os.path.relpath(target, from_dir)
    return "/".join(quote(seg) for seg in Path(rel).parts)


def rows(root: Path, show_done: bool = False,
         exclude: set[str] | None = None) -> list[dict]:
    out = []
    exclude = exclude or set()
    for job in iter_all_jobs(root):
        if job.get("job_id") in exclude:
            continue
        spec = job.get("spec") or {}
        dest = spec.get("deliver_to_source")
        name = spec.get("deliver_name")
        if not (dest and name):
            continue
        dest = Path(dest)
        # done- 前缀是人工标记的「已完成且已提交」，默认不再占用总览页。
        if not show_done and dest.name.startswith("done-"):
            continue
        final = dest / name
        cmp_name = spec.get("compare_deliver_name")
        cmp_path = dest / cmp_name if cmp_name else None
        # 只列真正交付过的任务：有 delivered 记录，或成片文件已经在素材文件夹里。
        # 计划阶段就会写 deliver_to_source / deliver_name，但那时文件还不存在。
        if not job.get("delivered") and not final.exists():
            continue
        out.append({
            "slug": job["job_id"],
            "folder": dest,
            "final": final,
            "final_ok": final.exists(),
            "cmp": cmp_path,
            "cmp_ok": bool(cmp_path and cmp_path.exists()),
            "note": (spec.get("notes") or "").strip(),
        })
    return out


def build_page(root: Path, show_done: bool = False,
               exclude: set[str] | None = None) -> Path:
    items = rows(root, show_done=show_done, exclude=exclude)
    total = len(rows(root, show_done=True))
    hidden = total - len(items)
    page = root / PAGE_NAME
    trs = []
    for it in items:
        folder_url = rel_url(root, it["folder"]) + "/"
        cells = [f'<td class="folder"><a href="{folder_url}">{html.escape(it["folder"].name)}/</a></td>']
        for key, ok_key in (("final", "final_ok"), ("cmp", "cmp_ok")):
            p: Path | None = it[key]
            if p is None:
                cells.append('<td class="na">（无）</td>')
                continue
            if not it[ok_key]:
                cells.append(f'<td class="na">缺失：{html.escape(p.name)}</td>')
                continue
            url = rel_url(root, p)
            mb = p.stat().st_size / 1048576
            cells.append(
                f'<td><video src="{url}" controls preload="metadata" width="220"></video>'
                f'<div class="file"><a href="{url}">{html.escape(p.name)}</a> '
                f'<span class="size">{mb:.1f} MB</span></div></td>'
            )
        trs.append("<tr>" + "".join(cells) + "</tr>")

    body = "\n".join(trs) or '<tr><td colspan="3">还没有已交付的成片</td></tr>'
    hidden_note = f" · 已隐藏 {hidden} 个（done- 前缀或指定排除）" if hidden else ""
    doc = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>变装成片总览</title>
<style>
:root{{--bg:#0f1420;--panel:#171d2e;--line:#2a3350;--txt:#e8ecf6;--dim:#94a0bd;--acc:#5b8cff}}
*{{box-sizing:border-box}}
body{{margin:0;font:14px/1.6 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;background:var(--bg);color:var(--txt)}}
header{{padding:14px 20px;border-bottom:1px solid var(--line)}}
h1{{margin:0 0 4px;font-size:18px}}
.meta{{color:var(--dim);font-size:13px}}
main{{padding:16px 20px}}
table{{border-collapse:collapse;width:100%;max-width:1180px;min-width:768px;table-layout:fixed}}
th,td{{border-bottom:1px solid var(--line);padding:10px 12px;vertical-align:top;text-align:left}}
th{{color:var(--dim);font-weight:600;font-size:13px;position:sticky;top:0;background:var(--bg)}}
/* table-layout:fixed 下列宽由表头决定：首列固定 280px，其余两列平分，
   否则自动布局会把首列压到一字一行（长文件名把宽度全抢走）。 */
th:first-child{{width:280px}}
td.folder{{word-break:break-all}}
td.folder a{{color:var(--acc);text-decoration:none;font-weight:600}}
td.folder a:hover{{text-decoration:underline}}
video{{display:block;background:#000;border-radius:6px}}
.file{{margin-top:6px;font-size:12px;word-break:break-all}}
.file a{{color:var(--acc);text-decoration:none}}
.file a:hover{{text-decoration:underline}}
.size{{color:var(--dim)}}
.na{{color:var(--dim)}}
</style></head>
<body>
<header>
  <h1>变装成片总览</h1>
  <div class="meta">{len(items)} 个已交付任务{hidden_note} · 生成 {time.strftime("%Y-%m-%d %H:%M:%S")} ·
  左列是任务素材文件夹（点开可看目录），中间是成片，右边是左右对比视频</div>
</header>
<main>
<table>
  <thead><tr><th>任务素材文件夹</th><th>成片（_剪辑成片）</th><th>左右对比视频</th></tr></thead>
  <tbody>
{body}
  </tbody>
</table>
</main>
</body></html>
"""
    page.write_text(doc, encoding="utf-8")
    return page


def serve(root: Path, port: int) -> None:
    class H(SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=str(root))

        def do_GET(self):  # noqa: N802
            if self.path in ("/", ""):
                self.path = "/" + quote(PAGE_NAME)
            super().do_GET()

        def log_message(self, *a):  # 静音
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", port), H)
    print(f"成片总览: http://127.0.0.1:{port}/{PAGE_NAME}  （Ctrl+C 结束）")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", required=True)
    ap.add_argument("--serve", action="store_true", help="生成后顺便起本地静态服务")
    ap.add_argument("--port", type=int, default=8766)
    ap.add_argument("--show-done", action="store_true",
                    help="也列出素材文件夹带 done- 前缀（已完成且已提交）的任务")
    ap.add_argument("--exclude", action="append", default=[], metavar="JOB_ID",
                    help="隐藏指定任务（job_id，可重复）")
    args = ap.parse_args()
    root = Path(args.root).expanduser().resolve()
    exclude = set(args.exclude)
    page = build_page(root, show_done=args.show_done, exclude=exclude)
    items = rows(root, show_done=args.show_done, exclude=exclude)
    missing = [it["slug"] for it in items if not (it["final_ok"] and it["cmp_ok"])]
    print(f"总览页: {page}（{len(items)} 个任务）")
    if missing:
        print("文件缺失的任务: " + ", ".join(missing))
    if args.serve:
        serve(root, args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
