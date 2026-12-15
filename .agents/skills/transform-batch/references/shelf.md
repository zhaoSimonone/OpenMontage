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

标题 1–32 字且不得含 `.` 或 `·`，标签 3–5 个不同的非空字符串，角色名必填。`job.status` 必须是 `delivered`，`delivered` 必须依次为该素材目录内的成片与对比，`review.pass` 为布尔真，`review.sha256` 和 `visual.sha256` 都匹配当前成片，`review.compare_sha256` 匹配当前对比。`visual.sha256` 必须由实际目视通过后记录；脚本不会判断视觉质量。

联网时先查 SHA-256，再列举「我的创作」中同角色或时长相差小于 0.04 秒的视频（缺时长也检查）；逐个下载、按 2 fps 解码为 64×64 灰度帧并均匀对齐，平均绝对差小于 3 时停止。远端读取或解码失败也停止。上传后重新读取 ID、名称、文件夹、标签、角色、哈希及字节数，全部一致且本地验收仍有效才合并到 `_batch/uploaded_assets.json`，保留其他任务回执，兼容 `batch_mark_done.py`；该脚本不改名或标记完成。

如果上传后回读或写回执失败，远端可能已有素材；先人工检查服务器，勿盲目重试。校验与上传之间文件可能被其他进程修改，运行期间应避免同时改动交付、manifest 和回执。离线测试：`python3 -m unittest discover -s "$S/../tests" -p test_shelf.py`。
