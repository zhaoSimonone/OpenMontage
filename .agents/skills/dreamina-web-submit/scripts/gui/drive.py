#!/usr/bin/env python3
"""Dreamina 即梦画布网页 GUI 驱动辅助（macOS Retina 2x, 屏幕 1728x1117 pt）。

依赖 scripts/gui/build.sh 编译出的工具（默认 /tmp/dreamina-gui）：
  click rclick dclick key2 setclip scroll ocr
所有坐标均为 pt（屏幕点），截图 px = pt * 2。
"""
import os
import re
import subprocess
import time

from PIL import Image

BIN = os.environ.get("DREAMINA_GUI_BIN", "/tmp/dreamina-gui")
SCALE = 2.0

KEYCODES = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9,
    "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19,
    "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25, "7": 26, "-": 27, "8": 28,
    "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35, "return": 36,
    "l": 37, "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45,
    "m": 46, ".": 47, "tab": 48, "space": 49, "`": 50, "backspace": 51, "escape": 53,
    "left": 123, "right": 124, "down": 125, "up": 126,
}


def _run(args, **kw):
    return subprocess.run(args, capture_output=True, text=True, **kw)


def click(x, y):
    _run([f"{BIN}/click", str(x), str(y)])


def rclick(x, y):
    _run([f"{BIN}/rclick", str(x), str(y)])


def dclick(x, y):
    _run([f"{BIN}/dclick", str(x), str(y)])


def scroll(x, y, dy):
    _run([f"{BIN}/scroll", str(x), str(y), str(dy)])


def drag(x1, y1, x2, y2, steps=24, dur_ms=500):
    _run([f"{BIN}/drag", str(x1), str(y1), str(x2), str(y2), str(steps), str(dur_ms)])


def scroll2(x, y, dy=0, dx=0):
    """二维滚动平移画布：dy 垂直（正=向下翻看下方），dx 水平（正=向右翻看右侧）。"""
    _run([f"{BIN}/scroll2", str(x), str(y), str(dy), str(dx)])


def key(name, flags=""):
    """key('v','cmd') / key('return') / key('@' 不支持, 用 key_code(19,'shift'))"""
    if isinstance(name, int):
        code = name
    else:
        code = KEYCODES.get(name.lower(), None)
        if code is None:
            code = int(name)
    args = [f"{BIN}/key2", str(code)]
    if flags:
        args.append(flags)
    _run(args)


def type_digits(s):
    for ch in str(s):
        key(ch)


def setclip_text(s, path="/tmp/dg_clip.txt"):
    with open(path, "w", encoding="utf-8") as f:
        f.write(s)
    _run([f"{BIN}/setclip", path])


def paste_text(s, path="/tmp/dg_clip.txt", wait=0.25):
    setclip_text(s, path)
    time.sleep(0.15)
    key("v", "cmd")
    time.sleep(wait)


def screenshot(path="/tmp/dg_shot.png"):
    subprocess.run(["screencapture", "-x", path], check=True)
    return path


def frontmost_app():
    """当前前台应用名（全屏坐标点击只对最前面的窗口有效）。"""
    r = _run(["osascript", "-e",
              'tell application "System Events" to get name of first application process whose frontmost is true'])
    return r.stdout.strip()


def chrome_front_url():
    """Chrome 第 1 个窗口当前标签 URL（用于校验是不是目标画布）。"""
    r = _run(["osascript", "-e",
              'tell application "Google Chrome" to get URL of active tab of window 1'])
    return r.stdout.strip()


def ensure_chrome_front():
    """把 Google Chrome 激活到前台并返回前台应用名（GUI 脚本按全屏坐标操作，别的前台 app/弹窗会吃掉点击）。"""
    _run(["osascript", "-e", 'tell application "Google Chrome" to activate'])
    time.sleep(0.8)
    return frontmost_app()


# macOS 系统/浏览器弹窗关键词（Chrome 本地网络权限、系统权限、隐私提示等）
BLOCKER_HINTS = ("查找本地", "本地网络", "是否允许", "允许“Google Chrome”", '允许"Google Chrome"',
                 "打开“系统设置”", "屏幕录制", "辅助功能")


def detect_blocker_dialog(path=None):
    """截图 OCR 检测遮挡浏览器的系统弹窗；返回命中的 OCR 项（空列表=未发现）。"""
    path = path or screenshot()
    items = ocr(path)
    return [i for i in items if any(k in i["text"] for k in BLOCKER_HINTS)]


def ocr(path, filt=None):
    cmd = [f"{BIN}/ocr", path, str(int(SCALE))]
    if filt:
        cmd.append(filt)
    out = _run(cmd).stdout
    items = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) >= 6:
            try:
                cx, cy, w, h, conf = map(float, parts[:5])
            except ValueError:
                continue
            items.append({"cx": cx, "cy": cy, "w": w, "h": h, "conf": conf, "text": parts[5]})
    return items


def ocr_region(path, x0, y0, x1, y1, upscale=1, tmp="/tmp/dg_ocr_crop.png"):
    """裁剪 pt 区域（可选放大）再 OCR；返回坐标仍为全屏 pt。"""
    im = Image.open(path).convert("RGB")
    c = im.crop((int(x0 * SCALE), int(y0 * SCALE), int(x1 * SCALE), int(y1 * SCALE)))
    if upscale > 1:
        c = c.resize((c.width * upscale, c.height * upscale), Image.LANCZOS)
    c.save(tmp)
    scale = SCALE * upscale
    out = _run([f"{BIN}/ocr", tmp, str(int(scale))]).stdout
    items = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) >= 6:
            try:
                cx, cy, w, h, conf = map(float, parts[:5])
            except ValueError:
                continue
            items.append({"cx": cx + x0, "cy": cy + y0, "w": w, "h": h, "conf": conf, "text": parts[5]})
    return items


def bar_ocr(path, pad=26):
    """compose 底栏 OCR：先全屏 OCR 找「积分畅用」锚点，再裁剪其上下条带放大识别。

    底栏的屏幕位置随画布缩放/输入框高度变化（观测到 y≈814~922pt），不能用固定坐标。
    """
    items = ocr(path)
    anchor = next((i for i in items if "积分畅用" in i["text"]), None)
    if anchor is None:
        anchor = next((i for i in items if "免积分" in i["text"]), None)
    if anchor is not None:
        cy = anchor["cy"]
        return ocr_region(path, 540, cy - pad, 1300, cy + pad, upscale=3)
    return ocr_region(path, 760, 892, 1130, 948, upscale=3)


def snap_ocr(path="/tmp/dg_shot.png"):
    screenshot(path)
    return ocr(path)


def find(items, text, exact=True, region=None, min_conf=0.0):
    out = []
    for it in items:
        ok = (it["text"].strip() == text) if exact else (text in it["text"])
        if not ok or it["conf"] < min_conf:
            continue
        if region:
            x0, y0, x1, y1 = region
            if not (x0 <= it["cx"] <= x1 and y0 <= it["cy"] <= y1):
                continue
        out.append(it)
    return out


def click_text(text, exact=True, region=None, min_conf=0.0, path="/tmp/dg_shot.png"):
    items = snap_ocr(path)
    hits = find(items, text, exact=exact, region=region, min_conf=min_conf)
    if not hits:
        return None
    h = hits[0]
    click(h["cx"], h["cy"])
    return h


def _pixels(path):
    return Image.open(path).convert("RGB")


def _qiyong_hits(path):
    """全屏 OCR 找「0积分畅用」；长提示词/多行输入时全屏 OCR 偶发漏掉底栏右侧，裁剪底栏区域放大兜底。"""
    items = ocr(path)
    hits = [i for i in items if "积分畅用" in i["text"] or ("积分" in i["text"] and "用" in i["text"])]
    if hits:
        return hits
    items = ocr_region(path, 540, 800, 1500, 1020, upscale=2)
    return [i for i in items if "积分畅用" in i["text"] or ("积分" in i["text"] and "用" in i["text"])]


def toggle_on(path="/tmp/dg_shot.png"):
    """定位底栏「0积分畅用」文本并在其左侧采样开关的蓝色像素。"""
    hits = _qiyong_hits(path)
    if not hits:
        return None
    t = hits[0]
    im = _pixels(path)
    blue = 0
    total = 0
    # 新版底栏 OCR 常把「[开关] 0积分畅用 | ✦ 0 774」合并成一项（中心偏右），窗口向左放宽到 150pt；
    # 更左侧的蓝色「免积分」徽章不在该窗口内，不会误判
    x0 = int((t["cx"] - 150) * SCALE)
    x1 = int((t["cx"] - 5) * SCALE)
    y0 = int((t["cy"] - 18) * SCALE)
    y1 = int((t["cy"] + 18) * SCALE)
    for x in range(x0, x1, 3):
        for y in range(y0, y1, 3):
            r, g, b = im.getpixel((x, y))
            total += 1
            if b > 170 and b - r > 70 and g > 90:
                blue += 1
    return blue / max(total, 1) > 0.02


def find_submit(path="/tmp/dg_shot.png", cy_range=None):
    """在底栏右侧找白色圆形提交按钮的质心(亮度 blob)。cy_range 可限定纵向搜索条带。"""
    im = _pixels(path)
    y0, y1 = cy_range if cy_range else (885, 955)
    xs, ys = [], []
    for x in range(int(1140 * SCALE), int(1320 * SCALE), 2):
        for y in range(int(y0 * SCALE), int(y1 * SCALE), 2):
            r, g, b = im.getpixel((x, y))
            if r > 195 and g > 195 and b > 195:
                xs.append(x)
                ys.append(y)
    if len(xs) < 400:
        return None
    return (sum(xs) / len(xs) / SCALE, sum(ys) / len(ys) / SCALE)


def find_plus(path="/tmp/dg_shot.png"):
    """compose 输入区“+”按钮：在「配色」下方找尺寸≈12.5pt 的亮色十字连通域（找最右一个）。

    提示词变长/出现参考芯片时 compose 面板高度变化，「配色」的 y 会在 540~720pt 间漂移，
    因此先全宽 OCR 查找锚点，再在其下方搜索。
    """
    items = [i for i in ocr_region(path, 450, 420, 1300, 950, upscale=2) if "配色" in i["text"]]
    if not items:
        return None
    t = items[0]
    im = _pixels(path)
    x0, x1 = int((t["cx"] - 80) * SCALE), int((t["cx"] + 320) * SCALE)
    y0, y1 = int((t["cy"] + 20) * SCALE), int((t["cy"] + 130) * SCALE)
    W, H = x1 - x0, y1 - y0
    step = 2
    mask = [[False] * W for _ in range(H)]
    for j in range(0, H, step):
        for i in range(0, W, step):
            r, g, b = im.getpixel((x0 + i, y0 + j))
            if r > 160 and g > 160 and b > 160:
                mask[j][i] = True
    seen = [[False] * W for _ in range(H)]
    cands = []
    for j in range(0, H, step):
        for i in range(0, W, step):
            if mask[j][i] and not seen[j][i]:
                st = [(i, j)]
                seen[j][i] = True
                xs, ys = [], []
                while st:
                    x, y = st.pop()
                    xs.append(x)
                    ys.append(y)
                    for dx, dy in ((step, 0), (-step, 0), (0, step), (0, -step)):
                        nx, ny = x + dx, y + dy
                        if 0 <= nx < W and 0 <= ny < H and mask[ny][nx] and not seen[ny][nx]:
                            seen[ny][nx] = True
                            st.append((nx, ny))
                w = (max(xs) - min(xs)) / SCALE
                h = (max(ys) - min(ys)) / SCALE
                cx = (x0 + sum(xs) / len(xs)) / SCALE
                cy = (y0 + sum(ys) / len(ys)) / SCALE
                if 8 <= w <= 18 and 8 <= h <= 18 and abs(w - h) <= 4:
                    cands.append((cx, cy))
    if not cands:
        return None
    cands.sort(key=lambda c: -c[0])
    return cands[0]


def find_duration_picker_anchor(items):
    """底栏被折叠时，找「全能参」锚点右侧的 chevron 按钮位置。"""
    hits = [i for i in items if "全能" in i["text"]]
    if not hits:
        return None
    it = hits[0]
    return (it["cx"] + it["w"] / 2 + 14, it["cy"])


def find_toolbar_video_icon(path="/tmp/dg_shot.png"):
    """定位左侧工具栏的「视频节点」图标（从上往下第 3 个图标：T / 图片 / 视频）。

    工具栏的 y 位置会因窗口/页面布局变化漂移（实测视频图标 448 → 469pt），
    故按白色图标像素的纵向聚类定位，不硬编码坐标。
    """
    im = _pixels(path)
    x0, x1 = int(72 * SCALE), int(108 * SCALE)
    y0, y1 = int(330 * SCALE), int(900 * SCALE)
    rows = []
    for y in range(y0, y1):
        cnt = 0
        for x in range(x0, x1, 2):
            r, g, b = im.getpixel((x, y))
            if r > 150 and g > 150 and b > 150:
                cnt += 1
        if cnt >= 6:
            rows.append(y)
    if not rows:
        return None
    clusters = []
    start = prev = rows[0]
    for y in rows[1:]:
        if y - prev > 30:      # 同一图标内部笔画间隙 <15pt(30px)，图标之间间距 ~23pt(46px)
            clusters.append((start, prev))
            start = y
        prev = y
    clusters.append((start, prev))
    clusters = [c for c in clusters if c[1] - c[0] >= 14]   # 过滤分割线等细小像素
    if len(clusters) < 3:
        return None
    gy0, gy1 = clusters[2]
    xs = []
    for y in range(gy0, gy1 + 1, 2):
        for x in range(x0, x1, 2):
            r, g, b = im.getpixel((x, y))
            if r > 150 and g > 150 and b > 150:
                xs.append(x)
    cx = (sum(xs) / len(xs) / SCALE) if xs else 88.0
    return (cx, (gy0 + gy1) / 2 / SCALE)


def find_zoom_label(path="/tmp/dg_shot.png"):
    """OCR 左下角画布缩放百分比标签（如 '50%'）。"""
    hits = [i for i in ocr_region(path, 140, 970, 260, 1025, upscale=4) if "%" in i["text"]]
    return hits[0] if hits else None


def wait_until(fn, timeout=10.0, interval=0.4):
    t0 = time.time()
    while time.time() - t0 < timeout:
        v = fn()
        if v:
            return v
        time.sleep(interval)
    return None
