#!/usr/bin/env python3
"""把原片音轨整体换到另一条视频上，并对齐到指定事件锚点。

要点（都是踩过的坑）：
  * 音轨是「整体替换」，不叠加、不保留原轨；成片长度由底板视频决定。
  * 对齐锚点用鼓点（低频起振），不要用切点旁的转场 whoosh。
  * 原声比底板短时，尾段用「drop 段循环 + 等功率交叉淡化」补齐；
    ffmpeg 的 acrossfade 对截断片段会塌成 0 秒，必须用 numpy 手写。
  * 末尾做 0.3s 线性淡出。

依赖：numpy / scipy（可选，仅自动锚点检测用）。
"""
import argparse, subprocess, sys, wave
import numpy as np


def decode_audio(ffmpeg, path, sr, ch=2):
    if path.lower().endswith(".wav"):
        x = _read_wav(path, sr, ch)
        if x is not None:
            return x
    raw = subprocess.run([ffmpeg, "-v", "error", "-i", path, "-map", "0:a:0",
                          "-ac", str(ch), "-ar", str(sr),
                          "-f", "f32le", "-acodec", "pcm_f32le", "-"],
                         capture_output=True).stdout
    if not raw:
        raise SystemExit(f"cannot decode audio from {path}")
    return np.frombuffer(raw, np.float32).reshape(-1, ch).copy()


def _read_wav(path, sr, ch):
    """直读 PCM WAV（避免走 ffmpeg 重解码）。采样率/声道数不匹配时返回 None 交给 ffmpeg。"""
    import wave
    try:
        with wave.open(path, "rb") as w:
            nch, sw, fr, n = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
            raw = w.readframes(n)
    except Exception:
        return None
    if fr != sr or nch != ch or sw not in (2, 4):
        return None
    if sw == 2:
        x = np.frombuffer(raw, "<i2").astype(np.float32) / 32768.0
    else:
        x = np.frombuffer(raw, "<i4").astype(np.float32) / 2147483648.0
    return x.reshape(-1, nch).copy()


def db(v):
    return 20 * np.log10(np.abs(v) + 1e-12)


def envelope(x, sr, hop=0.010):
    n = int(len(x) / (sr * hop))
    y = x[:n * int(sr * hop)].reshape(n, int(sr * hop))
    return np.sqrt((y ** 2).mean(axis=1)), hop


def list_anchors(audio, sr, hop=0.010):
    """低频带（25-140Hz）起振点 = 鼓点。返回 (时间, 低频峰值dB, 全带谷底dB)。"""
    try:
        from scipy.signal import butter, sosfilt
    except ImportError:
        print("[anchors] scipy 不可用，退回全带包络")
        sosfilt = None
    mono = audio.mean(axis=1)
    full, _ = envelope(mono, sr, hop)
    if sosfilt is not None:
        sos = butter(4, [25, 140], btype="bandpass", fs=sr, output="sos")
        low = sosfilt(sos, mono)
    else:
        low = mono
    lowe, _ = envelope(low, sr, hop)
    out = []
    for i in range(2, len(lowe) - 2):
        if lowe[i - 2] < 10 ** (-60 / 20) and lowe[i] > 10 ** (-30 / 20):
            out.append((i * hop, db(lowe[i]), db(full[max(0, i - 10):i].min())))
    out.sort(key=lambda t: -t[1])
    return out


def build(a):
    if not a.target_duration or not a.cut_target:
        raise SystemExit("需要 --target-duration 与 --cut-target（鼓点应落在成片的第几秒）")
    sr, ch = a.sample_rate, a.channels
    audio = decode_audio(a.ffmpeg, a.source, sr, ch)
    src_end = len(audio) / sr
    print(f"[audio] 源音轨 {src_end:.4f}s / {ch}ch / {sr}Hz")

    if a.anchor_source is None:
        cands = list_anchors(audio, sr)
        print(f"[audio] 低频起振候选 {len(cands)} 个（按峰值排序，前 8）:")
        for t, peak, floor in cands[:8]:
            print(f"        {t:7.3f}s  低频峰值 {peak:6.1f}dB  此前谷底 {floor:7.1f}dB")
        raise SystemExit("请用 --anchor-source 指定一个鼓点锚点（可从上面候选里选）")

    anchor_src = a.anchor_source
    s_main = anchor_src - a.cut_target
    if s_main < 0:
        raise SystemExit(f"锚点换算失败：源偏移 {s_main:.3f}s 为负")
    xf, half = a.xfade, a.half
    xf_len = 2 * half - xf
    s_loop = a.loop_start if a.loop_start is not None else anchor_src + a.loop_offset
    lrest_len = max(0.0, src_end - s_loop - half)
    s_seam = s_main + a.target_duration - xf_len - lrest_len
    if s_seam < s_main:
        raise SystemExit("补声后仍不够长：需要缩短 target 或增大 loop_start 之前的可用段")
    if s_seam + half > src_end:
        raise SystemExit(f"接缝越界：seam+half={s_seam+half:.3f}s > 源尾 {src_end:.3f}s")
    print(f"[audio] 源偏移 {s_main:.4f}s  接缝 {s_seam:.4f}s  循环起点 {s_loop:.4f}s  "
          f"淡化 {xf:.2f}s  尾段补 {lrest_len:.4f}s")

    def S(t):
        return int(round(t * sr))

    main = audio[S(s_main):S(s_seam)]
    mtail = audio[S(s_seam):S(s_seam + half)]
    lhead = audio[S(s_loop):S(s_loop + half)]
    lrest = audio[S(s_loop + half):]
    if len(mtail) < half or len(lhead) < half:
        raise SystemExit("接缝两侧取不到足够样本，放宽 half 或改 loop_start")

    t = np.linspace(0, 1, S(xf), endpoint=False)
    fo, fi = np.cos(t * np.pi / 2), np.sin(t * np.pi / 2)
    xfblk = np.concatenate([
        mtail[:len(mtail) - S(xf)],
        (mtail[len(mtail) - S(xf):] * fo[:, None] + lhead[:S(xf)] * fi[:, None]).astype(np.float32),
        lhead[S(xf):],
    ], axis=0)
    # 接缝不连续度（用于判断会不会爆音）
    seam_jump = float(np.abs(np.diff(xfblk, axis=0)).max()) if len(xfblk) > 1 else 0.0
    trans = float(np.abs(np.diff(audio, axis=0)).max())

    out = np.concatenate([main, xfblk, lrest], axis=0)
    need = S(a.target_duration)
    if len(out) < need:
        out = np.concatenate([out, np.zeros((need - len(out), ch), np.float32)], axis=0)
    else:
        out = out[:need]
    n_fade = S(a.fade_out)
    fade = np.linspace(0, 1, n_fade, endpoint=False)
    out[-n_fade:] *= (1 - fade)[:, None]

    pcm = (np.clip(out, -1, 1) * 32767).astype("<i2")
    with wave.open(a.out, "wb") as w:
        w.setnchannels(ch); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes(pcm.tobytes())

    rms, hop = envelope(out.mean(axis=1), sr, 0.05)
    tail = rms[int(max(0, a.target_duration - 3.0) / 0.05):]
    print(f"[audio] 输出 {a.out}  {len(out)/sr:.4f}s  峰值 {db(np.abs(out).max()):.1f}dBFS")
    print(f"[audio] 接缝跳变 {seam_jump:.4f} vs 音乐瞬态 {trans:.4f}  "
          f"→ {'无爆音风险' if seam_jump <= trans else '接缝可能爆音，检查 loop_start'}")
    print(f"[audio] 尾段 3s RMS 中位 {db(np.median(tail)):.1f}dB  最低 {db(tail.min()):.1f}dB  "
          f"→ {'尾段有声' if db(tail.min()) > -60 else '尾段有静音，检查补声'}")


def main():
    p = argparse.ArgumentParser(description="原声整体替换 + 事件锚点对齐 + 尾段补声")
    p.add_argument("--source", required=True, help="含原声的源视频")
    p.add_argument("--target-duration", type=float, help="底板视频时长（秒）")
    p.add_argument("--cut-target", type=float, help="鼓点应落在成片的第几秒")
    p.add_argument("--anchor-source", type=float, help="鼓点在源视频里的时间（秒）")
    p.add_argument("--list-anchors", action="store_true", help="只打印低频起振候选")
    p.add_argument("--loop-start", type=float, help="循环段起点（秒），默认=锚点+loop_offset")
    p.add_argument("--loop-offset", type=float, default=0.031, help="循环起点相对锚点的偏移")
    p.add_argument("--xfade", type=float, default=0.4)
    p.add_argument("--half", type=float, default=0.5)
    p.add_argument("--fade-out", type=float, default=0.3)
    p.add_argument("--sample-rate", type=int, default=44100)
    p.add_argument("--channels", type=int, default=2)
    p.add_argument("--out", default="audio_final.wav")
    p.add_argument("--ffmpeg", default="ffmpeg")
    a = p.parse_args()
    if a.list_anchors:
        au = decode_audio(a.ffmpeg, a.source, a.sample_rate, a.channels)
        for t, peak, floor in list_anchors(au, a.sample_rate)[:12]:
            print(f"{t:7.3f}s  低频峰值 {peak:6.1f}dB  此前谷底 {floor:7.1f}dB")
        return
    build(a)


if __name__ == "__main__":
    main()
