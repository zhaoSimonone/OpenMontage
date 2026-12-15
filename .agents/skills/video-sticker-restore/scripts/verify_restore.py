#!/usr/bin/env python3
"""成片验收：容器、帧数、贴图区外保真、贴图时间窗边界、尾段音频、解码完整性。

每一项都给出可证伪的数字，不接受「看起来没问题」。
"""
import argparse, json, os, subprocess, sys
import numpy as np


def run(cmd):
    return subprocess.run(cmd, capture_output=True)


def probe(ffprobe, path):
    r = run([ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", path])
    return json.loads(r.stdout)


def stream_frames(ffmpeg, path, w, h, limit):
    cmd = [ffmpeg, "-v", "error", "-xerror", "-i", path, "-map", "0:v:0",
           "-fps_mode", "passthrough", "-frames:v", str(limit),
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    size = w * h * 3
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
        try:
            for i in range(limit):
                raw = proc.stdout.read(size)
                if len(raw) != size:
                    raise ValueError(f"{path} 第 {i} 帧不完整")
                yield np.frombuffer(raw, np.uint8).reshape(h, w, 3)
            if proc.wait():
                raise ValueError(f"{path} 解码失败")
        finally:
            proc.stdout.close()
            if proc.poll() is None:
                proc.terminate()


def main():
    p = argparse.ArgumentParser(description="贴图还原 + 换声成片验收")
    p.add_argument("--base", required=True, help="底板视频（贴图前的画面来源）")
    p.add_argument("--final", required=True, help="最终成片")
    p.add_argument("--region", required=True, help="贴图区 X,Y,W,H（成片坐标系）")
    p.add_argument("--overlay-first-frame", type=int, default=0)
    p.add_argument("--overlay-last-frame", type=int, required=True, help="最后一张带贴图的帧号")
    p.add_argument("--expect-frames", type=int, default=0)
    p.add_argument("--tail-start", type=float, default=0.0, help="尾段起点（秒），检查是否有静音")
    p.add_argument("--ref", default="", help="参照原片（音画时长基准）：成片的音画末端关系应与原片一致，"
                                             "即不引入新的偏差；不给则用绝对阈值 0.05s 判")
    p.add_argument("--max-decode-frames", type=int, default=240,
                   help="解码帧数上限。贴图窗口超过它时撤除帧检查会被跳过并给 WARN，"
                        "需要覆盖更靠后的撤除帧就调大")
    p.add_argument("--ffmpeg", default="ffmpeg")
    p.add_argument("--ffprobe", default="ffprobe")
    a = p.parse_args()
    rx, ry, rw, rh = [int(v) for v in a.region.split(",")]
    fails, warns = [], []

    # 1) 容器
    d = probe(a.ffprobe, a.final)
    v = next(s for s in d["streams"] if s["codec_type"] == "video")
    aud = [s for s in d["streams"] if s["codec_type"] == "audio"]
    nb = int(v.get("nb_frames", 0) or 0)
    dur = float(v["duration"])
    print(f"[容器] {v['width']}x{v['height']} fps={v['r_frame_rate']} frames={nb or '?'} "
          f"dur={dur:.6f}s pix={v['pix_fmt']} size={os.path.getsize(a.final)/1e6:.1f}MB")
    print(f"[音频] {[(x['codec_name'], x['sample_rate'], x['channels'], round(float(x['duration']),3)) for x in aud]}")
    if not aud:
        fails.append("成片没有音轨")
    if a.expect_frames and nb and nb != a.expect_frames:
        fails.append(f"帧数 {nb} != 期望 {a.expect_frames}")
    if aud:
        # 音视频时长按「末端时间」比（start_time + duration），不是直接比 duration：
        # 多数原片的视频流 start_time≈0.116s 而音轨从 0 开始，素材固有的这个偏移会被
        # 误判成缺陷（实测 1208 批次原始差 0.14s > 0.05s 阈值，而末端差只有 0.024s）。
        a0 = aud[0]
        a_dur = float(a0["duration"])
        a_start = float(a0.get("start_time", 0) or 0)
        v_start = float(v.get("start_time", 0) or 0)
        end_gap = abs((a_start + a_dur) - (v_start + dur))
        print(f"[时长] 视频 {v_start:.6f}+{dur:.6f}={v_start + dur:.6f}s · "
              f"音频 {a_start:.6f}+{a_dur:.6f}={a_start + a_dur:.6f}s · 末端差 {end_gap:.4f}s")
        # 给了 --ref 就跟原片比：判据是「成片相对原片没有引入新的音画偏差」。
        # 素材固有的偏移（原片音轨比视频长、视频流 start_time≈0.116s）不是我们造成的，
        # 绝对阈值会把忠实复刻原片时间轴的成片判成缺陷
        # （艾莉莎实测：原片末端差就是 0.0744s，成片与原片完全一致）。
        if a.ref:
            rd = probe(a.ffprobe, a.ref)
            rv = next(s for s in rd["streams"] if s["codec_type"] == "video")
            ra = next((s for s in rd["streams"] if s["codec_type"] == "audio"), None)
            if ra is not None:
                r_v_end = float(rv.get("start_time", 0) or 0) + float(rv["duration"])
                r_a_end = float(ra.get("start_time", 0) or 0) + float(ra["duration"])
                ref_gap = abs(r_a_end - r_v_end)
                drift = abs(end_gap - ref_gap)
                print(f"[时长] 参照原片末端差 {ref_gap:.4f}s → 成片偏差 {drift:.4f}s（阈值 0.05s）")
                if drift > 0.05:
                    fails.append(f"音视频末端关系与原片不一致：偏差 {drift:.3f}s"
                                 f"（成片 {end_gap:.3f}s vs 原片 {ref_gap:.3f}s）")
            else:
                print("[时长] 参照原片没有音轨，退回绝对阈值判据")
                if end_gap > 0.05:
                    fails.append(f"音视频时长不一致：音频末端 {a_start + a_dur:.3f} vs 视频末端 {v_start + dur:.3f}"
                                 f"（差 {end_gap:.3f}s）")
        elif end_gap > 0.05:
            fails.append(f"音视频时长不一致：音频末端 {a_start + a_dur:.3f} vs 视频末端 {v_start + dur:.3f}"
                         f"（差 {end_gap:.3f}s）")

    # 2) 解码
    err = run([a.ffmpeg, "-v", "error", "-i", a.final, "-f", "null", "-"]).stderr.decode().strip()
    print(f"[解码] {'无错误' if not err else err[:400]}")
    if err:
        fails.append("解码有报错")

    # 3) 贴图区外保真：与底板逐像素 PSNR
    base = probe(a.ffprobe, a.base)
    bvs = next(s for s in base["streams"] if s["codec_type"] == "video")
    bw, bh = int(bvs["width"]), int(bvs["height"])
    w, h = int(v["width"]), int(v["height"])
    first, last = a.overlay_first_frame, a.overlay_last_frame
    total = nb or a.expect_frames
    if not (0 <= first <= last and (not total or last < total)):
        p.error("贴图起止帧越界")
    if bw < w or bh < h or rx < 0 or ry < 0 or min(rw, rh) <= 0 or rx+rw > w or ry+rh > h or rw*rh >= w*h:
        p.error("底板或贴图区域不合法")
    through_end = bool(total and last == total-1)
    need = last + (1 if through_end else 2)
    n = min(need, a.max_decode_frames)
    if n < need:
        warns.append(f"解码上限 {n} 帧 < 需要的 {need} 帧，请调大 --max-decode-frames")
    if n <= first:
        p.error("未解码到贴图首帧")
    area = np.s_[ry:ry+rh, rx:rx+rw]
    outside_sum = inside_count = 0
    # 每次仅保留一对帧。使用 zip_longest 避免任一解码器提前结束造成漏检。
    from itertools import zip_longest
    pairs = zip_longest(stream_frames(a.ffmpeg, a.final, w, h, n),
                        stream_frames(a.ffmpeg, a.base, bw, bh, n))
    for k, (fa, fb) in enumerate(pairs):
        if fa is None or fb is None:
            raise ValueError("底板与成片解码帧数不一致")
        delta = np.abs(np.subtract(fa, fb[:h, :w], dtype=np.int16))
        squared = np.square(delta, dtype=np.int32).sum(axis=2)
        outside_sum += int(squared.sum() - squared[area].sum())
        inside_count += int((squared[area] > 90).sum())
        if k in (first-1, last+1):
            out_pct = float((delta > 60).mean()) * 100
            print(f"[时间窗] 第 {k} 帧与底板 diff 均值 {delta.mean():.3f}，>60 占比 {out_pct:.4f}%")
            if delta.mean() > 2.0 or out_pct > 0.05:
                fails.append(f"贴图窗口外第 {k} 帧与底板差异过大")
        if k == first or (through_end and k == last):
            count = int((delta[area].max(axis=2) > 30).sum())
            print(f"[时间窗] 第 {k} 帧贴图区差异像素(>30) {count}")
            if count < 1000:
                fails.append(f"第 {k} 帧贴图区几乎没有差异，贴图可能没贴上")
    if through_end:
        print("[时间窗] 贴图持续至成片末帧，无撤除后帧")
    mse = outside_sum / (n * (w*h - rw*rh) * 3)
    psnr = 10 * np.log10(255.0 ** 2 / max(mse, 1e-9))
    print(f"[保真] 贴图区外 PSNR(成片 vs 底板) = {psnr:.2f} dB")
    if psnr < 42:
        fails.append(f"贴图区外 PSNR {psnr:.2f} dB 过低")
    print(f"[保真] 贴图区内差异像素占比 {inside_count / (rw * rh * n):.3f}")

    # 6) 尾段音频
    if a.tail_start > 0:
        r = run([a.ffmpeg, "-hide_banner", "-ss", str(a.tail_start), "-i", a.final,
                 "-map", "0:a", "-af", "volumedetect", "-f", "null", "-"])
        for line in r.stderr.decode().splitlines():
            if "mean_volume" in line or "max_volume" in line:
                print(f"[尾段 {a.tail_start}s+] {line.split('] ')[-1].strip()}")
                if "mean_volume: -91" in line or "max_volume: -91" in line:
                    fails.append(f"{a.tail_start}s 之后静音")
    r = run([a.ffmpeg, "-hide_banner", "-i", a.final, "-map", "0:a", "-af", "volumedetect", "-f", "null", "-"])
    for line in r.stderr.decode().splitlines():
        if "max_volume" in line:
            print(f"[峰值] {line.split('] ')[-1].strip()}")

    print("\n==== 结论 ====")
    for w_ in warns:
        print("WARN:", w_)
    for f in fails:
        print("FAIL:", f)
    print("PASS" if not fails else f"FAIL ({len(fails)} 项)")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
