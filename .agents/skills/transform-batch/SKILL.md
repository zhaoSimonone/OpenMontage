---
name: transform-batch
description: |
  变装视频批量剪辑流水线：把一个「成片」目录里的多个任务一次性扫描、分析、集中确认、批量渲染、
  按需串接项目内韩文圣光等遮挡，并出验收卡。覆盖四类任务：1 生成变装前+原片变装后拼接；2 生成前后两段拼接；
  3 生成整条底板+原片音轨/贴图还原；4 只取生成素材的一部分再执行 1/2/3（取用区间按原片卡点自动给候选）。
  Load this skill when the user says 批量 / 流水线 / 队列 / 一批视频 / 成片目录 / 提效 / 一次跑完，
  or gives a directory of 变装 jobs to process. Do NOT use for 单个任务的精细剪辑（直接用
  transform-splice-cover / transform-split / video-sticker-restore），也不用于生成类任务。
---

# 变装批量流水线（transform-batch）

核心思路：**机械段全自动，判断段由 agent 一次做完，人只做批准**。
扫描/探测/切点候选/区间候选/黑条候选/音频指纹/合成/换声/遮挡/验收全部脚本化；
「切点确认、贴图盘点、冲突取舍」由 agent 看 QA 图后写成**剪辑计划**，每条判断留依据；
已有批次授权时，按授权范围继续执行；仅在没有合规处理路径且缺少决定时，集中提交剩余问题（每题 2–4 个具体选项 + 推荐项）。
**不要让人去填「类型 / 变体 / 切点 / 区间 / 有无贴图」这些原始字段**——那是 agent 的活。

## 硬规则（高于效率）

1. **角色与任务类型只是建议值**。渲染的唯一闸门是 `spec.approved === true`（`batch_render.py`）；
   `spec` 只能由「计划 + 页面批准」产生（`batch_plan.py` → 页面批准 → `apply_decisions`）。
   用户已经明确批准批次或选择方案时，通过页面记录该授权，无需再次询问。agent 不得直接写 `approved: true`。
2. **禁止静默取舍**。素材不够长、场景不一致、穿插剪辑、身份可能泄漏、贴图装不下——写进计划的
   `open_questions`（给选项 + 推荐）或 `risks`。授权内可逆、可验证的取舍由 agent 做并留依据；
   更改交付范围、放宽硬验收或替换未获授权的素材才需要用户拍板。
3. **纯剪辑**：不生成、不重绘、不补帧、不变速。帧率差只用帧复制重采样
   （输出帧 k ← 源帧 `start + floor(k × fps_src / fps_out)`）。
4. **帧边界只用解码帧号**：禁止 `-ss` 猜切点、禁止 `-t` 当帧边界、禁止 `-c copy` 切视频。
5. **音轨默认以基准视频为准**：`-c:a copy`，禁止 `-shortest`，禁止用画面时长截音轨；验收比对解码后 MD5。
   扫描时先查是否有音轨；缺音轨也继续做视觉候选及对比。用户已指定借声音源时，记录来源，按其解码样本核对，
   补静音等必要操作分段验收并记录长度，别用原片的空音轨做 MD5 对比。
6. **成片只编码一次**；合成源必须是源文件直解的 rawvideo / 无损 PNG，禁止用分析 JPG 组装成片。
7. **AIGC 回读核验后标记 `done-`**：本工作区用户已明确授权把此标记作为上传后的常规收尾。
   先确认成片、对比文件齐全，回执确认标题、素材库、标签、角色、SHA-256、大小且对应当前交付文件。
   运行 `batch_mark_done.py --root "$ROOT" --apply` 同步素材目录、计划、分析和回执路径，再刷新进度页。
   其他改名与清理仍按用户授权；本规则不授予上传权限。
8. **不覆盖任何已有文件**；产物默认落在 `_batch/<job>/out/`，交付到素材文件夹需显式 `deliver_to_source`。
9. **成片不得出现大头特写**。大头特写指头脸占据大半画面、肩颈以下或换装主体大面积出框的构图，
   包括突兀插入的近景和短暂闪现的单帧。普通半身镜头仍可保留。发现大头特写须修掉整段；
   合格替代做不出来就 hold 该条，继续其他任务。

10. **按原片造型和卡点选帧，全片逐帧对照。** 原片与成片按解码帧号对齐，先列全所有变装后造型
    `post_looks`，包含前半段、单帧闪切、连续穿插和末段。保留每次切入、切出的帧号和持续帧数。
    获准使用原片的目标造型只取本任务原片对应帧。即使闪切早于中点也要保留，禁止用蓝发前段盖掉。
    变装前露脸镜头在任何时刻都必须是生成蓝发，切回第一帧即生效。无合格素材时 hold。

    **不露脸过场**：原片本身**不露脸**的片段可以留在前半段。这类片段只有手臂、衣物、
    道具、过场或进度动画，不含原片人物面部，保留原片不会泄漏身份，也就没有替换的必要。
    必须在计划里用 `original_face_free` 显式声明（见「spec 契约」），每段都要写核实依据，
    且原片片段必须**完整落在**某个声明区间内 —— 声明一小段却用一大段会被 `batch_timeline` 拦下。
    非生成素材仍然只能是本任务原片，声明不覆盖这条。
    验收时 `batch_audit` 会在这些区间跑 Haar 人脸检测，命中只写警告（Haar 常把裙子、阴影误判成人脸），
    必须由人逐帧看图确认后才算通过。

11. **全片逐帧核对所有造型，原片人物漏帧必须为零。** 按
    每个镜头应出现的人物、发色和服装验收。变装前造型每次重现都必须是已核实的生成蓝发，
    包括后半段穿插回切和单帧闪现。逐段列出获准使用本任务原片的变装后目标造型及其边界，
    不得从首次变装或中点起放行整段原片。整条生成底板也要检查身份回退。
    任何一帧泄漏、身份存疑或漏查均 hold。修复或核清后，只有当前版本通过机器验收和全片
    逐帧目视，确认零残留，才可按授权交付、上传或替换远端资产。

## 环境

```bash
# ffmpeg/ffprobe 7.0 已在 PATH 上（~/.local/bin 软链到 ~/.cache/ffmpeg-bin/darwin_arm64），
# 脚本本身也用绝对路径兜底，所以这行 export 现在只是保险，可以不设
VPY=/Users/macbook/Desktop/dev/code/palmier-pro/.venv-lama/bin/python  # numpy/scipy/opencv/PIL 齐备
S=/Users/macbook/Desktop/dev/code/OpenMontage/.agents/skills/transform-batch/scripts
ROOT="/Users/macbook/Desktop/AIGC/1205视频/成片"     # 换成用户的成片目录
```

所有脚本都用 `$VPY` 跑（系统 `python3` 缺 scipy）。状态与产物全部写在 `$ROOT/_batch/`，
对素材目录的操作仅限授权交付与上传回读后的 `done-` 标记。

## 执行模型与跨会话规则

开工读 [执行约定和复用提示词](references/execution.md)。用户授权内部调度时，默认全部任务优先交给 gpt-6.1-terra 执行，含复杂剪辑、修复和目视验收。当前模型负责统筹与必要的异常处理。未授权调度或缺少所需能力时由当前会话直接运行。模型不改变用户的批准范围。

## 七段流程

### 1. scan —— 建队列

```bash
$VPY $S/batch_scan.py --root "$ROOT"
$VPY $S/batch_preflight.py --root "$ROOT"
```

* 每个子文件夹 → `_batch/<slug>/job.json`；汇总表 `_batch/queue.md` / `queue.json`。
* 角色指纹：**原片 = ≥29.5fps（常见 30/60/29.75）+ 44.1kHz 音轨；生成素材 = 24fps + 32kHz 或无音轨**。
  24fps+44.1kHz 判为 `derived`（可能已换过原声）；产物（`对比*` / `*_with_audio*` / `*_贴图版*` /
  `*_放大*%` / `*圣光*` / 1080×960）直接排除，不参与判定。
* 任务类型：1 条生成素材 → 按时长比给类型 1 或 3 的建议；2 条 → 类型 2；原片 ≠1 条 → 待定。
* 跳过 `done-` 前缀（`--include-done` 可扫）与 `_`/`.` 开头目录；`--force` 覆盖已有 job.json。
* `--include-done` 时，如果某个 `done-` 目录只是已有任务改名而来（目录名包含已有任务的 `folder_name`），
  **不会**重复建任务。素材文件夹已不存在的任务会被标 `folder_missing`，渲染一律拒绝。

### 1b. skip —— 把任务移出队列（人工决定，留痕可撤销）

```bash
$VPY $S/batch_skip.py --root "$ROOT" --job <slug> --reason "已在其他会话剪完"
$VPY $S/batch_skip.py --root "$ROOT" --list
$VPY $S/batch_skip.py --root "$ROOT" --job <slug> --undo
```

* 跳过的任务不参与 analyze / plan / render / review，页面显示「已跳过」且不能批准，
  `queue.md` / `plan.md` / `approve.md` 单独列出（**不做静默删除**）。
* 跳过必须写 `--reason`；会同时把 `spec.approved` 归零，避免以后 `--undo` 时突然可渲染。
* 计划文件请移到 `_batch/plans/_skipped/`（`batch_plan.py` 只读 `plans/*.json`，不会合并跳过任务的计划）。
* 典型场景：任务已在别处剪完、素材目录被改名或移走。

### 2. analyze —— 全量分析（无副作用，可并行）

```bash
$VPY $S/batch_analyze.py --root "$ROOT"          # 只跑 status=scanned 的
$VPY $S/batch_analyze.py --root "$ROOT" --force  # 全量重跑
```

每个任务产出 `_batch/<slug>/analysis`（写进 job.json）+ `qa/`：

| 产物 | 内容 | 怎么用 |
|---|---|---|
| `cut_candidates` | 原片躯干 ROI 相邻帧差 top-3（≥12 帧间隔），含 `stable_after_4`、白闪帧 | **候选**。必须看 `qa/orig_cand*_f*.jpg` 逐帧确认 C |
| `strong_peaks` | 所有 ≥0.5×峰值的强跳变 | >1 个说明可能是穿插剪辑（前后往返），必须先列全部分段 |
| `clip_ranges` | 每个生成素材在 front/back/full 变体下的取用区间候选（head / tail / cut_aligned）+ 缺帧冲突 | 类型 4 的区间来源；`shortfall_src_frames` = 硬冲突 |
| `black_bar` | 生成素材下半幅近黑实心横带的帧范围与 bbox | 候选，自然黑衣/夜景会误报，需目视 |
| `scene_consistency` | 原片前段 vs 生成素材上沿两角平均色差（0-255） | >20 提示可能不同场景/机位 |
| `audio` | 原片切点处低频鼓点、两条音轨 5 段频谱互相关 | 角色交叉验证；相关 >0.7 说明指纹失效 |
| `qa/*_dense.jpg` | 全片密集缩略（带帧号） | 盘点烧录层、筛查大头特写；疑似区间回源逐帧确认 |
| `qa/*_full_f*.png` | 首/中/末原生分辨率帧 | 贴图与文字的 1:1 目视 |

### 3. plan —— agent 出剪辑计划（实测并看图）

```bash
$VPY $S/batch_plan.py --root "$ROOT" --check   # 只校验
$VPY $S/batch_plan.py --root "$ROOT" --job "$JOB"  # 校验 + 合并进 job.json + 写 _batch/plan.md
```

agent 逐个任务看 `qa/` 图后写 `_batch/plans/<slug>.json`，再跑 `batch_plan.py` 合并。
**这一步必须由 agent 看图做，不要写自动判定脚本**：

* 切点 C 的最终确认（看 `orig_cand*.jpg`，C 为原片目标造型首帧，后续 ≥4 帧稳定仅作主切点参考；
  白闪/运动模糊是 TRANSITION，不算 PRE 也不算 POST）。
* 烧录层盘点：有几层、各层类型与时间窗、ROI 坐标。**不要写自动贴图检测**——历史实测会把生成素材
  误判成「有 5 个烧录层」；用 `qa/*_dense.jpg` + `*_full_*.png` 目视盘点。
* 分别标记造型切点和身份泄漏边界。后段替换须从第一个能辨认原身份的帧起覆盖。
  上述稳定帧规则仅用于确认主切点，短于 4 帧的闪切也要逐段列出。穿插剪辑逐次记录进入和退出帧、
  预期造型、允许来源和对应源帧，按 `segments` 映射，不能用单个 C 概括。
* 取用区间在 head / tail 之间的取舍：按动作节奏对齐（把原片关键动作的输出帧号算出来比）。
* 大头特写：先扫拟用区间，结合镜头跳变和密集缩略找候选，再从源视频直解逐帧确认首末帧。
  在 `decisions` 记录每段输出帧范围、对应源帧、替换来源与 QA 图，修复时优先选已授权的生成素材中
  构图合格的同造型区间；原片目标造型须保持对应帧，不能错位借帧。
  如果同时间点原片会跳回变装前，另选原片同造型区间，并记录两端动作、发色与场景变化。
  保持总帧数、变装卡点、贴图时间窗和音轨验收要求。缩放或移动贴图无法修复大头特写本身。
* 其他冲突：先做源文件直解的低成本候选。贴图先试提取与目视复核，保留可行方案与风险；
  授权不足且无合规路径才进 `open_questions`。

plan 文件结构（`batch_plan.py` 会校验，缺字段或自相矛盾直接拒绝合并）：

```json
{
  "headline": "一句话人话结论",
  "task_type": 1, "variant": "front", "recipe": "splice_plain",
  "base": "/abs/原片.mp4", "cut_frame": 115, "cut_frame_source": "agent",
  "front": {"source": "/abs/生成素材.mp4", "start": 15},
  "back":  {"source": "/abs/原片.mp4",   "start": 115},
  "steps_human": ["人话步骤 1", "人话步骤 2"],
  "decisions": [{"topic": "切点 C", "call": "C=115", "evidence": "qa/orig_cand1_f115.jpg：…", "confidence": "高"}],
  "open_questions": [{"id": "overlay", "question": "…", "options": ["A", "B"], "default": "A", "why": "…"}],
  "risks": ["…"],
  "steps": [], "censor": [],
  "authored_by": "填写实际执行模型"
}
```

* `open_questions` 只放**真正定不了**的，每题 2–4 个具体选项 + `default`（推荐项）。
  同类问题在全目录重复出现时，改写 `_batch/policy.json` 的全局策略，不要每个任务问一遍；
  plan 偏离全局策略必须写进 `deviations`，否则校验失败。改计划始终以 `batch_plan.py --job <job_id>` 逐项合并。
  单条 hold 时继续渲染和验收其他任务。把欠缺项与可已完成的证据集中在一张表上，避免同一风险反复询问。
* `decisions[].evidence` 必须指到具体 QA 图或 analysis 字段，让人能复核。
* `authored_by` 记写计划的模型，用于审计与计费归因。

### 4. approve —— 你只做批准

```bash
$VPY $S/batch_board.py --root "$ROOT" --serve --port 8765   # 审批台（推荐）
$VPY $S/batch_report.py --root "$ROOT"                      # Markdown 总表 _batch/approve.md
```

**审批台**（`http://127.0.0.1:8765/board.html`）每个任务一张「剪辑计划」卡：人话步骤 + 每条判断的
依据 + 风险；下面只有「需你回答」（有 `open_questions` 时）和「批准执行 / 驳回」。
原始字段（类型 / 变体 / 切点 / 区间 / 贴图）收在底部「高级」折叠区，想覆盖 agent 的判断时才展开。
判定存在浏览器 localStorage，点「写回 job.json」落盘；不带 `--serve` 时只能「导出判定 JSON」。

写回规则（`apply_decisions`）：
* 批准 = 把 `plan` 转成 `spec` 并置 `approved: true`；`plan` 不存在、或还有没答的
  `open_questions` → **拒绝批准**，只在 `needs_confirm` 记一条。
* 高级字段算「覆盖」，记进 `plan_overrides` 并重建 `spec`，但**保留** plan 的 `steps` / `censor`
  （贴图链与遮挡参数不会被清空）。
* 驳回会把备注写进 `needs_confirm`，等 agent 改计划。

### 5. render —— 批量执行（幂等、可续跑）

```bash
$VPY $S/batch_render.py --root "$ROOT" --dry-run   # 先看命令
$VPY $S/batch_render.py --root "$ROOT"             # 执行已批准的
$VPY $S/batch_render.py --root "$ROOT" --job "$JOB"
```

每步写 `logs/<step>.log`，`job.steps[]` 记录命令/状态/产物；只有命令、输入与成品哈希一致才复用。渲染只写候选，不交付。

### 6. review —— 验收卡及待上传候选

```bash
$VPY $S/batch_review.py --root "$ROOT"
```

检查：解码无错误、帧数/FPS/分辨率/start_time 与基准一致、拼接类音轨解码 MD5 与基准一致、
换声类音轨存在且非静音；出 `qa/review_card.jpg`（首帧 / C-1 / C / C+1 / 中段 / 末帧）。
汇总 `_batch/review.md`。先在工作区验证候选；贴图任务必须用 `verify_restore --ref <原片>`，
遮盖贴图 ROI 后按帧号核对来源，逐帧复核每个拼接前后和贴图出现、撤除边界。
**身份验收独立于机器验收。** 即使 11/11 通过，映射本身仍可能选错人物。按
[全片漏帧审计与修复](references/execution.md#全片漏帧审计与修复) 看完 `qa/paired_*.jpg`（左原片右成片）及 `qa/all_*.jpg` 的每一帧，
放大每次切入、切出、回切及修复接缝两侧，逐帧对照原片、生成源和最终成片。不得仅凭首中尾、
验收卡、自动候选或前半段蓝发判定通过。在 `VISUAL_NOTES` 写明实查帧范围、切点与回切、
获准的原片造型区间、修复及复验依据、残留帧数和图版路径。
**无大头特写是交付门槛**：复看成片全段，逐帧检查已修补区间和两端接缝，确认原特写及边界漏帧都已去除，
同时检查服装、动作和贴图衔接。在验收记录中写明「无大头特写」或列出残留帧号，残留则 hold，不交付、不上传。
机器通过只标记 reviewed。对照 `review.json` 的 `timeline`，将 `missing_candidates`、`extra_candidates`、
`weak_edges` 和 `undeclared_jumps` 中每个疑点写进 `CUT_NOTES`（逐个列出如 f192、f193 及实查结论）。无疑点也记录
全片对照结果。任何卡点缺失、偏移或回切时原人物残留都要先修复重验，不能以备注放行。目视通过且已授权本地交付时执行：

```bash
$VPY "$S/batch_deliver.py" --root "$ROOT" --job "$JOB" --visual-pass --visual-sha256 "$REVIEW_SHA" --notes "$VISUAL_NOTES" --cut-notes "$CUT_NOTES"
```

**AIGC 视频名称必须为 `YYMMDD-批次号-原标题`。** 例如 2026 年的 `1218视频/素材/第一批` 对应
`261218-1-条纹T恤变装菱格女仆装`。只计算原标题的 1–32 字，日期、批次号和两个连字符均不计入。
上传清单的 `name` 优先填原标题，由 `batch_shelf.py` 根据 ROOT 补齐或核验。禁止重复加前缀、截断标题
或拿上传日期、任务编号代替原片日期、批次号。路径缺信息时用清单顶层 `batchPrefix` 固定整批前缀。

上传必须单独获授权。按 [AIGC 上架约定](references/shelf.md) 运行 batch_shelf.py，通过回读后执行 batch_mark_done.py --root "$ROOT" --job "$JOB" --apply。
大头特写、身份泄漏帧数、黑条残余、贴图稳定性**不在本脚本自动判定**，须结合成片目视、验收卡与专项 verify 输出。

### 7. progress —— 生成执行进度页（可交付的单文件 HTML）

```bash
$VPY $S/batch_progress.py --root "$ROOT"                     # 默认写 $ROOT/执行进度.html
$VPY $S/batch_progress.py --root "$ROOT" --title "批次名"     # 改标题
```

* **不要手写这一页**：脚本读 `_batch/*/job.json` + `_batch/uploaded_assets.json` 生成，
  状态、帧数口径、AIGC 入库情况自动对得上；每次里程碑变化重跑脚本覆盖同一文件。
* **输出位置**：`<成片目录>/执行进度.html`（与这批视频放在一起，能直接发给别人）。
  页面**自包含**：样式内联、不引用任何本地文件、不引外链。
* **完成时间**：每个任务的完成时间取**交付成片的文件 mtime**（拿不到时退到最后一个步骤的时间）。
  页面头部另有「批次完成时间」＝全部任务里最晚的那个。
* **手写叙述**（决策、踩坑、时间线、关键路径、逐任务补充说明）放 `_batch/progress_notes.json`，
  键：`lead` / `stages` / `benches` / `jobs`（按 job_id 给 name/how/qa/note）/ `decisions` /
  `problems` / `timeline` / `paths`。没有这个文件脚本也能跑（只出自动统计口径）。
* **必须复核**：生成后至少看一次桌面（1280）与手机（390）截图，确认没有横向溢出、
  任务名没有被挤断行；有溢出就调 `batch_progress.py` 里的 CSS 再重跑，别手改 HTML。
* 表格列：任务 / 类型 / 状态 / **完成时间** / 做法 / 验收 / 备注。

## spec 契约（写进 job.json 的 `spec`）

```json
{
  "approved": true,
  "task_type": 1,
  "variant": "front",
  "recipe": "splice_plain",
  "base": "/abs/原片.mp4",
  "cut_frame": 110,
  "front": {"source": "/abs/生成变装前.mp4", "start": 0},
  "back":  {"source": "/abs/原片.mp4",       "start": 110},
  "crf": 16, "preset": "slow",
  "output_name": "final.mp4",
  "steps": [],
  "censor": [],
  "deliver_to_source": null
}
```

* `recipe: "splice_plain"` —— 无贴图拼接（类型 1/2）。`front` 覆盖输出帧 `0..C-1`，
  `back` 覆盖 `C..N-1`；`start` 是源起始帧（帧号，不是秒）。前段变体 `back` 用原片 `start=C`；
  禁止前段使用原片；双生成素材（类型 2）两条都是生成素材。
* `post_looks` 必填，逐段列出原片变装后造型，例见[卡点契约](references/execution.md#卡点契约)。
  无变装明确填 `[]`。不能将旧计划缺字段视为无变装。旧任务重新执行前补齐、重新合并审批并验收。
* `original_face_free` —— 可选，声明原片本身不露脸的**输出帧**区间，
  允许这些区间在前半段保留原片画面。`first`/`last` 是闭区间，`evidence` 必填（写清看的是哪张
  QA 图、为什么判定不露脸）。原片片段必须完整落在某个区间内，区间之间不能重叠。
  ```json
  "original_face_free": [
    {"first": 0, "last": 60, "evidence": "qa/orig_dense.jpg：f0–f60 只有手臂与红白圣诞裙，无面部"}
  ]
  ```
* `recipe: "segments"` 按输出顺序多段直解拼接。steps_only 也必须提供 segments 作为核验依据，详见 references/execution.md。
* `steps` —— 需要人工测量参数的链（贴图链、贴图还原链）写成显式命令：
  ```json
  {"id": "overlay_extract", "cmd": ["$VPY", ".../extract_overlay_layers_v2.py", "<reel>", "<rootdir>", "110", "spec.json"],
   "outputs": ["layers/overlay_geom.json"]}
  ```
  有烧录贴图时走 `extract_overlay_layers_v2.py → compose_splice_yuv.py → verify_splice.py`；
  类型 3 走 `extract_sticker_sprite.py（mask → LaMa 板 → extract）→ build_audio_swap.py → build_final.sh → verify_restore.py`。
  参数与坑见各自 SKILL.md，本 skill 不重复。
* `censor` —— 可选遮挡，韩文圣光使用项目内 ../video-holy-light-censor/SKILL.md，其余使用 palmier-pro，按顺序串接，上一步产物是下一步输入：
  ```json
  {"skill": "video-holy-light-censor", "suffix": "圣光",
   "args": {"start": 8.333, "end": 12.167, "track_file": "/abs/tracks.json", "holy-size": "83,104;80,78",
            "sticker_style": true, "sticker_look": "korean"}}
  {"skill": "video-exact-sticker-cover", "args": {"rect": ["306,1288,468,622"], "start": 0, "end": 3.2}}
  {"skill": "video-overlay-censor", "args": {"overlay": "/abs/a.gif", "start": 1.0, "end": 4.0,
                                             "width": 350, "height": 194, "x": 540, "y": 960,
                                             "remove_edge_white": true}}
  {"skill": "video-local-lama-inpaint", "args": {"mask": ["/abs/mask.png"], "crf": "12"}}
  ```
  用户指定遮挡目标和范围后自行测量轨道、尺寸和时间窗。韩文圣光每个区域独立使用 wide 高斯预设，不传 holy-lobes。
* `deliver_to_source` —— **默认就是该任务的素材文件夹**（`job.folder`），成片文件名默认
  `<原片名>_剪辑成片.mp4`，对比视频默认 `对比_原视频_vs_成片_剪辑成片.mp4`（沿用素材目录既有前缀约定）。
  plan 里可用 `deliver_tag` / `deliver_name` / `compare_deliver_name` 覆盖；同名已存在则不覆盖并告警。

## 输出命名

`_batch/<slug>/out/` 内：`<output_name>`（成片）、`<name>.report.json`（拼接报告）、
每步遮挡追加 `_<suffix>`，交付沿用上方剪辑成片命名。

**每个任务固定产出一个对比视频** `<成片名>_对比.mp4`（左 = 原视频，右 = 成片，顶部烧录标签，
右下角烧录输出帧号），由 `batch_render.py` 在最后自动追加 `batch_compare.py`，不需要写进 plan。
它按帧序号配对两侧画面（不依赖各自的容器起始偏移），帧数/帧率/音轨都以 base 为准。
对比视频必需。交付到素材文件夹时对比视频一并交付。

## 与其他 skill 的分工

| 场景 | 用谁 |
|---|---|
| 单个任务、要精细控制 | `transform-splice-cover` / `transform-split` / `video-sticker-restore` |
| 一批任务、要统一确认与留痕 | **本 skill**（内部仍调用上面这些 skill 的脚本） |
| 只做遮挡/去水印 | 项目内韩文圣光或 palmier-pro 其他工具 `video-holy-light-censor` / `video-exact-sticker-cover` / `video-overlay-censor` / `video-local-lama-inpaint` |

## 常见坑（已在本流水线里规避）

* ffmpeg/ffprobe 已在 PATH（`~/.local/bin` 软链，7.0）；抠像/音频脚本仍必须用 `$VPY`（系统 python3 缺 scipy）。
* `-fps_mode passthrough` 是输出侧选项，必须写在 `-i` 之后。
* rawvideo 管道必须在 `-i -` 之前声明 `-color_range tv -colorspace bt709 -color_primaries bt709 -color_trc bt709`。
* 分析帧（JPG/缩略）绝不能作为成片组装源。
* 60fps / 29.75fps 原片会改变帧复制比例（24→60 每帧重复 2.5 次），必须先确认再剪。
* 24fps + 44.1kHz 的文件多半是已换声的派生片段，不能当生成素材直接用。
* 贴图 ROI **必须实测**（对窗口内帧做时间中值，再按「暗像素 ∪ 纯白像素」取包围盒），不要目测估；
  估错会把脖子/头发当标题抠出来。
* `extract_overlay_layers_v2.py` 的 `opaque_rect` 会把原片背景整块带进贴图：换装差异大的任务
  （原片粉毛衣 → 生成段薄荷绿毛衣）贴回就是一块异色方块，必须改用带 alpha 的层类型。
* `white_text` 默认字形上限 70×90、描边环 15px：大号标题（字高 ~100px）会被全部丢掉（0 个字形），
  粗黑字（笔画 40–60px）会被抠成空心。用 `max_glyph_h` / `max_glyph_w` / `stroke_ring` 放宽；
  `stroke_mode: temporal` 在 ROI 高于 96 行时曾因 `stability()` 越界崩溃（已修）。
* **贴图层参数必须先目视验证图版，再正式渲染。** 2026-12-05 批量首轮 9 个任务里有 4 个标题贴坏：
  `white_text` 的字形判据是「纯白像素（V>238 且 S<60）」，所以
  ① 黄色/彩色发光字（sayusayu「Megumin CosPlay」）几乎抠不到；
  ② 白字压在白衬衫上（alya换装-1）白字与背景连成一片，只剩碎片；
  ③ 白描边与白衬衫相连、且左半压在插画上（rin）只剩几个残片；
  ④ 非纯白的小图形（alya换装-3 的 ♥）被抠成小白块——用 `exclude_boxes` 把它们排除即可。
  这些情况**不会报错**，步骤照样 rc=0、照样交付，只有看图才能发现。
  规矩：写完 `extract_spec.json` 后先在 `chain_try/` 里跑一遍提取，把 `title.png` 与
  「图版贴到生成段对应帧」的预览目视核对，通过再进正式 `chain/`。
* `white_digit` 的空窗口曾只追加 1 个占位，导致 `present[t-w0]` 索引错位并越界（`IndexError`），
  已修为按窗口长度逐帧追加；没有倒计时层时 `layers` 可以是空数组，提取/合成/验收都能跑通。
* 批准后调整 `extract_spec.json`（去掉某层、加 `exclude_boxes`）属于实现细节，但必须在文件里加
  `_note` 写明依据（谁的决定、实测数据），不要静默改。
* 常规渲染不覆盖素材。用户要求修订已交付成片时，先在工作区保留前版；
  新版及其对比通过验收后再替换交付文件，重算 SHA-256，旧上传回执不能用于给新版标记完成。
* **素材被外部批量改名后，必须补跑两个同步脚本**（只重跑 `batch_plan.py` 不会修好记录）：
  ```bash
  $VPY $S/batch_sync_paths.py --root "$ROOT" --apply      # folder/inputs/plan/spec/delivered + plans/*.json
  $VPY $S/batch_rekey_analysis.py --root "$ROOT" --apply  # analysis 里以路径为键/值的字典
  ```
  `batch_sync_paths.py` 按「上级目录已加 done- / 自身加 done- / 文件名清洗 / 按字节数」解析旧路径；
  只要有一个路径解析不了就**整任务不写盘**并以退出码 1 结束。`job.steps[].cmd` 永远不动（执行记录）。
  `batch_rekey_analysis.py` 必须放在它**后面**跑：`analysis.per_input` / `clip_ranges` /
  `audio.fingerprint_corr` 的键要和 `inputs[].path` 一致，否则 `batch_board` / `batch_report`
  按 `per_input[inputs[i].path]` 查表会**静默返回空**——切点候选、强峰、场景色差全变「—」，不报任何错。
  两个脚本都先 dry-run 打印映射，加 `--apply` 才写盘；`--job <slug>` 可只处理一个任务。
* **把变装点推到指定帧只能在 60fps 侧补帧**：`tpad=start=N:start_mode=clone` 必须放在 `fps=60` 之后；
  放在 24fps 侧（`setpts` 之后）时克隆帧 pts=0 与原第 0 帧同 pts，会被 `fps` 滤镜吃掉，补了等于没补。
* 链尾的 `fps=…:start_time=…` 会吞掉结尾 1 帧 → `trim=end_frame=N` 必须写在它**之后**。
* 成片级帧映射核对必须加 `-fps_mode passthrough`（默认 CFR 会在起始空档补帧，核对结果不可信）；
  `-f framemd5` 要加 `-an`，而 `-f md5`（音轨）**不能**加 `-an`。
* **AIGC 会话 30 天过期**：过期后 `GET /api/auth/me` 与 `POST /api/assets/check-hashes` 一律 401，
  本机没有任何凭据可自动重登（env / shell rc / 钥匙串都没有），`upload_assets.py` 会在密码提示处 `EOFError`。
  开工前先用 `python3 "$UP/login.py" --check` 无交互验证；失效就让人交互跑一次 `login.py` 再继续。

## 烧录文字/字幕修复与遮挡（2027-01-02 ROSE 12/13/04 复盘）

用户反馈「文字出现白色背景框 / 有残留没扣干净 / 有阴影残留 / 多出 @cosplay」时，先查 sprite 的 alpha 口径与遮挡范围，
不是编码问题。按下面口径重做：

* **旧版常见错因**：① 只用亮度阈值或时间中值抠字，把文字周围的白色/浅色底和衣服高光一起抠进 sprite，
  贴到别的画面上就是一圈**白色背景框**；② 只删了黑描边，没剔描边外的暗色/彩色辉光阴影 → 字母外圈**暗红阴影残边**；
  ③ 字形判据没要求「白芯必须被深色描边包围」，衣领高光、字腔、残笔混进 alpha；④ 自行叠了原片没有的文字
  （如 `@cosplay`），用户不需要时直接删；⑤ 遮挡矩形比实测灰块大一圈（额外 pad + 大 σ 羽化），白雾面积显眼。
* **干净重抠（v3 口径）**：在贴图显示窗口内取多帧做时间统计重抠 RGBA：
  - 按颜色 + 几何约束分别筛出白填充、描边、彩色芯（白填充必须被描边包围；彩色三角等按连通域）；
  - alpha 按颜色投影反解（白↔描边过渡），外缘加约 2px 抗锯齿过渡带并逐帧反推边界 alpha；
  - 描边外的阴影/辉光、字腔、残色一律透明，不保留「柔边阴影」；
  - 保持原坐标、原字形、原显示窗口；需挪位/缩放（如放进白雾条内）时，先按 alpha 包围盒裁剪，
    再用 premultiplied LANCZOS 等比缩放并居中，四边留 ≥ ~20px；
  - 不需要的图标（⚠ 三角等）按 alpha 连通域面积整块剔除，只留文字。不要新增原片没有的文字/水印。
* **遮挡只盖实测灰块**：先实测灰块核心 rect（`bar_core`），磨砂白雾仅覆盖核心 +2px、外扩 2.5px 羽化；
  先 inpaint 去掉灰条再混周围底色（约 52% 乳白）提亮；不要用 24px pad / σ12 大羽化。
  用户说「文字放进白雾里」时把文字重定位到雾条内（雾条宽度不够就等比缩字），不要靠扩大白雾解决；
  用户说「去掉感叹号」时把对应图标整块剔除（不是只删其中的 `!` 点）。
* **每轮改完必做**：文字 1:1 / 2x（必要时 4x）放大对照原片边缘——无白框、无残边、无阴影、无重影；
  全帧 `all_*.jpg` 目视；后段与对应整片蓝发版逐帧一致性（PSNR）；通过后才 `--upload --replace`，
  回读 `mediaMetadata.audioCodecs` 与 `sha256/sizeBytes` 匹配本地。

## 可选：微信视频号发布文案

用户要求配文时，验收后按 `../wechat-channels-copy/SKILL.md` 逐条查看最终成片，排除对比视频和旧版。生成草稿不依赖 AIGC 上传，不发布到微信。
