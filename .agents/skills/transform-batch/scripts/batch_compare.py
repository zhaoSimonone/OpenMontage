#!/usr/bin/env python3
"""生成「原视频 vs 成片」左右对比视频（每个任务的固定交付物之一）。

布局：左 = 原视频（base），右 = 成片（final），各自等比缩放到基准宽度的一半并居中补黑，
顶部烧录「原视频」/「成片」标签，右下角烧录输出帧号（方便核对切点 C）。
帧数 / 帧率 / 音轨都以 base 为准：帧数用解码帧数，绝不用 -shortest 截断；
音轨 -c:a copy 复用 base（成片音轨已由验收证明与 base 一致）。
成片比原片短、或成片音轨已重定时时用 --pair-to final：画布/帧数/音轨改成跟成片，
否则右栏会在成片结束后定格、声音也会跟右栏错位。

用法:
  $VPY batch_compare.py --base <原片.mp4> --final <成片.mp4> --out <对比.mp4> [--crf 20]
                        [--pair-to base|final]
"""
from __future__ import annotations

import argparse
import subprocess
import tempfile
from fractions import Fraction
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from om_batch_common import FFMPEG, audio_md5, env_with_ffmpeg, probe  # noqa: E402

# drawtext 需要字体文件；优先中文字体，找不到就退回 ASCII 标签
FONTS = [
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/Library/Fonts/Arial Unicode.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
]


def pick_font() -> str | None:
    for f in FONTS:
        if Path(f).exists():
            return f
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", required=True, help="原视频（基准）")
    ap.add_argument("--final", required=True, help="成片")
    ap.add_argument("--out", required=True)
    ap.add_argument("--crf", type=int, default=20)
    ap.add_argument("--preset", default="medium")
    ap.add_argument("--pair-to", choices=("base", "final"), default="base",
                    help="哪一侧决定输出帧数与音轨：base（默认，成片与原片等长、"
                         "音轨复用原片）或 final（成片比原片短、或音轨已重定时，"
                         "按成片的帧数与音轨出对比，避免右栏定格、声音错位）")
    args = ap.parse_args()

    bv = probe(args.base, count_frames=True).get("video") or {}
    if not bv:
        print(f"基准视频无视频流: {args.base}", file=sys.stderr)
        return 2
    # ref 决定画布尺寸、帧数、帧率、起始偏移和音轨
    ref, audio_src = bv, args.base
    if args.pair_to == "final":
        fv = probe(args.final, count_frames=True).get("video") or {}
        if not fv:
            print(f"成片无视频流: {args.final}", file=sys.stderr)
            return 2
        ref, audio_src = fv, args.final
    W, H, N = ref["width"], ref["height"], ref["frames"]
    fps = ref.get("avg_frame_rate") or ref.get("r_frame_rate") or str(ref["fps"])
    timebase = 1 / Fraction(fps)
    # 单侧宽度取偶数，避免 hstack 后色度栅格错位
    W2 = (W // 2) // 2 * 2
    H2 = (H // 2) // 2 * 2
    font = pick_font()
    fs = max(18, H2 // 22)
    box = "box=1:boxcolor=black@0.55:boxborderw=10"

    def side(label: str, ascii_label: str) -> str:
        text = label if font else ascii_label
        dt = (f",drawtext=fontfile='{font}':text='{text}':x=24:y=24:fontsize={fs}:"
              f"fontcolor=white:{box}") if font else \
             (f",drawtext=text='{ascii_label}':x=24:y=24:fontsize={fs}:fontcolor=white:{box}")
        # 按帧序号重排 PTS：左右两侧必须严格按帧号配对，不能依赖各自的容器起始偏移
        return (f"settb={timebase},setpts=N,"
                f"scale={W2}:{H2}:force_original_aspect_ratio=decrease,"
                f"pad={W2}:{H2}:(ow-iw)/2:(oh-ih)/2:black,setsar=1{dt}")

    counter = (f"drawtext=fontfile='{font}':text='%{{n}}':x=w-tw-24:y=h-th-24:fontsize={fs}:"
               f"fontcolor=white:{box}") if font else \
              (f"drawtext=text='%{{n}}':x=w-tw-24:y=h-th-24:fontsize={fs}:fontcolor=white:{box}")

    # 还原 ref 的视频起始偏移，保持与复用音轨的 A/V 关系
    start = float(ref.get("start_time") or 0.0)
    fc = (f"[0:v]{side('原视频', 'ORIGINAL')}[l];"
          f"[1:v]{side('成片', 'RESULT')}[r];"
          f"[l][r]hstack=inputs=2,settb={timebase},setpts=N,{counter}[v]")
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    # 受管环境的批量删除闸门会拦截 TemporaryDirectory 清理；改为固定工作子目录，不自动删除。
    tmp = Path(tempfile.mkdtemp(prefix="compare_work_", dir=out.parent))
    video = str(tmp / "video.mp4")
    for cmd in (
        [FFMPEG, "-v", "error", "-reinit_filter", "0", "-i", args.base,
         "-reinit_filter", "0", "-i", args.final, "-filter_complex", fc,
         "-map", "[v]", "-an", "-r", fps, "-fps_mode", "cfr",
         "-enc_time_base", str(timebase), "-frames:v", str(N),
         "-c:v", "libx264", "-preset", args.preset, "-crf", str(args.crf),
         "-pix_fmt", "yuv420p", video],
        [FFMPEG, "-v", "error", "-n", "-copyts", "-itsoffset", str(start),
         "-i", video, "-i", audio_src, "-map", "0:v", "-map", "1:a:0?",
         "-c", "copy", "-movflags", "+faststart", str(out)],
    ):
        p = subprocess.run(cmd, capture_output=True, text=True, env=env_with_ffmpeg())
        if p.returncode:
            print(p.stderr[-3000:], file=sys.stderr)
            return p.returncode
    ov = probe(str(out), count_frames=True).get("video") or {}
    if (ov.get("frames") != N or abs(ov["fps"] - ref["fps"]) >= .01
            or abs(ov["start_time"] - start) >= .005
            or audio_md5(audio_src) != audio_md5(out)):
        print(f"对比视频规格或音轨不一致: {ov} / {ref}", file=sys.stderr)
        return 1
    print(f"对比视频: {out}  {ov.get('width')}x{ov.get('height')} "
          f"{ov.get('frames')} 帧 @ {ov.get('r_frame_rate')}（基准 {N} 帧 @ {fps}）"
          + ("" if ov.get("frames") == N else "  [警告] 帧数与基准不一致"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
