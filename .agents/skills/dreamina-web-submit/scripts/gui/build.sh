#!/bin/bash
# 编译 GUI 自动化小工具到指定目录（默认 /tmp/dreamina-gui）
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
BIN="${1:-/tmp/dreamina-gui}"
mkdir -p "$BIN"
for t in click rclick dclick key2 setclip scroll scroll2 drag; do
  swiftc -O "$DIR/$t.swift" -o "$BIN/$t"
done
swiftc -O "$DIR/ocr.swift" -framework Vision -framework AppKit -o "$BIN/ocr"
echo "built into $BIN"
ls -1 "$BIN"
