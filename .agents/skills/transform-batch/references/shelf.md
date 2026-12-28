# 单条 AIGC 上架

`batch_shelf.py` 默认只做本地校验，不登录、不联网、不写回执。必须已有用户对本条上架的授权，才加 `--upload`；不要在用户未授权时运行联网模式。

```bash
python3 "$S/batch_shelf.py" --root "$ROOT" --job <slug>
python3 "$S/batch_shelf.py" --root "$ROOT" --job <slug> --upload
```

默认从本机 `aigc-workbench/skills/aigc-asset-upload/scripts` 加载客户端；其他安装位置可用 `--client-dir`。联网模式需要已登录，`ffmpeg` 和 `ffprobe` 在 PATH。认证失效需由用户交互登录，禁止将密码交给脚本。

`_batch/upload_manifest.json` 使用用户提供的条目，且最终视频绝对路径须唯一匹配：

```json
{"items":[{"path":"/绝对路径/成片.mp4","folder":"我的创作","name":"红色裙装变装","tags":["穿搭","变装","红裙"],"characterName":"角色名"}]}
```

## 名称与原片批次

- AIGC 视频统一使用 `YYMMDD-批次号-原标题`。例如 2026 年 `1218视频/素材/第一批/...` 下的
  `条纹T恤变装菱格女仆装` 会上传为 `261218-1-条纹T恤变装菱格女仆装`。**仅原标题计入 1–32 字**，
  按 Unicode 码点计算，前缀不占额度。原标题不得含 `.` 或 `·`、首尾空白或第二个批次前缀。
- 从 ROOT 的目录名识别 `MMDD视频`、`YYMMDD视频`、`YYYYMMDD视频`（20xx 年）和
  `第一批`、`第十二批`、`第12批` 等。只有月日时默认用本地年份；历史批次用清单顶层
  `"batchPrefix": "261218-1-"` 或已有完整名称固定年份。目录信息不足时必须提供完整前缀。
  路径与前缀冲突、日期无效、批次号非正整数或重复前缀均停止，不猜批次、不截断。
- 默认按条读取清单，在内存中补齐名称，正确前缀只保留一次。离线预览、上传、远端回读和回执均用完整名。
  如需跨会话固定前缀，执行 `python3 "$S/batch_shelf.py" --root "$ROOT" --normalize-manifest`。
  该命令只在整批标题校验通过后写回顶层 `batchPrefix` 和各条 `name`，保留其他字段，不联网、不改本地视频名。
- 原 ID 替换使用 `--upload --replace`，写入前核对远端 ID 及完整名称。替换文件不会改远端标题，
  旧名称不符时先停止。外部上传客户端与 AIGC 服务端也须支持前缀免计，遇旧版拒绝时不得缩短原标题或去掉前缀。

## 验收与回读

标签 3–5 个不同的非空字符串，角色名必填。`job.status` 必须是 `delivered`，`delivered` 必须依次为该素材目录内的成片与对比，`review.pass` 为布尔真，`review.sha256` 和 `visual.sha256` 都匹配当前成片，`review.compare_sha256` 匹配当前对比。`visual.sha256` 必须由实际目视通过后记录；脚本不会判断视觉质量。

联网时默认只做 SHA-256 精确去重（`check-hashes`），不列举「我的创作」也不下载候选成片；只有显式传 `--visual-dedupe` 才进行画面查重：列举「我的创作」中同角色或时长相差小于 0.04 秒的视频（缺时长也检查），按「同角色且时长接近 → 时长接近 → 同角色 → 仅缺时长」优先级取**最多 3 条**最相近的候选，逐个下载、按 2 fps 解码为 64×64 灰度帧并均匀对齐，平均绝对差小于 3 时停止。候选解码帧按素材 ID/哈希/大小缓存在 `_batch/shelf-frame-cache/`，同一批多个任务复用，不重复下载同一素材；磁盘不可写时跳过缓存。远端读取或解码失败也停止。上传后重新读取 ID、名称、文件夹、标签、角色、哈希及字节数，全部一致且本地验收仍有效才合并到 `_batch/uploaded_assets.json`，保留其他任务回执，兼容 `batch_mark_done.py`；该脚本不改名或标记完成。

如果上传后回读或写回执失败，远端可能已有素材；先人工检查服务器，勿盲目重试。校验与上传之间文件可能被其他进程修改，运行期间应避免同时改动交付、manifest 和回执。离线测试：`python3 -m unittest discover -s "$S/../tests" -p test_shelf.py`。
