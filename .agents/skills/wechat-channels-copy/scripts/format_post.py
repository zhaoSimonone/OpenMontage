"""Format one WeChat Channels caption for copying."""
import argparse

FIXED = ("OOC致歉", "换装", "cosplay", "舞蹈", "蕾姆", "蓝色恋人")


def format_post(caption, tags):
    caption = caption.strip()
    if not caption or len(caption.splitlines()) != 1 or "#" in caption:
        raise ValueError("文案须为非空单行，标签单独填写")
    if not 4 <= len(tags) <= 6:
        raise ValueError("需要 4–6 个动态标签")
    all_tags = (*tags, *FIXED)
    if any(not t or "#" in t or any(c.isspace() for c in t) for t in tags):
        raise ValueError("标签不能为空或含空格、井号")
    if len(set(t.casefold() for t in all_tags)) != len(all_tags):
        raise ValueError("标签重复")
    return caption + "\n\n" + "".join("#" + t for t in all_tags)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("caption")
    parser.add_argument("tags", nargs="+")
    args = parser.parse_args()
    try:
        print(format_post(args.caption, args.tags))
    except ValueError as exc:
        parser.error(str(exc))
