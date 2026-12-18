---
name: dreamina-web-submit
description: 即梦（Dreamina）画布网页端「0积分畅用」提交与质检工作流。用于在 macOS Chrome 已登录的即梦画布上，以 GUI 自动化逐个完成：新建视频节点 → 上传参考（图片1/视频1）→ 设置整数秒时长 → 插入 @视频1/@图片1 芯片标签提示词 → 校验 0积分畅用 开关 → 提交生成；随后下载成片、逐条质检评分并生成汇总 HTML 报告。触发词：即梦网页提交、0积分畅用、变装任务批量、dreamina 画布、视频NN、蓝色头发标准、质检报告。
---

# 即梦网页画布提交工作流（dreamina-web-submit）

## 0. 为什么必须走网页

- 用户账号的「0积分畅用」（无限生成）权益**只在网页画布提交时生效**；CLI 直接提交会扣积分。
- `/Users/macbook/.local/bin/dreamina-canvas` CLI **仅用于只读监控与下载**：`node ls` / `node show` / `resource download`。**禁止**用 CLI 提交或生成。
- 0积分校验以只读 CLI 的 `resources[0].creditsAmount == 0` 为最终证据；网页底栏余额处显示 `✦ 0 1̶0̶8̶`（原价划线、实付 0）。

## 1. 硬性规则（每次提交前逐条核对）

1. **0积分畅用 ON**：底栏开关必须为蓝色（drive.toggle_on() 采蓝色像素），余额区显示 0（划线原价）。若 OFF，点击文字左侧约 39pt 处打开。
2. **引用芯片化**：提示词中的 `@视频1`、`@图片1` 在网页里必须是芯片标签，而不是纯文本。做法：文本分段粘贴 → 光标处按 `Shift+@` → 在「引用素材」选择器里点对应行（视频1/图片1）→ Esc。只读 CLI 校验：`generation.prompt` 必须严格等于 `expected_concat`（引用被替换为 `{{vid:<id>}}` / `{{uri:<id>}}`，逐字符相等）。
3. **整数秒时长**：时长 = `ceil(原视频时长)`（如 8.567s → 9s），或提示词里「生成N秒」。网页时长弹窗输入纯整数并回车；CLI 校验 `generation.durationSeconds == 目标`。
4. **固定规格**：模型 `seedance_2.0_fast_vip`（即梦 Seedance 2.0 Fast VIP）、`9:16`、`720P`、`1个`、输出数量 1。不要改其它参数。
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

`qc_video.py` 产出 `metrics.json` + 4 张拼图；人工/多模态按 `references/qc-rubric.md` 评分后把结论写入 `/tmp/qc_results/<id>.json`（字段见 HANDOFF.md），`make_report.py` 汇总为 `<task_root>/qc-report.html`（内部也会先跑一遍 `validate_results.validate_results` 打印告警，不阻断出报告）。`recommendation` 允许带备注（如 `通过（建议备注：…）`），报告按前缀识别徽章与档位。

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

更多 GUI 细节（OCR 裁剪放大、坐标换算、按键码、弹窗偏移等）见 `references/gui-playbook.md`；评分标准见 `references/qc-rubric.md`。
持续维护：遇到新卡点先解决，再把「现象/原因/解决」补进上表与 gui-playbook。

## 5. 批次收尾检查清单

1. `validate_results.py --results-dir <qc_results_dir>` 输出 `N tasks, 0 errors, 0 warnings`（N = 任务总数）。
2. `qc-report.html` 已刷新且行数 = 任务总数，逐条核对评分/结论档位。
3. 每个任务目录的 `video-<ID>-output.mp4` 均存在，sha256 与 `qc_results` 记录一致。
4. 无残留后台进程：`ps aux | grep -E "watchdog.py|submit_task.py|run_batch.py"` 结果为空；确认报告已刷新后停掉 watchdog。
5. 画布统一命名：成片节点 `视频NN`、失败/废弃节点 `草稿XX-废弃` 或保留失败节点作历史；`node ls` 复核。
