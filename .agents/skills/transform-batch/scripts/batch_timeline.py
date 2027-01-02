"""Frame-domain edit list shared by planning, rendering and independent review."""
from __future__ import annotations

import argparse
import json
import math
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


def face_free_ranges(spec, n):
    """显式核实的不露脸原片区间，与变装后造型分开记录。"""
    items = spec.get("original_face_free") or []
    if not isinstance(items, list):
        raise ValueError("original_face_free 应为区间数组")
    ranges = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError(f"original_face_free 条目非法: {item}")
        first, last, evidence = item.get("first"), item.get("last"), item.get("evidence")
        if type(first) != int or type(last) != int or first < 0 or last < first or last >= n:
            raise ValueError(f"original_face_free 区间非法: {item}")
        if not isinstance(evidence, str) or not evidence.strip():
            raise ValueError("original_face_free 每段都要记录非空的不露脸核实依据")
        ranges.append((first, last + 1))
    ranges.sort()
    for (_, prev_end), (next_start, _) in zip(ranges, ranges[1:]):
        if next_start < prev_end:
            raise ValueError("original_face_free 区间互相重叠")
    return ranges


def reference_start(spec, video):
    """原片中与输出 f0 对齐的帧。仅显式裁短的任务可偏移。"""
    if not spec.get("allow_short"):
        return 0
    if spec["back"]["source"] == spec["base"]:
        return spec["back"]["start"] - spec["cut_frame"]
    return round(spec["audio_offset"] * rate(video))


def validate_looks(spec, spans, video, length):
    """POST 窗口独立于剪辑映射，按原片对齐后的输出帧号声明。"""
    looks = spec.get("post_looks")
    if not isinstance(looks, list):
        raise ValueError("请逐帧核对原片并填写 post_looks，无变装填 []")
    offset = reference_start(spec, video)
    if offset < 0 or offset + length > video["frames"]:
        raise ValueError("原片对照区间越界")
    expected = [None] * length
    face_free = face_free_ranges(spec, length)
    for lo, hi in face_free:
        expected[lo:hi] = ["face_free"] * (hi - lo)
    for item in looks:
        if not isinstance(item, dict) or item.get("source") not in ("original", "generated"):
            raise ValueError("post_looks 需指定 original 或 generated")
        lo, last = item.get("first"), item.get("last")
        if type(lo) is not int or type(last) is not int or not 0 <= lo <= last < length:
            raise ValueError(f"post_looks 区间非法: {item}")
        if not isinstance(item.get("evidence"), str) or not item["evidence"].strip():
            raise ValueError("post_looks 需记录造型与切入、切出依据")
        if any(expected[lo:last+1]):
            raise ValueError("post_looks 与其他造型或不露脸区间重叠")
        expected[lo:last+1] = [item["source"]] * (last + 1 - lo)
    for pos, path, indices in spans:
        if path == spec["base"] and "face_free" in expected[pos:pos+len(indices)]:
            if not any(a <= pos and pos + len(indices) <= b for a, b in face_free):
                raise ValueError("原片不露脸段必须独立映射，不能跨越声明区间")
        for frame, idx in enumerate(indices, pos):
            if path == spec["base"]:
                if expected[frame] not in ("original", "face_free"):
                    raise ValueError(f"f{frame} 变装前或回切必须用生成蓝发，原片越界")
                if idx != frame + offset:
                    raise ValueError(f"f{frame} 原片错位，期望源帧 {frame + offset}，实际 {idx}")
            elif expected[frame] == "original":
                raise ValueError(f"f{frame} 缺失声明的原片变装后造型")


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
        if spec.get("allow_short"):
            # 前段（生成素材）比原片变装前短：后段原片从 back.start 起填到素材末尾，
            # 输出变短（不补帧/不定格/不变速）。音轨必须配合 audio_offset 重定时。
            back = spec["back"]
            path, start = back["source"], back.get("start", 0)
            if path not in inputs or type(start) != int or start < 0:
                raise ValueError("allow_short 的后段来源或起点非法")
            sv = inputs[path]["probe"]["video"]
            ratio = rate(sv) / rate(video)
            avail = sv["frames"] - start
            if avail <= 0:
                raise ValueError("allow_short 后段素材为空")
            back_count = min(n - cut, math.ceil(Fraction(avail) / ratio))
            segments = [dict(spec["front"], count=cut), dict(back, count=back_count)]
        else:
            segments = [dict(spec["front"], count=cut), dict(spec["back"], count=n-cut)]
    if spec.get("allow_short") and spec["recipe"] != "splice_plain":
        raise ValueError("allow_short 仅支持 splice_plain 配方")
    if spec.get("allow_short") and spec.get("audio_offset") is None:
        raise ValueError("allow_short 成片变短时必须指定 audio_offset，重定时原声音轨")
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
        if not generated:
            if path != base["path"]:
                raise ValueError(f"输出帧 {pos} 来源不合规，非生成素材只能是本任务原片")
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
        if spec.get("a_max_src") is not None and pos == 0:
            last = indices[-1]
            if last > spec["a_max_src"]:
                raise ValueError(f"前段读到源帧 {last}，超过 a_max_src={spec['a_max_src']}")
        seen = used.setdefault(path, set())
        if not seen.isdisjoint(indices) and not str(seg.get("reuse_reason") or "").strip():
            raise ValueError(f"输出 {pos} 回用了已有源帧，需在该段记录 reuse_reason")
        seen.update(indices)
        spans.append((pos, path, indices))
        pos += count
    if spec.get("allow_short"):
        if pos >= n:
            raise ValueError(f"allow_short 但输出帧数 {pos} 未短于原片 {n}")
    elif pos != n:
        raise ValueError(f"输出帧数 {pos} 与原片 {n} 不同")
    audio_offset = spec.get("audio_offset")
    if audio_offset is not None:
        if isinstance(audio_offset, bool) or not isinstance(audio_offset, (int, float)) or audio_offset < 0:
            raise ValueError(f"audio_offset 非法: {audio_offset}")
        ba = base["probe"].get("audio") or {}
        if not ba.get("duration") or audio_offset >= ba["duration"]:
            raise ValueError("原片无音轨或 audio_offset 超出音轨时长")
        if spec["recipe"] == "splice_plain":
            bseg = segments[1]
            if bseg["source"] == base["path"]:
                expect = float(bseg["start"] - spec["cut_frame"]) / float(rate(video))
                if abs(audio_offset - expect) > 0.02:
                    raise ValueError(
                        f"audio_offset={audio_offset} 与变装点错位（应为 {expect:.6f} 秒，"
                        f"原片帧 {bseg['start']} - 输出切点 {spec['cut_frame']}）")
    validate_looks(spec, spans, video, pos)
    return spans


def render(job, out):
    spec = job["spec"]
    spans = timeline(job, spec)
    base = spec["base"]
    v = probe(base, count_frames=True)["video"]
    if v["frames"] != sum(len(s[2]) for s in spans):
        raise ValueError("原片帧数变更，请重做分析")
    width, height = v["width"], v["height"]
    if spec.get("output_size"):
        width, height = (int(x) for x in spec["output_size"])
    scale_flags = spec.get("scale_flags") or "bicubic"
    with TemporaryDirectory(dir=out.parent) as tmp:
        video = Path(tmp) / "video.mp4"
        enc = encoder(video, width, height, str(rate(v)), spec.get("crf", 16),
                      spec.get("preset", "slow"))
        with enc:
            for pos, path, indices in spans:
                with closing(decoder(path, width, height, None, indices[0], scale_flags,
                                     spec.get("scale_mode", "cover"),
                                     spec.get("custom_filter"))) as frames:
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
                        "-map", "0:v", "-map", "1:a:0?", "-c", "copy",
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
