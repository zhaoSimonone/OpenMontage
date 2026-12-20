# dreamina-web-submit 交接说明（供 Review）

> 日期：2026-12-18
> 位置：`.agents/skills/dreamina-web-submit/`（git 中为未跟踪新增目录）

## 1. 需求背景

用户在本地 Mac 的 Chrome 里已登录即梦（Dreamina）画布网页，需要通过 **网页 GUI 操作** 批量完成一批「蓝发变装」视频生成，并把重复踩坑固化成可复用工作流。

硬性约束（来自用户原话，不可违背）：

1. **必须走网页提交**：CLI `/Users/macbook/.local/bin/dreamina-canvas` 只用于只读查询/下载，**绝不能用 CLI 提交生成**（CLI 提交没有 0 积分畅用）。
2. **0 积分畅用**：提交前必须确认画布底栏「0 积分畅用」开关为开启状态，成片记录 `creditsAmount == 0`。并发满时页面会出现「消耗108积分生成」按钮，**绝不能点**。
3. **@ 引用必须转成网页芯片**：提示词文本里的 `@视频1` / `@图片1` 在网页编辑器中必须通过 `@` 下拉菜单插入，CLI 中表现为 `{{vid:<id>}}` / `{{uri:<id>}}` 芯片，且最终 prompt 文本需与预期逐字符一致。
4. **时长统一整数秒**：向上取整（如 7.1s → 8s），不能用小数。
5. **并发上限 = 1**：同时只能有 1 个生成任务，提交要等画布空闲；否则 toast「无限生成最多同时支持1个任务，请稍后再试」。
6. 成片命名 `video-<ID>-output.mp4` 放入各任务文件夹；质检忽略音频（只看画面/动作/一致性）；不处理「AI生成」水印。

### 批量任务需求

任务根目录：`/Users/macbook/Desktop/AIGC/1217视频/素材/第一批/jimeng-bluehair-1217-standard`
共 14 个任务（含 02A/02B、07A/07B 子任务）：

1. 逐个检查子文件夹；已有 `video-NN-output.mp4` 的跳过生成，但**仍要**评分和质检。
2. 未完成的任务按工作流走网页提交生成。
3. 每个视频完成后立即质检 + 评分，输出：综合评分、简要质检结论、主要问题、是否建议通过/返工/重新生成。
4. 评分标准要统一（建立可复用 rubric）。
5. 全部完成后在任务根目录生成汇总 `qc-report.html`，含：任务文件夹名、视频文件名、视频状态（已存在/已生成/生成失败/待处理）、综合评分、画面质量评价、动作与一致性评价、提示词执行情况、瑕疵或异常说明、最终质检结论、是否建议通过。

## 2. 已完成内容

### 2.1 技能包 `.agents/skills/dreamina-web-submit/`（git 未跟踪）

| 文件 | 行数 | 作用 |
|---|---|---|
| `SKILL.md` | 105 | 技能入口：3 条硬性规则、任务目录约定、标准流程命令、常见问题速查表（已补 12 条踩坑） |
| `references/gui-playbook.md` | 85 | GUI 自动化手册：坐标换算（截图 px = pt×2）、定位器、@ 芯片插入、上传、改名/提交、17 条踩坑记录 |
| `references/qc-rubric.md` | 74 | 100 分制评分标准：A 身份/发型妆造 25、B 服装/身体/动作/场景 25、C 时序与时长 20、D 提示词执行 20、E 画质与稳定性 10；区间 ≥85 通过 / 75–84 有条件通过 / 60–74 返工 / <60 或致命项重新生成 |
| `scripts/scan_tasks.py` | 111 | 扫描任务根目录，输出 `/tmp/tasks.json`（id、rel_dir、prompt、refs、目标时长=提示词「生成N秒」或 ceil(源时长)、源/成片 probe）；跳过 `qc-artifacts`/`outputs`/隐藏目录及非任务分组目录 |
| `scripts/run_batch.py` | 66 | 批量顺序驱动：读 tasks.json，跳过已提交/已有成片任务，逐个调用 `submit_task.py`，写 `<results-dir>/<id>.json`；支持 `--resume-file {id: nodeId}` 续跑空草稿节点 |
| `scripts/collect_outputs.py` | 82 | 轮询结果 JSON 对应节点，success 则 `resource download` 到任务目录 `video-<ID>-output.mp4`，回写 sha256/size |
| `scripts/run_qc.py` | 48 | 对已有成片任务批量调用 `qc_video.py`（支持 `--only` / `--skip-existing`） |
| `scripts/watchdog.py` | 100 | 一体化看门狗（自 `/tmp/watchdog.py` 固化）：每轮下载 success 成片 → 新成片跑 QC → 评分 JSON 变化时校验并刷新 HTML；支持 `--once` 自检；failed 节点只提示一次「不自动重试」 |
| `scripts/validate_results.py` | 150 | 校验 `/tmp/qc_results/*.json`：必填字段、子项上限、维度分=子项和、总分=维度和、分数档位与 recommendation 一致性；`make_report.py` 出报告前也会调用（只告警不阻断） |
| `scripts/submit_task.py` | 572 | 核心提交脚本：resume 已有空节点（`--node-id`）或新建节点 → 上传参考 → 设置时长 → 改名 `视频NN` → 填提示词（@ 芯片）→ 校验 0 积分开关 → 提交；含并发等待、toast 检测、参数 pre-submit 校验 |
| `scripts/gui/drive.py` | 273 | GUI 驱动：screencapture 截图、OCR（Vision）、点击/按键/剪贴板、坐标换算、锚点定位 |
| `scripts/gui/*.swift`, `build.sh` | 112 | 编译到 `/tmp/dreamina-gui/` 的 click/dclick/rclick/key2/scroll/setclip/ocr 辅助程序 |
| `scripts/plan_prompt.py` | 42 | 解析提示词文件为 text/ref 分段，供 `fill_prompt` 使用 |
| `scripts/qc_video.py` | 329 | 成片质检指标：ffprobe、2fps 灰度归一化相关时间轴映射（mean_corr/good_frac/median_lag/jumps/covered_frac/tail_beyond_src）、30fps 切帧/冻结检测、90×160 蓝色头发占比、清晰度 Laplacian；输出 `metrics.json` + `sheet_out.jpg` / `sheet_cmp.jpg` / `heads.jpg` / `corners.jpg` |
| `scripts/make_report.py` | 205 | 汇总 `/tmp/qc_results/*.json` + `/tmp/qc/` artifacts → 复制到 `<root>/qc-artifacts/<id>/` 并生成 `<root>/qc-report.html`（概览表 + 每任务明细 + rubric 表 + 对比图） |

### 2.2 关键实现点

- **定位抗漂移**：画布缩放会变化（出现过 25% 缩放），不能用固定坐标。`bar_ocr` 先全屏 OCR 找「积分畅用」的 `cy`，再裁 `cy±26` 条带放大 3× 识别底栏；`find_submit(path, cy_range)` 在锚点 `cy±30` 条带内找白色圆形按钮质心；「+」用连通域 `find_plus`；节点标题用网格裁剪 OCR `find_title_ocr`。
- **提交防误扣**：`submit()` 先 `wait_canvas_idle`（轮询 `node ls` 的 running/queued/pending/processing/generating，每 5s，超时 2700s）→ 截图校验 0 积分开关（`toggle_on` 采样蓝色像素）→ 点提交 → 20s 内轮询节点状态变为非 empty → 若未变则 `read_toast` 读顶部区域 OCR：含「最多同时/稍后」等待重试（≤3 次），其他提示直接失败退出。提交后校验 `durationSeconds/model/ratio/resolution/outputCount` 与 `creditsAmount==0`。
- **提示词芯片**：`fill_prompt` 用 `@` 下拉菜单选择素材插入芯片，随后通过 CLI `node show` 取回实际 `prompt` 与期望拼接文本比对；若不一致（如 `Shift+@` 残留字面量 `@`、多 1 字符）清空重填，最多 3 次。
- **上传参考**：原生文件对话框走 Cmd+Shift+G + 粘贴完整路径；视频参考若高 > 2160（网页 toast「视频高度不能超过 2160 像素」）自动 ffmpeg `scale=-2:'min(2160,ih)'` 缩小到 `/tmp/dg_upload/<slug>/视频1.mp4` 再上传；轮询 CLI references 确认 `图片1`+`视频1` 齐备。
- **时长设置**：折叠态底栏先点「全能」项右缘展开，再 OCR 找 `\d+s` 选项点击（OCR 会粘连时裁剪该项上采样拆出）；弹窗数值框偏移 `(+248, +34)`；失败 Esc + backspace 清理。
- **改名**：收起 compose → OCR 定位自动标题 → 双击 → `Cmd+C` 剪贴板比对 → 粘贴新标题 → CLI 复核仅目标节点变化。

### 2.3 运行中/已完成的批次

- 已提交成功：02A（node_191rj1fb00，credits 0，已下载并质检 97 分 通过）、02B（node_43mxfcq48j，运行中）、10/12/14 为已有成片直接质检（84/96/84）。
- 当前后台 `nohup python3 /tmp/batch_submit.py` 正在顺序处理：06（resume node_n27z7a6fxx，10s，正在重填提示词）→ 05（node_e059axegky，已自动缩放到 1216×2160）→ 03（node_zcx5x59s1r）→ 07A（node_qj08hfhc6x）→ 07B/08/09/11/13 新建。
- 临时胶水脚本在 `/tmp`（**未固化进 skill**）：`/tmp/batch_submit.py`（顺序驱动 + 读写 `/tmp/submit_results/<id>.json`）、`/tmp/collect.py`（轮询 success → `resource download` 到任务目录并记 sha256）、`/tmp/qc_results/*.json`（评分结论）。
  - 注：`run_batch.py` / `collect_outputs.py` / `run_qc.py` 已固化进本 skill（S 节），当前在跑的这一轮仍用 /tmp 驱动，后续批次可直接用 skill 内脚本。

## 3. 已知缺口 / 待 Review 关注点

1. **批次未跑完**：14 条中仅 4 条完成质检；`qc-report.html` 目前只含 10/12/14 三条，02A/02B 等全部完成后需重跑 `make_report.py`。
2. **`/tmp` 胶水已部分固化**：`run_batch.py` / `collect_outputs.py` / `run_qc.py` 已加入 skill scripts；`/tmp/qc_results/<id>.json` 的字段约定仍靠人工/模型写入，`make_report.py` 依赖 `id/folder/video_file/status/scores/visual_quality/motion_consistency/prompt_execution/issues/conclusion/recommendation/sha256` 等字段（可选补一个校验脚本）。
3. **OCR 启发式脆弱**：依赖中文 OCR（Vision）+ 固定阈值（白色 >195、蓝色像素），缩放/主题变化时可能失效；`find_submit` 在空提示词面板返回 None 是已知正常现象（禁用态灰色圆圈）。
4. **`make_report.py` 图片路径**：依赖 `/tmp/qc/<id>/` 存在 `sheet_cmp.jpg` 等，缺失时如何处理需 review。
5. **评分主观项**：`qc_video.py` 只产出可量化指标（时间轴映射、切点、蓝发占比、清晰度），A/B/D 等主观分由人工/模型看 contact sheet 打分写入 JSON，非自动打分。
6. **文档补充**：`SKILL.md` 表格与 `gui-playbook.md` 17 条踩坑已更新至最新（含 2106 像素限制、并发 toast、全能參繁体、时长 OCR 粘连等）。
7. **未做单测**：脚本为面向 GUI 的操作型代码，无自动化测试；验证靠 02A 端到端跑通 + 当前批次续跑。

## 4. 建议 Review 顺序

1. `SKILL.md`（看规则与流程是否正确表达需求）
2. `scripts/submit_task.py`（核心逻辑：submit/fill_prompt/set_duration/upload_refs/rename_node）
3. `scripts/gui/drive.py`（定位与 OCR 锚点）
4. `scripts/qc_video.py` + `references/qc-rubric.md`（指标与评分口径）
5. `scripts/make_report.py` + `scripts/scan_tasks.py`（报告字段与目录过滤）
6. `scripts/watchdog.py` + `scripts/validate_results.py`（看门狗与结果校验）

## 5. 接续改进（2026-12-18 下午，Qoder 会话中止后接手）

本轮在 Qoder 会话额度截断后接手：读完 Qoder 会话与 `qc-report.html` 现场，继续跑完 07A / 13 / 06，同时修掉当天暴露的问题：

1. **`submit_task.py::upload_refs` 确认窗口 60s → 150s**（常量 `REF_CONFIRM_TIMEOUT`），每 15s 打进度日志，超时报错附带当前 refs 与 `--node-id` 续跑提示。原因：06 首次提交时报「参考 视频1 上传未在草稿中确认」，但稍后 `node show` 显示两个参考其实已在草稿里，属于 CLI 注册延迟导致的误报超时；用 `--node-id` 续跑同一节点即可成功提交（`creditsAmount=0`）。
2. **`/tmp/watchdog.py` 固化进 skill**：`scripts/watchdog.py`（参数化 tasks / submit-results-dir / qc-dir / qc-results-dir / interval，`--once` 自检）；新增 failed 节点一次性提醒（不自动重试）；每轮刷新报告前先跑校验。
3. **新增 `scripts/validate_results.py`**：校验评分 JSON 字段、子项上限、维度分/总分加总与「总分档位 ↔ recommendation」一致性；`make_report.py` 出报告前也会调用（仅告警不阻断）。顺手修正历史数据两处笔误：08 `total` 95→96（=维度之和）；09 `A2` 9→8（超 8 分上限，多出 1 分归入 A1，A=24 / total=97 不变）。
4. **`make_report.py` 健壮性**：`recommendation` 允许带备注（如 02B「通过（建议备注：…）」），徽章与「建议通过」计数按前缀归一；详情页分数徽章按档位着色，无评分（生成失败）显示「无评分」。
5. **SKILL.md**：3.3 增补 watchdog 用法、3.4 增补 validate_results、速查表更新上传确认超时与 `--node-id` 续跑处理。
6. **仍未固化**：`/tmp/batch_submit.py` 的顺序驱动+resume 映射已由 `run_batch.py --resume-file` 覆盖；评分（A/B/D 主观项）仍由模型看拼图打分后手写 JSON，没有自动评分。

## 6. 1219 批补充（2026-12-19，19 条：15 成片 + 4 条 20115 失败待决策）

本轮新增的经验已固化回技能文档与脚本：

1. **前台守卫（代码）**：`gui/drive.py` 新增 `frontmost_app()`、`chrome_front_url()`、`ensure_chrome_front()`、`detect_blocker_dialog()`；`submit_task.py` 新增 `ensure_fg()` 并在启动与提交前各调用一次（校验前台应用=Chrome、标签 URL 含 `DREAMINA_PROJECT_ID`、无系统弹窗），对应 1219 批 11:10 因 ChatGPT 在前台 + Chrome「本地网络」权限弹窗导致提交连续失败的根因。
2. **重做清理脚本（新增）**：`scripts/prep_redo.py` 一键归档旧 `submit_results/<id>.json`、`qc_results/<id>.json`、`qc/<id>/`、旧成片，生成只含待重做 id 的 tasks json（status 置 pending），`--rename-old` 把旧节点改名 `旧版<ID>-<tag>-废弃`。解决 `run_batch` 的 `skip ... already submitted`、`collect_outputs` 不覆盖旧成片、`watchdog` 不重跑 QC 三个缓存陷阱。
3. **SKILL.md**：新增 §3.5「重做（重新生成 / redo）与生成失败处置」（20114 静音重试一次 / 20115 不重试 / GUI 准备失败不算重试 / redo 流程 / 归档约定 / waiter 哨兵）；速查表新增 8 行（前台不对、本地网络弹窗、skip already submitted、旧成片/qc 缓存、waiter 空等、validate total≠和、自动映射误配、多镜头反复重做）；§5 收尾清单扩充。
4. **gui-playbook.md**：新增 §1.1 前台与系统弹窗、§7 dense 抽帧命令与判读要点、§8 waiter 模板、§9 prep_redo 说明；踩坑表补 31–36。
5. **qc-rubric.md**：新增 §五「批量执行补充口径」——自动指标仅线索、`sheet_cmp` 右列是映射 src 时间、致命项按量级+实质判定（17-redo5 22.5% 身份回退→有条件通过 79 的判例）、身份回退必查、0.1s 边界抽帧、致命封顶时把分项和压到 59、重做轮次纪律。
6. **待决策遗留**：04/05/06/16 四条 `errorCode=20115` 生成失败按用户要求**不重试**，`qc_results` 记「生成失败 / 待用户决策」；1219 的 17 号经历主批 + redo2/3/4 共 4 轮致命后，第 5 轮（redo5）79 分有条件通过收尾。

## 7. 1219 第二批补充（2026-12-19，8 条：3 通过 + 4 有条件通过 + 1 条 20115 放弃）

根目录 `…/1219视频/素材/第二批/jimeng-bluehair-1219-batch2-standard`（8 条）。结果：01=96 通过、03=91 通过、06=93 通过；04=84、05=80、07=80、08=77 有条件通过；02 两次提交（仅遮字幕 / 遮字幕+遮衣服）均 20115，用户决定本批放弃。

本轮固化：
1. **预处理优先**：首次提交即用 `video-transform-prep` 对含独立贴图/字幕的视频做「遮挡+静音」（`cover_export.py --rect … --audio none`），原片不动，产物放 `<root>/.prep_batch2/<id>/`，再用 1080x1920/30fps 转码副本上传（非标准分辨率 1008x1792/1016x1806 直接上传报橙色「!」不进草稿）。
2. **提示词改写**：不照抄要点名的贴图文字（04：提示词写 `Wait for it...` → 模型重绘该文字 0–12.5s）；只泛称贴图 + 正向「以原背景/原衣物补全」。
3. **分段提交（步骤二）**：03/06 因整片 20115 改为只提交变装前段——`analyze.py` 找 `post_start_frame` → `cut.py` 切帧；前段提示词删后段描述、「全程锁定」、片段时长+整数秒+尾段延续；06 加「严格按@视频1片段每一时刻对应动作，禁止提前、延后、重演或重复动作」→ 均通过（91/93）。
4. **大面积遮挡教训（02）**：遮衣服仍 20115；且遮得越大越容易灰块/面板残留（04 深色面板+重绘文字；07 0–2.55s 灰块残留、2.57s 突消失+切点延后 0.68s）。只遮小面积贴图/字幕。
5. **失败留档**：两次失败节点改名「02遮挡文字-20115失败」「02遮挡衣服-20115失败」；02.json 记录两次经过（节点/resource/时间/遮挡参数）；用户决定放弃后 recommendation 写 `待用户决策（用户已定：本批02放弃，不再重试）`（前缀保持「待用户决策」，validate 0 warnings）。
6. **文档更新**：SKILL.md 新增 §3.6 与速查表 6 行；gui-playbook.md 踩坑表补 37–40；qc-rubric.md §五 补 8–9 两条（遮挡参考成片核查口径 / 分段成片核查）。本轮未改技能脚本；临时胶水（`fill_robust.py`、`finalize_submit.py`、`ffmpeg_passthrough.sh` 包装）留在 /tmp 未固化。

## 8. 1219 第三批补充（2026-12-20，13 条：6 通过 + 4 有条件通过 + 1 返工 + 1 重新生成 + 1 条 20115 失败不重试）

根目录 `…/1219视频/素材/第三批/jimeng-bluehair-1219-batch3-standard`（13 条）。结果：通过 01=96、03=89、07=94、08=92、11=88（仅前段 5s）、13=92；有条件通过 02=84、05=81、10=79、12=83；返工 04=63；重新生成 09=59（致命 1，女仆段 35% 未替换）；生成失败 06=20115（整片 12s 遮挡+静音 20115；步骤②前段 0–10.267s/308 帧+遮挡+前段提示词 仍 20115）。用户 18:11 决定：本批到此，失败/低分均不重试；06 记 `待用户决策（用户已定：本批06放弃，不再重试）`，validate 13 tasks 0/0、qc-report 13 tasks。

本轮固化：
1. **步骤②分段实测（第三批）**：11 整片 20115 → 只交前段（`analyze.py` post_start_frame=144=4.800s 闪白变装起点 → 0–4.8s/144 帧、输出 5s、遮挡窗口本就 0–4.8s、720x1280 直传）→ **成功，88 分通过**；06 前段（post_start_frame=308=10.267s、输出 11s、1016x1806→1080x1920 转码）仍 20115。结论：前段成功说明拦截常在后段素材；前段仍 20115 说明与后段/时长无关，不要再缩短/加遮反复试，直接记生成失败待用户决策。
2. **前段切点与遮挡对齐**：遮挡 `--rect` 结束时间=前段切点，`cut.py --cut-frame <post_start_frame>` 直接切出前段（无需重做遮挡），前段分辨率非标准照例转 1080x1920/30fps。
3. **前段提示词 5 芯片版**：句式「仅将@视频1…@图片1同一蓝发角色。@视频1 提供…；@图片1 仅提供…。全段（0–N秒）变装前：…；移除…按前后可见的原背景与衣料连贯补全…；严格按**原片段**每一时刻对应动作…输出 N+1 秒，多出的 x 秒只在原片结束后延续最后画面或原黑场…」；「严格按@视频1片段」改「严格按原片段」省 1 芯片（5 芯片顺序 视频1,图片1,视频1,图片1,图片1）；加「不新增原片没有的参考图紫色发饰」（11 实测未新增 ✓）；前段发型按原片阶段写（11：取参考蓝色、及肩柔弯、不拉长为参考长波浪）。
4. **GUI 踩坑（第三批新）**：① 失败节点标题含「失败」会被 `read_toast` 顶部 OCR 命中 → 误报「上传 视频1 被网页拒绝」（06 a1 因此假失败一次），失败/作废节点一律改名「作废/废弃」（`NN-整片20115作废`、`NN-前段20115作废`）；② 前段提交连续 GUI flake（a1 点时长未出弹窗、a2 chip part1 失败、a3 成功；11 a1 chip part5 失败、a2 成功）→ 串行 loop `MAX_ATTEMPTS=3`＋失败节点改名废弃即可；③ `watchdog.failed_seen` 按 id 去重，同一任务二次失败不再打 `FAILED` 日志，要自己 `node show`/查结果 json；④ 分段重提交前必须归档旧 `<results-dir>/<id>.json`（`_archive/<id>_try1_20115.json`），并改 tasks json 的 `prompt_txt/video/duration/mentions`（06→11、11→5）。
5. **前段成片 QC 口径**：`run_qc` 的 target_duration 仍按整片 ceil（11 前段 5.088s → duration_ok false）、timeline 映射失效（covered_frac 0、jumps 全误配）→ 手写 `duration_target`=前段整数秒，用 0.1s「原片前段|成片」paired 抽帧逐拍核对；11 前段 88 分：手势简化/4.1–4.8s 未闭眼低头扣 B3/D3、领口轮廓略美颜扣 B2/E1、尾段 0.2s 轻微口型延续记 C3；成片只有前段，交付时注明「后段鬼灭装缺」。
6. **文档更新**：SKILL.md §3.6 增补 6 条 + 速查表 3 行；gui-playbook.md 踩坑表补 41–44；qc-rubric.md §五 第 9 条补 11 前段判例、新增第 10 条「第三批判例刻度」；本轮未改技能脚本；临时胶水（`loop_b3_pre.py`、`salvage_pre.py`、`qc11_pre.py`/`qc11_pairs.py`、`finish_11.py`、`ffmpeg_passthrough.sh`）留在 /tmp 未固化。

## 9. 1220 第二批补充（2026-12-20，同一 8.4s 原片 × 7 套蓝发服装，7 条全部成功）

根目录 `…/1220视频/素材/第二批/jimeng-bluehair-1220-maki-outfits7-standard-v2`（7 条，单段 8.4s→9s，新画布「1220视频-第二批」PID `0dd40675-1feb-4c4b-9351-282b94ac3ce8`）。结果：通过 02=92、05=93、06=93、07=92；有条件通过 01=80、03=81、04=81（三条原深灰矩形遮挡条 0–9.09s 全程保留未覆盖）。`validate_results.py` 7 tasks 0 errors 0 warnings；`qc-report.html` 7 条；watchdog 已停、loop 已 `=== LOOP DONE`、无残留进程。

本轮固化：
1. **代码 `submit_task.insert_mention` 加固**：新画布弹层 header「输入“@”引用素材」，候选项在 header 下方约 40px（图片1）/90px（视频1），「视频1」TextOCR conf 常 0.3 → 旧 `conf>=0.5` 等值匹配连续失败。现改为：精确同名(conf>=0.45) → 关键词+尾号 loose → header+(10,40)/(0,88) 偏移兜底点击；`tries=4`。填错行仍由 `fill_prompt` 逐字符校验清空重填兜住。
2. **新增脚本 `scripts/qc_pairs.py`**：同刻 paired 抽帧（左原片右成片），支持 `--start/--end/--step/--name/--width/--cols`；用于自动 timeline 失效的同源多套整批质检（0.4s 网格 + 0.1s 密集边界）。
3. **提示词预处理副本**：源提示词 `\n\n` 空行会被网页折叠 → `<root>/.prep_1220_b2/<id>/prompt_web.txt` 只留单 `\n`；文本段以 `\n` 落尾紧接芯片时换行被吃 1 字（got 1044 vs exp 1045）→ 改成 `节奏。@视频1`。源 TXT 未改，tasks 的 `prompt_txt` 指向副本。
4. **串行 loop 提交**：`MAX_ATTEMPTS=3`，GUI 假失败（no popup header / ref failed / 文件对话框未出现）后把新节点改名 `废弃-<id>-cN` 再重试；本批 11 次失败（01×6、02×3、04/05 各 1）全部被吸收，7/7 成功、`creditsAmount=0`。单条 22–34 分钟（07 34 分钟仍成功）。
5. **质检口径（遮挡条覆盖）**：提示词明确写「以新衣料覆盖原黑色遮挡条区域、不要出现独立黑条」，实测 4/7 干净覆盖、3/7 仍保留；qc-rubric §五 新增第 11 条「第四批判例刻度」：贯穿全片 100% 留条但不触发致命 → 80–81 有条件通过（D1 3 / D2 1 / B2 3），覆盖成功 → 92–93 通过；并写明 24fps `freeze_frac 0.2` 与 C3 口径。
6. **文档更新**：SKILL.md 新增 §3.7 + 速查表 6 行 + §5 第 5 条补 `废弃-<id>-cN`；gui-playbook.md 踩坑 45–48 + 新增 §10 `qc_pairs.py`；qc-rubric.md §五 新增第 11 条；本节。
7. **临时胶水未固化**：`/tmp/prep_1220_b2/{robust_submit.py,loop_robust.py,qc_pair.py,qc_dense.py}` 留在 /tmp；robust_submit 的 loose/兜底逻辑已并入 `insert_mention`，loop 逻辑可按下一条命令重搭。`/tmp/qc_1220_b2/`、`/tmp/qc_results_1220_b2/`、`/tmp/submit_results_1220_b2/` 保留作证据。
8. **待用户决策**：01/03/04 遮挡条未覆盖（80/81）——按 1219 用户口径「失败/低分不重试」暂不返工；如要返工建议先预处理把原条抹平再生成。下一批候选：`1220视频/素材/第一批/jimeng-bluehair-1220-batch1-standard`（19 条，仅准备素材未处理，待用户确认）。
