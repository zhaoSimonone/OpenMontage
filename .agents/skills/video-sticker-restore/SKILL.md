---
name: video-sticker-restore
description: |
  把原片里烧录的动漫贴图/标题文字提取成干净 RGBA 精灵，贴回另一条（生成/重绘）视频，
  同时把音轨整体替换成原声并补齐尾段，输出成片与左右对比视频。
  Load this skill when the user says 把原片的贴图和文字补回成片 / 换成原声 / 尾段没声音 /
  贴图边缘有残留阴影、灰块、锯齿 / 成片没有原声, or when a generated clip must regain the
  burned-in overlay of a source clip. Triggers on phrases like 贴图还原, 补回贴图, 换原声, 阴影块, 边缘毛刺.
  Do NOT use for 遮挡或抹掉贴图 (use video-sticker-cover-720p / video-local-lama-inpaint),
  前后段拼接与黑块覆盖 (use transform-splice-cover), 字幕转写或纯转码.
---

# 贴图还原 + 音轨整体替换

成片 = **底板视频全片** + **原片音轨（整体替换）** + **原片烧录贴图/文字（还原）**。
底板与原片是同一个镜头的两个版本（底板是生成/重绘的），所以贴图是**静态图形**，
用屏幕坐标贴回即可，不跟随人物。

与 `transform-splice-cover` 的分工（**互不重复、互为补充**）：

| 关注点 | 归属 |
|---|---|
| 抠像通用细则：投影式 alpha、纯前景色、连通域与部件回收、复原上限 | `transform-splice-cover` §4.2–§4.8（本 skill 只用结论） |
| 对比视频版式（1080×960 两栏） | `transform-splice-cover` §9（固定版式，别另起炉灶） |
| 通用保护区/PSNR/贴图稳定性验收 | `transform-splice-cover` §7 |
| **LaMa 背景板 + 双判据 + 亮度上界** | 本 skill §2 |
| **鼓点锚点换声 + 尾段补声** | 本 skill §4 |
| **贴图时间窗自动判定 + 尾段音频验收** | 本 skill §3 / §7 |

反之，`transform-splice-cover` 的 description 已写明"不做前后段拼接时用 video-sticker-restore"。

## Inputs to collect

- 底板视频（生成/重绘后的画面）与原片（含烧录贴图与原声）。两者是不是同一条镜头要确认：
  贴图还原成立的前提是**贴图是静态图形**，逐帧跟着人物走的贴图不适用本流程。
- 输出目录与命名（默认与底板同目录，文件名 = 底板原名 + `_with_audio`）。
- 是否要对比视频（默认要）。
- 变装切点在哪（用于把原片的鼓点锚点映射到底板时间轴）。

## 环境（本机）

```bash
# ffmpeg/ffprobe 7.0 已在 PATH 上（~/.local/bin 软链），这行 export 只是保险
VPY=/Users/macbook/Desktop/dev/code/palmier-pro/.venv-lama/bin/python   # numpy/scipy/opencv/PIL 齐备
LAMA=/Users/macbook/Desktop/dev/code/palmier-pro/.agents/skills/video-local-lama-inpaint/scripts/lama_remove_overlay.py
```

系统 `python3` 只有 numpy、没有 scipy，抠像脚本要用 `$VPY` 跑。

## Procedure

### 0. 先翻素材包（能省掉一半的猜测）

AIGC 素材包（`/Users/macbook/Desktop/AIGC/<批次>/素材/.../bluehair-h3-<批次>/NN/`）里通常有：

| 文件 | 内容 | 怎么用 |
|---|---|---|
| `video-NN-drive-audio.wav` | **完整无损原声**，与原片音轨逐样本相同 | **优先用它当音频源**（mp4 里的音轨往往被截短 0.04s，且要重新解码） |
| `video-NN-source-24fps.mp4` | 24fps 归一化源 | **仍然带贴图**，不能当干净底板，只能当原片用 |
| `video-NN-reference.png` | H3 生成用的参考图（3:2） | 用于确认底板是谁生成的，不参与合成 |
| `video-NN-h3-prompt.txt` | 生成提示词 | 了解底板与原片的同源关系 |

实测：`video-06-drive-audio.wav`（11.000s）与原片音轨（10.9598s）corr=1.0、max|diff|=3e-5，
但 wav 更完整——**mp4 的音轨尾端会被截掉，做尾段补声时长度算错就是这么来的**。

### 1. 探测与基准

`ffprobe` 读两条视频：宽高、FPS、总帧数、时长、音轨采样率/声道。
底板比原片宽是常态（1088 vs 1080），**合成与比较前先裁齐**（裁宽用 `arr[:, :1080, :]`，不是 `arr[:, :, :1080]`）。
成片帧数必须等于底板帧数；帧数对不上通常是 overlay 辅助输入的 `-framerate` 没和主输入一致。

### 2. 贴图精灵提取（三条铁律）

用 `scripts/extract_sticker_sprite.py`，三步走：**出遮罩 → 生成 LaMa 背景板 → 出精灵**。

```bash
# 2.1 静态判据：输出 LaMa 遮罩 + 贴图时间窗（贴图存在的最后一帧）
python scripts/extract_sticker_sprite.py --mode mask \
  --source 原片.mp4 --out-mask mask_sticker.png --out-info roi.json

# 2.2 用 video-local-lama-inpaint 技能生成背景板（局部修复、只回写被遮罩像素、音轨 copy）
#     遮罩是「跨帧静态核心 ∩ ROI 膨胀 5px」；不要用用户截图当遮罩（截图带红框）
#     ★ 帧率必须钉死：LaMa 脚本把帧率只设在输入侧，封装时回落到 25fps 并丢帧
#       （实测 30fps/325 帧的源 → 板变成 25fps/271 帧，板与原片错位，抠像全错）
"$VPY" "$LAMA" --source 原片.mp4 --output v2_clean.mp4 \
  --mask mask_sticker.png:1-172 \
  --ffmpeg /Users/macbook/.cache/ffmpeg-bin/darwin_arm64/ffmpeg \
  --ffprobe /Users/macbook/.cache/ffmpeg-bin/darwin_arm64/ffprobe
#     遮罩帧号是 1-based；172 帧约 70 秒。生成后必须核对：
#       ffprobe v2_clean.mp4 的 r_frame_rate 与帧数要和原片一致（脚本会自动拦截并报错）。

# 2.3 有板后提取精灵
python scripts/extract_sticker_sprite.py --mode extract \
  --source 原片.mp4 --plate v2_clean.mp4 --region X,Y,W,H \
  --out-sprite sprite.png --out-qa qa/
```

**铁律一：掩膜不能只用「LaMa 板与原片做差分」。**
LaMa 在 500×660 的大洞里只能幻想出一片平灰矩形，凡它失真的地方（手臂、裙摆、发梢）都会被差分
判成"贴图"，把原片的肤色/裙料整块粘到成片上——这就是用户看到的**阴影块**。
必须用**双判据**：`与背景颜色差异大` **且** `时间静止`。LaMa 的失真区背景在动，时间判据会把它们否决掉。

**铁律二：不要只用时间方差判断"是不是半透明"。**
贴图压在几乎静止的背景上时，h264 编码噪声与背景运动同量级（实测不透明翅膀 σ=4.5，
而紧邻背景 σ=4.2），方差比值会把**不透明**翅膀判成半透明，颜色被洗淡。
判断不透明要靠**物理上界**：如果观测色的某通道已经高到半透明混合达不到的高度，它必然不透明。
实测翅膀绿通道 G=242，而它压着的背景 G 只有 90 —— α<1 不可能得到这个亮度，所以翅膀是不透明的。
时间方差只能用来否决"在动的东西"，不能单独用来判定透明度。

**铁律三：边缘颜色必须用纯前景色，不能用合成色。**
合成色 = α·S + (1−α)·B₂，里面混着原片背景 B₂；贴到另一条视频上时残留项 (1−α)·(B₂−B₁)
就是**边缘暗影**。边缘带（core 外扩约 7px）的颜色取**最近的不透明贴图像素本色**，
alpha 用投影式反解：`α = (C−B̂)·(P−B̂)/|P−B̂|²`，B̂ 取 core 周围可见背景（对中值图以 core 为洞做 Telea inpaint）。
（完整的推导、逐通道相除为何会放大噪声、边缘颜色为何不能 `M/a` 反预乘，见
`transform-splice-cover` §4.2.3——本 skill 只取结论，不重复展开。）

**LaMa 板的定位**：它是**背景参考**，不是成品。板修得再干净也比原片差，
只用于「与背景差异」这一个判据；其余判据（时间静止、亮度上界）都不依赖它。
**LaMa 不是万能的**：贴图很小、或背景大面积静止时，LaMa 的幻觉反而更致命，
此时改用 `transform-splice-cover` §4.8 的「时间稳定 + 定向回收」路线（不需要外部背景板）。

**两个必须自己盯住的坑**（脚本已加拦截/警告）：

1. **自动 ROI 会咬到静止背景。** 静止的墙、柜子、纹丝不动的毛衣都满足"时间静止"，
   自动探测经常框住一片墙而不是贴图（实测直接框出 0,0,1080,1340）。
   自动 ROI 只是候选，**必须目视确认框住的是贴图**，否则手工指定 `--region`。
2. **帧号一律用容器/流索引。** 源视频 `start_time ≠ 0` 时（实测 0.1s），
   按 CFR 解码会在片头补若干重复帧，**解码帧号 = 容器帧号 + N**（实测 N=3）。
   对外报帧号、做遮罩帧号区间时统一用容器索引，脚本会打印换算量。

诊断图与逐项排查表见 `references/matte-diagnostics.md`。

### 3. 贴图时间窗与坐标

脚本按「逐帧与时间中值的一致率」自动判定贴图存在的帧区间（一致率 ≥ 0.9 即视为贴图在场）。
把原片的撤除帧换算到底板时间轴：用变装切点锚定的尾段偏移换算
（示例：原片第 172 帧 t=5.7333s 撤除，尾段偏移 +1.5333s → 底板第 101 帧 t=4.2083s 起无贴图）。
贴图与文字共用同一时间窗；**同一时间窗内出现的所有静态层都要还原**，不要只还原立绘而漏掉标题。

### 4. 音轨整体替换

用 `scripts/build_audio_swap.py`。这是整体替换：不叠加、不保留底板原轨，**不要加 `-shortest`**。
`--source` 可以给原片 mp4，也可以直接给素材包里的 `drive-audio.wav`（更完整，见 §0）。

```bash
# 4.1 找鼓点锚点：低频 25–140Hz 起振（不要用切点旁的转场 whoosh，它只有高频）
#     脚本按「低频能量从 -60dB 以下起跳」列出候选，实测能自动命中 drop 鼓点
python scripts/build_audio_swap.py --source 原片.mp4 --list-anchors

# 4.2 构建：源偏移 = 鼓点源时间 − 鼓点应落在成片的秒数
python scripts/build_audio_swap.py --source 原片.mp4 \
  --target-duration 11.541667 --cut-target 5.8333 --anchor-source 7.640 \
  --out audio_final.wav
```

- 锚点选**鼓点（低频起振）**：转场 whoosh 中高频为主、低频仅 11dB，不是鼓。
  成片鼓点应落在切点附近（实测偏差 +8.4ms 可接受）。
  **不要锚在变装切点本身**：切点是画面事件，鼓点是音乐事件，两者在原片里差 0.2s，
  锚切点会让 drop 整整错开一拍（实测锚切点的版本与原声在最佳偏移处 corr 仍只有 0.969）。
- 原声比底板短时，尾段用**drop 段循环 + 等功率交叉淡化**补齐。
  **ffmpeg 的 `acrossfade` 对截断片段会塌成 0 秒**（`len1=len2=d` 时长度归零），必须用 numpy 手写。
- 末尾 0.3s 线性淡出；接缝跳变要低于音乐自身的瞬态幅度，否则会爆音。
- 编码 AAC 192k / 44.1k 立体声 + `+faststart`。

### 5. 合成

用 `scripts/build_final.sh`：

```bash
bash scripts/build_final.sh 底板.mp4 sprite.png audio_final.wav 成片.mp4 对比.mp4 原片.mp4 24 100
```

- overlay 的 `-framerate` 必须与主输入一致，否则多出 1 帧。
- 精灵图按 **1:1 贴在 x=0**；底板比原片宽时右侧窄条保持底板原样，**不要拉伸精灵图去对齐**
  （拉伸会让边缘发虚，并引入 alpha 预乘问题）。
- 贴图层外用 libx264 CRF 14 / `yuv420p` / 单次编码，实测贴图层外 PSNR 46.9dB。

### 6. 对比视频

版式**沿用 `transform-splice-cover` §9 的固定规格**（画布 1080×960、每栏 540×960、两栏紧贴、
左上角 `ORIGINAL` / `FINAL`、底部黄色时间码、音轨复用成片），不要另起炉灶。
本 skill 的脚本已内置该版式；额外注意标签**只用 ASCII**（系统字体常缺中日韩字形，中文会变方框）。

### 7. 验收

用 `scripts/verify_restore.py`，每项都要可证伪的数字：

```bash
python scripts/verify_restore.py --base 底板.mp4 --final 成片.mp4 \
  --region X,Y,W,H --overlay-last-frame 100 --expect-frames 277 --tail-start 8.5
```

通用验收项（帧数/时长/FPS、保护区 diff、贴图稳定性、语义污染）沿用 `transform-splice-cover` §7，
下面只列本流程**特有**的三条硬指标：

1. **贴图区外 PSNR ≥ 42dB**（成片 vs 底板；实测 46.94dB）——重编码必然掉画质，但低于 42 说明参数错了。
2. **贴图撤除后的那一帧必须与底板逐像素一致**：看**均值 ≤ 2.0** 且 **>60 的离群像素占比 ≤ 0.05%**，
   不要用单像素 max 卡——H.264 在发丝等高对比边缘的量化噪声就能把 max 顶到 25–30。
3. **尾段音频不得静音**：脚本用 `volumedetect` 查末段 mean/max_volume。

另外三项人工检查（不可省略）：

1. **棋盘格精灵图**（1:1 原生像素或 NEAREST 放大）：alpha 外必须透明，不得有原片人物、衣服、墙面。
2. **文字与翅膀边缘 1:1 放大对照**：与原片并排看，确认没有灰雾、没有色块、没有"洗淡"。
3. **与上一版成片并排**：确认阴影块真的消失了（贴图层外零差异）。

**再加一道双路交叉验证**（成本低，能直接证伪抠像取错）：
用一条**与 LaMa 板无关**的路径再抠一次同一层——例如"贴图撤除事件核"：
贴图撤除前后那两帧的差异区域就是贴图本体，它不依赖任何背景板。
两路结果的核心像素数应当接近（实测 168940 vs 167931），
主体区（α≥200）RGB 平均差应 < 1（实测 0.063）、边缘过渡带平均差 < 6（实测 5.26）。
若两路核心差很多，说明其中一路把背景吃进来了，**以差值大的那路为错**。

## Output contract

- 成片（与底板同目录，文件名 = 底板原名 + `_with_audio`）。
- 对比视频（1080×960，左右两栏）。
- QA 图：精灵棋盘格、边缘放大对照。
- 报告：帧数/时长、贴图时间窗、锚点与偏差、PSNR、尾段音频峰值、验收结论。
- 不覆盖底板与原片。

## Failure handling

- 贴图在画面里**逐帧移动** → 本流程不适用（静态精灵贴不回去），改用逐帧图层提取。
- LaMa 板大面积失真（手臂、裙摆被修成平灰）→ 不要靠提高差异阈值硬扛，回到双判据；
  阴影块的根因是缺时间判据。
- 翅膀/半透明区域被洗淡 → 多半是用时间方差判了透明度，回到亮度上界验证。
- 音轨尾部仍静音 → 补声段起点选错（应从鼓点起），或底板比原片长太多，循环次数不够。
- 成片多一帧/少一帧 → overlay 的 `-framerate` 与主输入不一致。
- 字体缺失导致对比视频标签变方框 → 标签只用 ASCII。
- 文字/字幕精灵出现「白色背景框」或「字母外暗色阴影/彩边」→ alpha 把浅色背景/高光或描边外光辉当成了不透明像素，
  或边缘用了合成色。重抠口径：白芯必须被深色描边包围（排除衣服高光）、alpha 用颜色投影反解、剔除描边外阴影/辉光/字腔，
  外缘加约 2px 抗锯齿过渡；不要自行叠原片没有的文字。详见 `../transform-batch/SKILL.md`「烧录文字/字幕修复与遮挡」。

## Examples

Input: 底板 = 生成视频（1088×1920, 24fps, 277 帧, 11.5417s），
原片 = 1080×1920, 30fps, 10.9597s，贴图+标题烧在 0–171 帧，变装切点在原片 7.3667s。

Output: 精灵图 1080×1920 RGBA（alpha>0 共 172953px）→ overlay 到第 0–100 帧 →
原声按鼓点 7.640s ↔ 成片 5.8333s 对齐、drop 段循环补到 11.5417s、末尾 0.3s 淡出 →
成片 1088×1920 / 277 帧 / 11.541667s，贴图层外 PSNR 46.94dB，尾段 8.5s 后 mean −12.1dB。

## Windows (win32) platform notes

- `python3` 改 `python`；ffmpeg 不在 PATH 时用 `--ffmpeg` / `--ffprobe` 指定绝对路径。
- 不要依赖 `/tmp`；用 `--out-mask` / `--out-sprite` / `--out` 指定显式路径。
- bash 脚本用 PowerShell 等价命令时注意 `set -euo pipefail` 与引号转义。
