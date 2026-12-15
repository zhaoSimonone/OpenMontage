#!/usr/bin/env python3
"""transform-batch 公共工具：ffprobe / 命令执行 / job.json 读写 / 队列。

设计约束（来自 transform-splice-cover / video-sticker-restore 的既有教训）：
  * 时间边界一律用解码帧号，不用 -ss / -t / -c copy 切视频；
  * ffmpeg 不在系统 PATH，固定用 ~/.cache/ffmpeg-bin/darwin_arm64；
  * 抠像 / 音频脚本需要 numpy+scipy+opencv，用 palmier 的 .venv-lama 解释器跑。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import subprocess
import time
from pathlib import Path

FFMPEG_DIR = os.environ.get("OM_FFMPEG_DIR", "/Users/macbook/.cache/ffmpeg-bin/darwin_arm64")
FFMPEG = os.environ.get("OM_FFMPEG") or (
    f"{FFMPEG_DIR}/ffmpeg" if os.path.exists(f"{FFMPEG_DIR}/ffmpeg") else "ffmpeg"
)
FFPROBE = os.environ.get("OM_FFPROBE") or (
    f"{FFMPEG_DIR}/ffprobe" if os.path.exists(f"{FFMPEG_DIR}/ffprobe") else "ffprobe"
)
# 带 numpy / scipy / opencv / PIL 的解释器（系统 python3 缺 scipy）
VPY = os.environ.get("OM_VPY", "/Users/macbook/Desktop/dev/code/palmier-pro/.venv-lama/bin/python")

BATCH_DIRNAME = "_batch"
SCHEMA = "om-transform-batch/1"

# 产物/派生文件的文件名特征（命中即不参与角色判定）
OUTPUT_PATTERNS = [
    r"^对比", r"_剪辑成片", r"_with_audio", r"_贴图版", r"_放大\d+%", r"_加宽\d+%", r"圣光",
    r"_v\d+\.mp4$", r"_局部修复", r"_修复前后对比", r"^out", r"^final",
]
DERIVED_PATTERNS = [r"静音版", r"_帧\.mp4$", r"^变装前_", r"^变装后_"]


def env_with_ffmpeg() -> dict:
    env = dict(os.environ)
    env["PATH"] = f"{FFMPEG_DIR}:{env.get('PATH', '')}"
    # transform-splice-cover / video-sticker-restore 的脚本读这两个变量，
    # 不设就会回退到 /opt/homebrew/bin（本机不存在）。
    env.setdefault("OM_FFMPEG", FFMPEG)
    env.setdefault("OM_FFPROBE", FFPROBE)
    return env


def run(cmd, log_path: Path | None = None, check: bool = False) -> tuple[int, str, str]:
    """执行命令；cmd 为 list。返回 (rc, stdout, stderr)。"""
    cmd = [str(c) for c in cmd]
    p = subprocess.run(cmd, capture_output=True, text=True, env=env_with_ffmpeg())
    if log_path is not None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(f"\n$ {shlex.join(cmd)}\n[rc={p.returncode}]\n")
            if p.stdout:
                fh.write(p.stdout[-20000:] + "\n")
            if p.stderr:
                fh.write("--- stderr ---\n" + p.stderr[-20000:] + "\n")
    if check and p.returncode != 0:
        raise RuntimeError(f"command failed rc={p.returncode}: {shlex.join(cmd)}\n{p.stderr[-2000:]}")
    return p.returncode, p.stdout, p.stderr


def _frac(s: str | None) -> float:
    if not s:
        return 0.0
    if "/" in s:
        a, b = s.split("/", 1)
        try:
            return float(a) / float(b) if float(b) else 0.0
        except ValueError:
            return 0.0
    try:
        return float(s)
    except ValueError:
        return 0.0


def probe(path: str | Path, count_frames: bool = False) -> dict:
    """ffprobe 读取容器/流参数。count_frames=True 时用解码计数（慢但准确）。"""
    path = str(path)
    cmd = [FFPROBE, "-v", "error", "-show_format", "-show_streams", "-of", "json"]
    if count_frames:
        cmd += ["-count_frames"]
    cmd.append(path)
    rc, out, err = run(cmd)
    if rc != 0:
        return {"path": path, "error": err.strip()[-500:]}
    d = json.loads(out or "{}")
    v = next((s for s in d.get("streams", []) if s.get("codec_type") == "video"), None)
    a = next((s for s in d.get("streams", []) if s.get("codec_type") == "audio"), None)
    info = {
        "path": path,
        "size_bytes": int(d.get("format", {}).get("size", 0) or 0),
        "container_duration": _frac(d.get("format", {}).get("duration")),
        "video": None,
        "audio": None,
    }
    if v:
        frames = v.get("nb_read_frames") or v.get("nb_frames")
        info["video"] = {
            "width": int(v.get("width", 0) or 0),
            "height": int(v.get("height", 0) or 0),
            "fps": round(_frac(v.get("avg_frame_rate") or v.get("r_frame_rate")), 4),
            "avg_frame_rate": v.get("avg_frame_rate"),
            "r_frame_rate": v.get("r_frame_rate"),
            "frames": int(frames) if frames and str(frames).isdigit() else None,
            "duration": _frac(v.get("duration")),
            "start_time": _frac(v.get("start_time")),
            "pix_fmt": v.get("pix_fmt"),
            "codec": v.get("codec_name"),
            "sar": v.get("sample_aspect_ratio"),
            "dar": v.get("display_aspect_ratio"),
            "color_range": v.get("color_range"),
            "color_space": v.get("color_space"),
        }
    if a:
        info["audio"] = {
            "codec": a.get("codec_name"),
            "sample_rate": int(a.get("sample_rate", 0) or 0),
            "channels": int(a.get("channels", 0) or 0),
            "duration": _frac(a.get("duration")),
            "start_time": _frac(a.get("start_time")),
        }
    return info


def audio_md5(path: str | Path) -> str | None:
    """解码后音频 MD5（音轨复用验收用）。"""
    rc, out, _ = run([FFMPEG, "-v", "error", "-i", str(path), "-map", "0:a:0", "-f", "md5", "-"])
    if rc != 0:
        return None
    return out.strip().replace("MD5=", "") or None


def slugify(name: str) -> str:
    s = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", name, flags=re.UNICODE).strip("-")
    return s[:80] or "job"


def batch_dir(root: Path) -> Path:
    return root / BATCH_DIRNAME


def job_dir(root: Path, slug: str) -> Path:
    return batch_dir(root) / slug


def load_job(root: Path, slug: str) -> dict:
    p = job_dir(root, slug) / "job.json"
    return json.loads(p.read_text(encoding="utf-8"))


def save_job(root: Path, job: dict) -> Path:
    d = job_dir(root, job["job_id"])
    d.mkdir(parents=True, exist_ok=True)
    job["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    p = d / "job.json"
    p.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def iter_all_jobs(root: Path) -> list[dict]:
    """全部任务（含已跳过的）。需要看到跳过记录的脚本用这个。"""
    b = batch_dir(root)
    if not b.exists():
        return []
    jobs = []
    for p in sorted(b.glob("*/job.json")):
        try:
            jobs.append(json.loads(p.read_text(encoding="utf-8")))
        except json.JSONDecodeError:
            continue
    return jobs


def is_skipped(job: dict) -> bool:
    """任务是否被人工标记为「跳过」（例如已在别处剪完）。"""
    s = job.get("skip")
    if isinstance(s, dict):
        return bool(s.get("reason"))
    return bool(s)


def skip_reason(job: dict) -> str:
    s = job.get("skip")
    if isinstance(s, dict):
        return str(s.get("reason") or "")
    return "已跳过" if s else ""


def iter_jobs(root: Path, include_skipped: bool = False) -> list[dict]:
    """默认只返回在跑的任务；跳过的不参与分析 / 计划 / 渲染 / 验收。"""
    jobs = iter_all_jobs(root)
    return jobs if include_skipped else [j for j in jobs if not is_skipped(j)]


def is_output_name(name: str, width: int, height: int) -> bool:
    if width == 1080 and height == 960:  # 既有对比视频规格
        return True
    return any(re.search(p, name) for p in OUTPUT_PATTERNS)


def is_derived_name(name: str) -> bool:
    return any(re.search(p, name) for p in DERIVED_PATTERNS)


def classify_role(name: str, info: dict) -> tuple[str, str, list[str]]:
    """返回 (role, 依据, 疑点)。role 只是建议值，必须经人确认。"""
    v, a = info.get("video") or {}, info.get("audio") or {}
    w, h, fps = v.get("width", 0), v.get("height", 0), v.get("fps", 0.0)
    sr = (a or {}).get("sample_rate", 0)
    notes: list[str] = []
    if is_output_name(name, w, h):
        return "output", "文件名/画幅命中产物特征", notes
    derived = is_derived_name(name)
    if fps >= 29.5:
        if fps >= 50:
            notes.append(f"原片为高帧率 {fps}fps，帧映射与常规 30fps 原片不同，需确认")
        if abs(fps - 29.75) < 0.2:
            notes.append("原片帧率 119/4（29.75fps），需确认按哪个基准帧率映射")
        if not sr:
            notes.append("帧率像原片但没有音轨：可能是无声副本或纯画面导出，不能当音轨基准")
        elif sr != 44100:
            notes.append(f"原片音轨采样率 {sr}Hz ≠ 44.1kHz 指纹")
        if derived:
            notes.append("文件名像派生片段，但帧率指纹像原片，需确认")
        return "original", f"fps={fps} + audio={sr or '无'}", notes
    if abs(fps - 24) < 0.6:
        if derived:
            return "derived", "文件名含派生特征（静音版/按帧切出的片段）", notes
        if sr in (0, 32000):
            return "generated", f"fps={fps} + audio={sr or '无'}（生成模型指纹）", notes
        if sr == 44100:
            notes.append("24fps 但音轨 44.1kHz：可能已换过原声的派生片段，角色需确认")
            return "derived", f"fps={fps} + audio={sr}（指纹冲突）", notes
        notes.append(f"24fps 但音轨 {sr}Hz 未知指纹")
        return "generated", f"fps={fps} + audio={sr}", notes
    notes.append(f"帧率 {fps} 不在已知指纹内（30/60=原片，24=生成）")
    return "unknown", f"fps={fps} + audio={sr or '无'}", notes


def subrole_from_name(name: str) -> str | None:
    if "变装前" in name:
        return "generated_pre"
    if "变装后" in name:
        return "generated_post"
    return None


def write_queue(root: Path) -> Path:
    """汇总所有 job.json → _batch/queue.json + queue.md（跳过的不进主表，单独列出）。"""
    all_jobs = iter_all_jobs(root)
    jobs = [j for j in all_jobs if not is_skipped(j)]
    skipped = [j for j in all_jobs if is_skipped(j)]
    b = batch_dir(root)
    b.mkdir(parents=True, exist_ok=True)
    (b / "queue.json").write_text(json.dumps(jobs, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [
        "# 变装批量队列",
        "",
        f"根目录：`{root}`　生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}",
        "",
        "| 任务 | 状态 | 类型 | 原片 | 生成素材 | 待确认 |",
        "|---|---|---|---|---|---|",
    ]
    for j in jobs:
        ins = j.get("inputs", [])
        orig = [Path(i["path"]).name for i in ins if i["role"] == "original"]
        gens = [Path(i["path"]).name for i in ins if i["role"].startswith("generated")]
        tt = j.get("task_type")
        tt_s = f"{tt}" + ("+片段" if j.get("clip_range_needed") else "") if tt else "待定"
        lines.append(
            f"| {j['job_id']} | {j.get('status')} | {tt_s} | "
            f"{'<br>'.join(orig) or '—'} | {'<br>'.join(gens) or '—'} | "
            f"{len(j.get('needs_confirm', []))} 项 |"
        )
    if skipped:
        lines += ["", f"## 已跳过（{len(skipped)}，不参与分析/计划/渲染/验收）", ""]
        lines += [f"- `{j['job_id']}`：{skip_reason(j)}" for j in skipped]
    (b / "queue.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return b / "queue.md"


def sha1_short(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:10]
