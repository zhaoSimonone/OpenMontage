# 变装批量剪辑流水线 · 复用作业手册

> 目标：给我一个「成片」目录 → 自动识别素材与剪辑方案 → 输出**一页「剪辑处理方案」表** → 我确认 → 执行 →
> 输出**一页「检查表」**（含成片与对比视频）→ 通过的成片上传 AIGC → 本地目录标 `done-`。
>
> 本手册是 `.agents/skills/transform-batch/SKILL.md` 的操作层补充：SKILL.md 讲规则与脚本契约，这里讲**怎么跑、怎么交、踩过哪些坑**。
> 首次实战：2026-12-05 ~ 12-06，`/Users/macbook/Desktop/AIGC/1205视频/成片`（26 个任务）。

---

## 0. 模型分工（省钱的关键，别搞反）

| 阶段 | 模型 | 说明 |
|---|---|---|
| 扫描后判读、出计划、看图定切点/贴图、质检、下结论 | `minimax/MiniMax-M4`（父代理） | 需要看图 + 多种约束同时成立，判错代价高 |
| 跑 `batch_render.py` / `batch_compare.py`、看日志、续跑、上传 AIGC | `minimax/MiniMax-M3.1-Flash` 子代理 | 纯脚本调度 + 取证。**必须显式给 `effort: "default"`** |
| 方案确认、标 `done-` 授权、库内元数据改写 | 人 | 硬闸门，见 §7 |

子代理的硬约束（写进 prompt）：只跑脚本、只读日志、把原文带回；**不得改计划、不得批准/驳回、不得重命名文件夹、不得删除文件、不得碰其他任务**；
发现计划有问题就停下报告。不要打印 COS 密钥 / 密码 / 完整 Cookie / 带签名的 URL（`thumbUrl`/`src`/`streamUrl`/`directUrl`）。

---

## 1. 环境（每个 bash 调用都是新 shell，export 不跨调用）

```bash
export PATH="/Users/macbook/.cache/ffmpeg-bin/darwin_arm64:$PATH"   # ffmpeg/ffprobe 7.0，系统 PATH 没有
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
删除文件只能用 `"/Users/macbook/.minimax/bin/mavis-trash" -- <target>`（可恢复）。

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
| 3 | plan 出剪辑计划 | 看 `qa/` 图 → 写 `_batch/plans/<slug>.json` → `batch_plan.py --root "$ROOT" --check --job <slug>` → 去掉 `--check` 合并 | `plans/<slug>.json`、`_batch/plan.md`、`job.json.plan/spec` | **M4**；校验失败就改计划，别改脚本 |
| 4 | **一页方案表** | 在回复正文里输出（见 §3.1） | 给人看的表 | **M4** → **人确认** |
| 5 | approve 写回 | `batch_board.apply_decisions(root, {job: {"approve": True, "notes": ..., "answers": {...}}})` + `write_board(root, serve=True)` | `spec.approved=true`、审批台刷新 | **M4 代执行，人已授权**；`open_questions` 必须逐题作答、`blocked_on` 必须为空 |
| 6 | render 执行 | `$VPY $S/batch_render.py --root "$ROOT" --job <slug>`（先 `--dry-run`） | `chain/`、`out/`、`logs/`、交付到素材文件夹的成片 + 对比视频 | **M3.1-Flash 子代理**；`spec.approved !== true` 一律拒绝执行 |
| 7 | **一页检查表** | 数值复核 + 抽帧目视（见 §3.2） | 给人看的表 | **M4**；不通过就回到 3 改计划 |
| 8 | upload 上传 AIGC | 写 `/tmp/manifest_<x>.json` → `$VPY $UP/upload_assets.py --manifest ... --parent-asset-id <UUID> "<绝对路径>"` → 回读 | 素材 ID | 清单由 **M4** 写，上传由**子代理**跑 |
| 9 | 标 `done-` | `cp -p job.json job.json.bak_before_done` → `mv` → 同步路径 → 刷新总览页 | `done-<slug>/` | **必须人授权**（硬规则禁止自动重命名） |

审批台：`$VPY $S/batch_board.py --root "$ROOT" --serve --port 8765`；成片总览页：`$VPY $S/batch_gallery.py --root "$ROOT"`
（默认隐藏 `done-`，`--show-done` 显示全部，`--exclude <job_id>` 临时排除）。
`batch_review.py --root "$ROOT"` 会另写 `_batch/review.md`（含 `done-` 候选）与 `qa/review_card.jpg`；本次实战没有跑它，验收靠计划自带的 `verify` 步骤 + 人工检查表。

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
7. 禁止静默取舍：素材不够、场景不一致、穿插剪辑、身份可能泄漏、贴图装不下 → 进 `open_questions` 或 `risks`，不替用户选。
8. **绝不自动重命名文件夹**；`done-` 只在 `_batch/review.md` 列候选，等人确认。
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
5. `batch_plan.py` **不带 `--job` 会重置所有已批准任务的批准** → 一律带 `--job`。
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
23. 报告里不输出带签名的 `thumbUrl` 等字段；不声称「质量已验证」——子代理只负责执行与取证，结论由 M4 下。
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
$VPY $S/batch_review.py --root "$ROOT"          # 可选：验收卡 + review.md（含 done- 候选）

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

# 总览页（默认隐藏 done-）
OM_FFMPEG=$FF OM_FFPROBE=$FP $VPY "$S/batch_gallery.py" --root "$ROOT"

# 上传（parentAssetIds 只能走 CLI；manifest 支持 name/tags/folder/characterName/source/sourceUrl）
$VPY "$UP/upload_assets.py" --manifest /tmp/manifest_xx.json --parent-asset-id "<UUID>" "<绝对路径.mp4>"

# 库内元数据修正（先预览再 --confirm）
$VPY "$ORG/organize_assets.py" apply --plan /tmp/organize_xx.json
$VPY "$ORG/organize_assets.py" apply --plan /tmp/organize_xx.json --confirm

# 标 done-（需人授权）：先备份，再改名，再同步路径
cp -p "$ROOT/_batch/<job_id>/job.json" "$ROOT/_batch/<job_id>/job.json.bak_before_done"
mv "$ROOT/<job_id>" "$ROOT/done-<job_id>"
```

**改名后的记录同步**（先 dry-run 看映射，再 `--apply`；两个脚本顺序不能反）：

```bash
$VPY "$S/batch_sync_paths.py" --root "$ROOT" --apply      # 值：folder/inputs/plan/spec/delivered + plans/*.json
$VPY "$S/batch_rekey_analysis.py" --root "$ROOT" --apply  # 键：analysis.per_input / clip_ranges / fingerprint_corr
# 校验：除 job.steps[].cmd 外没有失效绝对路径；per_input 的键集合 == inputs[].path 集合
```

**改名后的路径全量同步**（每个文件先备份；长路径优先替换，避免 `A` 是 `A-B` 前缀时误伤；`folder_name` 不动）：

```bash
$VPY - "$ROOT" <<'PY'
import sys, json, shutil
from pathlib import Path
root = Path(sys.argv[1]).resolve(); b = root / "_batch"
pairs = []
for jd in sorted(p for p in b.iterdir() if p.is_dir() and (p / "job.json").exists()):
    job = json.loads((jd / "job.json").read_text(encoding="utf-8"))
    fn = job.get("folder_name") or job["job_id"]
    if not (root / ("done-" + fn)).exists():          # 只收已经标 done- 的任务
        continue
    old = str(root / fn)
    if old in (jd / "job.json").read_text(encoding="utf-8"):
        pairs.append((old, str(root / ("done-" + fn)), job["job_id"]))
pairs.sort(key=lambda x: -len(x[0]))                  # 长路径优先
changed = 0
for old, new, jid in pairs:
    for t in (b / jid / "job.json", b / "plans" / (jid + ".json")):
        if not t.exists():
            continue
        txt = t.read_text(encoding="utf-8")
        if old not in txt:
            continue
        bak = t.with_name(t.name + ".bak_before_pathsync")
        if not bak.exists():
            shutil.copy2(t, bak)
        t.write_text(txt.replace(old, new), encoding="utf-8")
        changed += txt.count(old)
q = b / "queue.json"
if q.exists():
    qbak = q.with_name("queue.json.bak_before_pathsync")
    if not qbak.exists():
        shutil.copy2(q, qbak)
    qtxt = q.read_text(encoding="utf-8")
    for old, new, _ in pairs:
        qtxt = qtxt.replace(old, new)
    q.write_text(qtxt, encoding="utf-8")
print("同步任务数", len(pairs), "替换处数", changed)
PY
# 之后校验：残留旧路径 0、done-done- 0、JSON 全可解析、
# 抽 1–2 个任务 batch_render --dry-run 不再报「素材文件夹不存在」
```

---

## 7. 不自动化、必须人拍板的事

- **方案确认**（一页方案表）与 **标 `done-`**（含是否全量同步旧路径）。
- 切点 C、贴图盘点、身份泄漏、取用区间、冲突取舍：agent 给依据 + 选项，人定。
- 库内元数据改写：除用户明确指定的写法外不改；改完必须回读并如实汇报。
- 清理体积（`chain_try/`、旧备份）：先查引用再删，且只用 `mavis-trash`。

---

## 8. 一页自检清单（每次跑完对照）

- [ ] 方案表与检查表都写在回复正文里，路径是当前有效路径
- [ ] 每个计划都有 `final_output`；`blocked_on` 为空；`open_questions` 已逐题作答
- [ ] 步骤 id 没有沿用旧链的同名 id
- [ ] 成片帧数/帧率/分辨率/起始偏移与基准一致；音轨 MD5 一致；解码零告警
- [ ] 帧映射在**交付文件**上复测过（不是只在滤镜链上测）
- [ ] 目视看过抽帧拼图（身份泄漏、贴图、变形、开头是否蓝发）
- [ ] **不通过的任务没有上传、没有标 `done-`，仍留在总览页**
- [ ] 上传前查重 + 库内近似素材感知比对；上传后回读 name/folder/tags 集合/characterName/parentAssetIds
- [ ] 标 `done-` 有用户授权、有 `job.json.bak_before_done`、路径已同步、总览页已刷新且 0 条「文件缺失」
