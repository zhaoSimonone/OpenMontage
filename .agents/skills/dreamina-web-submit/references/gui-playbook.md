# GUI 自动化操作手册（Dreamina 画布 · macOS Chrome）

所有坐标均为**屏幕 pt**（主屏 1728×1117 pt）；`screencapture -x` 输出 px = pt × 2（3456×2234）。
GUI 二进制由 `scripts/gui/build.sh` 编译到 `/tmp/dreamina-gui/`：`click rclick dclick key2 setclip scroll ocr`。
Python 封装：`scripts/gui/drive.py`（下文 `G.xxx`）。

## 1. 基本操作

- `G.screenshot(path)` → `G.ocr(path)`：全屏 OCR，返回 `{cx,cy,w,h,conf,text}`（pt）。
- **全屏 OCR 对小字/低对比度不可靠**（菜单项、底栏小控件、节点标题经常漏或合并）。稳妥做法：`G.ocr_region(path, x0,y0,x1,y1, upscale=2~3)` 裁剪后 LANCZOS 放大再 OCR（返回坐标仍为全屏 pt）。
- `G.bar_ocr(path)`：底栏中部 (760,892)-(1130,948) 3× 放大 OCR。折叠态可见 `即梦 Seedance 2.0 Fast VIP / 9:16 / 720P / 免积分 / 1个∨ / 全能参>`；展开态可见 `全能参考∨ / <N>s∨ / @`。
- 键盘：`G.key('v','cmd')`，组合键用逗号分隔 flags：`G.key('g','cmd,shift')`；`@` 用 `G.key(19,'shift')`。常用键码：a=0 v=9 c=8 g=5 1=18 2=19 3=20 4=21 5=23 6=22 7=26 8=28 9=25 0=29 return=36 backspace=51 escape=53 left/right/up/down=123..126。
- 剪贴板：`G.paste_text(s)` = `setclip` + Cmd+V；读回用 `pbpaste`。
- 输入数字：`G.type_digits('9')`（不要用 setclip 粘贴到数字输入框）。
- 原生文件对话框：`Cmd+Shift+G` → 粘贴**完整文件路径** → `Return`（选中文件，蓝色高亮，打开按钮可用）→ `Return`（打开）。只给文件夹路径+手动点列不可靠。

## 1.1 前台应用与系统弹窗（1219 新增，必看）

驱动全部用**全屏坐标**点击 + 全屏截图 OCR，所以：
- **只有 Chrome（且当前标签=目标画布）在最前时操作才有效**；否则点击打到别的 app（即便目标窗口"在后面"）。
- 辅助函数（`scripts/gui/drive.py`）：
  - `G.frontmost_app()` → `System Events … frontmost …` 返回前台 app 名；
  - `G.chrome_front_url()` → Chrome 第 1 个窗口当前标签 URL（校验含 `projectId`）；
  - `G.ensure_chrome_front()` → `osascript -e 'tell application "Google Chrome" to activate'` 后返回前台 app 名；
  - `G.detect_blocker_dialog()` → 截图 OCR 命中 `BLOCKER_HINTS`（`查找本地/本地网络/是否允许/允许“Google Chrome”/打开“系统设置”/屏幕录制/辅助功能`）返回命中项。
- `submit_task.py::ensure_fg()` 在启动与每次提交前调用：前台不是 Chrome → Fail；标签 URL 不含 `DREAMINA_PROJECT_ID` → Fail；命中弹窗关键词 → Fail 并提示关闭。
- macOS 弹窗判例：「允许“Google Chrome”查找本地网络中的设备?」出现在屏幕中央（OCR：`允许“Google Chrome”查找本地` cy≈311、`不允许`≈(806,417)pt、`允许`≈(923,417)pt）。建议点**不允许**；关闭后 `screencapture -x` 确认画布恢复，必要时再 activate Chrome。
- 手动切前台：`osascript -e 'tell application "Google Chrome" to activate'`；如 Chrome 有多个窗口/标签，用 `osascript -e 'tell application "Google Chrome" to set active tab index of window 1 to <i>'` 或先人工点目标画布页。

## 2. 定位器（抗缩放/抗平移）

画布缩放会随节点数量/自动适配变化（观测过 24%→50%→37%），**禁止硬编码世界→屏幕变换**。

| 目标 | 定位方法 |
|---|---|
| 新建视频节点 | 左侧工具栏视频图标 `(88, 448)`；点击后轮询 CLI `node ls` 出现新 nodeId |
| 节点标题 | `find_title_ocr(title)`：网格裁剪 OCR（x 360..1450 步长 220，y 210..900 步长 130，300×170，3×） |
| 打开节点 compose | `ensure_compose_open`：点标题下方 (0, dy) dy∈(70,120,40,160,95) 直到 OCR 出现「积分畅用」 |
| compose 是否打开 | 全屏 OCR 出现「积分畅用」（或「选择视频生成时长」等底栏文字） |
| 收起 compose | `close_compose`：点空白画布 (330,750)/(300,500)/(300,300) 直到关闭 |
| 「+」上传按钮 | `G.find_plus`：OCR「配色」→ 在其下方 x∈[cx-80,cx+260], y∈[cy+20,cy+120] 找亮像素(r,g,b>160)连通域，取 8≤w,h≤18 且近正方形的最右一个 |
| 上传菜单 | 点「+」后在 (px-200,py-300)-(px+200,py-10) 2× OCR 找「上传参考」 |
| 时长入口 | `bar_ocr`：折叠态点「全能参」锚点右侧 chevron ≈ (cx+w/2+16, cy)；展开态找 `^\d+\s*[sS]` 项 |
| 时长弹窗输入框 | OCR「选择视频生成时长」标题位置 → 输入框 ≈ (title.cx+248, title.cy+34)；点击 → Cmd+A → 输数字 → Return |
| 0积分畅用开关 | `G.toggle_on`：全屏 OCR「积分畅用」文本，在其左侧 [cx-75,cx-12]×cy±14 采样蓝色像素(b>170, b-r>70, g>90) 占比 >5%；点击中心 ≈ (cx-39, cy) |
| 提交按钮 | `G.find_submit`：x 1140–1320, y 885–955 内白色圆斑质心（阈值 r,g,b>195；按钮填充约 RGB 217，阈值过高会漏） |
| 顶部 toast | `read_toast`：区域 (420,140)-(1380,280) 2× OCR，含「最多同时/稍后/积分/失败/敏感…」判定 |

## 3. 提示词 @ 芯片

1. 点编辑区（占位文字「参考内容/上传最多/输入文字」，否则点底栏上方约 75pt 处）。
2. `Cmd+A` → `Backspace` 清空。
3. 用 `plan(text)` 切成文本段/引用段；文本段直接 `paste_text`（每段等 ~0.45s）；引用段：
   - `Shift+@` 弹出「引用素材」选择器（1.3s 动画）
   - 在标题下方 150pt 内找文本严格等于 `视频1`/`图片1` 的行（conf≥0.5）并点击
   - `Esc` 关闭选择器
4. 校验：CLI `generation.prompt` 必须 == `expected_concat(parts, {名称: '{{vid:id}}' 或 '{{uri:id}}'})`。引用 kind 由 references 的 `type`（video→vid，其余→uri）决定。

注意：芯片插入后提示词文本区会变长，compose 拉伸/重排；底栏位置可能微移，重新截图定位。

## 4. 上传参考素材

1. 本地素材复制到 `/tmp/dg_upload/<slug>/图片1.png`、`视频1.mp4`（避免中文长路径/空格问题，且文件名即网页引用显示名）。
2. 每个缺的参考依次：`find_plus` → 点「+」→ OCR 菜单点「上传参考内容」→ 文件对话框完整路径打开。
3. 轮询 CLI（最多 40s）直到 `generation.references` 出现该 title。视频注册明显慢（~18s）。
4. 最终 references 标题集合必须 == {图片1, 视频1}。**不要重复上传已存在的参考**（会产生重复引用）。

## 5. 改名与提交

- 改名：收起 compose → 网格 OCR 找到节点自动标题 → 双击 → `Cmd+C` 取剪贴板，必须与自动标题匹配（`_norm` 去除非字母数字汉字；OCR 噪声如 `】・视频02A` 可容忍；同含「视频」且数字串相同也算匹配）→ 粘贴新标题 → Return → CLI 核对目标标题且其余节点标题未变。
- pre-submit 校验：`durationSeconds==目标`、`model=='seedance_2.0_fast_vip'`、`ratio=='9:16'`、`resolution=='720p'`、`outputCount==1`。
- 并发限制：`wait_canvas_idle` 轮询 `node ls`，只要存在 status ∈ {running,queued,pending,processing,generating} 且非本节点，就每 5s 等待。
- 点击提交后 20s 内轮询节点状态变为非 empty（通常 1-2s）。未变化则截图 `read_toast`：
  - 「最多同时/稍后」→ 等 idle 再点（最多 3 次）
  - 其它提示 → 记录 toast 原文并失败退出
- 成功后读取 `resources[0]`：`resourceId / submitId / creditsAmount`，必须 creditsAmount==0。

## 6. 踩坑记录（按发现顺序）

| # | 踩坑 | 现象 | 修复 |
|---|---|---|---|
| 1 | 全屏 OCR 漏菜单 | 「上传参考内容」OCR 为空 | `ocr_region` 裁剪+放大 |
| 2 | 「+」坐标随缩放漂移 | 点空/点到别处 | 连通域 `find_plus` |
| 3 | 文件夹路径上传 | 文件列灰、打开按钮禁用 | 完整文件路径走 Cmd+Shift+G |
| 4 | 视频参考未注册就切节点 | references 丢视频 | 上传后轮询 CLI 确认，逐个上传 |
| 5 | 重复上传图片 | references 重复 | 只上传缺失项 |
| 6 | 时长输入偏移错 | 数字进提示词 | 偏移 (+248,+34)，失败清残留 |
| 7 | drive.key 传 int 崩溃 | TypeError | key() 支持 int 键码 |
| 8 | 画布缩放变化 | 世界变换全失效 | OCR 网格扫描标题 |
| 9 | OCR 噪声/合并 | 标题/底栏项粘连 | `_norm`、`title_match`、收窄 `bar_ocr` 区域 |
| 10 | 提交按钮填充仅 ~217 | 阈值 235 找不到按钮 | 阈值降为 195 |
| 11 | 并发上限 1 | 点提交无反应，顶部 toast「无限生成最多同时支持1个任务，请稍后再试 [消耗108积分生成]」 | `wait_canvas_idle` 预热等待；绝不点扣积分按钮 |
| 12 | 上传视频超高被拒 | toast「视频高度不能超过 2160 像素」，视频参考未注册 | `upload_refs` 自动用 ffmpeg `scale=-2:'min(2160,ih)'` 等比缩到高≤2160 再上传；上传后 6s 读 toast 判拒 |
| 13 | 提示词残留字面量 `@` | `Shift+@` 后芯片前多出一个 `@`，CLI prompt 比预期多 1 字符（如 1020 vs 1019，差异在 `。 @{{vid:`） | `fill_prompt` 校验不一致则清空重填，最多 3 次 |
| 14 | 底栏 y 漂移（面板高度/缩放变化） | 底栏落在 y≈814 或 858 pt，而非 892–948：`bar_ocr` 找不到「全能参」锚点、`find_submit` 固定 y 点空 | 全屏 OCR 找「积分畅用」的 `cy` 作锚点：`bar_ocr` 裁 `cy±pad`；`find_submit(sh, (cy-30, cy+30))` |
| 15 | 提交按钮呈灰色圆圈 | 提示词/参考未填全时按钮是禁用灰色（非白色 blob），`find_submit` 返回 None 属正常 | 提交前已确保 refs+prompt 就绪；调试时别在空提示词面板上找白点 |
| 16 | 「全能参」被 OCR 识别为繁体「全能參」（裁剪放大后） | `"全能参" in text` 匹配不到，报「底栏未找到全能参锚点」 | 统一用 `"全能" in text` 匹配（submit_task 与 drive.find_duration_picker_anchor） |
| 17 | 折叠底栏展开后时长与「全能参考」粘成一项 | OCR 返回 `•1个～全能参考♥8s`，`^\d+\s*[sS]$` 匹配不到 | 先点「全能」项右缘 +16 展开；找不到独立时长项时对该项框裁剪上采样再 OCR 拆出 `8s`（`_duration_cands`） |
| 18 | compose 面板高度随提示词/芯片变长而变高 | 「配色」y 在 540~720pt 间漂移，底栏可在 814/858/922pt；`find_plus` 固定裁剪区找不到「+」 | `find_plus` 的 OCR 区域放宽到 (450,420)-(1300,950)；`bar_ocr`/`find_submit` 始终以「积分畅用」cy 为锚点 |
| 19 | **续跑时 compose 误操作到别的节点**（严重） | 画布同一时刻只有一个 compose，且提交/收起失败会残留；`ensure_compose_open` 若直接复用已开面板，`fill_prompt` 会把 A 任务提示词写进 B 节点（曾污染失败的 06 节点并误传重复 图片1） | `ensure_compose_open` 入口先强制 `close_compose()`（多点兜底，关不掉直接 Fail）；点卡片后用 `_compose_matches` 校验当前编辑器内容与目标节点 CLI prompt 片段/占位符一致，不符则收起重试；新节点流程不受影响 |
| 20 | errorCode 20115（生成后版权校验失败） | 运行 ~22-40 分钟后节点 `failed`，`resources[0].errorCode=20115`，0 积分，无详情 | 平台侧非确定性；**按用户规则不自动重试**：标记生成失败并继续下一个任务，等待用户决策；如用户要求重试再新建节点重新提交 |
| 21 | 画布缩放/平移导致节点不可见（OCR 找不到标题） | 画布会被缩放（21% 适应画布时标题不可 OCR）或拖/滚到空白处；`find_title_ocr` 只在当前视口网格 OCR，报「未找到节点标题」 | `_ensure_zoom_50()`：OCR 左下角缩放标签（如 `50%`），点击后从缩放菜单选「缩放至50%」；仍找不到则开小地图（左下地图图标 `(113,1003)`），`_minimap_node_pts` 按像素灰度（节点灰块 35≤亮度≤80，面板底 32，白框/选中 110+）取粗网格候选点逐个点击跳转；视口外可看顶部 toast「回到节点」一键复位；小地图是否打开用面板底色占比判断 `_minimap_open` |
| 22 | `create_node` 失败「CLI 未出现新节点」 | 左侧工具栏图标位置漂移（视频图标 y 448→461/469pt），固定坐标点到了图片图标/空隙 | `drive.find_toolbar_video_icon`：在工具栏条带按白色像素纵向聚类（T/图片/视频…），取第 3 个图标质心；`create_node` 先 `close_compose()` 再点击 |
| 23 | 空草稿（prompt 为空）无法用提示词校验归属 + 卡片相互重叠 | 早期失败遗留的多个空草稿在画布上堆叠，`_compose_matches` 对空 prompt 只能比对占位符，点到后面的卡片会误操作到别的节点 | 剩余任务优先**新建节点**重跑（新建节点在最上层且自动选中），不再续跑空草稿；若必须续跑，先确认目标卡片在最上层（点击后右侧选中白框） |
| 24 | 改名到 `视频NN` 后重开 compose 却点到旧草稿（同标题重名） | 早期失败/重试遗留的同名节点（如旧 `视频03` 带旧提示词）与新节点重名，`find_title_ocr` 只返回其中一个，`_compose_matches` 校验失败报「打开的不是目标节点」 | 新节点流程改为：新建 → 上传参考 → 设时长 → **趁 compose 还开着直接填提示词并逐字符校验** → 再改名（关闭 compose 后双击自动标题改名）→ 用改名时拿到的卡片位置 `open_compose_at(pos, nid)` 重开 compose 并按提示词内容校验归属 → 提交；从不在改名后靠标题 OCR 找卡片 |
| 25 | 上传参考卡住/后续上传接连失败（"参考 X 上传未在草稿中确认"） | 原生文件对话框出现慢或焦点丢失，`Cmd+Shift+G`/粘贴/Return 没生效，对话框残留挡住后续操作 | `_open_dialog_for` 逐步 OCR 确认状态：等「打开+取消」对话框出现（最多 8s）→ 等「前往」浮层 → 粘贴路径后确认浮层含路径/`dg_upload`（否则重粘）→ Return 直至对话框关闭（「打开+取消」消失），不关直接 Fail；残留对话框可先 Esc |
| 26 | 设时长报「底栏未找到全能参锚点」 | OCR 把折叠底栏的「•1个 全能参考」截断成 `•1个、全`，`"全能" in text` 匹配不到 | 锚点匹配降级：先找 `全能`，没有则找包含 `全` 的底栏项（如 `1个、全`），点击其右缘展开后再读时长项 |
| 27 | 引用候选 OCR 带首尾标点（`，视频1`）→ 芯片插不上/残留字面 `@` | OCR 把候选名前后的分隔符一起读出，`i["text"].strip() == name` 匹配失败；重试时孤立 `@` 叠加成字面量 | `insert_mention` 用 `_clean_ref_ocr()` 去掉首尾非文字字符再匹配；弹层未出现或没有候选时按 `backspace` 删掉刚输入的 `@`；`fill_prompt` 校验不一致仍会整段清空重填 |
| 28 | 点「+」没弹出上传参考菜单，或原 OCR 区找不到「上传参考内容」 | 面板高度/焦点变化，单次点击未命中或 OCR 区域偏小 | `_open_dialog_for` 重试 3 次：每次重新截图、`find_plus` 重定位，OCR 区扩大到 `(px±260, py-360 ~ py+30)`，失败先 `Esc`；点击菜单项后再走原生对话框状态机 |
| 29 | 半成品草稿续跑报「打开的不是目标节点」/提示词归属校验失败 | 草稿已有参考、时长或部分提示词，但 CLI 中 prompt 仍为空/不同，`_compose_matches` 严格校验拦住续跑 | 首选新建节点重跑；必须续跑时用 `submit_task.py --node-id <nid> --resume-loose` 跳过 compose 归属校验（仍需确认当前 compose 就选中的目标卡片），脚本照常重填提示词并做 CLI 逐字符校验 |
| 30 | 画布节点标题杂乱（`视频 1`/`视频 4`/`视频 5`）或需批量标识废弃草稿 | 新建节点自动标题不定、OCR 双击改名偶尔失败 | 只读/元数据 CLI 可安全改名：`dreamina-canvas node edit video --node-id <nid> --project-id $PID --title "视频NN" --format json`（不触发生成、不扣积分），改完 `node ls` 复核 |
| 31 | **前台不是 Chrome 导致所有 GUI 操作打空** | 连续报「find_plus 未定位到 + 按钮」「未找到上传参考内容菜单」「新建节点失败：CLI 未出现新节点」，且任务几秒内 FAIL；截屏发现前台是别的 app（ChatGPT 等） | `ensure_chrome_front()` / `osascript … activate`；`submit_task.ensure_fg()` 已内置前置校验（含标签 URL 校验），失败信息直接指出前台应用 |
| 32 | Chrome 本地网络权限弹窗挡住画布 | 屏幕中央系统弹窗「允许“Google Chrome”查找本地网络中的设备?」，底栏 OCR 找不到、点击全失效 | OCR 找「不允许」按钮点击（或人工关）；之后激活 Chrome。`detect_blocker_dialog()` 会自动识别并 Fail 提示 |
| 33 | `run_batch` 重做时 `skip <id>: already submitted` | `<results-dir>/<id>.json` 还在 | 用 `scripts/prep_redo.py` 归档旧记录/评分/qc/成片并生成只含重做 id 的 tasks json（会把 status 重置为 pending） |
| 34 | 重做后下载/质检不更新 | `collect_outputs` 见到旧 `video-<id>-output.mp4`(>100KB) 直接跳过；`watchdog` 见到旧 `qc/<id>/metrics.json` 不重跑 | `prep_redo.py` 同时归档旧成片与旧 qc 目录；`watchdog` 下一轮自然重新下载+跑 QC |
| 35 | 等待脚本空等 | 只等 submit json；GUI 提交失败不写 json | waiter 加 4 类哨兵：json 出现 / log `FAIL` / 成片+metrics.json / node failed（模板见 §8） |
| 36 | 多模态/自动映射误判时间轴 | 火焰/锅盖/同厨房等相似镜头使 2fps 灰度相关误配（把 out 段火焰配到 src 的另一段火焰），`sheet_cmp` 右列是「映射 src 时间」帧而非同一时刻 | 用 §7 的 0.25s dense 网格目视核对，切点边界用 0.1s 级抽帧确认；结论写清「自动映射 ×××，目视 ×××」 |
| 37 | 遮挡后的参考视频上传后草稿里不出现（网页出现橙色「!」） | 参考分辨率非标准（1008x1792、1016x1806） | 先转码 1080x1920/30fps（`ffmpeg -vf "scale=1080:1920:flags=lanczos,fps=30" -an`）再上传；1080x1920 源片可直接传 |
| 38 | 底栏折叠/续跑报「底栏未找到全能参锚点」或 compose 校验失败 | 底栏折叠成「1个、全」；面板残留 | OCR 找含「全」的底栏项点其右缘（+16pt）展开；确认 compose 已打开后用 `submit_task.py --node-id <nid> --resume-loose` 续跑 |
| 39 | 提示词芯片插不上/校验不一致反复重试 | GUI 时序 flake | 确认 compose 已打开（底栏 OCR 有「全能参考」/节点已选中）后可用 /tmp 胶水脚本填词+提交；前提不满足绝不能跑（cmd+a/backspace 可能删掉节点） |
| 40 | 预处理重编码后帧数/时间戳漂移 | ffmpeg 默认 fps/vsync 重采样 | 包装脚本在输出前注入 `-fps_mode passthrough` 后传给 `cover_export.py --ffmpeg`；切前段按 `analyze.py` 的 `post_start_frame` 精确取帧数 |
| 41 | 旧失败节点改名带「失败」后，上传视频被误报「上传 视频1 被网页拒绝: …失败…」 | `read_toast` 的 OCR 区覆盖画布顶部，把可见节点标题里的「失败」等词当成 toast；`TOAST_KEYS` 含 失败/错误/审核/上限/重试/消耗/不支持… | 失败/作废节点标题一律用「作废」「废弃」等不含 TOAST_KEYS 的词（`NN-整片20115作废`、`NN-前段20115作废`）；改名后重新提交即正常 |
| 42 | 同一任务二次 failed 时 watchdog 不再打印 `FAILED …` | `failed_seen` 按任务 id 去重，同 id 只提示第一次（如 06 整片失败后再前段失败无日志） | 前段/重做重新提交后自行用 `node show` 或 `<results-dir>/<id>.json` 的 nodeId 查状态；别只等 watchdog 日志 |
| 43 | 前段提交连续 GUI 假失败（a1 点时长未出弹窗；a2/a3 `@视频1 芯片插入失败 part1/part5`） | 弹窗时机 + 芯片 OCR flake，约 2/3 概率首次不中 | 串行 loop 设 `MAX_ATTEMPTS=3`，每次失败把新建节点改名 `废弃-<id>-pre<k>` 再重试；需人工兜底时复用 `finish_11.py` 式 salvage 脚本（参数 TID/NID：OCR loose 匹配「视频/图片」+尾号、弹层 header 偏移兜底 `图片1(+10,+40)`/`视频1(0,+88)`），填词校验通过后再 `S.submit(NID, duration)` 并写结果 json |
| 44 | 前段成片 metrics `duration_ok=false`、timeline `covered_frac=0`、jumps 一堆 | `run_qc` 的 target_duration 仍按整片 ceil（如 11 前段 5.088s vs 10）；遮挡参考与原片差异大导致 2fps 灰度相关全误配 | 写 `qc_results` 时 `duration_target` 用前段目标整数秒；用 0.1s「原片前段↔成片」paired 抽帧逐拍核对（11 前段：0–1.3s 同步、1.4s 抬手早 0.15s、1.6–2.7s 手势简化、4.1–4.8s 未闭眼低头） |
| 45 | 提示词 `\n\n` 空行被折叠、提交后 CLI prompt 偏短；或校验 got 比 exp 少 1 字且差异在 `。\n@视频1` | 网页编辑器折叠连续空行；文本段以 `\n` 结尾紧接芯片时该换行被吃掉 | 预生成归一化 `prompt_web.txt`（仅单 `\n`、芯片前不留换行），把 `tasks.json` 的 `prompt_txt` 指过去；源 TXT 不改 |
| 46 | 新画布 `@` 弹层里「视频1」TextOCR conf 常 0.3，`insert_mention(conf≥0.5)` 连挂；`[视频1] no popup header` | 弹层 header=「输入“@”引用素材」，候选行在 header 下约 40px（图片1）/90px（视频1）；弹层偶发未出现 | `insert_mention` 已改：精确同名(conf≥0.45) → 关键词+尾号 loose → header+(10,40)/(0,88) 偏移兜底；`no popup header` 时删孤立 `@` 重试（tries=4） |
| 47 | 串行提交偶发 `no popup header` / `ref failed at part N` / 「点击上传参考内容后原生文件对话框未出现」 | GUI 时序 flake（1220 二批 7 条 11 次失败：01×6、02×3、04/05 各 1） | 串行 loop `MAX_ATTEMPTS=3`：每次失败把新建节点改名 `废弃-<id>-cN`（避开 TOAST_KEYS）再重试；最终 7/7 成功、credits=0 |
| 48 | 单条生成 >30 分钟仍未出片 | 平台排队/波动（1220 二批 07 用 34 分钟仍 success） | 先 `node ls` 确认仍 `running` 再等；不要提前判失败或重复提交 |

## 7. 质检目视核对命令（0.25s dense 网格 / 边界帧）

`qc_video.py` 的 8 帧接触表跨度太大，且 `sheet_cmp.jpg` 右列取的是**自动映射到的 src 时间**（相似镜头会配错）。出现 jumps、缺失切点、身份回退争议时，按下面命令逐段核对（160~200px 宽，11×4 拼图 ≈ 0–10.75s @0.25s）：

```bash
cd "<任务目录>"
# 0.25s 步长 dense 网格（out/src 各做一份）
rm -rf /tmp/insp/<id>/q && mkdir -p /tmp/insp/<id>/q
i=0; for t in $(python3 -c "print(' '.join(f'{x/4:.2f}' for x in range(0,44)))"); do
  ffmpeg -y -loglevel error -ss $t -i video-<id>-output.mp4 -frames:v 1 -vf "scale=160:-1" /tmp/insp/<id>/q/$(printf %02d $i).jpg
  i=$((i+1)); done
cd /tmp/insp/<id>/q && ffmpeg -y -loglevel error -pattern_type glob -i '*.jpg' -vf "tile=11x4" -frames:v 1 /tmp/insp/<id>/dense_out.jpg
# 原片同理（-i 视频1.mp4 → dense_src.jpg）后并排看

# 切点/身份回退边界：0.1s 级单帧
for t in 0.8 1.0 1.05 1.1 7.4 7.5 7.55 7.6; do
  ffmpeg -y -loglevel error -ss $t -i video-<id>-output.mp4 -frames:v 1 -vf "scale=200:-1" /tmp/insp/<id>/b/t_$t.jpg; done
```

判读要点：① 按提示词分段时间逐段核对（如 0–0.05 火焰 / 0.05–6.017 备菜 / 6.017–7.55 火焰 / 7.55–8.5 锅盖菜品 / 8.5–9.45 近景 / 9.45+ 试吃）；② 火焰/特写等「无人镜头」也要看人物发色是否被替换（原片棕发回退是常见扣分点）；③ 强切点实际位置用边界帧判定（如 1.05s、7.55s），别用 1.5s 间隔抽样的假象；④ 蓝发占比（`blue`）只看可见人物段，厨房白背景/青蓝衣服会抬高基线。

## 8. 后台等待脚本模板（waiter）

必须同时监控 4 类哨兵，避免「任务已失败但脚本空等」或「GUI 提交失败没有 json」：

```bash
#!/bin/bash
# wait_<batch>.sh — 等待某任务出片+QC 或失败；变量按需替换
export DREAMINA_PROJECT_ID=<projectId>
CLI=/Users/macbook/.local/bin/dreamina-canvas
TASK_DIR="<任务目录>"; ID=<id>; TAG=<tag>; NID=<nodeId>
while true; do
  if [ -f /tmp/qc_<batch>/$ID/metrics.json ] && [ -f "$TASK_DIR/video-$ID-output.mp4" ]; then
    echo "READY $ID: downloaded+qc $(date +%H:%M:%S)"; break; fi
  if [ -f /tmp/submit_results_<batch>/$ID.json ]; then
    st=$($CLI node show --node-id $NID --project-id $DREAMINA_PROJECT_ID --format json | python3 -c "import sys,json
d=json.load(sys.stdin); n=d['data']['nodes'][0]['node']; r=(n.get('resources') or [{}])[0]; print(n.get('status'), r.get('errorCode',''))")
    case "$st" in failed*) echo "FAILED $ID GEN: $st $(date +%H:%M:%S)"; break;; esac
  elif grep -q "FAIL $ID" /tmp/logs_<batch>/run_batch_$TAG.log 2>/dev/null; then
    echo "FAILED $ID SUBMIT: $(tail -3 /tmp/logs_<batch>/submit_$ID.log | tr '\n' ' ')"; break
  fi
  sleep 30
done
```

运行用后台任务并设足够 `timeout_ms`（如 7200000）；完成后看输出再评分。

## 9. 重做清理脚本（prep_redo.py）

`scripts/prep_redo.py` 自动完成：归档 `submit_results/<id>.json`、`qc_results/<id>.json`、`qc/<id>/`、任务目录旧成片 → 生成只含待重做 id 的 tasks json（status 置 pending）→ 可选 `--rename-old` 把旧节点改名 `旧版<ID>-<tag>-废弃`。用法见 SKILL.md §3.5。

## 10. 同刻 paired 抽帧脚本（qc_pairs.py，自动 timeline 失效时用）

```bash
cd .agents/skills/dreamina-web-submit/scripts
# 0.4s 同刻 paired 网格（左原片 / 右成片，同 t 秒；原片超时长自动钳到末帧前）
python3 qc_pairs.py --tasks /tmp/tasks.json --id 05 --out-dir /tmp/qc_05 \
    --start 0 --end 8.8 --step 0.4 --name cmp_a
# 0.1s 密集边界（伸手大特写 6.6–7.4s、尾段 8.2–9.05s）
python3 qc_pairs.py --tasks /tmp/tasks.json --id 05 --out-dir /tmp/qc_05 \
    --start 6.6 --end 7.4 --step 0.1 --name dense_67
python3 qc_pairs.py --tasks /tmp/tasks.json --id 05 --out-dir /tmp/qc_05 \
    --start 8.2 --end 9.05 --step 0.1 --name dense_end
```

输出 `<out-dir>/<id>/<name>.jpg`（每格左=原片同刻、右=成片；带 `t=秒` 角标）。同源多套换装（外观全变）时 `qc_video.py` 的 2fps 映射整批失效，用此脚本 + `heads.jpg`/`corners.jpg` 目检；另抽 1–2 张全分辨率单帧（`ffmpeg -ss <t> -i video-<id>-output.mp4 -frames:v 1`）确认遮挡条/服装印花等细节。
