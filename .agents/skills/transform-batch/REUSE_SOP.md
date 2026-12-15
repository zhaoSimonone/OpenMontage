# 变装批量剪辑流水线 · 复用作业手册

> 目标：给我一个「成片」目录 → 自动识别素材与剪辑方案 → 输出**一页「剪辑处理方案」表** → 我确认 → 执行 →
> 输出**一页「检查表」**（含成片与对比视频）→ 通过的成片上传 AIGC → 本地目录标 `done-`。
>
> 本手册是 `.agents/skills/transform-batch/SKILL.md` 的操作层补充：SKILL.md 讲规则与脚本契约，这里讲**怎么跑、怎么交、踩过哪些坑**。
> 首次实战：2026-12-05 ~ 12-06，`/Users/macbook/Desktop/AIGC/1205视频/成片`（26 个任务）。

---

## 0. 当前执行方式

先读 SKILL.md 和 [执行约定](references/execution.md)。本页保留历史案例及排错方法。当前模型可在用户授权后调度 Terra，队列与回执串行写入，授权范围内自主继续。上传、额外改名和清理按用户授权执行。

## 1. 环境（每个 bash 调用都是新 shell，export 不跨调用）

```bash
# ffmpeg/ffprobe 7.0 已在 PATH 上（~/.local/bin 软链）；下面两行仍用绝对路径，行为不变
FF=/Users/macbook/.cache/ffmpeg-bin/darwin_arm64/ffmpeg
FP=/Users/macbook/.cache/ffmpeg-bin/darwin_arm64/ffprobe
VPY=/Users/macbook/Desktop/dev/code/palmier-pro/.venv-lama/bin/python   # numpy/scipy/opencv/PIL 齐备
S=/Users/macbook/Desktop/dev/code/OpenMontage/.agents/skills/transform-batch/scripts
ROOT="<用户的成片目录>"          # 换成新目录即可，脚本全部以 --root 为入口
UP=/Users/macbook/Desktop/dev/code/aigc-workbench/skills/aigc-asset-upload/scripts
ORG=/Users/macbook/Desktop/dev/code/aigc-workbench/skills/aigc-asset-organize/scripts
```

调用 batch_* 脚本时带上 `OM_FFMPEG=$FF OM_FFPROBE=$FP`。AIGC 脚本**不要**设 `AIGC_SHELF_URL/EMAIL/PASSWORD`，
会话文件默认解析 `~/.config/aigc-workbench/aigc-shelf-session.json`（不是 `~/.config/aigc-shelf-session.json`）。
未授权不得清理。

> **AIGC 会话 30 天 TTL**：过期后所有接口 401，本机没有任何凭据能自动重登（`upload_assets.py` 会在密码提示处
> `EOFError`）。每批开工前先跑 `python3 "$UP/login.py" --check`；失效就让人交互跑一次 `login.py`。
> 上传脚本只用标准库传输，所以 `$VPY`（无 requests）和 `python3` 都能跑。

> 以上都是**本机**（macOS / 用户 macbook）的路径。换机器或换用户时要重新解析四处：ffmpeg 二进制目录、`$VPY` 解释器、
> 流水线脚本目录 `$S`、回收站工具 `mavis-trash`。脚本本身不硬编码任何成片目录，全部以 `--root` 为入口（已核对 9 个脚本的参数）。

---

## 2. 九段流程（每段的产出与闸门）

| # | 阶段 | 命令 / 动作 | 产出 | 谁做 / 闸门 |
|---|---|---|---|---|
| 1 | scan 建队列 | `$VPY $S/batch_scan.py --root "$ROOT"` | `_batch/<slug>/job.json`、`queue.md/json` | 脚本；`done-` 目录自动跳过（`--include-done` 才扫） |
| 2 | analyze 全量分析 | `$VPY $S/batch_analyze.py --root "$ROOT"` | `job.json.analysis` + `qa/*_dense.jpg`、`qa/*_full_f*.png` | 脚本（无副作用） |
| 3 | plan 出剪辑计划 | 看 `qa/` 图 → 写 `_batch/plans/<slug>.json` → `batch_plan.py --root "$ROOT" --check --job <slug>` → 去掉 `--check` 合并 | `plans/<slug>.json`、`_batch/plan.md`、`job.json.plan/spec` | 主会话；校验失败就改计划，别改脚本 |
| 4 | **一页方案表** | 在回复正文里输出（见 §3.1） | 给人看的表 | 主会话 → 按用户批准范围执行 |
| 5 | approve 写回 | `batch_board.apply_decisions(root, {job: {"approve": True, "notes": ..., "answers": {...}}})` + `write_board(root, serve=True)` | `spec.approved=true`、审批台刷新 | **主会话代执行，人已授权**；`open_questions` 必须逐题作答、`blocked_on` 必须为空 |
| 6 | render 执行 | `$VPY $S/batch_render.py --root "$ROOT" --job <slug>`（先 `--dry-run`） | `chain/`、`out/`、`logs/`、工作区候选片和对比视频 | 执行模型；`spec.approved !== true` 一律拒绝执行 |
| 7 | 验收、交付 | batch_review.py → 全帧目视 → batch_deliver.py | 两个文件和检查表 | 任一失败则 hold |
| 8 | 可选上传 | batch_shelf.py | 回读记录 | 先获上传授权 |
| 9 | 标 done- | batch_mark_done.py --job "$JOB" --apply | 同步路径与刷新进度 | 只处理已验证回执 |

审批台：`$VPY $S/batch_board.py --root "$ROOT" --serve --port 8765`；成片总览页：`$VPY $S/batch_gallery.py --root "$ROOT"`
（默认隐藏 `done-`，`--show-done` 显示全部，`--exclude <job_id>` 临时排除）。
`batch_review.py --root "$ROOT"` 会另写 `_batch/review.md`（含 `done-` 候选）与 `qa/review_card.jpg`。

**通过 / 不通过的闸门（不能跳）**

- 检查表结论＝**通过** → 才允许上传；上传后**回读一致** → 才允许标 `done-`。
- 结论＝**不通过** → **不上传、不标 `done-`、任务留在总览页**；把要改的计划项写进检查表，回到第 3 段改计划后重跑。
- 渲染出现 `[hold]`（任一步失败）或交付被跳过 → 同样按不通过处理。
- 上传失败或回读不一致 → 不标 `done-`，把错误原文带回，先查清再决定是否重传。

---

## 3. 两页交付物的固定格式

两页都**必须写在回复正文里**——用户明确说过「问卷卡片我看不到」，只放在审批台/问卷里的内容等于没交付。

### 3.1 剪辑处理方案（一页表，渲染前给）

| 任务 | 类型 | 做法 | 交付物 | 风险 | 需你拍板 |
|---|---|---|---|---|---|

- 「做法」一行里必须写清：**底板/前段来源文件、切点帧号、帧映射公式、贴图怎么处理、音轨来源、输出规格（分辨率/帧率/帧数）**。
- 「交付物」写清成片与对比视频的**完整文件名**（默认 `<原片名>_剪辑成片.mp4` 与 `对比_原视频_vs_成片_剪辑成片.mp4`）。
- 「需你拍板」只放真正定不了的事，每题 2–4 个具体选项 + 推荐项 + 一句话依据；同类问题全目录重复时改 `_batch/policy.json`，不要每题问一遍。
- 表下面附：计划已校验通过、尚未渲染、素材文件夹未被改动。

### 3.2 检查表（一页表，渲染后给）

| 任务 | 成片 | 对比视频 | 规格 | 音轨 | 帧映射/拼接点 | 解码 | 目视 | 结论 |
|---|---|---|---|---|---|---|---|---|

- 「成片」「对比视频」两列给**当前有效路径**（文件夹改过名后旧路径失效，必须重新给）。
- 「规格」：帧数 / r_frame_rate 与 avg_frame_rate / 分辨率 / 起始偏移 / 时长，逐项与基准（原片）比。
- 「音轨」：解码 MD5 是否与基准一致（拼接类必须一致；换声类只要求存在且非静音）。
- 「帧映射/拼接点」：类型 3 给映射公式与偏差帧数；类型 1/2 给切点帧号与切点前后逐帧核对结果。
- 「目视」：抽帧拼成一张图一次看完（`ffmpeg select` + PIL 横向拼），看身份泄漏、贴图稳定性、拉伸变形、开头是否蓝发。
- 「结论」：通过 / 不通过 + 原因；不通过就写清要改计划里的哪一项。
- 交付文件用 `<deliver-assets><media .../></deliver-assets>` 给出，路径必须是当前有效路径。

---

## 4. 硬规则（不可协商）

1. 纯剪辑：不生成、不重绘、不补帧、不变速；帧率差只用**帧复制**（输出帧 k ← 源帧 `start + floor(k × fps_src / fps_out)`）。
2. 帧边界只用**解码帧号**；禁止 `-ss` 猜切点、禁止 `-t` 当帧边界、禁止 `-c copy` 切视频。
3. 音轨以基准为准：`-c:a copy`，禁止 `-shortest`，禁止用画面时长截音轨；验收比解码后 MD5。
4. 成片**只编码一次**；合成源必须是源文件直解的 rawvideo / 无损 PNG，**分析帧（JPG/缩略）绝不能当合成源**。
5. 不覆盖任何已有文件；交付同名只 warn 不覆盖，要替换必须先把旧文件移入回收站。
6. `spec.approved !== true` 一律不执行；`spec` 只能由「计划 + 页面批准」产生，agent 不得直接把 `approved` 写成 true。
7. 禁止静默取舍：素材不够、场景不一致、穿插剪辑、身份可能泄漏、贴图装不下 → 进 `open_questions` 或 `risks`，授权内自行处理并记录依据。
8. 上传并回读通过后按既有授权标记 done-，不动其他目录。
9. 贴图 ROI 必须**实测**（时间中值 + 暗像素∪纯白像素包围盒），不要目测估；ROI 宽高必须**偶数**（奇数会让 ffmpeg `crop` 静默丢帧）。
10. 贴图层参数先在 `chain_try/` 试跑并目视验证图版，通过再进正式 `chain/`（历史实测有 4 个标题贴坏且 rc=0、照样交付）。

---

## 5. 本次沉淀的坑（症状 → 根因 → 修法）

**计划与流程**

1. 渲染整链失败，`prep` 步骤「已完成」被跳过 → `batch_render.py` 的 `step_done()` **先于**「产物已存在」判断，`job.steps` 里同名 id 且 `status=done` 就会跳过。
   修法：复用旧链时给步骤**换新 id**（本次 `prep` → `prep_a2`），并追加一条决策记录后重新校验/合并/批准。
2. 交付的对比视频其实是旧版本 → 同上，`compare` 步骤 id 撞名被跳过。修法：换 id，或用 `batch_compare.py` 单独重生成。
3. `plan.final_output` 为空 → `batch_render` 把验收 JSON 当成片。**每个计划都要写 `final_output`**（类型 3 一般是 `chain/final_restore.mp4`）。
4. `blocked_on` 与 `steps` 必须同时改：清掉 `blocked_on` 却不补 `steps`，`batch_plan.py:110` 直接报错。
5. `batch_plan.py` 旧版不带 --job 会重置整批批准，新版拒绝该操作 → 一律带 `--job`。
6. 文件夹改名后，旧路径会随「重新合并计划」回来；`batch_gallery` 按 `spec.deliver_to_source` 取文件，路径不同步就报「文件缺失」。
   修法：改完名同步路径（见 §6 的全量同步脚本），并注意 `folder_name` 保持原名、只换路径。

**帧率与时间戳（60fps / 29.75fps 基准最易踩）**

7. **帧映射不要照抄任何一种写法，必须实测。** `fps` 滤镜的取帧规则是 输出帧 k ← 输入帧 `floor(k × F_in / F_out)`，但 `round` 参数会改变边界帧：
   - 24→60、基准 `start_time=0`（乐佩）：`round=near`（默认）720/720 零偏差；`round=down` 偏 144 帧。
   - 24→29.75（119/4）、基准 `start_time=0.099987`（omu）：用的是 `fps=119/4:round=up`。
   做法：在 `chain_try/` 里对滤镜链跑 `framemd5`，与源帧逐帧比对，确认与理论映射零偏差后再定稿。
8. **输出时间戳同样要实测**，五项一起看：帧数 / `avg_frame_rate` / 时长 / `start_time` / 解码告警。
   - 只写 `setpts=N/OFPS/TB` → 末帧没有时长，成片 `avg_frame_rate` 变成 `43200/719`、时长少一帧，重编码还会报「non monotonically increasing dts」。
   - 链尾补 `fps=…:start_time=0` 能修好帧率与告警，但**映射会偏几帧**（乐佩实测偏 4 帧）。
   - 乐佩（基准 start=0）最终用**输出侧 `-r 60 -fps_mode cfr`**：720 帧、`60/1`、12.000000s、start 0、零告警、映射零偏差。
   - omu（基准 start=0.099987，不是整帧）用的是链尾 `setpts=ceil(PTS+0.099987/TB),fps=119/4:start_time=0.099987`。
   **`-r … -fps_mode cfr` 只在基准 `start_time=0` 时验证过；基准带起始偏移时不要直接套用，按上面五项实测。**
9. 起始偏移不是整帧时（如 29.75fps 的 0.099987），模板的 `setpts=PTS+offset/TB` 会被截断、尾部 `fps` 吃掉最后一帧 → 改 `setpts=ceil(PTS+offset/TB)`。
10. `overlay` 不加 `shortest=1` 时，主输入 245 帧 + 贴图输入 371 帧会被撑成 372 帧。
11. `-loop 1` 精灵不 `trim` → overlay framesync 永不收敛；overlay 后省掉 `setpts=N/OFPS/TB` → 最后一帧被末尾 `fps` 吃掉。
12. LaMa 脚本输出会回落 25fps 并丢帧 → 先做 25fps 时基、帧数不变的工作副本再喂给它。
13. 对比视频的 `avg_frame_rate` 与 `r_frame_rate` 不一致、时长少一帧，是 `batch_compare.py` 输出的**固有特征**（老任务的对比视频同样如此），不是新缺陷，别当 FAIL。

**AIGC 上传**

14. `parentAssetIds` **只能走 CLI `--parent-asset-id`**，写进 manifest 无效。
15. 元数据校验（`shelf_client.validate_metadata`）：标题 1–32 字（按 `len(name.strip())`）、禁含 `·` 和 `.`；标签 3–5 个、互异、不含空格和逗号；IP 片标签必须含**作品名 + 角色名**。
    库内已有超长标题时改不动（本次父条目 34 字），只能去掉一个词并把该词保留在标签里——**必须向用户说明**。
16. 服务端会把 `tags` 数组排序后返回，集合相同即一致，**不要为顺序做写回**。
17. 上传前先查重：脚本内置 `POST /api/assets/check-hashes`（SHA-256）；再对**库内同角色近似素材做感知比对**（缩到 64×64 灰度算 MAD，`<3` 视为同一画面）。
    本次实测：库里「换发版」其实就是我们**没选**的那条生成素材（字节数相同），靠 MAD 比对才确认成片不是重复。
18. `GET /api/assets?q=关键词` 的中文必须 `urlencode`，否则 `UnicodeEncodeError`；单条回读用 `get_asset(id)`，响应在 `payload["asset"]`。
19. 库内元数据改写走 `organize_assets.py apply --plan`（每项 `{"id","before","after","reason"}`；`before` 必须包含 `after` 的所有键且与当前值一致，否则判漂移拒绝）；**先不带 `--confirm` 预览，再 `--confirm`，然后回读**。
20. 所有平台请求串行；只上传用户明确指定的文件（同目录的 `对比_*.mp4` 不上传）。

**协作与清理**

21. 问卷卡片用户看不到 → 每个问题都要在回复正文里用文字讲清（选项 + 推荐 + 依据），再配合卡片。
22. 清理前先查引用：把 `job.json` / 计划里出现的路径按 JSON 路径分类，**执行链（`steps`/`spec.steps`/`outputs`/`final`）里的引用不能删**，只在 `decisions`/`risks`/`notes` 文字里的可以删（本次 99 处全在文字里）。
23. 报告里不输出带签名的 `thumbUrl` 等字段；不声称「质量已验证」——子代理只负责执行与取证，结论由主会话复核。
24. 素材被外部批量改名（文件名被清洗）再标 `done-` 之后，记录里有**两类**路径要同步：值（`folder` /
    `inputs` / `plan` / `spec` / `delivered` + `plans/*.json`）和**键**（`analysis.per_input` /
    `clip_ranges` / `audio.fingerprint_corr`）。用 `batch_sync_paths.py` → `batch_rekey_analysis.py`
    （**顺序不能反**，后者靠 `inputs[].path` 配对）。漏掉键的后果是看板/报告按 `per_input[inputs[i].path]`
    查表**静默取空**，切点候选/强峰/场景色差全变「—」，不报任何错。
25. 同步脚本自身的两个坑：顶层 `folder` 是纯字符串，只遍历 dict/list 的实现会漏掉它；
    `--root` 被 `resolve()` 之后（如 `/tmp` → `/private/tmp`）记录里的「原样」路径匹配不上根目录，
    必须「原样 + 解析后」两套基准都认。两个脚本都是「有未解析就整任务不写盘 + 退出码 1」。
26. 把变装点推到指定帧只能在 **60fps 侧**补帧（`tpad=start=N:start_mode=clone` 放在 `fps=60` 之后）；
    24fps 侧补帧无效（克隆帧 pts=0 与原第 0 帧同 pts，被 `fps` 滤镜吃掉）。链尾
    `fps=…:start_time=…` 会吞掉结尾 1 帧，`trim=end_frame=N` 必须放在它之后。
27. 成片级帧映射核对必须加 `-fps_mode passthrough`（默认 CFR 会在起始空档补帧）；
    `-f framemd5` 要加 `-an`，`-f md5`（音轨）**不能**加 `-an`。

---

## 6. 命令速查

```bash
# 扫描 / 分析（--job 可只处理指定任务，可重复）
$VPY $S/batch_scan.py --root "$ROOT"
$VPY $S/batch_analyze.py --root "$ROOT"
$VPY $S/batch_preflight.py --root "$ROOT"

# 只校验 / 合并计划（务必带 --job）
OM_FFMPEG=$FF OM_FFPROBE=$FP $VPY "$S/batch_plan.py" --root "$ROOT" --check --job "<job_id>"
OM_FFMPEG=$FF OM_FFPROBE=$FP $VPY "$S/batch_plan.py" --root "$ROOT" --job "<job_id>"

# 记录批准 + 刷新审批台（answers 必须逐题作答）
OM_FFMPEG=$FF OM_FFPROBE=$FP $VPY - "$ROOT" <<'PY'
import sys; from pathlib import Path
sys.path.insert(0, "/Users/macbook/Desktop/dev/code/OpenMontage/.agents/skills/transform-batch/scripts")
import batch_board
root = Path(sys.argv[1]).resolve()
n, skipped = batch_board.apply_decisions(root, {"<job_id>": {"approve": True, "notes": "...", "answers": {}}})
print(batch_board.write_board(root, serve=True))
PY

# 渲染（不要加 --force；产物都是新文件名时不会被跳过）
OM_FFMPEG=$FF OM_FFPROBE=$FP $VPY "$S/batch_render.py" --root "$ROOT" --job "<job_id>" --dry-run
OM_FFMPEG=$FF OM_FFPROBE=$FP $VPY "$S/batch_render.py" --root "$ROOT" --job "<job_id>"

# 重新生成左右对比视频（base 决定帧数/音轨；成片更短或音轨重定时时用 --pair-to final）
OM_FFMPEG=$FF OM_FFPROBE=$FP $VPY "$S/batch_compare.py" --base "<原片>" --final "<成片>" --out "<对比.mp4>"

$VPY "$S/batch_review.py" --root "$ROOT" --job "$JOB"
# 目视合格且授权交付后
$VPY "$S/batch_deliver.py" --root "$ROOT" --job "$JOB" --visual-pass --visual-sha256 "$REVIEW_SHA" --notes "$VISUAL_NOTES"
$VPY "$S/batch_progress.py" --root "$ROOT"
```

上传和回读见 [单条上架](references/shelf.md)。完成后仅对通过回读的任务运行 batch_mark_done.py 并刷新进度。未授权不得外发。
