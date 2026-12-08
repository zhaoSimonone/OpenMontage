#!/bin/bash
# 贴图还原成片 + 左右对比视频。
#
# 两个必须记住的陷阱：
#   1) overlay 辅助输入的 -framerate 必须与主输入一致，否则 overlay 会多出 1 帧
#      （曾出现 278 帧 / 11.5833s）。
#   2) 底板视频比原片宽时（1088 vs 1080），精灵图按 1:1 贴在 x=0，
#      右侧多出的窄条保持底板原样；不要为了对齐去拉伸精灵图。
set -euo pipefail

BASE="$1"; SPRITE="$2"; WAV="$3"; OUT="$4"
CMP="$5"; REF="$6"
FRAMERATE="${7:-24}"
LAST_OVERLAY_FRAME="${8:-100}"
DUR="${9:-}"
FF="${FFMPEG:-ffmpeg}"
export PATH="/Users/macbook/.cache/ffmpeg-bin/darwin_arm64:$PATH"

if [ -z "$DUR" ]; then
  DUR=$("$FF" -i "$BASE" 2>&1 | sed -n 's/.*Duration: \([0-9:.]*\).*/\1/p' | awk -F: '{print $NF}')
fi

"$FF" -y -hide_banner -loglevel warning \
  -i "$BASE" \
  -framerate "$FRAMERATE" -loop 1 -t "$DUR" -i "$SPRITE" \
  -i "$WAV" \
  -filter_complex "[0:v][1:v]overlay=0:0:enable='lte(n\,${LAST_OVERLAY_FRAME})':format=auto,format=yuv420p[v]" \
  -map "[v]" -map 2:a \
  -c:v libx264 -crf 14 -preset slow -profile:v high -level 4.1 -pix_fmt yuv420p \
  -c:a aac -b:a 192k -ar 44100 -ac 2 \
  -movflags +faststart \
  "$OUT"
echo "== 成片 = $OUT"

"$FF" -y -hide_banner -loglevel warning \
  -i "$REF" -i "$OUT" \
  -filter_complex "\
[0:v]scale=540:960,fps=${FRAMERATE},tpad=stop_mode=clone:stop_duration=1.2,trim=duration=${DUR},setpts=N/${FRAMERATE}/TB,\
drawtext=text='ORIGINAL':x=10:y=8:fontsize=24:fontcolor=white:box=1:boxcolor=black@0.65:boxborderw=6,\
drawtext=text='%{pts\:hms}':x=10:y=906:fontsize=20:fontcolor=yellow:box=1:boxcolor=black@0.65:boxborderw=5[a];\
[1:v]scale=540:960,fps=${FRAMERATE},trim=duration=${DUR},setpts=N/${FRAMERATE}/TB,\
drawtext=text='FINAL':x=10:y=8:fontsize=24:fontcolor=white:box=1:boxcolor=black@0.65:boxborderw=6,\
drawtext=text='%{pts\:hms}':x=10:y=906:fontsize=20:fontcolor=yellow:box=1:boxcolor=black@0.65:boxborderw=5[b];\
[a][b]hstack=inputs=2[v]" \
  -map "[v]" -map 1:a \
  -r "$FRAMERATE" -c:v libx264 -crf 16 -preset medium -pix_fmt yuv420p \
  -c:a copy -movflags +faststart \
  "$CMP"
echo "== 对比视频 = $CMP"
