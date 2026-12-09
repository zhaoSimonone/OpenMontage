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


def frames(ffmpeg, path, w, h, limit=None):
    # `-fps_mode passthrough` 是必须的：视频流 start_time 非 0（多数原片是 0.1s）时，
    # rawvideo 默认按 CFR 会在片头补重复帧，解码帧号 = 容器帧号 + 3，
    # 「撤除后第一帧」「贴图窗口」这些按帧号卡的检查就全错位了。
    # 行高必须按实际高度传：以前这里写死 1920，非 1920 高的成片（1008×1792、720×1280）
    # 会按错的高度 reshape，整帧被剪切，PSNR 与撤除帧检查全是假值。
    cmd = [ffmpeg, "-v", "error", "-i", path, "-fps_mode", "passthrough",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    if limit:
        cmd = [ffmpeg, "-v", "error", "-i", path, "-fps_mode", "passthrough",
               "-frames:v", str(limit),
               "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    raw = run(cmd).stdout
    k = len(raw) // (w * h * 3)
    return np.frombuffer(raw, np.uint8)[:k * w * h * 3].reshape(k, h, w, 3)


def db(v):
    return 20 * np.log10(np.abs(v) + 1e-12)


def main():
    p = argparse.ArgumentParser(description="贴图还原 + 换声成片验收")
    p.add_argument("--base", required=True, help="底板视频（贴图前的画面来源）")
    p.add_argument("--final", required=True, help="最终成片")
    p.add_argument("--region", required=True, help="贴图区 X,Y,W,H（成片坐标系）")
    p.add_argument("--overlay-last-frame", type=int, required=True, help="最后一张带贴图的帧号")
    p.add_argument("--expect-frames", type=int, default=0)
    p.add_argument("--tail-start", type=float, default=0.0, help="尾段起点（秒），检查是否有静音")
    p.add_argument("--ref", default="", help="参照原片（音画时长基准）：成片的音画末端关系应与原片一致，"
                                             "即不引入新的偏差；不给则用绝对阈值 0.05s 判")
    p.add_argument("--max-decode-frames", type=int, default=240,
                   help="解码帧数上限（内存保护）。贴图窗口超过它时撤除帧检查会被跳过并给 WARN，"
                        "需要覆盖更靠后的撤除帧就调大（每帧约占 w*h*3 字节，成片与底板各一份）")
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
    need = a.overlay_last_frame + 2        # 多解一帧，才能验到「撤除后第一帧」
    n = min(need, a.max_decode_frames)
    if n < need:
        warns.append(f"解码上限 {a.max_decode_frames} 帧 < 需要的 {need} 帧，撤除帧检查会被跳过"
                     f"（用 --max-decode-frames 调大）")
    def decode(path, w, h_, limit):
        # 兼容两种签名：有的验收包装器会把 frames 换成自己按真实高度解帧的复刻，
        # 复刻仍是旧签名 (ffmpeg, path, w, limit)，多传一个高度会 TypeError。
        try:
            return frames(a.ffmpeg, path, w, h_, limit)
        except TypeError:
            return frames(a.ffmpeg, path, w, limit)

    fa = decode(a.final, int(v["width"]), int(v["height"]), n)
    fb = decode(a.base, bw, bh, n)
    if fb.shape[1] != fa.shape[1]:
        fb = fb[:, :, :fa.shape[1]]      # 底板更宽时裁到成片宽度
    h = min(fa.shape[1], fb.shape[1])
    fa, fb = fa[:, :h], fb[:, :h]
    mse = ((fa.astype(np.float32) - fb.astype(np.float32)) ** 2).mean(axis=3)
    outside = np.ones((h, fa.shape[2]), bool)
    outside[ry:ry + rh, rx:rx + rw] = False
    m = np.repeat(outside[None], fa.shape[0], 0)
    psnr = 10 * np.log10(255.0 ** 2 / max(mse[m].mean(), 1e-9))
    print(f"[保真] 贴图区外 PSNR(成片 vs 底板) = {psnr:.2f} dB  "
          f"（重编码下限，低于 42 dB 视为画质损失过大）")
    if psnr < 42:
        fails.append(f"贴图区外 PSNR {psnr:.2f} dB 过低")
    inside = mse[~m]
    print(f"[保真] 贴图区内差异像素占比 {float((inside>30).mean()):.3f}")

    # 4) 贴图撤除后的帧应与底板一致（只允许编码噪声）
    if a.overlay_last_frame + 1 < fa.shape[0]:
        k = a.overlay_last_frame + 1
        d2 = np.abs(fa[k].astype(np.int32) - fb[k].astype(np.int32))
        out_pct = float((d2 > 60).mean()) * 100
        print(f"[时间窗] 第 {k} 帧（撤除后）与底板 diff：均值 {d2.mean():.3f}  "
              f"最大 {int(d2.max())}  >60 的像素占比 {out_pct:.4f}%")
        # 撤除帧必须只剩编码噪声：看均值与离群点比例，不要用单像素 max 卡
        # （H.264 在发丝等高对比边缘的量化噪声就能把 max 顶到 25–30）
        if d2.mean() > 2.0 or out_pct > 0.05:
            fails.append(f"撤除后第 {k} 帧与底板差异过大（均值 {d2.mean():.2f}, >60 占比 {out_pct:.4f}%）")
    else:
        warns.append(f"只解到 {fa.shape[0]} 帧，未覆盖撤除帧 {a.overlay_last_frame+1}")

    # 5) 贴图在场帧的差异应显著（证明贴图真的贴上了）
    if fa.shape[0] > 0:
        d3 = np.abs(fa[0].astype(np.int32) - fb[0].astype(np.int32)).max(axis=2)
        inside0 = d3[ry:ry + rh, rx:rx + rw]
        print(f"[时间窗] 第 0 帧贴图区差异像素(>30) {int((inside0>30).sum())}")
        if (inside0 > 30).sum() < 1000:
            fails.append("第 0 帧贴图区几乎没有差异，贴图可能没贴上")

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
