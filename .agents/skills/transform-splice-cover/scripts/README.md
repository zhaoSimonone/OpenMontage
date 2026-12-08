# transform-splice-cover 可执行脚本

这些脚本实现了本 Skill 里**容易写错、且写错就会出毛边/黑边/漏字**的部分。
**优先调用它们，不要临场重写**——重写就等于把本 Skill 已经记录在案的坑重新踩一遍。

| 脚本 | 作用 |
|---|---|
| `detect_costume_point.py` | 帧级换装点检测：输出躯干区相邻帧差候选 + 每个候选的对照 contact sheet，供人工确认 C |
| `extract_overlay_layers.py` | 提取静态贴图/标题（填充+描边两 plate）与逐帧动态数字，全部带亚像素 matte |
| `extract_overlay_layers_v2.py` | **v2 提取器**：静态层时间窗、白字+黑描边标题、彩色贴纸、不透明矩形贴图、白色动态倒计时 |
| `compose_splice.py` | 前段映射 + 贴图合成 + 后段拼接 + 单次编码（同时输出无贴图版） |
| `compose_splice_yuv.py` | **YUV 域合成器**：后段逐字保真（见下面「坑 9」「坑 10」） |
| `compose_overlay_yuv.py` | **YUV 域贴图叠加器**：把 RGBA 贴图叠到背景视频上，色度按 4:2:0 栅格精确重叠平均（SKILL §6.12） |
| `repair_overlay_contour.py` | **贴图轮廓完整性修复**：回收被背景泛洪漏掉的部件（SKILL §4.8） |
| `verify_splice.py` | 全帧验收：容器一致性、后段 PSNR、保护区零改动、贴图稳定性、文字卫生、复原残差、字形保真度、音频 MD5、左右对比视频 |

依赖：`python3` + `opencv-python` + `numpy`，以及 `ffmpeg` / `ffprobe`。

## 典型流程

```bash
S=.agents/skills/transform-splice-cover/scripts
ROOT=projects/transform-splice-cover-<tag>
mkdir -p $ROOT/{layers,qa,out}

# 1) 换装点候选（分析窗口必须越过 C 至少 16 帧，否则最大的帧差正好被截掉）
python3 $S/detect_costume_point.py <reel.mp4> $ROOT/qa 300
#    人工看 qa/costume_candidate1_fXXX.jpg，确认 C

# 2) 提取贴图层（title_roi / digit_roi 需覆盖标题带与倒计时位）
python3 $S/extract_overlay_layers.py <reel.mp4> $ROOT <C> \
        "x0,y0,x1,y1" "x0,y0,x1,y1"

# 3) 合成（同时产出含贴图版与无贴图版）
python3 $S/compose_splice.py <v1.mp4> <reel.mp4> $ROOT 16

# 4) 全帧验收
python3 $S/verify_splice.py <v1.mp4> <reel.mp4> \
        "$ROOT/out/成片_最终含贴图.mp4" "$ROOT/out/中间版_无贴图替换版.mp4" $ROOT
```

### 静态贴图会在半程消失 / 白字标题 / 白色倒计时 —— 用 v2 流程

v1 提取器假设「静态层贯穿整个 PRE 段、标题是饱和色填充、数字是饱和色填充」。
真实片源常常不是这样。**先确认静态贴图的时间窗**，再选提取器：

```bash
# 2b) 写一个 spec.json，声明静态层的时间窗与各层类型
cat > $ROOT/extract_spec.json <<'EOF'
{
  "pre_end": 180,
  "layers": [
    {"name": "cluster", "type": "opaque_rect", "box": [306, 1288, 774, 1910]},
    {"name": "title",   "type": "white_text",  "roi": [175, 1195, 915, 1285], "tol": 8},
    {"name": "digit",   "type": "white_digit", "roi": [450, 1430, 640, 1560],
                        "window": [180, 251], "white_v": 235}
  ]
}
EOF
python3 $S/extract_overlay_layers_v2.py <reel.mp4> $ROOT <C> $ROOT/extract_spec.json

# 3b) YUV 域合成（后段逐字保真）
python3 $S/compose_splice_yuv.py <v1.mp4> <reel.mp4> $ROOT 16

# 可选：v1 不是 1× 播放（见「坑 18」）
V1_SPEED=1.10 python3 $S/compose_splice_yuv.py ...            # 统一提速
V1_MAP=$ROOT/layers/phase_map.json python3 $S/compose_splice_yuv.py ...
```

`V1_SPEED` 是统一变速（`floor(k·src_fps/out_fps·speed)`）；`V1_MAP` 是显式**单调**时间映射
（JSON `{"mapping": [C 个源帧号]}`），用来做相位对齐：两条同题不同拍的素材，关键手势时刻不同，
统一速度只能折中。映射必须非递减、起点/终点在片内，脚本会校验；它仍是帧复制，不是插帧或拉伸。

`pre_end` 是**静态贴图存在的最后一帧 + 1**。v1 提取器在 `0..C-1` 全段取中值，
贴图若在中途整帧消失，中值会把贴图与人物平均掉（贴图发虚甚至消失）。

## 脚本里已经固化的坑（别再改回去）

1. **取色用时间中值，不用时间均值** —— 均值会把烧录贴图 1px 亚像素抖动平均掉 → 贴图发虚。
2. **边缘 alpha 是投影式亚像素 matte** `a=(M−B)·(P−B)/|P−B|²` —— 二值掩膜会出 1px 毛边。
3. **边缘颜色取最近的核心像素本色 P**，绝不 `M/a` 反预乘 —— 会把 h264 噪声放大成麻点。
4. **深色元素只按明度 V 选** —— 近黑像素的 HSV 饱和度是 255 而非 0，带饱和度条件会漏掉整条描边。
5. **标题填充取「全部」合格连通域**，不是只取最大的那个 —— 否则只捞到半个字。
6. **标题的烧录连通域要从插画层剔除** —— 否则整行标题会糊进插画贴图。
7. **plate 叠放顺序跟原片渲染顺序**：插画 → 描边 → 彩色填充 → 动态数字。
8. **所有 QA 预览 1:1 原生像素或 NEAREST 放大** —— LANCZOS 缩放出来的预览本身就是模糊。
9. **前段映射用 `floor(k × src_fps / out_fps)`，不要用 `floor(k × N1 / C)`** ——
   后者在两段帧率不同时会**真的变速**（把视频1拉快/压慢），抬手与握拳的相位会错位。
   前者保持视频1原生 1× 速度，用帧复制吸收帧率差，多余尾帧按原速截掉。
10. **rawvideo 管道必须显式声明输入色彩属性** —— demuxer 不带色彩元数据，ffmpeg 会把
    limited-range 源当 full-range 重新拉伸亮度。实测后段 Y 平面平均偏 **2.6 灰阶**
    （PSNR 39.2 dB）；在 `-i -` **之前**加
    `-color_range tv -colorspace bt709 -color_primaries bt709 -color_trc bt709`
    后降到 0.2 灰阶（PSNR **52.8 dB**），优于对原片做纯转码的对照组。
11. **字腔是合法镂空，不能 flood-fill** —— `a`/`o`/`p` 的字腔是封闭孔洞，
    整块填洞会把原视频的头发/墙面冻进贴图层。只填 ≤12px 的针孔。
12. **黑描边要靠「明度 + 邻接字形 + 时间稳定性」三重判定** —— 贴在运动人体上的黑描边与
    黑发/黑衣在像素层面同色，只有时间稳定性能把二者分开。
13. **贴图层要带时间窗** —— 静态贴图可能在中途整帧消失（实测某片 f180 起标题与插画卡同时消失）。
    合成时按 `from/to` 过滤，否则贴图会残留到片尾。
14. **后段保真要独立解码验证** —— 用 ffmpeg 直接解 Y/U/V 平面比对，不要只用 OpenCV 解码
    两侧对比（同一个解码器会把色彩矩阵偏差抵消掉，测不出来）。
15. **rawvideo 解码必须加 `-fps_mode passthrough`** —— rawvideo muxer 会把帧重新对到输出
    时基上，对不上就**复制帧**。实测视频流 `start_time=0.1s` 的 231 帧 30fps 片源，不加这个
    参数解出 **234 帧**：此后每个帧号都指向错的画面，C、后段搬运和全部验收会静默错位 3 帧。
    合成器与验证脚本的 `read_yuv420()` 都已加上。
16. **前段缺口补重复帧时，落点要「逐个贪心 + 重算映射」** —— 每插一个重复帧，其后所有输出帧
    的源帧号整体 −1，所以在**原始映射**上排名会挑到相邻帧运动量在均值附近的假「静止点」。
    正确代价函数是 `cost(s) = max(motion[s], motion[s+1])`（重复 s 前后两个相邻帧差的较大者），
    且必须每选一个就重算一次。实测同一片源：一次性排名选出的落点 cost = 5.9/7.0/5.1，
    重算后真实 cost = 5.2/11.5/6.9 —— 差一倍，肉眼正好能看出停顿。
17. **「贴图层数量为 0」是一个合法的交付结论，不是漏做** —— 先做全片烧录层盘点（每 4 帧密集
    缩略 + 全分辨率抽查 + 上下边条 2× 放大）再动手，否则会照着提示词去硬造一张不存在的贴图。
    同理，黑色遮挡检测为 0 时，必须附「注入式自检」证明检测器可用（往画面里贴一块纯黑矩形
    看它是否命中），否则「0 命中」和「检测器坏了」无法区分。
18. **红色签名要把「红发」排除掉** —— `white_text` 的红色元素默认判据是 `S>130 & V>60`，
    而红发在同样灯光下 V≈70–90、S≈150–170，会被当成贴纸整片扫进标题层（实测 6 个连通域 2820 px，
    其中 2 个是头发）。用 spec 的 `"red_v": 150` 抬起明度下限：纯红字形 V≈255，红发 V≈70–90，
    抬到 150 后只剩真正的红色字形/圆点（4 个连通域 1268 px）。
19. **标题的投影阴影是独立的一层半透明黑** —— 白字+黑描边抠出来只到描边外缘，原片那圈
    "描边外 3–4 px 的软阴影 + 字腔里的灰" 会整片丢失（实测字腔 77 vs 200 灰阶）。
    用 `a = 1 − M/B`（B 由「字形+字腔」整体 inpaint 得到，mask 需 dilate 40+ px，否则 B 会
    被黑描边拉低）反解 alpha，按 `(1 − 贴图 alpha)` 叠加避免与 matte 带重复压暗。
    验收口径：字腔与描边外环带的成片亮度应逼近原片（本片 93 vs 77、132 vs 122）。
20. **24 fps 素材拷到 30 fps 时间轴，"1× 原速"会每 5 帧重复 1 帧（20%），观感偏顿，且片子本身可能
    比参考片平缓** —— 这不是 bug，是帧复制的代价。先按要求按 1× 交付并量出证据（重复帧数、
    每秒运动量、与参考片 motion signature 的相关与最佳 lag）；用户要求更跟手时，用 `V1_SPEED`
    统一提速，或用 `V1_MAP` 分段相位对齐。相位对齐的判据是 motion signature 最佳相关从大 lag
    收敛到 lag≈0（本项目实测 lag 74→3、相关 0.34→0.344）。任何方案都必须保持帧复制、单调映射，
    并在报告里写明局部速度区间与哪些段落被加速/放缓。

### 把 RGBA 贴图叠到背景视频上 —— 用 `compose_overlay_yuv.py`

```bash
python3 $S/compose_overlay_yuv.py \
    --bg <背景视频.mp4> --sticker <贴图RGBA.png> \
    --src-wh 1008 1792 --native-box 0 815 957 1792 \
    --out-wh 1088 1920 --fps 24 --from 0 --to 114 \
    --out <成片_无音.mp4> --baseline <无贴图基线.mp4> \
    --audio <已校验音轨源.mp4>
```
- `--native-box` 是贴图在**源画幅**里的裁剪框；落位按整帧比例映射（源画幅 → 输出画幅）自动算。
- `--from/--to` 是贴图出现/消失的帧区间（半开区间）。
- `--baseline` 会同时产出同管线的**无贴图基线**，用于验收「背景零污染」
  （含贴图版与基线的背景区逐像素指标必须一致）。

### 贴图缺部件（腿/脚不见了）—— 用 `repair_overlay_contour.py`

```bash
python3 $S/repair_overlay_contour.py \
    --median layers/median.npy --stable layers/stable.npy \
    --trange layers/trange.npy --bg qa/bg_flood.png \
    --core qa/sticker_core2.png --out qa/sticker_core3.png \
    --judge-map qa/judge_map.png
```
- 定向回收「稳定却被判背景」的泄漏块（面积 ≥300、距主体 ≤3px、触及画面边框）。
- `--judge-map` 输出的判据地图是**定位问题最快的手段**：
  红 = 稳定却被判背景（漏进来的部件），绿 = 正常，橙 = 被时域极差误伤，灰 = 真的在动，黑 = 已在 core 内。
- 回收后**必须按新 core 的 bbox 重算裁剪框**（脚本会打印建议值），并逐块 4× 目视核对。

21. **不要只保留最大连通域** —— 静态插画里与主体断开的部件（实测精灵的靴子 `comp406` area=3994）
    会被整块丢掉。正确做法是「最大连通域 + 按 SKILL §4.8.3 定向回收断块」。
22. **背景泛洪会从画面边框漏进被裁断的贴图** —— 立绘在画面底边被裁断时，
    泛洪从边框灌入直接漏进靴子内部，把它判成背景（采样点 `stable=1, R=8` 却 `bg=255`）。
    识别法是判据地图：红色区域会**恰好描出丢失部件的轮廓**。
23. **不要用全局形态学闭运算来连接断开的部件** —— 7×7 闭运算会让**整圈**轮廓外扩约 3px，
    产生一圈自身颜色的晕圈（实测外扩 27 662 px，远超真正需要桥接的量）。
24. **uint8 下 `1 - mask` 会溢出** —— `1 - uint8(255) = 2` 而非 0，带外全部被判透明。
    一律写 `core = (cv2.imread(...) > 0).astype(np.uint8)`。
25. **色度块边界必须按画布栅格算，不能按贴图自身宽高算** —— 贴图宽高常为奇数（999×1047），
    直接切色度平面会广播不上：`ValueError: operands could not be broadcast (523,499) (524,500)`。
    正确切片：行 `oy//2 … (oy+nh+1)//2`、列 `ox//2 … (ox+nw+1)//2`。
26. **贴图叠背景绝不能走 RGB 往返** —— `YUV→RGB→YUV` 一圈会让背景色度被降采样两次、
    贴图细部被背景色「吃掉」，看起来像贴图不完整。实测背景区 \|ΔU\| 从 0.427 降到 0.151、
    贴图本体色度偏差 mean 从 2.24 降到 0.63。详见 SKILL §6.12。

## 输出目录约定

```
<ROOT>/
├── layers/    overlay_geom.json  digit_meta.json  cluster.png  title_fill.png  title_stroke.png  digit/d####.png
├── qa/        pre_median.png  graphic_mask.png  *_checker.png  protection_zone.json  verification.json
└── out/       成片_最终含贴图.mp4  中间版_无贴图替换版.mp4  对比视频_原视频_vs_成片.mp4
```
