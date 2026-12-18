#!/usr/bin/env python3
"""把提示词按 @视频1/@图片1 切成「文本段 / 引用芯片」序列，供网页逐个插入 @ 芯片。

用法: python3 plan_prompt.py <prompt.txt> [--json]
输出: 每行 "[T] 文本…" 或 "[R] 视频1"；--json 输出结构化数组。
"""
import json
import re
import sys


def plan(text):
    text = text.strip()
    parts = []
    for tok in re.split(r"(@(?:视频\d+|图片\d+))", text):
        if not tok:
            continue
        m = re.fullmatch(r"@(视频\d+|图片\d+)", tok)
        if m:
            parts.append({"type": "ref", "name": m.group(1)})
        else:
            parts.append({"type": "text", "text": tok})
    return parts


def expected_concat(parts, ref_tokens):
    """ref_tokens: {name: '{{vid:...}}'/'{{uri:...}}'}"""
    return "".join(p["text"] if p["type"] == "text" else ref_tokens[p["name"]] for p in parts)


if __name__ == "__main__":
    path = sys.argv[1]
    parts = plan(open(path, encoding="utf-8").read())
    if "--json" in sys.argv:
        print(json.dumps(parts, ensure_ascii=False, indent=1))
    else:
        for p in parts:
            if p["type"] == "ref":
                print(f"[R] {p['name']}")
            else:
                t = p["text"].replace("\n", "\\n")
                print(f"[T] ({len(t)}ch) {t[:60]}{'…' if len(t) > 60 else ''}")
