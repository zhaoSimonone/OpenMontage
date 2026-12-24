#!/usr/bin/env python3
"""即梦网页画布「新建节点 → 上传参考 → 整数秒时长 → @芯片提示词 → 0积分畅用校验 → 提交」全流程。

用法:
  python3 submit_task.py --dir <task_dir> --prompt <prompt.txt> --image <图片1.png> \
      --video <视频1.mp4> --title 视频02A --duration 8 [--node-id <草稿节点>]

成功时打印一行 "RESULT {json}"（含 nodeId/resourceId/creditsAmount）。
失败时以非 0 退出并在 stderr 说明停在哪一步（便于人工接管；可用 --node-id 续跑）。
所有验证均以只读 CLI（dreamina-canvas node show）的草稿数据为准。
注意：GUI 坐标随窗口/画布缩放变化，凡定位尽量靠 OCR/像素锚点而非硬编码坐标。
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "gui"))
import drive as G  # noqa: E402
from plan_prompt import plan, expected_concat  # noqa: E402

CLI = os.environ.get("DREAMINA_CLI", "/Users/macbook/.local/bin/dreamina-canvas")
PID = os.environ.get("DREAMINA_PROJECT_ID", "bdf83319-a36d-47d7-b9cd-3281fbb2aa1c")

TASKBAR_VIDEO_ICON = (88, 461)      # 兜底：左侧工具栏视频图标（以 find_toolbar_video_icon 像素检测为准）
PLUS_BUTTON_EMPTY = (560, 783)      # 兜底坐标：空 compose box 的 "+"
EMPTY_CANVAS_SAFE = (330, 750)      # 左侧空白画布（点击取消选中/收起 compose）
MINIMAP_TOGGLE = (113, 1003)        # 左下角小地图按钮
MINIMAP_BOX_PX = (130, 1738, 441, 1968)   # 小地图区域（screenshot px；pt = px/2）
REF_CONFIRM_TIMEOUT = 150                 # 等待参考出现在 CLI 草稿 references 的秒数（视频参考偶发 >60s）


class Fail(Exception):
    pass


def cli_json(*args):
    r = subprocess.run([CLI, *args, "--format", "json"], capture_output=True, text=True)
    try:
        return json.loads(r.stdout)
    except Exception:
        return None


def node_ls():
    d = cli_json("node", "ls", "--project-id", PID, "--limit", "50")
    if d and d.get("data"):
        return d["data"]["items"]
    return []


def node_show(nid, tries=4):
    for _ in range(tries):
        d = cli_json("node", "show", "--project-id", PID, "--node-id", nid)
        try:
            n = d["data"]["nodes"][0]["node"]
            if n:
                return n
        except Exception:
            pass
        time.sleep(0.8)
    return None


def cli_rename_node(nid, new_title):
    """用元数据 CLI 改节点标题（不触发生成、不扣积分），避免 GUI 双击标题在缩放/平移的画布上失手。"""
    try:
        r = subprocess.run([CLI, "node", "edit", "video", "--node-id", nid, "--project-id", PID,
                            "--title", new_title, "--format", "json"],
                           capture_output=True, text=True, timeout=60)
    except Exception as e:
        log(f"cli rename failed: {e}")
        return False
    if r.returncode != 0:
        log(f"cli rename failed rc={r.returncode}: {(r.stderr or r.stdout).strip()[:240]}")
        return False
    time.sleep(0.8)
    now = node_show(nid) or {}
    if now.get("title") == new_title:
        log(f"rename ok (cli): {new_title!r}")
        return True
    log(f"cli rename verify failed: title={now.get('title')!r}")
    return False


def log(msg):
    print(f"[submit] {msg}", flush=True)


def dismiss_survey(sh=None):
    """关闭即梦画布偶发的「推荐给朋友/同事」NPS 问卷弹窗（会遮住底栏画幅/时长控件）。"""
    sh = sh or G.screenshot()
    hit = next((i for i in G.ocr(sh)
                if "推荐给朋友" in i["text"] or "有多大可能" in i["text"]), None)
    if hit is None:
        return False
    G.click(hit["cx"] + hit["w"] / 2 + 60, hit["cy"])
    time.sleep(0.9)
    log("dismissed NPS survey popup")
    return True


def ensure_fg():
    """GUI 按全屏坐标操作：确认 Chrome 在前台且当前标签=目标画布、无系统弹窗遮挡；否则 fail-fast。

    教训（1219 批）：用户切到别的 app（如 ChatGPT）或 macOS 弹出「允许 Chrome 查找本地网络中的设备?」
    时，所有点击都落到别的窗口，表现为「find_plus 未定位到 + 按钮」「未找到上传参考内容菜单」
    「新建节点失败：CLI 未出现新节点」等误导性报错——真实原因是前台不对。
    """
    front = G.ensure_chrome_front()
    if front != "Google Chrome":
        raise Fail(f"前台应用不是 Google Chrome（当前={front!r}）：GUI 点击会打到别的窗口，"
                   f"请先把即梦画布所在的 Chrome 窗口切回前台再重试")
    url = G.chrome_front_url()
    if PID not in (url or ""):
        raise Fail(f"Chrome 当前标签不是目标画布（URL={url!r}，期望包含 projectId={PID}）："
                   f"请切到对应画布标签，或检查 DREAMINA_PROJECT_ID 是否正确")
    dismiss_survey()
    blockers = G.detect_blocker_dialog()
    if blockers:
        raise Fail("检测到系统弹窗遮挡浏览器：" + "；".join(i["text"] for i in blockers[:3])
                   + " → 请人工关闭该弹窗（Chrome 本地网络权限弹窗点「不允许」即可）后重跑")


def read_clipboard():
    r = subprocess.run(["pbpaste"], capture_output=True)
    return r.stdout.decode("utf-8", "replace")


def _norm(s):
    return re.sub(r"[^0-9A-Za-z\u4e00-\u9fff]", "", s)


def title_match(text, title):
    nt, na = _norm(text), _norm(title)
    if not nt or not na:
        return False
    if nt == na:
        return True
    if "视频" in nt and "视频" in na:
        dt, da = re.sub(r"\D", "", nt), re.sub(r"\D", "", na)
        if da and dt == da:
            return True
    return False


def compose_open():
    items = G.snap_ocr()
    if any("积分畅用" in i["text"] for i in items):
        return True
    reg = G.ocr_region("/tmp/dg_shot.png", 540, 800, 1500, 1020, upscale=2)
    return any("积分畅用" in i["text"] or ("积分" in i["text"] and "用" in i["text"]) for i in reg)


def close_compose():
    for _ in range(2):
        if not compose_open():
            return True
        G.key("escape")
        time.sleep(0.8)
    for pt in (EMPTY_CANVAS_SAFE, (250, 750), (200, 650), (300, 500), (300, 300)):
        if not compose_open():
            return True
        G.click(*pt)
        time.sleep(0.9)
    return not compose_open()


def _probes(plain, k=8, n=6):
    s = re.sub(r"\s+", "", plain)
    if len(s) < k:
        return []
    if len(s) == k:
        return [s]
    step = max(1, (len(s) - k) // (n - 1))
    out, i = [], 0
    while i <= len(s) - k and len(out) < n:
        out.append(s[i:i + k])
        i += step
    return out


def _compose_matches(nid, items):
    """当前打开的 compose 编辑器内容是否属于目标节点（防止误操作到别的节点的 compose）。"""
    n = node_show(nid)
    prompt = (n or {}).get("generation", {}).get("prompt", "")
    plain = re.sub(r"\{\{[^}]+\}\}", "", prompt)
    joined = re.sub(r"\s+", "", "".join(i["text"] for i in items))
    if len(plain.strip()) < 8:
        return any(k in joined for k in ("快速调用", "参考内容", "输入文字", "上传最多"))
    probes = _probes(plain)
    if not probes:
        return True
    hits = sum(1 for p in probes if p in joined)
    return hits >= max(1, (len(probes) + 1) // 2)


def _ocr_viewport_title(sh, title, grid=True, grid_only=False):
    # 先全屏 OCR（快）：节点标题很短（如 “视频 18”/“口・视频06”），排除提示词/引用芯片里的 @视频1
    if not grid_only:
        for i in G.ocr(sh):
            t = i["text"].strip()
            if "@" in t or "{{" in t or "视频" not in t:
                continue
            if len(_norm(t)) > 7 or not (150 <= i["cy"] <= 1000 and 60 <= i["cx"] <= 1660):
                continue
            if title_match(t, title):
                return (i["cx"], i["cy"])
    if not grid:
        return None
    for y0 in range(210, 900, 130):
        for x0 in range(360, 1450, 220):
            for i in G.ocr_region(sh, x0, y0, x0 + 300, y0 + 170, upscale=3):
                if title_match(i["text"], title) and "@" not in i["text"]:
                    return (i["cx"], i["cy"])
    return None


def _ensure_zoom_50():
    """节点标题在 21% 适应画布缩放下 OCR 不可读；统一把画布缩放调到 50%。"""
    sh = G.screenshot()
    z = G.find_zoom_label(sh)
    if z and "50" in z["text"]:
        return
    if z:
        G.click(z["cx"], z["cy"])
    else:
        G.click(198, 1003)
    time.sleep(0.9)
    sh = G.screenshot()
    mitems = G.ocr_region(sh, 20, 640, 330, 1020, upscale=2)
    hit = next((i for i in mitems if "50" in i["text"]), None)
    if not hit:
        G.key("escape")
        raise Fail(f"缩放菜单未找到 50% 项: {[(round(i['cx']), round(i['cy']), i['text']) for i in mitems]}")
    G.click(hit["cx"], hit["cy"])
    time.sleep(1.0)
    G.key("escape")
    time.sleep(0.5)
    log("canvas zoom -> 50%")


def _minimap_node_pts(sh):
    """从小地图检测所有节点缩略块中心（pt），用于点击跳转视口。"""
    from PIL import Image
    im = Image.open(sh).convert("RGB")
    x0, y0, x1, y1 = MINIMAP_BOX_PX
    c = im.crop((x0, y0, x1, y1))
    w, h = c.size
    px = c.load()
    mask = [[False] * w for _ in range(h)]
    for y in range(h):
        for x in range(w):
            r, g, b = px[x, y]
            a = (r + g + b) / 3
            if 35 <= a <= 80:       # 普通节点灰块(42/37)与面板底色(32)仅差几级；白框/高亮选中块(110+)是视口标记，排除
                mask[y][x] = True
    # 节点缩略块很小且常互相重叠成链，按 6px 网格统计密度再聚类（不依赖连通域）
    cell = 6
    pts = []
    for gy in range(0, h, cell):
        for gx in range(0, w, cell):
            cnt = 0
            for y in range(gy, min(gy + cell, h)):
                for x in range(gx, min(gx + cell, w)):
                    if mask[y][x]:
                        cnt += 1
            if cnt >= 2:
                pts.append(((x0 + gx + cell / 2) / 2, (y0 + gy + cell / 2) / 2))
    out = []
    for p in pts:
        if all((p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2 > 81 for q in out):
            out.append(p)
    out.sort(key=lambda p: (p[1], p[0]))
    return out


def _minimap_open(sh):
    """小地图面板打开时其内部底色为 #202021(≈32)，关闭时该区域是画布点阵(≈13)。"""
    from PIL import Image
    im = Image.open(sh).convert("RGB")
    n = ok = 0
    for y in range(1745, 1960, 3):
        for x in range(150, 430, 3):
            r, g, b = im.getpixel((x, y))
            a = (r + g + b) / 3
            n += 1
            if 27 <= a <= 37:
                ok += 1
    return n > 0 and ok / n > 0.5


def find_title_ocr(title, tries=3):
    """在当前视口查找节点标题；不在视口内则放大网格 OCR、再通过小地图跳转后重试。

    画布会被平移/缩放，节点可能在视口之外；仅靠固定位置网格 OCR 会失败。
    """
    for _ in range(tries):
        _ensure_zoom_50()
        time.sleep(0.4)
        sh = G.screenshot()
        pos = _ocr_viewport_title(sh, title)
        if pos:
            return pos
        pos = _ocr_viewport_title(sh, title, grid_only=True)
        if pos:
            return pos
        if _minimap_open(sh):
            G.click(*MINIMAP_TOGGLE)
            time.sleep(0.5)
            sh = G.screenshot()
        if not _minimap_open(sh):
            G.click(*MINIMAP_TOGGLE)
            time.sleep(0.8)
            sh = G.screenshot()
        pts = _minimap_node_pts(sh) if _minimap_open(sh) else []
        log(f"find_title_ocr: 视口内未见 {title!r}，小地图候选 {len(pts)} 个")
        for (mx, my) in pts[:24]:
            G.click(mx, my)
            time.sleep(0.9)
            pos = _ocr_viewport_title(G.screenshot(), title, grid=False)
            if pos:
                G.click(*MINIMAP_TOGGLE)    # 关闭小地图，避免遮挡画布点击
                time.sleep(0.5)
                return pos
        if _minimap_open(G.screenshot()):
            G.click(*MINIMAP_TOGGLE)
        time.sleep(0.4)
    return None


def ensure_compose_open(nid, title=None, verify=True):
    """确保当前打开的 compose 属于节点 nid。

    注意：画布上任意时刻最多一个 compose 面板，它可能残留自上一个节点或上次提交，
    所以进入时若有 compose 必须先收起，再按标题定位目标卡片并打开，随后用提示词内容校验归属。
    特例：目标节点已有较长提示词，且当前打开 compose 的编辑器内容与其匹配，直接复用（避免重复定位卡片）。
    """
    n = node_show(nid) or {}
    plain = re.sub(r"\{\{[^}]+\}\}", "", (n.get("generation") or {}).get("prompt", "") or "").strip()
    if plain and len(plain) >= 8 and compose_open() and verify:
        if _compose_matches(nid, G.ocr(G.screenshot())):
            return
    if compose_open() and not close_compose():
        raise Fail("无法收起当前 compose，拒绝在未知节点上继续")
    if not title:
        n = node_show(nid)
        title = (n or {}).get("title", "")
    for _ in range(2):
        pos = find_title_ocr(title)
        if not pos:
            raise Fail(f"未找到节点标题 {title!r}，无法定位卡片")
        tx, ty = pos
        for dy in (70, 120, 40, 160, 95):
            G.click(tx, ty + dy)
            time.sleep(0.9)
            if not compose_open():
                G.dclick(tx, ty + dy)   # 某些缩放下单击只选中卡片，双击才展开 compose
                time.sleep(1.0)
            if compose_open():
                if not verify:
                    return
                items = G.ocr(G.screenshot())
                if _compose_matches(nid, items):
                    return
                log("opened compose 不属于目标节点（提示词内容不符），收起重试")
                close_compose()
                time.sleep(0.4)
                break
    raise Fail("点击节点卡片后 compose 未打开或打开的不是目标节点")


def open_compose_at(pos, nid):
    """在已知卡片标题位置重新打开 compose，并按提示词内容校验归属（标题重名时仍可靠）。"""
    tx, ty = pos
    for dy in (0, 70, 120, 40, 160, 95):
        G.click(tx, ty + dy)
        time.sleep(0.8)
        if not compose_open():
            G.dclick(tx, ty + dy)
            time.sleep(1.0)
        if compose_open():
            if _compose_matches(nid, G.ocr(G.screenshot())):
                return True
            close_compose()
            time.sleep(0.3)
    return False


def create_node():
    # 注意：全新画布 nodes 为空是正常状态（items=[]），不能因 base 为空就报错；
    # 若 CLI 暂未返回数据（None）才重试几次，空列表直接用空集作为 before。
    base = node_ls()
    for _ in range(3):
        if base:
            break
        time.sleep(1.0)
        base = node_ls()
    before = {i["nodeId"] for i in base}
    close_compose()
    icon = G.find_toolbar_video_icon(G.screenshot()) or TASKBAR_VIDEO_ICON
    log(f"click toolbar video icon at ({icon[0]:.0f},{icon[1]:.0f})")
    G.click(*icon)
    t0 = time.time()
    while time.time() - t0 < 10:
        time.sleep(0.7)
        items = node_ls()
        new = [i for i in items if i["nodeId"] not in before]
        if new:
            return new[0]
    raise Fail("新建节点失败：CLI 未出现新节点")


def rename_node(nid, new_title):
    """收起 compose → OCR 定位节点自动标题并双击 → 剪贴板校验 → 改名 → 复核 CLI 仅目标节点变化。"""
    n = node_show(nid)
    auto = (n or {}).get("title", "")
    if _norm(auto) == _norm(new_title):
        return "noop"
    if not close_compose():
        log("warn: compose 未能收起，继续尝试 OCR 标题")
    pos = find_title_ocr(auto)
    if not pos:
        log(f"skip rename: OCR 未找到自动标题 {auto!r}")
        return None
    others_before = {i["nodeId"]: i["title"] for i in node_ls() if i["nodeId"] != nid}
    G.dclick(*pos)
    time.sleep(0.8)
    G.key("c", "cmd")
    time.sleep(0.4)
    clip = read_clipboard().strip()
    if not title_match(clip, auto):
        G.key("escape")
        log(f"skip rename: 双击标题未选中预期文本 (clipboard={clip!r} auto={auto!r})")
        return None
    G.paste_text(new_title)
    time.sleep(0.3)
    G.key("return")
    time.sleep(0.9)
    now = node_show(nid)
    others_after = {i["nodeId"]: i["title"] for i in node_ls() if i["nodeId"] != nid}
    if now and now.get("title") == new_title and others_before == others_after:
        log(f"rename ok: {auto!r} -> {new_title!r}")
        return pos
    log(f"rename verify failed: title={now.get('title') if now else None!r} others_changed={others_before != others_after}")
    return None


def _open_dialog_for(path):
    """点 compose 的 + → 上传参考内容 → 原生对话框里用 前往文件夹(完整文件路径) 选中文件并打开。

    原生对话框出现慢、焦点易丢：逐步 OCR 确认对话框已出现 → 前往浮层已出现 → 文件已选中 →
    对话框已关闭；任一步失败都给足等待/重试，确认关闭后才返回。
    """
    cands, items = [], []
    for attempt in range(3):
        sh = G.screenshot()
        pt = G.find_plus(sh)
        if not pt:
            log("find_plus 未定位到 + 按钮，使用兜底坐标")
            pt = PLUS_BUTTON_EMPTY
        log(f"click + at ({pt[0]:.0f},{pt[1]:.0f})" + (f" (retry {attempt + 1})" if attempt else ""))
        G.click(*pt)
        time.sleep(1.6)
        sh = G.screenshot()
        px, py = pt
        items = G.ocr_region(sh, px - 260, py - 360, px + 260, py + 30, upscale=2)
        cands = [i for i in items if "上传参考" in i["text"] or "上传本地" in i["text"]]
        if cands:
            break
        G.key("escape")
        time.sleep(0.5)
    if not cands:
        raise Fail(f"未找到「上传参考内容」菜单。区域OCR: {[(round(i['cx']), round(i['cy']), i['text']) for i in items]}")
    G.click(cands[0]["cx"], cands[0]["cy"])

    def dialog_texts():
        sh = G.screenshot()
        items = G.ocr(sh)
        txt = " ".join(i["text"] for i in items)
        return sh, items, txt

    def dialog_visible(txt):
        return ("打开" in txt and "取消" in txt) or "前往" in txt

    for _ in range(16):
        time.sleep(0.5)
        _, _, txt = dialog_texts()
        if dialog_visible(txt):
            break
    else:
        raise Fail("点击上传参考内容后原生文件对话框未出现")

    G.key("g", "cmd,shift")
    time.sleep(0.9)
    for _ in range(6):
        _, _, txt = dialog_texts()
        if "前往" in txt:
            break
        time.sleep(0.4)
    G.paste_text(path, wait=0.5)
    time.sleep(0.8)
    base = os.path.basename(path).split(".")[0]
    for attempt in range(2):
        _, _, txt = dialog_texts()
        if "前往" in txt and (base in txt or "dg_upload" in txt):
            break
        G.key("a", "cmd")
        time.sleep(0.2)
        G.paste_text(path, wait=0.5)
        time.sleep(0.8)

    for step in range(8):
        _, items, txt = dialog_texts()
        if not dialog_visible(txt):
            log(f"file dialog closed (step {step})")
            return
        btn = next((i for i in items if i["text"].strip() == "打开"), None)
        if "前往" in txt:
            G.key("return")
        elif btn and step >= 2:
            G.click(btn["cx"], btn["cy"])
        else:
            G.key("return")
        time.sleep(1.2)
    _, items, txt = dialog_texts()
    btn = next((i for i in items if i["text"].strip() == "打开"), None)
    if btn:
        G.click(btn["cx"], btn["cy"])
        time.sleep(1.5)
        _, _, txt = dialog_texts()
        if not dialog_visible(txt):
            log("file dialog closed via final click")
            return
    raise Fail(f"原生文件对话框未能关闭: {txt[:120]!r}")


def _video_dims(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0",
                        "-show_entries", "stream=width,height", "-of", "csv=p=0", path],
                       capture_output=True, text=True)
    try:
        w, h = r.stdout.strip().split(",")[:2]
        return int(w), int(h)
    except Exception:
        return None


def upload_refs(nid, image, video, slug, existing=()):
    """逐个上传缺少的参考素材（图片1.png / 视频1.mp4），以 CLI 草稿 references 为准。

    网页限制：视频高度不能超过 2160 像素。超高源视频先等比缩放（保持帧率/帧数/时长）再上传。
    """
    up = f"/tmp/dg_upload/{slug}"
    shutil.rmtree(up, ignore_errors=True)
    os.makedirs(up)
    todo = []
    if "图片1" not in existing:
        shutil.copy(image, os.path.join(up, "图片1.png"))
        todo.append(("图片1", os.path.join(up, "图片1.png")))
    if "视频1" not in existing:
        dst = os.path.join(up, "视频1.mp4")
        dims = _video_dims(video)
        if dims and dims[1] > 2160:
            # 高度超 2160 网页会拒绝并 toast「视频高度不能超过 2160 像素」
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", video,
                            "-vf", "scale=-2:'min(2160,ih)'", "-c:v", "libx264", "-crf", "18",
                            "-preset", "veryfast", "-pix_fmt", "yuv420p",
                            "-c:a", "copy", "-movflags", "+faststart", dst], check=True)
            log(f"视频1 源尺寸 {dims[0]}x{dims[1]} 超过 2160p 上传限制，已等比缩放为 {_video_dims(dst)}")
        else:
            shutil.copy(video, dst)
        todo.append(("视频1", dst))
    for title, fpath in todo:
        _open_dialog_for(fpath)
        ok = False
        t0 = time.time()
        last_log = 0.0
        # 参考注册耗时不稳定：常为 ~18s，实测视频参考偶发 >60s 才在 CLI 中体现（06 任务首次提交即因此误报超时）。
        # 确认窗口放宽到 REF_CONFIRM_TIMEOUT 秒，期间每 ~15s 打一行进度；超时报错时附带当前已确认的 refs。
        while time.time() - t0 < REF_CONFIRM_TIMEOUT:
            n = node_show(nid)
            cur_titles = [r.get("title", "") for r in ((n or {}).get("generation", {}).get("references", []) or [])]
            if title in cur_titles:
                ok = True
                log(f"ref {title} ok ({time.time() - t0:.1f}s)")
                break
            el = time.time() - t0
            if el - last_log >= 15:
                last_log = el
                log(f"ref {title} 确认中… {el:.0f}s refs={cur_titles}")
            if el > 6:
                toast = read_toast(G.screenshot())
                if toast and ("视频高度" in toast or "不能超过" in toast or "不支持" in toast or "失败" in toast):
                    raise Fail(f"上传 {title} 被网页拒绝: {toast}")
            time.sleep(1.5)
        if not ok:
            n = node_show(nid)
            cur_titles = [r.get("title", "") for r in ((n or {}).get("generation", {}).get("references", []) or [])]
            if title in cur_titles:
                ok = True
                log(f"ref {title} ok (final check)")
        if not ok:
            cur_titles = [r.get("title", "") for r in ((n or {}).get("generation", {}).get("references", []) or [])]
            raise Fail(f"参考 {title} 上传未在草稿中确认（等待 {REF_CONFIRM_TIMEOUT}s，当前 refs={cur_titles}）；"
                       f"若网页端稍后出现该参考，可用 --node-id {nid} 续跑（已上传参考不会重传）")
    n = node_show(nid)
    refs = (n or {}).get("generation", {}).get("references", [])
    titles = sorted(r.get("title", "") for r in refs)
    if set(titles) != {"图片1", "视频1"}:
        raise Fail(f"参考上传校验失败，草稿 references={[(r.get('title'), r.get('type')) for r in refs]}")
    log(f"refs ok: {titles}")
    return refs


def _duration_cands(sh, items):
    """底栏里找时长选项（如 '8s'）；OCR 常把 '1个∨全能参考♥8s' 粘成一项，需裁剪放大再拆。"""
    pat = re.compile(r"^\d+\s*[sS]")
    cands = [i for i in items if pat.match(i["text"].strip())]
    if cands:
        return cands
    out = []
    for i in items:
        if re.search(r"\d", i["text"]):
            x0 = i["cx"] - i["w"] / 2 - 8
            x1 = i["cx"] + i["w"] / 2 + 44
            sub = G.ocr_region(sh, x0, i["cy"] - 14, x1, i["cy"] + 14, upscale=4)
            found = [j for j in sub if pat.match(j["text"].strip())]
            if found:
                out += found
                continue
            # 新版底栏把「全能参考 12s」合并成一项且 s 被 OCR 误读（如「～15g～」「～125～」），
            # 无法靠文本匹配时直接给该项右段（时长段）一个可点击中心
            if "参考" in i["text"] and re.search(r"\d", i["text"]):
                out.append({"text": i["text"], "cx": i["cx"] + i["w"] * 0.32,
                            "cy": i["cy"], "w": 20.0, "h": i.get("h", 14), "conf": 1.0})
    return out


def set_duration(nid, target):
    n = node_show(nid)
    cur = (n or {}).get("generation", {}).get("durationSeconds")
    if cur == target:
        log(f"duration already {target}s")
        return
    def _bar_items(sh):
        items = G.bar_ocr(sh)
        # 放大条带 OCR 偶发漏掉「1个 全能参考 Ns」整行，补用全屏 OCR 的底栏区域
        extra = [i for i in G.ocr(sh) if 840 <= i["cy"] <= 960 and 520 <= i["cx"] <= 1320]
        seen = {i["text"] for i in items}
        items = items + [i for i in extra if i["text"] not in seen]
        return items

    for _ in range(2):
        sh = G.screenshot()
        items = _bar_items(sh)
        if "参考" not in "".join(i["text"] for i in items):
            hit = next((i for i in items if "全能" in i["text"]), None)
            if not hit:  # OCR 常把「全能参考」截断成「•1个、全」
                hit = next((i for i in items if "全" in i["text"]), None)
            if not hit:
                raise Fail(f"底栏未找到全能参锚点: {[(round(i['cx']), i['text']) for i in items]}")
            G.click(hit["cx"] + hit["w"] / 2 + 16, hit["cy"])
            time.sleep(1.3)
            sh = G.screenshot()
            items = _bar_items(sh)
        has_real = any(re.match(r"^\d+\s*[sS]", i["text"].strip()) for i in items)
        if not has_real:
            chev = next((i for i in items if "全能参" in i["text"]), None)
            if chev is not None:
                G.click(chev["cx"] + 42, chev["cy"])
                time.sleep(0.9)
                sh = G.screenshot()
                items = _bar_items(sh)
        cands = _duration_cands(sh, items)
        if not cands:
            continue
        G.click(cands[0]["cx"], cands[0]["cy"])
        time.sleep(1.2)
        sh = G.screenshot()
        title = next((i for i in G.ocr(sh) if "选择视频生成时长" in i["text"]), None)
        if not title:
            title = next((i for i in G.ocr_region(sh, 450, 250, 1300, 850, upscale=2)
                          if "时长" in i["text"] or "选择" in i["text"]), None)
        if not title:
            raise Fail("点击时长后未出现「选择视频生成时长」弹窗")
        G.click(title["cx"] + 248, title["cy"] + 34)   # 弹窗内时长数值输入框
        time.sleep(0.5)
        G.key("a", "cmd")
        time.sleep(0.2)
        G.type_digits(str(target))
        time.sleep(0.5)
        G.key("return")
        time.sleep(1.0)
        n = node_show(nid)
        got = (n or {}).get("generation", {}).get("durationSeconds")
        if got == target:
            # 新版弹窗回车后不会自动消失，确认仍在则 Esc 关闭（避免后续点击被弹窗遮挡）
            if any("选择视频生成时长" in i["text"] for i in G.ocr(G.screenshot())):
                G.key("escape")
                time.sleep(0.5)
            log(f"duration set to {got}s")
            return
        G.key("escape")
        time.sleep(0.6)
        n = node_show(nid)
        if (n or {}).get("generation", {}).get("durationSeconds") == target:
            log(f"duration set to {target}s")
            return
        # 弹窗可能把数字吞进了编辑器：清空编辑器避免污染提示词
        G.key("backspace")
    raise Fail(f"时长设置失败: want {target}s")


def _ratio_click_point(sh):
    """底栏里定位「9:16 / 16:9」画面比例文字的点击点（以积分畅用为锚点向左裁剪 OCR）。"""
    items = G.bar_ocr(sh)
    anchor = next((i for i in items if "积分畅用" in i["text"]), None)
    if anchor is None:
        anchor = next((i for i in G.ocr(sh) if "积分畅用" in i["text"]), None)
    if anchor is None:
        return None
    crops = G.ocr_region(sh, anchor["cx"] - 380, anchor["cy"] - 20,
                         anchor["cx"] - 180, anchor["cy"] + 20, upscale=4)
    hit = next((i for i in crops if re.search(r"\d+\s*[:：]\s*\d+", i["text"])), None)
    if hit is None:
        return (anchor["cx"] - 300, anchor["cy"])
    return (hit["cx"] - hit["w"] * 0.30, hit["cy"])


def _digits(s):
    return re.sub(r"\D", "", s or "")


def set_ratio(nid, target):
    """设置底栏画面比例（9:16 / 16:9 等）。通过「画面比例」弹窗网格选项点选，并用 CLI 校验。"""
    n = node_show(nid)
    cur = (n or {}).get("generation", {}).get("ratio")
    if cur == target:
        log(f"ratio already {target}")
        return
    order = ["21:9", "16:9", "4:3", "1:1", "3:4", "9:16"]
    want = _digits(target)
    for attempt in range(4):
        sh = G.screenshot()
        if dismiss_survey(sh):
            time.sleep(0.5)
            sh = G.screenshot()
        pt = _ratio_click_point(sh)
        if not pt:
            time.sleep(1.0)
            continue
        G.click(*pt)
        time.sleep(1.1)
        sh = G.screenshot()
        items = G.ocr(sh)
        title = next((i for i in items if "画面比例" in i["text"]), None)
        if not title:
            # 弹窗未出现（可能点偏 / 底栏刷新中）；按 Esc 避免残留，稍后重试
            G.key("escape")
            time.sleep(0.6)
            continue
        row_y = title["cy"] + 59
        cands = [i for i in items
                 if _digits(i["text"]) == want and abs(i["cy"] - row_y) < 26]
        if cands:
            pick = cands[0]
            G.click(pick["cx"], pick["cy"])
        else:
            idx = order.index(target) if target in order else None
            if idx is None:
                G.key("escape")
                raise Fail(f"未知画幅 {target}")
            G.click(title["cx"] + idx * 48, row_y)
        time.sleep(1.2)
        got = (node_show(nid) or {}).get("generation", {}).get("ratio")
        if got == target:
            log(f"ratio set to {got}")
            return
        if any("画面比例" in i["text"] for i in G.ocr(G.screenshot())):
            G.key("escape")
            time.sleep(0.5)
    raise Fail(f"画幅设置失败: want {target}")


def click_editor_placeholder():
    items = G.snap_ocr()
    hits = [i for i in items if ("参考内容" in i["text"]) or ("上传最多" in i["text"]) or ("输入文字" in i["text"])]
    if hits:
        h = hits[0]
        G.click(h["cx"], h["cy"])
    else:
        t = next((i for i in items if "积分畅用" in i["text"] or "Seedance" in i["text"]), None)
        G.click(700, (t["cy"] if t else 917) - 75)
    time.sleep(0.4)


def _clean_ref_ocr(text):
    """去掉 OCR 误读出的首尾标点（如 '，视频1'/'视频1.'），用于引用候选名匹配。"""
    return re.sub(r"^[^\w\u4e00-\u9fff]+|[^\w\u4e00-\u9fff]+$", "", str(text or "").strip())


def insert_mention(name, tries=4):
    """点击 @ 引用弹层里的候选行。

    1220 经验：弹层里「视频1」的 TextOCR 置信度常只有 0.3（旧阈值 >=0.5 会连续失败），
    新画布弹层 header 为「输入“@”引用素材」，候选项在 header 下方约 40px（图片1）/ 90px（视频1）。
    匹配顺序：精确同名(conf>=0.45) → 关键词+尾号(loose) → 按 header 相对偏移兜底点击；
    填错行时 fill_prompt 的逐字符校验仍会清空重填。
    """
    kw = "视频" if name.startswith("视频") else "图片"
    tail = name[-1]
    fallback_off = {"图片1": (10, 40), "视频1": (0, 88)}.get(name, (0, 60))
    for _ in range(tries):
        G.key(19, "shift")  # '@'
        time.sleep(1.3)
        sh = G.screenshot()
        items = G.ocr(sh)
        header = next((i for i in items if "引用素材" in i["text"]), None)
        if not header:
            # 弹层未出现时删掉刚输入的孤立 '@'，否则下次重试会叠加成字面 '@{{...}}' 导致校验失败
            G.key("backspace")
            time.sleep(0.35)
            continue
        near = [i for i in items if header["cy"] - 10 < i["cy"] < header["cy"] + 220
                and abs(i["cx"] - header["cx"]) < 320]
        cands = [i for i in near if _clean_ref_ocr(i["text"]) == name and i["cy"] > header["cy"]
                 and i["conf"] >= 0.45]
        if not cands:
            cands = [i for i in near if kw in i["text"] and tail in i["text"] and i["cy"] > header["cy"] + 10]
        if cands:
            cands.sort(key=lambda i: i["cy"])
            log(f"chip candidate {name}: ({cands[0]['cx']:.0f},{cands[0]['cy']:.0f}) conf={cands[0]['conf']:.2f}")
            G.click(cands[0]["cx"], cands[0]["cy"])
            time.sleep(0.6)
            G.key("escape")
            time.sleep(0.35)
            return True
        # OCR 没读出候选行：按 header 相对偏移兜底（新画布行高固定）
        fx, fy = header["cx"] + fallback_off[0], header["cy"] + fallback_off[1]
        log(f"chip candidate {name}: OCR miss, fallback click ({fx:.0f},{fy:.0f})")
        G.click(fx, fy)
        time.sleep(0.6)
        G.key("escape")
        time.sleep(0.35)
        return True
    return False


def fill_prompt(nid, parts, refs):
    tokens = {}
    for r in refs:
        kind = "vid" if r.get("type") == "video" else "uri"
        tokens[r.get("title")] = "{{%s:%s}}" % (kind, r["id"])
    expected = expected_concat(parts, tokens)
    detail = ""
    for attempt in range(3):
        click_editor_placeholder()
        G.key("a", "cmd")
        time.sleep(0.15)
        G.key("backspace")
        time.sleep(0.3)
        for idx, p in enumerate(parts):
            if p["type"] == "text":
                G.paste_text(p["text"], wait=0.45)
            else:
                ok = insert_mention(p["name"])
                if not ok:
                    raise Fail(f"@{p['name']} 芯片插入失败（part {idx}）")
                log(f"chip inserted: {p['name']}")
        time.sleep(1.2)
        n = node_show(nid)
        got = (n or {}).get("generation", {}).get("prompt", "")
        if got == expected:
            log(f"prompt ok: {len(expected)} chars, {len(parts)} parts")
            return
        k = 0
        while k < min(len(got), len(expected)) and got[k] == expected[k]:
            k += 1
        detail = (f"提示词校验不一致: len got={len(got)} exp={len(expected)}; first diff at {k}: "
                  f"got={got[max(0, k - 20):k + 30]!r} exp={expected[max(0, k - 20):k + 30]!r}")
        log(f"attempt {attempt + 1} mismatch, refilling: {detail}")
    raise Fail(detail)


BUSY_STATUSES = {"running", "queued", "pending", "processing", "generating"}
TOAST_KEYS = ("最多同时", "稍后", "重试", "积分不足", "敏感", "违规", "失败", "错误",
              "审核", "上限", "请求", "消耗", "不支持", "超限")


def read_toast(path):
    """读取画布顶部居中提示条（toast）文字；无提示返回 None。"""
    items = G.ocr_region(path, 420, 140, 1380, 280, upscale=2)
    text = " ".join(i["text"].strip() for i in items if i["text"].strip())
    if any(k in text for k in TOAST_KEYS):
        return text
    return None


def wait_canvas_idle(exclude, timeout=7200):
    """「无限生成」最多同时 1 个任务：等待除 exclude 外的所有节点结束。"""
    t0 = time.time()
    logged = False
    while time.time() - t0 < timeout:
        items = node_ls()
        if not items:
            # CLI 偶发超时/解析失败会返回空列表，这不是画布空闲；继续等下一轮
            time.sleep(5)
            continue
        busy = [i for i in items if i.get("status") in BUSY_STATUSES and i["nodeId"] != exclude]
        if not busy:
            # 连续两次确认空闲，避免瞬态误判（误判会导致在别的任务仍运行时点提交）
            time.sleep(4)
            items2 = node_ls()
            busy2 = [i for i in items2 if i.get("status") in BUSY_STATUSES and i["nodeId"] != exclude]
            if items2 and not busy2:
                if logged:
                    log("canvas idle, ready to submit")
                return True
            continue
        if not logged:
            log("waiting for running task(s): " + ", ".join(f"{i.get('title')}({i.get('status')})" for i in busy))
            logged = True
        time.sleep(5)
    return False



def set_model(nid, target):
    """切换/确认 composer 的模型（CLI 校验 generation.model）。
    target 为 CLI 模型 id：seedance_2.0_fast_vip / seedance_2.0_mini。"""
    query = "2.0 Mini" if target.endswith("mini") else "2.0 Fast VIP"
    for attempt in range(4):
        n = node_show(nid) or {}
        cur = (n.get("generation") or {}).get("model")
        if cur == target:
            log(f"model ok: {cur}")
            return True
        sh = G.screenshot()
        anchor = next((i for i in G.ocr(sh)
                       if "seedance" in i["text"].lower() and 760 <= i["cy"] <= 980), None)
        if anchor is None:
            raise Fail("底栏未找到模型选择器（Seedance 文案）")
        G.click(anchor["cx"], anchor["cy"])
        time.sleep(1.3)
        sh = G.screenshot()
        menu_items = [i for i in G.ocr(sh) if 340 <= i["cy"] <= 820]
        sbox = next((i for i in menu_items if "搜索" in i["text"]), None)
        if sbox is None:
            sbox = next((i for i in menu_items if i["text"].strip().startswith("Q")), None)
        if sbox is not None:
            G.click(sbox["cx"], sbox["cy"])
            time.sleep(0.5)
            G.key("a", "cmd")
            time.sleep(0.2)
            G.setclip_text(query)
            G.key("v", "cmd")
            time.sleep(1.0)
            sh = G.screenshot()
            menu_items = [i for i in G.ocr(sh) if 340 <= i["cy"] <= 820]
        want_tokens = ("mini",) if target.endswith("mini") else ("fast", "vip")
        cand = next((i for i in menu_items
                     if "seedance" in i["text"].lower() and all(t in i["text"].lower() for t in want_tokens)), None)
        if cand is None:
            # OCR 可能截断，退而匹配 2.0 + 关键字
            cand = next((i for i in menu_items
                         if "2.0" in i["text"] and want_tokens[0] in i["text"].lower()), None)
        if cand is None:
            G.key("escape")
            time.sleep(0.6)
            continue
        G.click(cand["cx"], cand["cy"])
        time.sleep(1.4)
        n = node_show(nid) or {}
        got = (n.get("generation") or {}).get("model")
        log(f"set_model attempt {attempt + 1}: want={target} got={got}")
        if got == target:
            return True
        G.key("escape")
        time.sleep(0.5)
    raise Fail(f"模型切换失败: want={target}")



def _qiyong_item(sh):
    t = next((i for i in G.ocr(sh) if "积分畅用" in i["text"]), None)
    if t is None:
        reg = G.ocr_region(sh, 540, 800, 1500, 1020, upscale=2)
        t = next((i for i in reg if "积分畅用" in i["text"] or ("积分" in i["text"] and "用" in i["text"])), None)
    return t


def submit(nid, target, ratio="9:16", timeout=20, model="seedance_2.0_fast_vip"):
    n = node_show(nid)
    gen = (n or {}).get("generation", {})
    problems = []
    if gen.get("durationSeconds") != target:
        problems.append(f"duration={gen.get('durationSeconds')} want={target}")
    if gen.get("model") != model:
        problems.append(f"model={gen.get('model')} want={model}")
    if gen.get("ratio") != ratio or gen.get("resolution") != "720p" or gen.get("outputCount") != 1:
        problems.append(f"spec={gen.get('ratio')}/{gen.get('resolution')}/{gen.get('outputCount')} wantRatio={ratio}")
    if problems:
        raise Fail("提交前参数校验失败: " + "; ".join(problems))

    attempt = 0
    while True:
        attempt += 1
        if not wait_canvas_idle(nid):
            raise Fail("等待其他生成任务结束超时")
        ensure_fg()  # 等待期间用户可能切走 app / 弹出系统弹窗，点击前再确认一次
        time.sleep(1.5)  # 让画布 UI 从上一个任务结束的刷新中稳定
        sh = G.screenshot()
        t = _qiyong_item(sh)
        if t is None:
            # 偶发：任务状态切换瞬间面板重绘/遮挡导致 OCR 未识别，重试几次；仍没有则尝试重新打开目标节点 compose
            for _ in range(3):
                time.sleep(1.5)
                sh = G.screenshot()
                t = _qiyong_item(sh)
                if t:
                    break
        if t is None:
            log("底栏未找到「0积分畅用」文本，尝试重新打开目标节点 compose")
            try:
                n0 = node_show(nid) or {}
                ensure_compose_open(nid, n0.get("title"))
            except Exception as e:
                log(f"重新打开 compose 失败: {e}")
            time.sleep(1.0)
            sh = G.screenshot()
            t = _qiyong_item(sh)
        if t is None:
            dbg = f"/tmp/submit_no_bar_{nid}.png"
            shutil.copy(sh, dbg)
            raise Fail(f"底栏未找到「0积分畅用」文本（截图 {dbg}）")
        on = G.toggle_on(sh)
        if on is None:
            raise Fail("底栏未找到「0积分畅用」文本")
        if not on:
            # OCR 文本中心可能因合并识别偏右，多点位尝试点击开关
            for dx in (-80, -100, -60, -120, -45):
                G.click(t["cx"] + dx, t["cy"])
                time.sleep(0.6)
                sh = G.screenshot()
                on = G.toggle_on(sh)
                if on:
                    break
            if not on:
                raise Fail("「0积分畅用」开关无法打开")
            log("toggle switched ON")
        else:
            log(f"0积分畅用 toggle is ON (attempt {attempt})")
        pt = G.find_submit(sh, (t["cy"] - 30, t["cy"] + 30))
        if not pt:
            for _ in range(3):
                time.sleep(1.2)
                sh = G.screenshot()
                t2 = _qiyong_item(sh)
                if t2:
                    pt = G.find_submit(sh, (t2["cy"] - 30, t2["cy"] + 30))
                if pt:
                    break
            if not pt:
                dbg = f"/tmp/submit_no_button_{nid}.png"
                shutil.copy(sh, dbg)
                raise Fail(f"未找到白色圆形提交按钮（截图 {dbg}）")
        G.click(*pt)
        t0 = time.time()
        status = None
        while time.time() - t0 < timeout:
            time.sleep(1.5)
            it = next((i for i in node_ls() if i["nodeId"] == nid), None)
            status = it.get("status") if it else None
            if status and status != "empty":
                break
        if status and status != "empty":
            break
        sh = G.screenshot()
        toast = read_toast(sh)
        if toast:
            log(f"page toast: {toast}")
            if ("最多同时" in toast or "稍后" in toast) and attempt < 3:
                continue   # 并发生成限制：等前一个任务结束后再点
            raise Fail(f"网页提示拒绝提交: {toast}")
        if attempt >= 2:
            raise Fail("点击提交后节点仍为 empty（可能点空或页面要求确认）")
    n = node_show(nid)
    res = (n or {}).get("resources", [{}])[0]
    log(f"submitted: status={status} resourceId={res.get('resourceId')} credits={res.get('creditsAmount')}")
    return {"status": status, "resourceId": res.get("resourceId"), "submitId": res.get("submitId"),
            "creditsAmount": res.get("creditsAmount")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    ap.add_argument("--prompt", required=True)
    ap.add_argument("--image", required=True)
    ap.add_argument("--video", required=True)
    ap.add_argument("--title", required=True)
    ap.add_argument("--duration", type=int, required=True)
    ap.add_argument("--ratio", default="9:16", help="画面比例 9:16（默认）或 16:9 等")
    ap.add_argument("--model", default="seedance_2.0_fast_vip",
                    help="模型 id：seedance_2.0_fast_vip（默认）或 seedance_2.0_mini")
    ap.add_argument("--slug", default=None)
    ap.add_argument("--node-id", default=None, help="复用已存在的空草稿节点")
    ap.add_argument("--resume-loose", action="store_true",
                    help="续跑半成品草稿时不要用提示词内容校验 compose 归属（适合已填参考/时长但提示词未完成或需重填的节点）")
    a = ap.parse_args()
    ensure_fg()
    log(f"front ok: Google Chrome / project {PID}")
    prompt_text = open(a.prompt, encoding="utf-8").read().strip()
    parts = plan(prompt_text)
    slug = a.slug or a.title
    log(f"task {a.title} duration={a.duration}s parts={[(p['type'], p.get('name') or len(p['text'])) for p in parts]}")

    if a.node_id:
        nid = a.node_id
        n = node_show(nid) or {}
        if n.get("status") != "empty":
            raise Fail(f"节点状态为 {n.get('status')}，不是草稿(empty)")
        log(f"resume node {nid} title={n.get('title')!r}")
        close_compose()
        ensure_compose_open(nid, n.get("title"), verify=not a.resume_loose)
        existing = sorted(r.get("title", "") for r in n.get("generation", {}).get("references", []))
        if set(existing) == {"图片1", "视频1"}:
            refs = n["generation"]["references"]
            log("refs already uploaded")
        else:
            refs = upload_refs(nid, a.image, a.video, slug, existing)
        set_model(nid, a.model)
        set_ratio(nid, a.ratio)
        set_duration(nid, a.duration)
    else:
        item = create_node()
        nid = item["nodeId"]
        log(f"new node {nid} auto-title={item.get('title')!r}")
        time.sleep(0.8)
        if not compose_open():
            ensure_compose_open(nid, item.get("title"))
        set_model(nid, a.model)
        refs = upload_refs(nid, a.image, a.video, slug)
        set_ratio(nid, a.ratio)
        set_duration(nid, a.duration)

    # 先在仍在的 compose 里填好提示词（内容可唯一校验归属），最后再改名并按已知位置重开 compose 提交；
    # 避免先改名导致与旧草稿重名、再按标题 OCR 点到别的节点。
    fill_prompt(nid, parts, refs)
    cur = (node_show(nid) or {}).get("title", "")
    if _norm(cur) != _norm(a.title):
        if cli_rename_node(nid, a.title):
            pass  # CLI 改名不触碰界面，compose 仍打开在目标节点上，直接进入提交
        else:
            pos = rename_node(nid, a.title)
            if pos and pos != "noop":
                if not open_compose_at(pos, nid):
                    ensure_compose_open(nid, a.title)
            elif pos is None:
                log("warn: 改名未完成，继续以当前标题提交")
            else:
                log("title already target")
    sub = submit(nid, a.duration, a.ratio, model=a.model)
    out = {"title": a.title, "nodeId": nid, "duration": a.duration, "dir": a.dir, **sub}
    print("RESULT " + json.dumps(out, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    try:
        main()
    except Fail as e:
        print(f"[submit] FAIL: {e}", file=sys.stderr, flush=True)
        sys.exit(1)
