# -*- coding: utf-8 -*-
"""查询已采集的原神 wiki 图标索引。

示例：
    python wiki_icons/query_wiki_icons.py 派蒙
    python wiki_icons/query_wiki_icons.py --channel 敌人 BOSS
    python wiki_icons/query_wiki_icons.py --tag 元素/火 --limit 20
    python wiki_icons/query_wiki_icons.py --channel 角色 --json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent


def main() -> None:
    ap = argparse.ArgumentParser(description="查询 wiki_icons 索引")
    ap.add_argument("keyword", nargs="*", help="按标题/别名/简介模糊搜索")
    ap.add_argument("--channel", help="频道名或频道 id 过滤")
    ap.add_argument("--tag", action="append", default=[], help="标签过滤（可多次），如 元素/火")
    ap.add_argument("--limit", type=int, default=30)
    ap.add_argument("--json", action="store_true", help="输出 JSON 行")
    args = ap.parse_args()

    index = json.loads((ROOT / "index.json").read_text(encoding="utf-8"))
    entries = index["entries"]
    kw = " ".join(args.keyword).strip().lower()

    rows = []
    for e in entries:
        if args.channel and str(e["channel_id"]) != str(args.channel) and e["channel"] != args.channel:
            continue
        if args.tag and not all(t in e["tags"] for t in args.tag):
            continue
        if kw:
            hay = " ".join([e["title"], " ".join(e["aliases"]), e["summary"], " ".join(e["tags"])]).lower()
            if kw not in hay:
                continue
        rows.append(e)

    rows = rows[: args.limit]
    if args.json:
        for e in rows:
            print(json.dumps(e, ensure_ascii=False))
        return
    print(f"匹配 {len(rows)} 条（共 {len(entries)} 条）")
    for e in rows:
        print(
            f"- [{e['channel']}] {e['title']}  ({e['width']}x{e['height']}, {e['bytes']}B)\n"
            f"    id={e['id']}  summary={e['summary']}\n"
            f"    tags={', '.join(e['tags'])}\n"
            f"    file={e['icon_file']}\n"
            f"    detail={e['detail_url']}"
        )


if __name__ == "__main__":
    main()
