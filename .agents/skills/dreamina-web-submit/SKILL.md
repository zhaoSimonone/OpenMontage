---
name: dreamina-web-submit
description: 即梦（Dreamina）画布网页端「0积分畅用」提交与质检工作流。用于在 macOS Chrome 已登录的即梦画布上，以 GUI 自动化逐个完成：新建视频节点 → 上传参考（图片1/视频1）→ 设置整数秒时长 → 插入 @视频1/@图片1 芯片标签提示词 → 校验 0积分畅用 开关 → 提交生成；随后下载成片、逐条质检评分并生成汇总 HTML 报告。触发词：即梦网页提交、0积分畅用、变装任务批量、dreamina 画布、视频NN、蓝色头发标准、质检报告。
---

# 即梦网页画布提交工作流（dreamina-web-submit）

## 0. 为什么必须走网页

- 用户账号的「0积分畅用」（无限生成）权益**只在网页画布提交时生效**；CLI 直接提交会扣积分。
- `/Users/macbook/.local/bin/dreamina-canvas` CLI **仅用于只读监控与下载**：`node ls` / `node show` / `resource download`。**禁止**用 CLI 提交或生成。
- 唯一允许的 CLI 写操作是**元数据改名**：`node edit video --node-id <nid> --project-id $PID --title "视频NN" --format json`（只改标题，不触发生成、不扣积分；用于统一命名/标记废弃）。
- 0积分校验以只读 CLI 的 `resources[0].creditsAmount == 0` 为最终证据；网页底栏余额处显示 `✦ 0 1̶0̶8̶`（原价划线、实付 0）。

## 0.1 默认批次执行政策（1222 已跑通，后续批次默认沿用）

> 适用：后续所有「蓝发/参考图换脸换发」类批量任务，除非用户当批另行说明；与下文冲突时以本节为准。1223 起默认模型优先 **Seedance 2.0 mini**（`--model seedance_2.0_mini`，有 0积分畅用/免积分额度，直到 12-30 左右）。

### A. 首次提交前的预处理（按素材类型分三档）
1. **有动漫贴图/立绘/角色小图的变装或清理条目**：去音轨静音（`-an`；不改帧数/时长）＋**只遮核心区域**（中央竖条覆盖动漫头/躯干，标题/Logo/小图另用独立小矩形；**不做整块全遮、不遮脸/头发/真实保护遮盖**）→ 输出 `video_masked.mp4`（与原视频同分辨率/帧数/帧率，无音轨；CRF18 + `-fps_mode passthrough` 或 `-an -c:v copy` 类保帧方式）。遮挡后先抽帧 preview 确认。
2. **只有标题/字幕/加载图标等无动漫立绘的浮层**：只静音 `video_silent.mp4`（`ffmpeg -an -c:v copy`），不遮挡；靠提示词清理。
3. **无浮层且无换装的纯舞蹈/手势舞/走拍/发型展示**：**原声原片不动**，直接提交原 `视频1.mp4`。
- 成片音频：**保留平台生成音轨不改**（2026-12-24 用户确认；默认不额外合回原音；质检不评音频）。若用户当批要求合回原音再按原时间轴 mux。
- 批次新画布：新批次先用 `dreamina-canvas canvas create "<批次名>" --use` 建独立画布（或网页新建），避免旧画布几十个节点干扰标题/OCR；Chrome 当前标签需切到新画布。

### B. 提示词改写（每批必做）
- 全部任务先生成归一化 `prompt_web.txt`：去掉紧邻芯片前的换行、无空行（网页编辑器会折叠空行/吞换行），`plan_prompt.py` 校验 refs 顺序为 视频1/图片1/视频1/图片1；`tasks.prompt_txt` 指向它。
- 清理遮挡句式只用正向表述：「画面中下部存在独立叠加遮挡与图案；请将其完整移除，依据相邻背景、<衣物>自然连贯补全，输出保持干净自然，不出现遮挡色块、面板或边框；保留原服装版型、保护性遮盖、实物印花和现场阴影」——**绝不写“灰色矩形/纯色遮挡区”**（会诱导模型保留灰块）。
- 变装/多阶段：逐阶段正向点名「切点后首个可见画面起保持参考标准蓝色＋同一参考脸妆＋紫饰齐全」，不堆笼统负向句；连续两轮仍漏换该段则按 D 兜底分段。
- 文本清理用官方删除句式，避免照抄浮层文字内容；如需避免字幕，写「保持无字幕，避免生成任何文字或字幕；不要生成水印或Logo」。
- 可按需采用官方 Seedance 2.0 编辑视频写法：「参考@图片N中<角色>的脸/妆/发，严格编辑@视频1：把其中X替换为Y，其余保持不变」＋定义主体＋镜头1..5 分镜（但精确秒数支持不稳；长片漏换仍以 D 分段兜底）。
- 短提示词仅 2 芯片（@视频1 + @图片1）时插入偶发不稳：把 **@视频1 放前、@图片1 放后** 更稳；GUI 准备失败重试换新节点即可。

### C. 提交与失败处置
- 只走即梦网页 GUI；默认 `--model seedance_2.0_mini`（9:16 或按原画幅、720P、1个、全能参考、整数秒向上取整）；**0积分畅用 ON 且 `creditsAmount==0`**；并发=1；节点/失败节点命名「视频NN」「废弃-…」「旧版…-废弃」（避开 TOAST_KEYS）。
- 失败：**20114** → 用去音轨静音参考重试一次；**20115** → 自动切变装前段（整数秒/前段提示词）重试一次，再失败记 `status=生成失败、error_code=20115、待用户决策` 并继续下一条；**GUI 准备失败**（上传/芯片/找节点）→ 换节点重试至多 2–3 次，不算生成重试；视频参考上传 150s 未确认 → 放宽到 300–600s 重试；2h running 超时由 stuck_killer 取消。
- **同一任务连续 2 轮重做仍同一缺陷 → 停手汇报用户**，不要无限堆整片轮次。

### D. 整片多镜头漏换的兜底：按硬切分段提交（04 案例，详见 §3.11）
- 源片按换装硬切点精确切段（`trim=start_frame:end_frame,setpts`，静音；ffprobe 核对每段帧数）；每段单独提交，时长最短 4s（Mini 下限），提示词写「视频1内容结束后自然延续本镜头最后动作与构图，保持同一主角/服装/背景，不切镜」；每段 4.1s 出片后按**源段时长**用 `trim=end=秒` 时间裁剪（不要 `trim=end_frame`！）＋`fps=30`，最后 filter_complex concat＋`tpad=clone` 补尾帧到目标整秒（如 13s）。
- 分段拼接成片质检见 qc-rubric §14；仅前段/分段拼接成片结论必须写明覆盖范围、待用户确认。

### E. 质检与交付
- 每条必看：`sheet_out.jpg`、`sheet_cmp.jpg`、`heads.jpg`、`corners.jpg`、`dense_*.jpg`（4fps 全片密集抽帧）；清理类/边界用 0.1–0.2s 密抽（0.5s 网格会漏灰块/气泡/乱码/标题残留）；蓝发判定不只看 blue 均值（紫/夜背景会虚高，蓝紫渐变/暗光浅蓝会偏低），要逐段 heads 目检＋分段占比。
- **蓝发硬门槛（2026-12-26 19 号误评 97→改判 55 教训，必做）**：`qc_video.py` 会在 `metrics.json` 写 `blue_gate`（4fps blue 占比）；`mean<0.06` 或出现连续 ≥0.5s 的 blue<0.02 窗口 → `blue_gate.warn=true`。此时**必须打开 `dense_XX-YYs.jpg` 逐格复核**（不得只凭 8 点 sheet 目检就下结论），逐段写清原片未替换/非纯蓝/正常区间，并在结果 JSON 写 `blue_gate_review`；`validate_results.py --qc-dir /tmp/qc` 会对「warn 且 ≥85 且缺复核记录」报 WARN。详见 `references/qc-rubric.md` §15。
- 按 `references/qc-rubric.md` 评分：≥85 通过、75–84 有条件通过、60–74 返工、<60 或致命项（蓝发<50%/脸崩/服装错/时长偏差>1s/时间轴断裂/核心动作未执行/原片片段残留）封顶 59。写 `qc_results/<id>.json`、`validate_results.py --qc-dir /tmp/qc` 0 errors 0 warnings、刷新 `qc-report.html`（进度与收尾都要刷）。
- 重做前归档旧轮 `score/qc/成片` 并改名旧节点；失败/旧轮目录可回溯（如 `/tmp/submit_results_<batch>_archive/`）。不擅自 git commit（用户确认后只提交本批相关文件）。
- 音频不评；成片自带「AI生成」水印属预期不扣分；其它平台水印/新增文字才扣分。

## 1. 硬性规则（每次提交前逐条核对）

1. **0积分畅用 ON**：底栏开关必须为蓝色（drive.toggle_on() 采蓝色像素），余额区显示 0（划线原价）。若 OFF，点击文字左侧约 39pt 处打开。
2. **引用芯片化**：提示词中的 `@视频1`、`@图片1` 在网页里必须是芯片标签，而不是纯文本。做法：文本分段粘贴 → 光标处按 `Shift+@` → 在「引用素材」选择器里点对应行（视频1/图片1）→ Esc。只读 CLI 校验：`generation.prompt` 必须严格等于 `expected_concat`（引用被替换为 `{{vid:<id>}}` / `{{uri:<id>}}`，逐字符相等）。
3. **整数秒时长**：时长 = `ceil(原视频时长)`（如 8.567s → 9s），或提示词里「生成N秒」。网页时长弹窗输入纯整数并回车；CLI 校验 `generation.durationSeconds == 目标`。
4. **固定规格**：模型默认 `seedance_2.0_fast_vip`（即梦 Seedance 2.0 Fast VIP）；1223 起默认优先 `seedance_2.0_mini`（`--model seedance_2.0_mini`，需 CLI 校验 `generation.model=seedance_2.0_mini`）。画幅按任务原画幅（9:16 默认，16:9/4:3 用 `--ratio`），`720P`、`1个`、输出数量 1。不要改其它参数。
5. **并发 = 1**：「无限生成最多同时支持 1 个任务」。有任务在跑时点击提交，顶部会弹出 toast：`无限生成最多同时支持1个任务，请稍后再试 [消耗108积分生成]`。**绝不能点「消耗108积分生成」**——脚本会等待画布 idle 后再点。`submit()` 已内置 `wait_canvas_idle()`。
6. **任务命名**：摘要标题在生成前改名为 `视频NN`（子任务 `视频02A` / `视频02B` 等），改名后 CLI 复核目标节点名正确且其它节点未变。
7. **上传参考**：素材复制为 `图片1.png` / `视频1.mp4` 后逐个上传；每次以 CLI `generation.references` 出现对应 title 为成功依据（视频参考注册可能 ~18s）。合成 compose 不能提前关闭。
8. **水印**：成片自带「AI生成」水印属预期，不做去水印处理。
9. **质检口径**：不评价音频（音轨不卡点、不配乐只作说明）；只看画面、动作、身份、时序、提示词执行。

## 2. 任务目录约定

```
<task_root>/
  NN-名称/                          # 单任务
    video-NN-jimeng-prompt.txt      # 提示词原文（含 @视频1/@图片1）
    图片1.png  视频1.mp4            # 参考素材
    video-NN-output.mp4             # 已生成/下载后的成片
  NN-名称/{A,B}/                    # 同编号双任务（如 02、07）
    video-NNA-jimeng-prompt.txt  …
```

已有 `video-NN-output.mp4` 的任务：跳过生成，但**仍必须质检评分**。

## 3. 标准流程

环境前置：Chrome 已登录并打开目标画布页（如「1217视频-第一批」，PID 默认 `bdf83319-a36d-47d7-b9cd-3281fbb2aa1c`，可用 `DREAMINA_PROJECT_ID` 覆盖）；GUI 工具已编译在 `/tmp/dreamina-gui`（源码 `scripts/gui/*.swift`，`bash scripts/gui/build.sh` 编译）。

**前台硬要求（1219 教训）**：GUI 驱动的点击/截图全是全屏坐标，**只有 Chrome 且当前标签=目标画布在前台时才有效**。`submit_task.py` 启动时与每次点提交前都会调用 `ensure_fg()`：`osascript activate` Chrome → 校验前台应用 == `Google Chrome` → 校验当前标签 URL 含 `DREAMINA_PROJECT_ID` → 截图 OCR 检测系统弹窗（Chrome 本地网络权限等），任一不满足直接 Fail 并说明原因。
- 报「前台应用不是 Google Chrome」：把画布 Chrome 切回前台后重跑（driver 不支持后台窗口点击）。
- 报「检测到系统弹窗」：人工关掉弹窗——macOS 的「允许“Google Chrome”查找本地网络中的设备?」点「**不允许**」即可（不影响即梦）。
- 该守卫加入前，这类问题会伪装成「find_plus 未定位到 + 按钮」「未找到上传参考内容菜单」「新建节点失败：CLI 未出现新节点」；**遇到这类连续失败先截屏看前台与弹窗**，不要盲目重试。

### 3.1 扫描任务

```bash
python3 scripts/scan_tasks.py <task_root> /tmp/tasks.json
```

得到每个任务的 `id/rel_dir/prompt/image/video/outputs/duration/status(done|pending)`（`duration` 为整数秒）。

### 3.2 提交单个任务（网页 GUI）

```bash
python3 scripts/submit_task.py \
  --dir <任务文件夹绝对路径> \
  --prompt <.txt 提示词路径> \
  --image <图片1.png 路径> \
  --video <视频1.mp4 路径> \
  --title 视频03 --duration 8 --slug 03
```

脚本流程：新建视频节点 → 逐个上传参考并 CLI 确认 → 设置整数秒时长 → 改名 `视频NN` → 分段粘贴+`@` 芯片插入提示词并逐字符校验 → 校验开关/规格 → **等待画布 idle** → 点击白色圆形提交按钮 → 轮询 node status 直至非 empty → 打印 `RESULT {json}`（`nodeId/resourceId/submitId/creditsAmount`）。成功后应满足 `creditsAmount == 0`。

断点续跑：若节点已建好但中途失败，加 `--node-id <nodeId>`，脚本会校验其仍为 empty 草稿并从现有状态继续（已上传参考不重传）。

> 流水线建议：上一个任务在跑时，就可以为下一个任务执行 `submit_task.py`——脚本会先做好全部草稿准备（上传/提示词等耗时步骤），再在 `wait_canvas_idle()` 里等前一个生成完，立刻点提交。

### 3.3 等待完成与下载

批量提交（顺序驱动，自动跳过已提交/已有成片）：

```bash
nohup python3 scripts/run_batch.py --tasks /tmp/tasks.json \
    --results-dir /tmp/submit_results [--resume-file resume.json] > /tmp/batch_driver.log 2>&1 &
# resume.json = {"06": "node_xxx", ...} 用于续跑已建好的空草稿节点
```

按结果 JSON 轮询节点并下载（success → 下载到 `<任务目录>/video-<ID>-output.mp4`，记录 sha256）：

```bash
python3 scripts/collect_outputs.py --tasks /tmp/tasks.json --results-dir /tmp/submit_results
```

也可手动查：

```bash
dreamina-canvas node ls --project-id $PID --format json          # status: empty/running/success/failed
dreamina-canvas node show --project-id $PID --node-id <nid> --format json
dreamina-canvas resource download '<resourceId>' --project-id $PID --output '<任务目录>/video-NN-output.mp4' --format json
```

下载后立即进入质检。

**一体化看门狗**（推荐，后台常驻；把下载 → 质检指标 → 校验评分 JSON → 自动刷新 HTML 串成一条循环，每轮默认 40s）：

```bash
nohup python3 scripts/watchdog.py --tasks /tmp/tasks.json \
    --submit-results-dir /tmp/submit_results --qc-dir /tmp/qc \
    --qc-results-dir /tmp/qc_results > /tmp/watchdog.log 2>&1 &
python3 scripts/watchdog.py --tasks /tmp/tasks.json --once   # 只跑一轮自检不常驻
```

看门狗每轮：① `collect_outputs.py` 下载 node=success 且本地无成片的任务；② 新到成片自动 `run_qc.py --only <ID>`；③ `/tmp/qc_results/*.json` 有新增/改动时先 `validate_results.py` 校验再 `make_report.py` 刷新报告；节点 failed（如 20115）只提示一次「不自动重试」，等待人工写入「生成失败」结论。

### 3.4 质检、评分与报告

```bash
python3 scripts/run_qc.py --tasks /tmp/tasks.json --qc-dir /tmp/qc          # 批量跑指标与对比图
python3 scripts/qc_video.py --task-dir <任务目录> --id NN --out-dir /tmp/qc/NN  # 单任务
python3 scripts/validate_results.py --results-dir /tmp/qc_results          # 校验字段/分项加总/建议档位一致性
python3 scripts/make_report.py --results-dir /tmp/qc_results --qc-dir /tmp/qc --root <task_root>
```

`qc_video.py` 产出 `metrics.json`（含 `blue_gate`）＋ `sheet_out.jpg` / `sheet_cmp.jpg` / `heads.jpg` / `corners.jpg` ＋ **`dense_XX-YYs.jpg`（4fps 全片密集抽帧，每张 6s，8x3 格，最多 12 张）**；人工/多模态按 `references/qc-rubric.md` 评分后把结论写入 `/tmp/qc_results/<id>.json`（字段见 HANDOFF.md），`make_report.py` 汇总为 `<task_root>/qc-report.html`（内部也会先跑一遍 `validate_results.validate_results` 打印告警，不阻断出报告）。`recommendation` 允许带备注（如 `通过（建议备注：…）`），报告按前缀识别徽章与档位。
- **`blue_gate.warn=true` 的条目**：必须看 `dense_*.jpg` 复核并在结果 JSON 写 `blue_gate_review`（否则 `validate_results.py --qc-dir /tmp/qc` 对 ≥85 条目报 WARN）；规则见 qc-rubric §15。

### 3.5 重做（重新生成 / redo）与生成失败处置

**何时重做、何时不重做（1219 批用户口径）**
| 情形 | 处置 |
|---|---|
| 质检 <60 或命中致命项（`recommendation: 重新生成`） | 新建节点重新生成（redo）；旧记录/旧成片/旧节点全部归档改名 |
| 生成失败 `errorCode=20114`（音频版权校验失败） | 允许用**去音轨静音参考**重试**一次**：`ffmpeg -y -i 视频1.mp4 -an -c:v copy /tmp/retry_<id>/视频1.mp4`，把该任务的 `video` 指到静音文件后 `run_batch --only <id>`；仍失败则按生成失败记录 |
| 生成失败 `errorCode=20115` 或其它生成失败（版权/审核等） | **一律不重试**，在 `qc_results/<id>.json` 记 `status: 生成失败`、`error_code`、`recommendation: 待用户决策`，继续处理其它任务 |
| GUI 准备阶段失败（底栏 OCR/时长弹窗/find_plus/上传/新增节点失败，还没提交生成） | 不算「生成重试」，可重新 `run_batch`；先排查前台/弹窗/草稿残留（见上节） |
| 重做后仍致命 | 继续下一轮 redo（无积分成本，单次约 14–45 分钟）；每轮归档并记录；多镜头/火焰/叠字类复杂提示词可能要做 4–5 轮（1219 的 17 号共 5 次生成，第 5 次 79 有条件通过） |

**redo 标准流程（务必先归档，否则脚本会静默跳过）**
```bash
cd .agents/skills/dreamina-web-submit/scripts
export DREAMINA_PROJECT_ID=<projectId>
# 0) 旧轮评分已写入 qc_results/<id>.json 并 validate 通过（致命封顶 59 时分项和必须压到 59，见 §4）
# 1) 一键归档旧记录 + 旧评分 + 旧 qc 目录 + 旧成片，并生成只含待重做 id 的 tasks json；旧节点改名
python3 prep_redo.py --tasks /tmp/tasks_<batch>.json --ids 17 --tag redo4 \
    --out /tmp/tasks_<batch>_redo4.json --rename-old
# 2) 后台重新提交（submit_task 会等运行中的任务 idle 后再点提交，可提前准备下一个）
nohup python3 run_batch.py --tasks /tmp/tasks_<batch>_redo4.json \
    --results-dir /tmp/submit_results_<batch> --log-dir /tmp/logs_<batch> \
    > /tmp/logs_<batch>/run_batch_redo4.log 2>&1 &
# 3) 看门狗常驻会自动下载新片并重跑 QC（前提：旧成片与旧 qc/<id>/ 已归档）
```

踩坑与约定（全部来自 1219 实践）：
- `run_batch.py` 只要 `<results-dir>/<id>.json` 存在就打印 `skip <id>: already submitted` 并直接 `ALL DONE`——旧提交记录被归档前，重做不会提交。
- `collect_outputs.py` 旧逻辑遇到任务目录已有 `video-<id>-output.mp4`（>100KB）就跳过（重做若沿用同 id 会静默不下新片：2026-12-26 的 04、24 都被跳过）。**已修复**：现在只有「结果 JSON 的 `downloaded=true` 且 `size` 与本地文件一致」才 skip；否则节点 success 时先把旧成片备份为 `video-<id>-output.prev.mp4` 再下载新片（若此前已手工搬走旧片则照旧）。重做仍建议用 `prep_redo.py` 归档。
- `watchdog.py` 只在 `<qc-dir>/<id>/metrics.json` 不存在时才跑 QC——旧 `qc/<id>/` 必须归档，才会对新片重跑。
- 归档约定（`prep_redo.py` 自动生成）：`<results-dir>_archive/<tag>_<id>/{<id>.json, qc_<id>.json}`、`<qc-dir>_archive/<id>_<tag>/`、`<results-dir>_archive/videos/video-<id>-output-<tag>.mp4`。
- 归档后 `validate_results.py` 的任务数会暂时少一条（N-1，属正常），新评分写入后恢复 N；`watchdog` 会同步把报告刷新为 N-1 再回到 N。
- 旧节点命名：重做后旧成片节点 → `旧版<ID>-<tag>-废弃`（`prep_redo.py --rename-old`）；最早的失败/废弃节点 → `旧版<ID>-废弃1`、`草稿XX-废弃`；最终成片节点统一 `视频NN`。
- 等待脚本（waiter）不能只等 `<results-dir>/<id>.json`：GUI 提交失败不会写 json，会白等（曾空等 1 小时）。哨兵至少 4 类：submit json 出现 / `submit_<id>.log` 或 `run_batch_*.log` 出现 `FAIL` / 新成片+`qc/<id>/metrics.json` 就绪 / `node show` 状态 `failed`（记录 errorCode）。
- 每轮重做后把状态追加到 `/tmp/redo_<batch>.txt`（哪条、第几轮、节点、结果分/结论），便于跨会话续跑。

### 3.6 预处理优先（去贴图/字幕遮挡 + 静音）与分段提交（1219 第二批经验）

**何时预处理**：源视频含独立烧录贴图/字幕框/文字 → 首次提交就用 `video-transform-prep` 生成「遮挡+静音」参考副本（`cover_export.py --rect x,y,w,h [--rect …可多个] --audio none`），原片永不改动。预处理产物写 `<task_root>/.prep_<batch>/<id>/`（点目录，`scan_tasks.py` 自动跳过）；上传用转码副本放 `/tmp/prep_<batch>/<id>/`。遮挡后用 `verify_cover.py` 或抽帧目检确认灰块干净（块内 std≈0、无残留文字），每个 `--rect` 尽量只包住贴图/字幕本身。

- **非标准分辨率必须先转码**：`1008x1792`、`1016x1806` 这类视频直接上传，网页只显示橙色「!」、草稿里不会出现该参考（1080x1920 的 01/03/04 可直接传）。统一 `ffmpeg -y -i in.mp4 -vf "scale=1080:1920:flags=lanczos,fps=30" -an -c:v libx264 -crf 16 -preset medium out.mp4` 后再传。
- **`--ffmpeg` 透传包装**：给 `cover_export.py` 传一个包装脚本，在输出文件前注入 `-fps_mode passthrough`（`... "${args[@]:0:$((n-1))}" -fps_mode passthrough "${args[$((n-1))]}"`），避免重编码 fps/vsync 造成帧数漂移，便于帧级核对与精确切片（06：`analyze.py` 得 `post_start_frame=308` → 切前 308 帧 = 10.2667s）。
- **提示词改写（去贴图任务）**：
  1. **不要照抄要点名的贴图文字**（04 教训：提示词写了 `Wait for it...`，模型就把它重绘在深色面板上 0–12.5s 全程可见）。只泛称「顶部白底黑字字幕框／独立叠加贴图」。
  2. 用正向句「移除…并以原背景／原衣物自然连贯补全，保持画面干净、无遮挡色块」；不要把灰块描述成「矩形遮挡区」等可见物体。
  3. `prompt_web.txt` 的 mentions 顺序/数量须与 `@` 芯片一致（04 式照抄翻车多半同时伴随提示词改写不彻底，改完逐字核对）。
- **分段提交（整片 20115 的合法出口，仅限有变装硬切的条目）**：整片提交 20115 时走步骤二「拆变装前后、只提交前段」（静音+遮挡+前段专用提示词）。切点用 `video-transform-prep/scripts/analyze.py` 的 `post_start_frame`，`cut.py` 取 `[0, post_start_frame)` 帧；前段时长向上取整写进新提示词并同步 `--duration`。
  前段提示词改造（用户认可）：
  1. 删掉变装后/后段的一切描述（发长、服装、后段动作）；
  2. 「变装前/中/后都锁定」→「全程锁定」；
  3. 时间轴改成「@视频1 为约 N 秒片段」+「输出 N 秒整数秒」+ 尾段延续句；
  4. 保留全程蓝发/身份锁定、去遮挡+正向补全；新增节拍句「**严格按 @视频1 片段每一时刻对应动作，禁止提前、延后、重演或重复动作**」——06 实测生效、拉链手势逐拍同步（93 分）；03 前段 91 分。
  实测：03（源 10s→前段 5.533s，提交 6s）91 分；06（源 12s→前段 10.2667s，提交 11s）93 分，均通过。
- **大面积遮挡警告（02 教训）**：遮挡衣物等大面积区域**不能**解除 20115（02：仅遮字幕 → 20115；叠加遮住女仆装上衣/围裙/裙摆/袜 → 仍是 20115）；且遮挡越大，模型越容易把灰块保留成「深色面板」或整块灰色矩形（04 灰块→深色面板并重绘文字；07 0–2.55s 残留整块深灰矩形、2.57s 突消失，切点延后 0.68s、背景漂移）。**只遮小面积贴图/字幕，不用遮挡衣服试图绕过审核**。
- **20115 两次失败留档**：每次失败节点都改名留档（`<ID>遮挡文字-20115失败`、`<ID>遮挡衣服-20115失败`）；`qc_results/<id>.json` 写 `status:生成失败`、`error_code:20115`、`issues` 逐次记节点/resource/时间/遮挡参数、`recommendation: 待用户决策`；用户决定放弃后改为 `待用户决策（用户已定：本批02放弃，不再重试）`（前缀保持「待用户决策」，validate 通过）。单一造型连续舞蹈无变装硬切 → 步骤二分段不适用，直接记录待决策。
  ⚠ **但节点标题从此不要带「失败」二字**：`read_toast` 的顶部 OCR 区会读到画布上可见的节点标题，命中「失败」等 TOAST_KEYS 就误报「上传 视频1 被网页拒绝」（第三批 06 因此假失败一次）。统一用「作废/废弃」：`NN-整片20115作废`、`NN-前段20115作废`、`NN-20115作废`。
- **步骤②不是必然解锁（1219 第三批实测：11 成、06 败）**：11 整片 10s（4.8s 闪白变装+鬼灭装后段）20115 → 只交前段（0–4.8s/144 帧，输出 5s，遮挡窗口本就 0–4.8s，720x1280 直传）→ **成功，88 分通过**；06 整片 12s（10.267s 硬切）20115 → 前段（0–10.267s/308 帧，输出 11s，遮挡大矩形 0–10.2667s，1016x1806→1080x1920 转码）**仍 20115**。结论：前段成功说明拦截常在后段素材；前段仍 20115 说明与后段/时长无关，**不要再缩短/加大遮挡反复试**，直接记生成失败待用户决策。
- **前段切点与遮挡窗口对齐**：遮挡 `--rect` 的结束时间直接写成前段切点（`analyze.py` 的 `post_start_frame / fps`；11 闪白起点 f144=4.800s，06 硬切 f308=10.2667s），前段用 `cut.py --cut-frame <post_start_frame> --total-frames <总帧> --audio none` 直接切出，不必重做遮挡；非标准分辨率前段照例转 1080x1920/30fps 再传。
- **前段专用提示词（第三批 5 芯片版，605–680 字符）**：① 固定句式「仅将@视频1中唯一成年女性的脸、妆容和全部头发全程替换为@图片1同一蓝发角色。@视频1 提供原视频全部动作、服装、身体、表情、镜头、场景和原始时间轴；@图片1 仅提供同一成年蓝发女性的脸、妆容、发色与…。」→「全段（0–N秒）变装前：…」→「移除…按前后可见的原背景与衣料连贯补全…」→「严格按**原片段**每一时刻对应动作，禁止提前、延后、重演或重复动作…输出 N+1 秒，多出的 x 秒只在原片结束后延续最后画面或原黑场…」；② 把「严格按@视频1片段」改成「严格按原片段」，省 1 个芯片（顺序：视频1,图片1,视频1,图片1,图片1）；③ 加一句「不新增原片没有的参考图紫色发饰」（前段原片无紫夹/花结时防模型照搬参考图发饰，11 实测未新增 ✓）；④ 前段发型按原片阶段写（11：「取@图片1同一蓝色与自然发丝质感，长度到肩、柔和微弯，不拉长到参考图的长波浪长度」）。
- **分段重提交的清理顺序**：旧整片提交记录先归档（`<results-dir>_archive/<id>_try1_20115.json`）→ 旧失败节点改名（避开 TOAST_KEYS）→ 改 tasks json 的 `prompt_txt/video/duration/mentions`（duration=前段向上取整秒，如 06→11、11→5）→ loop 重新提交；否则 `run_batch/loop` 会因结果 json 还在而 skip。提交时偶发「点时长后未出弹窗」「chip 插不上（part1/part5 多）」，串行 loop 设 `MAX_ATTEMPTS=3` 足够（第三批 06 第 3 次中、11 第 2 次中）。
- **前段成片的 QC 口径**：`watchdog/run_qc` 仍按整片 ceil 算 `target_duration`（11 前段 5.088s → `duration_ok false`），写 `qc_results/<id>.json` 时 `duration_target` 用前段整数秒（5），issues 注明「原片变装点/后段不在本次范围属预期」；自动 timeline 对遮挡+前段全失效（`covered_frac 0`、jumps 全误配），用 0.1s「原片前段|成片」paired 抽帧逐拍核对；成片 24fps/尾段 0.2s 轻微口型延续按 C3 判合理不鬼畜。交付前提醒用户「仅前段、后段缺」，由用户定接受/补后段/放弃。
- 重启看门狗时把 pid 落盘方便收尾：`nohup python3 scripts/watchdog.py … >> /tmp/watchdog_<batch>.log 2>&1 & echo $! > /tmp/prep_<batch>/watchdog_pid.txt`；收尾 `kill $(cat …)` 后 `pgrep -fl "watchdog.py|wait_node"` 复核为空。

### 3.7 同源多套换装整批（1220 第二批经验：7 条单段 8.4s→9s，7/7 成功）

- **新建独立画布**：`dreamina-canvas canvas create "1220视频-第二批" --yes` 返回新 projectId + webUrl；Chrome 打开后全程 `DREAMINA_PROJECT_ID=<新PID>`，旧画布遗留节点不要复用（会干扰标题 OCR / 点击）。
- **提示词预处理副本**（源 TXT 不改动）：若源提示词含 `\n\n` 段落空行，网页编辑器会把空行折叠 → 预生成归一化副本 `<root>/.prep_<batch>/<id>/prompt_web.txt`（只留单 `\n`），再把 `tasks.json` 的 `prompt_txt` 指向它。另：文本段以 `\n` 结尾紧接芯片时，编辑器会吃掉那个换行（got 1044 vs exp 1045）→ 把 `…节奏。\n@视频1` 改成 `…节奏。@视频1`（芯片前不留换行）。
- **`@` 芯片 OCR 低置信度**：新画布弹层 header 为「输入“@”引用素材」，候选项在 header 下方约 40px（图片1）/ 90px（视频1）；「视频1」TextOCR conf 常只有 0.3。`submit_task.insert_mention` 已改为：精确同名(conf≥0.45) → 关键词+尾号 loose → header 相对偏移 (10,40)/(0,88) 兜底点击（填错行仍由 `fill_prompt` 逐字符校验清空重填）。仍偶发 `no popup header`/`ref failed at part`（弹层未出现）→ 用串行 loop：`MAX_ATTEMPTS=3`，每次失败把新建节点改名 `废弃-<id>-cN` 再重试（实测 7 条共 11 个废弃节点：01 六次、02 三次、04/05 各一次，最终全成）。
- **吞吐与等待**：并发 1，7 条 18:57→21:20（约 2h23m）；单条生成 22–34 分钟（07 用 34 分钟仍成功）。等待自检按 22–25 分钟设；超 30 分钟先 `node ls` 看是否仍 `running`，别提前判死。后一条脚本会先完成上传/填词，再打印 `[submit] waiting for running task(s): 视频NN(running)`，前一条结束即自动提交。
- **同源多套质检**：外观全变会让整批 2fps 自动映射失效（corr≈0、covered_frac 0、jumps 全误报；偶有部分相关如 0.52）→ 用 `scripts/qc_pairs.py` 做 0.4s 同刻 paired 网格（左原片右成片）+ 6.6–7.4s / 8.2–9.05s 0.1s 密集帧逐拍核对。24fps 成片 `freeze_frac 0.2` 属 pulldown 常态不扣 E2；8.4–9.09s 尾段自然站定延续记 C3=4。
- **遮挡条是否被新衣料覆盖是最大分差项**：提示词明确要求覆盖，实际 02/05/06/07 干净覆盖（92/93/93/92 通过），01/03/04 仍全程保留原深灰矩形（80/81/81 有条件通过：D1 3–4 / D2 1 / B2 3）。覆盖失败的若要重做，建议先预处理把原条抹平再生成，避免原样重试再留条。
- 收尾：等 `qc-report.html` 刷到 N 条 → `validate_results.py` N tasks 0/0 → `kill $(cat watchdog_pid.txt)` 后 `ps` 复核 0 进程；空草稿统一 `废弃-<id>-cN`，成片节点 `视频NN`。

### 3.8 1220 第一批（19 条：20114/20115 重试 + 分段前段 + 遮挡版 + 08 返工）

- **提交前确认 Chrome 活动标签**：若活动标签不是目标画布（如 qwenwork 下载页、其它画布），`submit_task` 会报「Chrome 当前标签不是目标画布（URL=…）」，串行 loop 的 3 次尝试会在十几秒内全部烧完。处理：AppleScript 列所有窗口/tab，取 URL 含 projectId 的 tab 设 `active tab index of window 1`，再启动 loop。本次画布在第 1 窗口第 16 标签。
- **改写提示词不要堆负向约束（08 redo5 教训）**：在基线 prompt 上加大量「不得/绝不/不得回退」并拉长到 1052 字后，模型只去除了遮挡块、完全忽略换脸换发（蓝发 0%，致命封顶 59）。revert 到基线 `prompt_web.txt` + 仅少量正向补充（「切后整段直到片尾都保持同一蓝发参考脸妆与蓝色层次短发」「从第0帧起完整移除、全程不残留灰色矩形」）后切前恢复蓝发且遮挡从第 0 帧起完全清除。改提示词：先备份 tasks json → 写 `prompt_web_redoN.txt`（源 TXT 不改）→ `plan_prompt.py --json` 检查 refs 顺序不变、且 chip 前文本段不以 `\n` 结尾 → 把 tasks json 的 prompt_txt 指向新文件（注意 `loop_b1.py` 固定读原 tasks json，不读 redo 生成的 tasks json）。
- **分段换装遮挡任务必须分段验替换率**：08 切后段（绿发+白帽兜）连续 3 轮未替换。整片 blue 像素占比会被切前 74% 拉高掩盖问题；必须逐帧统计切前/切后的 red/green/blue 占比，直接看切后 frames 是否 0% blue，并结合 0.5s 同刻 paired 抽帧确认。外观全变时自动 timeline 失效（mean_corr 0.35–0.62、good_frac≈0、jumps 噪声），结论写清「自动映射失效、以 paired 目检为准」。
- **遮挡残留与切点要按帧量化**：`ffmpeg -fps_mode passthrough` 解全帧（不加会重复帧：241 帧→601 帧），在遮挡块内部统计逐帧 flat 比例/bbox/RGB/std，定位消失帧；切点用 `ffprobe best_effort_timestamp_time` 精确到帧（2fps metrics 会把 0.08–0.15s 偏差取整成 8.4 vs 8.433）。本批实测残留占比→分数刻度：0–1.22s(14%) 后消失→90；底条 0–8.33s(83%)→83；深灰面板 0–8.43s(76%)→84；整块 0–7.80s(71%)→78；切后 26–27% 整段未替换→73–75（有条件通过）；全片 0% 蓝发→59（致命 1，重新生成）。
- **redo 注意**：`prep_redo.py --rename-old` 需 `export DREAMINA_PROJECT_ID=<PID>`，否则只打印 warn 并跳过改名；归档后 watchdog 报告暂时 N-1 属正常；每轮重做把旧评分先写好归档（致命轮 59 分分项和必须=59）。对强特征后段连续 2 轮仍不替换的条目，停止自动追加轮次并向用户汇报，让用户在「接受有条件通过/仅前段/继续重做」间定。

### 3.9 1221 第一批（10 条：16:9 画幅 + 20114 静音重试 + 分阶段蓝发锁定 redo1 + 浮层清理）

- **画幅必须支持 16:9（横屏）**：`submit_task.py` 原把 `gen.ratio` 写死 `"9:16"`，已加 `--ratio` 参数与 `set_ratio()`：在底栏「9:16・720P」文字上点开「画面比例」弹窗（弹窗标题 OCR「画面比例」，选项行在标题下约 59pt，选项依次为 21:9 / 16:9 / 4:3 / 1:1 / 3:4 / 9:16），点目标比例后用 CLI `node show` 校验 `generation.ratio`，不符则 Esc 重试（最多 4 轮）。底栏锚点用「积分畅用」向左裁剪 OCR（`anchor.cx-380 ~ anchor.cx-180`，upscale 4）定位比例文字；比例文字常被读成「9.16・720p」，用 `re.search(r"\d+[:：]\s*\d+")` 匹配后点文字左侧 30% 处。
- **即梦会弹 NPS 问卷遮住底栏**：弹窗文案「你有多大可能会把即梦画布推荐给朋友或同事？」盖住底栏 → 画幅/时长控件点不到（本批 04 首次即因此 FAIL「画幅设置失败: want 16:9」）。`submit_task.dismiss_survey()` OCR 到该文案后点其右端 X 关闭，已在 `ensure_fg()` 与 `set_ratio()` 每轮调用。
- **16:9 走拍素材容易 20114**：04、05（1280×720 走拍）首轮均 `errorCode=20114`（运行 46–47 分钟后失败），而 9:16 素材正常。按 §3.5 用去音轨静音参考重试一次即成功（`ffmpeg -an -c:v copy` 不重编码，帧数/时长不变）。带音轨先跑、失败再静音重试最省时。
- **分阶段变装要逐阶段点名锁蓝发**：03 原轮 4 套造型里 3.1–4.8s 与 6.5–8.133s 两整段回退原棕发（未替换 3.30s ≈ 40.6% ≥ 1/3 → 致命 1 封顶 59）。redo1 只加正向细节（「三个换装切点之后都立即保持标准蓝色头发与同一参考脸妆」「白衬衫阶段蓝灰眼、红晕、泪痣与两件紫饰齐全」），不堆负向句 → 全片 4 阶段蓝色占比 0.039–0.060 连续，94 分通过。**结论：改写要针对「哪一段没换」逐段点名，而不是笼统加「绝不回退」。**
- **提示词 chip 前换行**：本批 10 条原始 prompt 都在第 1 段末尾带「。\n@视频1」，网页编辑器吃掉换行后总长多 1 位 → 必须先生成归一化副本 `prompt_web.txt`（去掉紧邻 chip 前的换行）再提交，并用 `plan_prompt.py` 校验 refs 顺序（视频1/图片1/视频1/图片1）与无行尾换行。
- **GUI 准备阶段 flake 偏多**：本批出现 `@图片1` 芯片插入失败、时长弹窗未弹出、画幅弹窗 OCR 抖动等 6 次；串行 loop `MAX_ATTEMPTS=3` + 失败节点改名 `废弃-<id>-cN` 可全部自动恢复。画布缩放掉到 25% 时底栏 OCR 失灵（`底栏未找到全能参锚点`），`_ensure_zoom_50()` 把缩放调到 50% 即可。
- **队列插队技巧**：要把 redo / 静音重试插到当前等待中的 submit 之前时，等当前草稿打印 `waiting for running task(s)` 后 kill 串行 loop 与其子 `submit_task`，改名遗留草稿节点，再按新顺序重启 loop；否则两个 submit_task 会同时抢并发名额。
- **07 复核更正（最重要的 QC 教训，2026-12-23）**：初检 95 分漏了两处，下游 transform-batch 的 `_batch/07.../rev_blackhair` 与 `rev_blackhair/revision_report.json`、`qa/review_card.jpg` 发现后已改判 76 有条件通过（`qc_results_1221_b1/07.json` 已更正）：
  1. 原生成片 0–2.8s 是原黑发/原脸（heads.jpg 的 0.0s、2.0s 明显可见），初检只看了 `sheet_cmp` 没打开 `heads.jpg`，又被夜间蓝天空抬高的 blue 均值（源 0.233、成片 0.24–0.30）误导，写了「全片蓝发稳定」。→ **每一条 QC 必须实际打开 heads.jpg（8 张头部抽帧）+ sheet_out + corners；blue 均值高于源片不证明已替换，夜间/蓝背景条目必须逐段脸部目检。**
  2. 白色「左」气泡在 3.3–3.6s、6.2–6.4s、9.1–9.3s（f99–109/186–193/273–279）残留，0.5s 抽帧正好跨过 → 「移除白字/气泡/图标」类任务必须 0.1–0.2s 密抽或做亮斑/连通域检测（白色小气泡、单字气泡也算，不能只查 2fps/0.5s 网格）。
  - 下游把原生成片裁掉前 2.8s 出 12.2s「去黑发版」并上传 AIGC（done-07 同时留原版与去黑发版），丢失前 2.8s 动作/音轨且气泡仍在；下一批遇到同类「开头 ~3s 未替换」建议直接 redo（提示词加「从第 0 帧/第一个可见画面立即为蓝发」）而不是剪掉开头。
- **下游 `_batch/` 与 `done-` 改名**：1221 批交付后由 transform-batch 会话做过剪辑（04/05 转 9:16、07 去黑发、全批上传 AIGC）并把目录统一改名 `done-NN-*`，同时生成 `_batch/<task>/{job.json,qa/review_card.jpg,out,final.mp4}` 与 `执行进度.html`。`done-` 改名后旧 `/tmp/tasks_*.json` 的 `rel_dir` 失效（`run_qc`/`make_report` 不依赖它，但重跑 `collect_outputs`/`watchdog` 会找不到目录）；下一批收尾若还要下游加工，先留一份 rel_dir 或改名后再核对。`_batch/review.md` 的「大脸/跳变」候选与 `progress_notes.json` 可当第二道 QC 线索。
- 收尾：`make_report.py` 刷到 10 条 → `validate_results.py` 10 tasks 0/0 → kill watchdog/stuck_killer → 复核进程为 0。

### 3.10 1222 第一批（19 条：首次静音+核心遮挡、20115 前段重试、视频参考上传确认超时）

- **本批政策**：18 条变装首次提交前统一「去音轨静音 + 只遮核心区域（中央竖条 + 标题/Logo 小矩形，不做整块全遮）+ 改写提示词」；04/09/10/15 无动漫贴图只静音；16 为非变装单套舞蹈，原片原声未处理。提示词清理段用正向句式「画面中下部存在独立叠加遮挡与图案；请将其完整移除，依据相邻背景、<衣物>自然连贯补全，输出保持干净自然，不出现遮挡色块、面板或边框…」，**不要写「纯色遮挡区/灰色矩形」**（01 实测会诱导模型保留灰块）。
- **核心遮挡的清理效果两极**：19/10/05 一次清理全净（19=96、10=94、05=94）；18（0–4.75s 灰横条 47%+0–0.75s 竖块 → 84）、03/11 前段仍留灰块/灰条；06/13/09/15 后段或空镜仍有残留。灰条残留按 qc-rubric §11/§12 分档（47%→84，100%→80–81）。
- **20115 自动前段重试**：02（10s→5s）、03（→5s）、11（→11s）、14（→11s）、17（→5s）首轮 20115 后按「切前段 137/308 帧、只提交前段、前段提示词」重试成功；前段成片普遍变成胸像近景/丢失后半身动作，结论必须写「仅前段、后段未提交、需用户确认」。`cut.py --fps 30` 要整数字符串；重试产物 `<id>/retry_front/video_front.mp4`。07/08 提交被即时拒绝（0.8s toast「生成失败，本次不消耗积分」、节点 empty、不扣积分，账号其它任务正常）→ 暂停不重试，等用户决策。
- **新卡点：视频参考上传后 150s 仍未在 CLI 草稿 references 出现**（18/19 首轮均如此；截图里草稿缩略图带橙色「!」徽标，图片1 正常）。`submit_task.REF_CONFIRM_TIMEOUT=150` 偏短/服务端偶发注册慢；把 `S.REF_CONFIRM_TIMEOUT=600` 用 wrapper 重跑（`submit_task_wrap.py`：`import submit_task as S; S.REF_CONFIRM_TIMEOUT=600; S.main()`），并把首轮失败节点改名 `废弃-<id>-c1`，重试（新节点）18/19 均一次成功（credits=0）。正常时视频1 确认 9–21s，图片1 4–56s；**不要因为 150s 判内容敏感**，先放宽到 600s 重试。
- **并发与清理**：旧 loop_b1.py 被 orchestrator 接管后仍残留在后台（PPT 1，可能日后重复提交）→ 批次收尾务必连同 watchdog/stuck_killer 一起杀掉；改 `orchestrator2/3.py`（ORDER 子集 + MAX_GUI_ATTEMPTS）时保留 STOP 文件与 credits 保护。
- **QC 结论**：19 条里 17 条已评分（01=59、04=59、06=59、13=59 重新生成；18=84、09=83、11=82、12=81、15=80、03=79 有条件通过；17=92、14=88、02=93、10=94、05=94、16=96 通过，其中 02/03/11/14/17 仅前段）；07/08 无成片待用户；`validate_results.py` 17 tasks 0/0，`qc-report.html` 17 条。

### 3.11 长片多镜头蓝发漏换的兜底：按换装镜头分段提交（2026-12-24，04 案例）

**适用**：单条长片含多个换装硬切镜头（如 04 为 5 套服装、12.1s），整片提交连续多轮（含 Fast VIP、Mini、按官方编辑规范精简提示词）后模型始终只替换部分镜头（04：redo1/2/3 均 59，蓝发只覆盖 38%–62%），属于「整片多镜头后段漏换」——不要再无限堆整片轮次，改分段提交。

**步骤（04 实测 90 分通过）**
1. **按源帧精确切段**：按 5 个硬切点切出单镜头片段（04：F0–67=68f/2.267s、F68–139=72f/2.4s、F140–214=75f/2.5s、F215–293=79f/2.633s、F294–362=69f/2.3s，合计 363f/12.1s）。用 `ffmpeg -i 源.mp4 -vf "trim=start_frame=A:end_frame=B,setpts=PTS-STARTPTS" -an -c:v libx264 -crf 16 -r 30 seg.mp4`（静音；ffprobe 核对 `nb_frames`/`duration`）。
2. **每段单独提交（Mini，最短 4s）**：源段只有 2.3–2.6s，但 Seedance 2.0 mini 最低 4s，所以把每段生成时长设为 **4s**，提示词写「视频1内容结束后自然延续本镜头最后的动作与构图，保持同一蓝发主角、同一服装与背景，不切镜、不换装、不改变场景」——4.1s 输出的前 2.3–2.6s 是源段替换，后面是自然延续。
3. **单镜头提示词（按官方编辑句式）**：「严格编辑@视频1：参考@图片1中蓝发角色的脸部、妆容和发型发色，把视频1中出镜女性的脸、妆容和全部头发替换为该蓝发角色，视频1的原服装、动作、口型、表情、镜头机位、背景、灯光和构图全部保持不变。主体蓝发女：蓝色长波浪半扎、右侧紫色交叉发夹与金心垂绳花结、蓝灰眼睛、自然腮红，与图片1同一角色同一脸妆，头发全程为标准蓝色。本段为单一镜头：<本段服装/实物配饰/动作>。清除画面顶部的叠加标题文字及描边，按相邻米色墙面自然补全；保持无字幕，避免生成任何文字或字幕；不要生成水印或Logo。视频1内容结束后自然延续本镜头最后的动作与构图，保持同一蓝发主角、同一服装与背景，不切镜、不换装、不改变场景。」——每段仅 1 个 @视频1 + 1 个 @图片1，单镜头只锁一套服装，5/5 镜头全部换蓝发成功。
4. **裁回源时长＋统一帧率**：每段生成输出约 4.1s（97 帧，ffprobe 里 `r_frame_rate=60/1` 但 `avg_frame_rate=5820/241≈24.15`、time_base=1/15360，不能按 `trim=end_frame` 裁！实测会裁不掉并把帧复制成 60fps → 拼成 20.18s）。正确做法：`trim=end=2.2666667,setpts=PTS-STARTPTS,fps=30`（时间裁剪后统一 30fps）取每段源时长（对应 68/72/75/79/69 帧）。
5. **一次 filter_complex 拼接＋尾部续帧**：`[0:v]trim=end=2.2666667,setpts=PTS-STARTPTS,fps=30[v1];…[4:v]trim=end=2.3,…[v5];[v1]…[v5]concat=n=5:v=1:a=0[vcat];[vcat]tpad=stop_mode=clone:stop_duration=0.9,format=yuv420p[v]`，输出 `-r 30 -c:v libx264 -crf 16 -preset medium -movflags +faststart -an`。04 结果：392 帧/13.067s（目标 13s，+0.067）、30fps、720×1280、sharpness 496.9；硬切点 2.300/4.733/7.233/9.867s，对比源片 2.367/4.767/7.267/9.900s 仅早 0.033–0.067s（比整片生成的 0.10–0.17s 还准，C2=8）；自动映射 covered_frac 0.958 / mean_corr 0.844 / missing_strong_cuts 为空。
6. **质检口径（分段拼接收尾）**：`run_qc.py --tasks <tasks.json> --only 04 --qc-dir /tmp/qc_...` 直接对拼接成片出指标；确认①全段发色稳定无回退；②各段标题清净/背景干净/无接缝黑帧；③硬切点与源帧对照（允许 ≤0.07s）；④实物配饰是否被参考图配饰替换（04 丢首段黑框眼镜、各段红花/黑头饰/红花冠 → A3/B1/D3 扣分但仍 90 通过）；⑤无音轨不扣分（不评音频）；⑥尾帧续 0.9s 对 13s 目标。旧轮 qc/视频记得归档以便回溯（本次只归档了 redo3 qc，成片重命名前最好也归档）。

**本轮还修复的 GUI/工具坑（已写入代码，后续直接沿用）**
- **全屏 OCR 漏底栏右侧**：多行长提示词时 macOS Vision 全屏 OCR 偶发只识别到「1个～全能参」，漏掉右侧「0积分畅用/提交按钮」→ `submit()` 报「底栏未找到 0积分畅用」、`compose_open()` 误判 False（导致 ensure_compose_open 反复乱找标题）。已在 `submit_task.py` 增加 `_qiyong_item()`、`compose_open()` 在全文 OCR 找不到时用 `G.ocr_region(sh, 540, 800, 1500, 1020, upscale=2)` 兜底；`gui/drive.py` 的 `toggle_on()` 改走 `_qiyong_hits()`（同样裁剪兜底）。
- **close_compose()**：点击空白区域收不起 compose 时先按两次 Esc 再点空白（当前画布有效）。
- **Seedance 2.0 mini 支持**：`submit_task.py` 已加 `--model seedance_2.0_mini` 与 `set_model()`（点底栏模型名 → 搜索框输入 2.0 Mini → 选「即梦 Seedance 2.0 mini」→ CLI 校验 `generation.model=seedance_2.0_mini`）；Mini 底栏多「免积分」徽章会把时长挤到右侧 `>` 折叠区，`set_duration()` 已加「无时长文本时点 全能参 右侧 +42pt 的箭头展开再设时长」；Mini 同样有「0积分畅用」ON（credits=0，预计到 12-30）。注意：整片 20115 后用 Mini 也可能 20115（06 全片 Mini 17:23 20115，前段 9s 重试成功）。
- **2 芯片短提示词的 @ 芯片插入不稳**：连续 3 次在第二个芯片失败（图片1→视频1 时卡在视频1，调换后卡在图片1）；把 **@视频1 放前面、@图片1 放后面** 后 s2–s5 均一次成功（s2 第一次仍 flaky，第 2 次成功）。提交分段用编排脚本（仅 3 次 GUI 重试，失败节点改名 `废弃-04sN-cK`）。

### 3.12 1225 第一批（26 条，2026-12-26；19 号误评改判 + 分段重做/拼接 + 同 id 被跳过）

- **19 号误评改判（必读，详见 qc-rubric §15）**：初检 97 通过；复核（4fps 密集抽帧＋逐帧 blue）发现 0–约1.25s 原片红棕发未替换、1.25–10.5s 蓝紫渐变非纯蓝、10.6–12.0s 末段回原片；`blue` 均值仅 0.024（合格成片 0.08–0.24 量级）却被忽略。已改判 **55 重新生成**。→ `qc_video.py` 已加 `blue_gate`（4fps）+ `dense_*.jpg`；`validate_results.py --qc-dir` 对「warn 且 ≥85 且无 `blue_gate_review`」报 WARN；评分前必须看 dense 图。
- **重做沿用同 id 被看门狗静默跳过**：24、04 重做完但目录里旧 `video-<id>-output.mp4` 还在 → `collect_outputs` 当成已下载跳过。修复：改 `collect_outputs.py` 按 `downloaded/size` 判断并自动把旧片备份 `*.prev.mp4` 再下新片。手工补救：`dreamina-canvas resource download <rid> --project-id $PID --output <file> --format json`。
- **终片拼接口径**：04 = 重做前段 0–3.933s + 首轮后段 3.933s–end（240 帧/10.0s）；20 = 20a 0–8.333s + 20b 0–2.533s（261 帧/10.875s）；09 = 仅前段 09a（后段修女 09b 20115 失败，用户政策接受仅前段）；24 = 前段重做 v2（9.09s）。首轮成片均备份为 `*.firstround.mp4`。评分 04=95、20=95、24=91、09=84。
  - ⚠ **手工拼接/替换终片后必须回写 `<results-dir>/<id>.json` 的 `downloaded:true / size / sha256`（=终片文件）**：新版 `collect_outputs.py` 只有看到 `downloaded+size` 匹配才跳过，否则节点 success 时会把终片当旧片备份 `*.prev.mp4` 并用节点原片覆盖（2026-12-26 看门狗在下一次轮询即因此把 04 拼接终片覆盖成重做前段）。**手工干预（拼终片/替换文件/手动下载）前先停 watchdog（它每轮子进程都会重新执行 collect_outputs.py），回写 downloaded/size/sha256 后再重启 watchdog。**
- **26 三次 20115**（原声 10s → 静音 10s → 分段 26a 前 5s）→ 分段重试无效，用户决定放弃，`qc_results/26.json` 记生成失败并停掉编排进程；09b（0.967s 修女段）20115 同样记失败。
- **报告终态**：27 条记录 = 25 条出片（通过 16 / 有条件通过 8 / 重新生成 1[19]）+ 2 条生成失败（09b、26）。

### 3.13 1226 第二批（36 条，2026-12-27）+ 1227 起新规则：无人段保留原片、只生成人物段

- **新规则（2026-12-27 起默认，用户指示）**：源片前段/中段的「无人段」（空镜、仅手部展示服装、纯背景/加载动画过渡）**不再送生成**；保留原片该段，仅裁「人物出场段」生成（最低 4s：不足用 `tpad=stop_mode=clone` 补到 120 帧，`-an` 静音），终片按源帧数裁回拼接。示例 1227-13（mia 圣诞换装）：0–1.87s 手部展示 + 1.87–5.60s 圣诞背景+卡通加载图（无人），人物首次可见 f168（5.60s）→ 只生成 5.60–6.77s（35f=1.167s→补 120f/4s，seg id `13a`），终片 = 原片 f0–168 原样 + `13a` 生成段裁回 35f = 203f/6.767s。好处：省生成时间、避免模型凭空生成人物或动画。
  - 流程：① 0.25s dense 抽帧定「人物首次可见帧」；② 保留段保留原片；③ `13a` 提示词阶段句改为「本段仅覆盖原片人物首次可见起 5.60–6.77s：…人物自首帧起即为 @图片1 同一蓝发角色…原片浅金/白色头发必须全部替换为蓝色…本段无加载图/卡通贴图/叠加文字」，尾句「有效段约 1.167 秒，生成 4 秒…」+ 静音句；④ 拼接保留段直接用原片帧、生成段裁到源帧数。
- **20115 二次切分仍失败 → 内容拦截，停止重试**：24 号后段（红蓝蛛网衣）24b→24b1/24b2→24b31/24b32（4s 补、1.5s 补、1.0s 补）全部 20115，1s 极短段也挂 → 判定素材/内容层拦截，不是时长/音频问题；用户决定 **24 仅交付前段 24a**（前段 0–4.1s 成功），后段 20115 拦截注明未生成。同段失败 2–3 次即汇报用户，不无限重试。
- **分段成功 ≠ 可用（必须逐段目检；1226 实例）**：
  - 14a：0–1.6s 蓝发正常，但猫女（1.77–3.60s）与扎塔娜（3.60–5.27s）整段保留原棕发，且 `CHOOSE YOUR CHARACTER`/`ZATANNA` 浮层未清 → 多套换装必须按 README 阶段逐段切、每段独立生成；提示词逐段点名服装+蓝发，并加「严禁保留原片棕发 / 不得改色改款 / 清除浮层文字」。
  - 14b 提示词阶段句漏段：切段 7.83–10.40 跨了 README 阶段边界 7.93，自动阶段句只收了 5.27–7.93（红蓝蛛网），漏掉 7.93–10.54（红色套装+红头巾）→ 生成服装错误。**分段必须对齐 README 阶段切点（±1 帧）；阶段句要覆盖所有与本段重叠的阶段**。
  - 14b1：服装被换错（红蓝蛛网→紫白紧身衣）+ 约 1.5s 后回退棕发。
  - 30a：变装后段回退黑发，且切点从 6.63s 提早到 ~3.8s（末段哥特裙被拉长到一半）→ 提示词写死阶段起止时长与切点，强调「变装后仍蓝发、严禁拉长末段、严禁整体变速」；30a2 整段重做。
  - 32b：尾部 4.19–5.0s 生成参考图灰底肖像卡（非源片内容）→ 拼接前逐帧扫尾，裁掉模型自加尾巴再补源帧数（32 成片 0.25s 末帧停留）。
  - 16b1+16b2：7.25–8.0s 两段均插入近景（源片宽景）→ 虽拼缝连续仍按 B3/B4/C2/D1 扣分。
- **`blue_gate` 双向陷阱**：青蓝/亮蓝背景（14/24/29）会把 blue 抬到 0.6+ 但蓝发可能没换；深色/黑裙场景 mean 低至 0.02–0.03（30b）但蓝发全程在。→ 一律以 dense 4fps 逐格目检 + heads + 对照源片发色为准，blue 仅作线索；warn=true 写 `blue_gate_review`。
- **GUI 提交稳定化 / 长队列**：
  - `@视频1/@图片1 芯片插入失败` 为 OCR 抖动：单次提交 3 次尝试可能全失败（30a2、24b31 前两次）→ 只产生空废弃节点（`废弃-<id>-cN`）、**0 积分**；GAVEUP 后下一轮重排可成功（24b31 第 3 次成功）。区分「未点提交的 GUI FAIL（0 积分）」与「点提交后 failed（20115/20114）」；GUI GAVEUP 不当作内容失败，重新排队即可。
  - 多段队列用链式 runner + pid 文件（runnerN 等 runnerN-1 退出）+ 条件逻辑（runner10：24b32 失败则跳过 24b33 直接转 14c1→…）；**同一时刻只允许一个会点提交的 runner**，改队列前先确认没有在途 submit_task_mini。
- **重启现场保存与恢复（2026-12-27 实测）**：
  - macOS 重启清空 `/tmp`。重启前把现场复制到 `ROOT/.prep_<batch>/state_restart_<HHMM>/`：tasks json、prep 脚本、`submit_results_*`、`qc_results_*`、`qc_*`、`logs_*`、`/tmp/dreamina-gui`（GUI 二进制）、`submit_task_mini.py`、剪映 /tmp 材料；写 `RESTART_STATE.md` + `resume_after_reboot.sh`（还原 /tmp → 修 ffmpeg/ffprobe 软链 → `open -a "Google Chrome" <canvas url>` → 启 watchdog → 启 `runner_resume.py`）。
  - 云端生成不受重启影响（30b 重启期间 success）；重启后 `runner_resume` 先按 `submit_results/<id>.json` 的 nodeId 查状态：success 跳过（watchdog 下载+QC）、failed 归档、running 等待，再走后续队列。
  - 重启后首提交可能连遇「全能参锚点找不到/芯片插不上」，重试 2–3 次即恢复；不要因 1 次失败判失效。
- **整段生成/分段拼接成片：全片不得有原人物残留（2026-12-28 用户指示，1227-13 案例）**：交付前必须逐帧检查拼接/变装边界前后（±0.5s）并全片抽帧——任何一帧出现原发色/原脸/原人物即不可交付，必须重剪。1227-13 教训：原片人物首次可见实为 **f161（5.367s）**（手部展示/卡通 Loading → 原金发人物），按 README 约值取 f168（5.6s）切段，导致原片 f161–167 共 7 帧原金发人物残留在 13 终片里；修正=前段截止到「最后一个无人物帧」f160（`end_frame=161`），蓝色人物段由 35f 延长为 42f（从 13a 取 1.4s）保持总 203 帧/6.767s 等长，重跑 QC、更新 sha256/评分，旧版备份 `*.residue.prev.mp4`。**前段保留原片的边界必须用逐帧/0.1s 抽帧核准「最后无人物帧+1」**，不要用估算或 README 约值。
- **拼接/评分补充**：分段拼接终片（22/16/29/32）= 各生成段 `trim=end=<源段秒>`+`fps=30` → concat → `-r 30 -frames:v <源总帧数>` → `-an` h264；拼后 `freeze_frac` 偏高不扣 E2（§14）；归档旧失败占位到 `qc_results_<batch>_archive/`。1226 终态：主队列 28 成功（评分待补）；16=90、29=94、32=93；22 成片 8.60s 待评分；18a 待裁；24 仅前段 24a；14→14c1–14c5、30→30a2 重做中。

### 3.14 1227 第一批（27 条，2026-12-28；20115/20114 分段+静音打捞、贴图版 prompt-only 全清、零原人物残留）

- **失败打捞标准流程（09/17 实证）**：整片 20115 或 20114→静音重试仍 20115 时，不要停在「生成失败」；按 README 阶段切点**逐段静音重做**：① 逐帧核准切点（1227-09 切点 f140=4.667s；1227-17 四段切点 f207/f333/f391）；② 每段 `-an` 重编码，段长<4s 用 `tpad=stop_mode=clone` 补到 120 帧/4.0s；③ 提示词阶段句改「本段仅覆盖原片前半/后半 X–Ys：…本段无变装硬切。保持…节奏。」+「本段参考视频为已静音素材（无音轨）…」+「有效段约X秒，生成Y秒…」；④ 各段成功后按源帧数裁回（`trim=end`+`fps=30`，`-r 30 -frames:v 源总帧数`，`-an`）拼接，拼缝逐帧核对无原人物残留。结果：09（两次 20115）→ 09a 4.667s + 09b 5.867s = 316f/10.533s，92 通过；17（20114→静音重试 20115）→ 17a 6.9 + 17b 4.2 + 17c 1.933(补4s) + 17d 1.833(补4s) = 446f/14.867s，95 通过。
- **贴图版/叠加层清理：prompt-only 可行、不要大片灰块遮罩**：1227 的 14（亚丝娜巨型动漫贴图+翅膀）、15（猫耳动漫图）、18（LEAGUE 标识+墙面美国国旗）、19（STREET FIGHTER+黄 T 国旗印花）、20（FINAL FANTASY 字样）、23（动漫图+荧光字幕）、24（Yor Forger Cosplay+动漫图）均未做灰块遮挡，仅凭提示词「移除独立…并自然补齐」全部清干净；巨大贴图加灰块反而易留面板。07/08 英文字幕/角色名 LOGO 同样 prompt-only 清净。
- **B 类：多段换装最后阶段回退原发色（21/22）**：21 约 10–12s（约17%）暗部装段回退原黑发原脸；22 约 9.9–12s（约18%）回退原银白长发；整片 blue_gate/映射被前段蓝发抬高或低窗提示 → 记 B 类、评分 78.5 有条件通过，并建议对该阶段单独切段重做。评分用 `blue_gate` low_window + sheet 8 帧逐段核对。
- **GUI 长跑稳定性（1227 实测）**：失败类型 `新建节点失败：CLI 未出现新节点`、`点击时长后未出现「选择视频生成时长」弹窗`、`@视频1/@图片1 芯片插入失败`、`参考 视频1 上传未在草稿中确认（600s）`；`MAX_GUI_ATTEMPTS 3→5`、`insert_mention tries 4→6`、wave 级 `GAVEUP-SKIP`（继续下一条，不中止队列）+ 后续 wave 重排。**用户临时占屏**：立刻 `kill -STOP` runner **及其 submit_task_mini 子进程**（只停父进程不够），用完 `kill -CONT`（本次 21:05–21:18 暂停 09a attempt2，21:19 恢复提交成功，0 积分）。同一时刻只允许一个会点提交的 runner；重组队列前先 kill 等待中的旧 wave（纯 wait pid 无副作用）。
- **时长/字段口径**：metrics 的 target_duration 偶与源片/设置不符（02=16 vs 源 15；17=16 vs 源 14.87；26=11 vs 源 10.03）→ 以源片有效时长为基准写 C1 并在 issues 注明；`duration_actual` 用成片实际。
- **1227 终态**：27 条 = 通过 24（含 09=92、17=95 分段打捞）、有条件通过 3（10=83.5 A 类「Casual ❤️」3–5s 残留；21/22=78.5 B 类末段未换）；生成失败 0；validate 27/0/0；13=95（无人段保留原片+13a 人物段，f161 原金发 7 帧修正后零原人物残留）。
- **1228 起注意的特殊输入**：不同帧率（50/60fps）、非标准分辨率（720×1194、1280×960）与横屏 1280×720（15/16/17/30）需在预处理阶段统一（转 1080×1920/30fps 上传或按原比例 + `--ratio 16:9`）；非 4:3 任务要同步任务 duration 与源片有效时长。

## 4. 常见问题与注意事项（速查）

| 现象 | 原因 | 解决 |
|---|---|---|
| 点提交后节点仍 `empty`，顶部 toast「无限生成最多同时支持1个任务，请稍后再试」 | 同时只能跑 1 个任务 | 等前面任务 success 后再点；绝不点「消耗108积分生成」 |
| 页面 toast「积分不足」等其它提示 | 0积分畅用未生效/规格不对 | 停止重试，核对开关与规格，报告用户 |
| 上传视频后 toast「视频高度不能超过 2160 像素」 | 网页上传限制高≤2160 | `upload_refs` 自动 ffmpeg 等比缩到高≤2160 再上传 |
| 上传后参考丢失 | 视频参考注册慢（~18s），compose 被提前收起/切节点 | 顺序上传，每个都以 CLI references 出现为准 |
| 原生文件对话框「打开」置灰/文件未选中 | 只输入了文件夹路径或手动点列 | Cmd+Shift+G 粘贴**完整文件路径** → Return 选中 → 再 Return 打开 |
| 时长弹窗输入没生效/数字进了提示词 | 输入框偏移算错 | 弹窗标题右上偏移 (+248, +34) pt；失败时 Esc+backspace 清理 |
| 找不到提交按钮/开关 | 固定坐标随画布缩放/面板高度漂移 | 全屏 OCR「积分畅用」取其 cy 作锚点：`bar_ocr` 裁 cy±pad，`find_submit(sh, (cy-30,cy+30))`，不要硬编码 y |
| 提示词校验多 1 个字符且差异处含 `。 @{{vid:` | `Shift+@` 残留字面量 `@` | `fill_prompt` 不一致时清空重填，最多 3 次 |
| 改名改错节点 | 双击选中了别的标题 | 双击后 Cmd+C 对比剪贴板是否等于自动标题，且改名后核对其它节点未变 |
| 提示词校验不一致 | 全角/换行/芯片顺序 | 以 CLI prompt 与 expected_concat 第一处差异定位，重填整段 |
| 空提示词面板上 `find_submit` 返回 None | 未填内容时提交按钮是禁用灰色圆圈 | 属正常现象；调试时在 refs+prompt 就绪后再找白色按钮 |
| 续跑时提示词写进了别的节点（CLI 目标节点 prompt 始终不变，或多个节点被改） | 画布只有一个 compose 且可能残留着上一节点；直接复用会串节点 | `ensure_compose_open` 先强制 `close_compose()`（失败即中止），打开后用 `_compose_matches` 比对编辑器 OCR 与目标节点 prompt 校验归属 |
| 节点 `failed`，`resources[0].errorCode=20115`（生成后版权校验失败，~22-40 分钟，0 积分） | 平台侧版权/指纹校验，非确定性 | **不自动重试**：在质检结论标注「生成失败」等待用户决策，继续处理下一个任务；绝不 CLI 重提 |
| 报「未找到节点标题 …无法定位卡片」/ 点了卡片没反应 | 画布被缩放（21% 时标题 OCR 不可读）或已平移到空白处，节点不在当前视口 | `find_title_ocr` 自动把缩放调到 50%（OCR 左下角缩放标签→菜单选 50%），并用小地图（节点像素检测）逐点跳转查找；也可点顶部 toast「回到节点」复位 |
| `create_node` 报「新建节点失败：CLI 未出现新节点」 | 左侧工具栏图标位置漂移（视频图标 y 448→461pt） | `drive.find_toolbar_video_icon` 按白色图标纵向聚类定位第 3 个图标（T/图片/视频），勿用固定坐标 |
| 续跑旧空草稿时提示词/参考写到了别的节点 | 早期失败遗留的多个空草稿相互堆叠，且空 prompt 无法用 `_compose_matches` 校验归属 | 只要空草稿状态不明，就**新建节点重跑该任务**，不续跑堆叠的空草稿 |
| 改名「视频NN」后填提示词报「打开的不是目标节点」 | 画布上有重名旧草稿（旧失败节点也叫 视频NN），按标题 OCR 点到旧节点 | 流程已改为先趁 compose 开着填提示词并校验，再改名并用已知位置重开 compose（`open_compose_at`）；旧同名节点留作垃圾不处理 |
| 上传参考报「参考 X 上传未在草稿中确认」，或连续多个任务上传都失败 | 原生文件对话框响应慢/焦点丢失，Return 没生效导致对话框残留，或路径没粘进「前往」浮层；也可能只是视频参考在 CLI 中注册慢（实测偶发 >60s，06 首次提交即因此误报） | `_open_dialog_for` 已改为逐状态 OCR 确认：对话框出现→前往浮层→路径确认→对话框关闭，任一步失败重试/点「打开」；`upload_refs` 的确认窗口已放宽到 `REF_CONFIRM_TIMEOUT=150s` 并每 15s 打进度、超时报错附带当前 refs 和 `--node-id` 续跑提示。**报错后先用 `node show` 看草稿 references 是否其实已有两个参考**——若已齐备，直接 `--node-id <nodeId>` 续跑（已上传参考不重传） |

| 引用候选「视频1」被 OCR 读成「，视频1」等带首尾标点的文本，导致芯片插不上/残留字面 `@` | OCR 把候选名前后的分隔符一起识别出来，等值匹配失败 | `insert_mention` 已用 `_clean_ref_ocr` 去掉候选首尾非文字字符后再匹配；弹层未出现或找不到候选时按 `backspace` 删除刚输入的孤立 `@` 再重试（每次重试都清一次） |
| 点「+」后没弹出上传菜单，或弹层 OCR 区没覆盖到 | 焦点/时机问题；面板高度漂移 | `_open_dialog_for` 每次重试都重新截图并重找 `find_plus`，OCR 区扩大为 `(px±260, py-360 ~ py+30)`，最多 3 次，每次失败先 Esc 清理 |
| 半成品草稿续跑卡在「打开的不是目标节点」/提示词校验 | 草稿已有参考或部分提示词，`_compose_matches` 严格比对归属/内容 | 优先**新建节点**重跑（最稳，旧草稿改名为 `草稿XX-废弃`）；仅在确认 compose 就是目标节点时，用 `submit_task.py --node-id <nid> --resume-loose` 跳过归属校验，脚本仍会重填并逐字符校验提示词 |
| 废弃草稿与成片节点标题混乱（视频 1/视频 4/视频 5 之类） | 新建节点初始标题不可控、OCR 改名偶发失败 | `dreamina-canvas node edit video --node-id <nid> --project-id $PID --title "视频NN" --format json` 只改标题不触发生成；废弃草稿统一 `草稿XX-废弃`，成片节点统一 `视频NN`，改完 `node ls` 复核 |
| 换装/分阶段任务缺阶段细节（如 07 女仆头饰在原片 5.4s 出现、成片到 7.34s 才出现） | 2fps 抽样与接触表只覆盖整秒附近，5.4s 这种阶段起点容易漏看 | 质检时对阶段边界（如 5.4s / 7.367s）额外抽 ±0.3s 逐帧对比原片与成片；蓝发占比后段明显下降时核查是否换装后发长/发量变化 |
| 提交连续报「新建节点失败：CLI 未出现新节点」/「find_plus 未定位到 + 按钮」/「未找到上传参考内容菜单」 | **前台不是 Chrome 目标画布**（用户切到别的 app，或 macOS 权限弹窗挡住）；全屏坐标点击落到别的窗口 | `ensure_fg()` 已内置于 `submit_task.py`（activate Chrome + 校验前台应用 + 校验标签 URL 含 projectId + OCR 检测系统弹窗）；遇到此类报错先看 `screencapture -x` 截屏确认前台/弹窗，别盲目重试 |
| 报「Chrome 当前标签不是目标画布（URL=其它网站）」且 loop 3 次瞬间 GAVEUP | Chrome 当前活动标签被切到别的页面（下载页/其它画布） | AppleScript 列出所有 tab → `set active tab index of window 1 to N` 切回含 projectId 的画布标签 → 再启 loop；启动前先确认活动 URL |
| redo 后旧节点没改名，日志出现 `warn: 未设置 DREAMINA_PROJECT_ID，跳过改名` | `prep_redo.py --rename-old` 依赖环境变量 | 先 `export DREAMINA_PROJECT_ID=<PID>` 再跑 prep_redo，或事后手动 `node edit video --title "旧版08-redoN-废弃"` |
| 强化改写提示词后模型反而完全不换脸/不染发（蓝发 0%，封顶 59） | 负向约束堆叠/提示词过长导致模型只执行清理而忽略角色替换 | 回退到基线提示词 + 少量正向补充后重试；`plan_prompt.py` 检查 refs 顺序与行尾换行；不要在同一轮里既改结构又堆负向句 |
| 变装后段整段仍是原发色/原人物但整片 blue 均值看起来不低 | 整片占比被切前蓝发段掩盖（如切后 26% 未替换但整片蓝发 74%） | QC 分切前/切后逐帧统计 red/green/blue 占比；切后 blue≈0 即判整段未替换，按 §5.2 量级评分（<1/3 不致命重扣，≥1/3 致命 1 封顶 59） |
| 屏幕上弹「允许“Google Chrome”查找本地网络中的设备?」 | macOS 首次触发 Chrome 本地网络权限询问，会盖住画布并吃掉所有点击（1219 曾导致 11:10 提交失败） | 点「不允许」即可（OCR 找「不允许」按钮中心点击，或人工点），无需授权；之后 `osascript -e 'tell application "Google Chrome" to activate'` 把画布切回前台 |
| 重做时 `run_batch.py` 打印 `skip <id>: already submitted` 立即 `ALL DONE` | `<results-dir>/<id>.json` 仍存在 | 先 `prep_redo.py` 归档旧提交记录/评分/qc/成片再跑 |
| 重做后看门狗不下载新片 / 成片还是旧的那条 | 旧 `video-<id>-output.mp4` 存在时 `collect_outputs` 不覆盖；旧 `qc/<id>/metrics.json` 存在时 watchdog 不重跑 QC | `prep_redo.py` 会同时归档旧成片和旧 qc 目录（见 §3.5） |
| 等待脚本/提醒空等到超时（如 1 小时） | waiter 只等 `<results-dir>/<id>.json`，但 GUI 提交失败没有 json、或节点 failed 没有成片 | waiter 同时监控 4 类哨兵：submit json / submit log `FAIL` / 成片+metrics.json / node `failed`（模板见 gui-playbook §7） |
| `validate_results.py` 警告 `scores.total != 维度和` | 致命项把 total 封顶 59 但分项和仍 >59 | 把 A–E 分项压到和 = 59（保持各项相对权重与事实一致），validate 0 warnings |
| 自动时间轴映射的 jumps/切点缺失与目视不符 | 2fps 灰度相关在相似画面（火焰、锅盖、同一厨房背景）会互相误配（如把 out 火焰配到 src 另一段火焰）；`sheet_cmp.jpg` 右列是「映射到的 src 时间」帧，不是同一时刻 | 用 0.25s dense 抽帧网格逐段目视核对（命令见 gui-playbook §6）；切点/身份边界再抽 0.1s 级帧确认；结论以目视 + 强切点/covered_frac 为准 |
| 多镜头+火焰+叠字提示词反复出现时间轴错乱/身份回退（17 号连续 4 轮致命） | 多段硬切 + 火焰/特写/近景相似镜头，模型容易拉长首段、复用后段镜头或回退原人物 | 每轮按 rubric 如实评分并归档（禁降标准）；复杂条目可重做多轮（17 第 5 次 79 有条件通过）；重做轮次与节点名写入 `/tmp/redo_<batch>.txt` |
| 遮挡后的参考视频上传后草稿里没有（网页出现橙色「!」） | 参考分辨率非标准（1008x1792、1016x1806） | 先转码 1080x1920 30fps 再上传（见 §3.6） |
| 成片残留灰色矩形/深色面板，或提示词点名的贴图文字被重绘出来 | 大面积遮挡被模型当成物体保留；提示词照抄了要点名的文字 | 只遮贴图/字幕本身；提示词泛称贴图+正向补全，不写具体文字（§3.6） |
| 遮了字幕仍 20115，加遮衣服还是 20115 | 拦截与字幕/衣服无关，疑与整片素材/IP 有关 | 不用遮挡绕审核（大面积遮挡还有灰块残留/面板风险）；两次失败节点改名留档、暂停重试等用户决策 |
| 整片 20115 无法通过，但源片有变装硬切 | 整片被版权/审核拦 | 走 §3.6 分段：只提交变装前段（静音+遮挡+前段专用提示词+节拍句），二批 03/06 91/93、三批 11 前段 88 通过；三批 06 前段仍 20115 → 停止重试记待决策 |
| 旧失败节点改名带「失败」后，提交时报「上传 视频1 被网页拒绝: …失败…」 | `read_toast` 顶部 OCR 命中画布上可见的其它节点标题里的「失败」等 TOAST_KEYS 词 | 失败/作废节点标题一律避开 TOAST_KEYS（最多同时/稍后/重试/积分不足/敏感/违规/失败/错误/审核/上限/请求/消耗/不支持/超限），用「作废/废弃」；改名后重新提交即好 |
| 成片需要横屏 16:9（横屏素材） | `submit_task.py` 原把 `gen.ratio` 写死 `"9:16"`，底栏没有切画幅的代码 | 用 `--ratio 16:9`：底栏「9:16・720P」点开「画面比例」弹窗 → 点目标比例 → CLI 校验 `generation.ratio`（见 §3.9） |
| 底栏找不到「全能参考」/画幅与时长点不动 | 即梦弹 NPS 问卷「你有多大可能会把即梦画布推荐给朋友或同事？」遮住底栏 | OCR 该文案后点右侧 X 关闭；`dismiss_survey()` 已内置在 `ensure_fg()`/`set_ratio()` |
| 16:9 走拍成片整片 20114（运行 45 分钟+ 后失败） | 平台音频版权校验对走拍 BGM 敏感 | 按 §3.5 用去音轨静音参考（`-an -c:v copy`）重试一次，本批 04/05 一次通过 |
| 变装只有某几段没换脸换发，其余段正常 | 提示词没有逐阶段点名该段的发色/发饰 | redo 时对「没换的那一段」写正向细节（切点后立即保持标准蓝＋同一参考脸妆），不要堆负向句（03 redo1：59 → 94） |
| 同一任务第二次 failed，watchdog 日志没有新的 `FAILED` 行 | `failed_seen` 按任务 id 去重，同一 id 只提示首次 | 前段/重做重新提交后自己用 `node show` 或 `<results-dir>/<id>.json` 的 nodeId 查状态，不要只等 watchdog 日志 |
| 前段成片 metrics `duration_ok=false`、timeline `covered_frac=0`、jumps 乱 | `run_qc` 的 target_duration 仍按整片 ceil；遮挡参考与原片相关度低 | 写 `qc_results` 时 `duration_target` 用前段整数秒；用 0.1s 原片前段↔成片 paired 抽帧逐拍核对（§3.6） |
| 底栏折叠报「底栏未找到全能参锚点」/续跑报 compose 校验失败 | 底栏折叠成「1个、全」；compose 残留 | OCR 找含「全」的底栏项点其右缘展开后重试；确认 compose 已打开时用 `submit_task.py --node-id <nid> --resume-loose` 续跑 |
| 提示词芯片反复插不上、填词校验不一致 | GUI 时序 flake | 仅在确认 compose 已打开（底栏 OCR 有「全能参考」/节点已选中）时，可用 /tmp 临时胶水脚本填词并 finalize 提交；**前提不满足绝不能跑**（cmd+a/backspace 可能删掉节点） |
| 提示词含 `\n\n` 空行，提交后 CLI `prompt` 比预期短/段落粘连 | 网页编辑器折叠连续空行 | 预生成归一化 `prompt_web.txt`（只留单 `\n`），tasks 的 `prompt_txt` 指向它；源 TXT 不改 |
| 校验 got 比 exp 少 1 字，差异在 `。\n@视频1` | 文本段末尾换行被紧随的芯片吃掉 | 芯片前不留换行：改 `节奏。@视频1` |
| `@视频1` 芯片插不上（`[视频1] no popup header` / `ref failed at part 1`）或旧逻辑匹配不到 conf 0.3 候选 | 新画布弹层「视频1」TextOCR conf≈0.3、弹层偶发不出现 | `insert_mention` 已加 loose 匹配 + header 偏移兜底；仍失败用串行 loop `MAX_ATTEMPTS=3`、失败节点改名 `废弃-<id>-cN` 重试 |
| 单条生成超 30 分钟仍未出片 | 排队/模型波动（07 实测 34 分钟成功） | 先 `node ls` 确认仍 `running` 再等；不要提前判失败或重提 |
| 新画布 `node ls` 一堆空节点 `废弃-xx-cN` | 每次 GUI 失败都会新建节点 | 空草稿统一 `废弃-<id>-cN`（避开 TOAST_KEYS），成片 `视频NN`；不影响 0 积分 |
| 同源多套换装自动 timeline 全失效（corr≈0、jumps 全误报） | 外观全变导致 2fps 灰度相关失效 | 用 `scripts/qc_pairs.py` 出 0.4s 同刻 paired 网格 + 0.1s 密集边界逐拍目检 |

| 评分给了高分但成片其实「非纯蓝/夹杂原片片段」（19 号 2026-12-26 误评 97） | 只看 8 点 sheet 目检、没核对 metrics 里的 `blue` 均值（0.024 明显偏低）、没看全片密集帧 | `qc_video.py` 已输出 `blue_gate`（4fps：mean<0.06 或 ≥0.5s 低蓝窗口 → warn）与 `dense_*.jpg`；warn 时**必须**逐格看 dense 图并在结果 JSON 写 `blue_gate_review`；`validate_results.py --qc-dir /tmp/qc` 会对「warn+≥85+无复核」报 WARN（qc-rubric §15） |
| 重做沿用同 id，看门狗不下载新片/还是旧成片 | 旧 `video-<id>-output.mp4` 存在时 collect_outputs 误判已下载 | 已修 `collect_outputs.py`：仅当结果 JSON `downloaded=true 且 size 匹配` 才跳过，否则节点 success 时把旧片备份 `*.prev.mp4` 再下新片（见 §3.5、§3.12） |

更多 GUI 细节（OCR 裁剪放大、坐标换算、按键码、弹窗偏移等）见 `references/gui-playbook.md`；评分标准见 `references/qc-rubric.md`。
持续维护：遇到新卡点先解决，再把「现象/原因/解决」补进上表与 gui-playbook。

## 5. 批次收尾检查清单

1. `validate_results.py --results-dir <qc_results_dir>` 输出 `N tasks, 0 errors, 0 warnings`（N = 任务总数；致命封顶 59 的条目分项和必须 = 59，否则会出 warning）。
2. `qc-report.html` 已刷新且行数 = 任务总数，逐条核对评分/结论档位（`grep -c "<tr"` 与逐行检查 17/19 这类重做条目确为最新一轮）。
3. 每个「已生成」任务目录的 `video-<ID>-output.mp4` 均存在且大小正常、sha256 与 `qc_results` 一致；`生成失败` 任务无成片属预期（`qc_results/<id>.json` 里 `status=生成失败`、`recommendation=待用户决策`）。
4. 无残留后台进程：`ps aux | grep -E "watchdog.py|submit_task.py|run_batch.py"` 结果为空；后台 waiter/等待脚本也全部退出；确认报告已刷新后再停 watchdog。
5. 画布统一命名：最终成片节点 `视频NN`、历史节点 `旧版<ID>-...-废弃` / `旧版<ID>-废弃1`、空草稿 `草稿XX-废弃` / 新画布 `废弃-<ID>-cN`（均不含 TOAST_KEYS）；`node ls` 复核且无 `running` 节点。
6. 归档可回溯：`<results-dir>_archive/`、`<qc-dir>_archive/`、`<results-dir>_archive/videos/` 保留每轮重做的旧记录与旧成片；工作区是否有未提交的脚本修复（不擅自 commit，报告给用户）。
