"""Frame-domain edit list shared by planning, rendering and independent review."""
from __future__ import annotations

import argparse
import json
import subprocess
from contextlib import closing
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

from om_batch_common import FFMPEG, env_with_ffmpeg, probe
from splice_plain import decoder, encoder


def rate(video):
    fps = Fraction(str(video["fps"]))
    raw = video.get("avg_frame_rate") or video.get("r_frame_rate")
    if raw and raw != "0/0" and abs(Fraction(raw) - fps) < .001:
        fps = Fraction(raw)
    if fps <= 0:
        raise ValueError("素材帧率无效")
    return fps


def timeline(job, spec):
    inputs = {item["path"]: item for item in job["inputs"]}
    base = inputs[spec["base"]]
    if base["role"] != "original":
        raise ValueError("base 必须是本任务原片")
    video = base["probe"]["video"]
    n = video["frames"]
    segments = spec.get("segments")
    if spec["recipe"] == "splice_plain":
        cut = spec["cut_frame"]
        segments = [dict(spec["front"], count=cut), dict(spec["back"], count=n-cut)]
    if not isinstance(segments, list) or not segments:
        raise ValueError("需要 segments 列出全部输出段和源帧")
    verified = spec.get("verified_generated", {})
    if not isinstance(verified, dict):
        raise ValueError("verified_generated 应为源路径到核实依据的映射")
    for path, evidence in verified.items():
        if (path not in inputs or inputs[path]["role"] not in ("derived", "unknown")
                or not isinstance(evidence, str) or not evidence.strip()):
            raise ValueError("仅可为本任务 derived/unknown 素材记录非空的生成来源核实依据")
    spans, used, pos = [], {}, 0
    for seg in segments:
        path, start, count = seg["source"], seg["start"], seg["count"]
        if type(start) != int or type(count) != int or start < 0 or count <= 0 or pos + count > n:
            raise ValueError(f"输出 {pos} 处源起点或长度非法")
        source = inputs[path]
        generated = source["role"].startswith("generated") or path in verified
        if not generated and (pos < (n+1)//2 or path != base["path"]):
            raise ValueError(f"输出帧 {pos} 来源不合规，前半段只能使用生成素材")
        sv = source["probe"]["video"]
        ratio = rate(sv) / rate(video)
        if "source_count" in seg:
            length = seg["source_count"]
            reason = seg.get("retime_reason")
            if (spec["recipe"] == "splice_plain" or not generated or type(length) != int
                    or not 1 <= length <= sv["frames"] - start
                    or not isinstance(reason, str) or not reason.strip()):
                raise ValueError("重定时仅允许有依据、未越界的生成片段，需记录 retime_reason")
            mapped = Fraction(length, count)
            if not ratio / 2 <= mapped <= ratio * 2:
                raise ValueError("生成段重定时超出 0.5 至 2 倍，请另选连续镜头")
            ratio = mapped
        indices = [start + k * ratio.numerator // ratio.denominator for k in range(count)]
        if indices[-1] >= sv["frames"]:
            raise ValueError(f"{path} 缺源帧，需至 {indices[-1]}，只有 {sv['frames']} 帧")
        for lo, hi in (spec.get("exclude_frames") or {}).get(path, []):
            if lo < 0 or hi <= lo or any(lo <= i < hi for i in indices):
                raise ValueError(f"{path} 禁用区间 [{lo},{hi}) 非法或被选中")
        seen = used.setdefault(path, set())
        if not seen.isdisjoint(indices) and not str(seg.get("reuse_reason") or "").strip():
            raise ValueError(f"输出 {pos} 回用了已有源帧，需在该段记录 reuse_reason")
        seen.update(indices)
        spans.append((pos, path, indices))
        pos += count
    if pos != n:
        raise ValueError(f"输出帧数 {pos} 与原片 {n} 不同")
    return spans


def render(job, out):
    spec = job["spec"]
    spans = timeline(job, spec)
    base = spec["base"]
    v = probe(base, count_frames=True)["video"]
    if v["frames"] != sum(len(s[2]) for s in spans):
        raise ValueError("原片帧数变更，请重做分析")
    width, height = v["width"], v["height"]
    with TemporaryDirectory(dir=out.parent) as tmp:
        video = Path(tmp) / "video.mp4"
        enc = encoder(video, width, height, str(rate(v)), spec.get("crf", 16),
                      spec.get("preset", "slow"))
        with enc:
            for pos, path, indices in spans:
                with closing(decoder(path, width, height, None, indices[0])) as frames:
                    current = indices[0] - 1
                    for target in indices:
                        while current < target:
                            frame = next(frames, None)
                            if frame is None:
                                raise ValueError(f"源片提前结束 {path} {target}")
                            current += 1
                        enc.stdin.write(frame)
            enc.stdin.close()
            error = enc.stderr.read()
            if enc.wait():
                raise RuntimeError(error[-800:])
        subprocess.run([FFMPEG, "-v", "error", "-n", "-copyts", "-itsoffset",
                        str(v["start_time"]), "-i", str(video), "-i", base,
                        "-map", "0:v", "-map", "1:a:0", "-c", "copy",
                        "-movflags", "+faststart", str(out)], check=True, env=env_with_ffmpeg())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job-file", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    job = json.loads(args.job_file.read_text())
    if job["spec"].get("approved") is not True:
        parser.error("未批准")
    render(job, args.out)
