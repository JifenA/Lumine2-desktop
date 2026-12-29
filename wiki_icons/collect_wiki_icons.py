# -*- coding: utf-8 -*-
"""原神观测枢 Wiki 图鉴图标采集器。

采集方式：本地 Python + Selenium + Chrome（headless）。
- 阶段 lists：启动 Chrome 打开观测枢页面，在页面上下文内调用站内 blackboard API
  （getChannelTree / home/content/list），抓取全部图鉴频道的条目列表（含 icon URL）。
- 阶段 icons：根据列表中的 icon URL 并发下载图标，按内容 SHA-256 去重存盘（可断点续采）。
- 阶段 index：生成 index.json / icons.csv / stats.json。

用法：
    python wiki_icons/collect_wiki_icons.py lists
    python wiki_icons/collect_wiki_icons.py icons
    python wiki_icons/collect_wiki_icons.py index
    python wiki_icons/collect_wiki_icons.py all      # 一条龙

依赖：selenium（系统 Python 环境）、pillow（可选，用于校验图片与读取尺寸）。
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone, timedelta
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent
RAW = ROOT / "raw"
ICONS = ROOT / "icons"
STATE = ROOT / "state"

HOME = "https://baike.mihoyo.com/ys/obc/?bbs_presentation_style=no_header"
API_BASE = "https://act-api-takumi-static.mihoyo.com/common/blackboard/ys_obc/v1"
TREE_URL = f"{API_BASE}/getChannelTree?app_sn=ys_obc"
LIST_URL = API_BASE + "/home/content/list?app_sn=ys_obc&channel_id={cid}"
DETAIL_URL = "https://baike.mihoyo.com/ys/obc/content/{cid}/detail"
GEN_ROOT_ID = 189  # 「图鉴」频道
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
TZ = timezone(timedelta(hours=8))

FETCH_TEXT_JS = """
const cb = arguments[arguments.length - 1];
const url = arguments[0];
fetch(url, {credentials: 'omit'})
  .then(r => r.text().then(t => cb({status: r.status, text: t})))
  .catch(e => cb({status: 0, text: String(e)}));
"""


def now_iso() -> str:
    return datetime.now(TZ).isoformat(timespec="seconds")


def ensure_dirs() -> None:
    for p in (RAW, ICONS, STATE):
        p.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# 阶段 A：Selenium Chrome 抓取频道树与列表
# ---------------------------------------------------------------------------
def make_driver(headful: bool = False):
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options

    opts = Options()
    if not headful:
        opts.add_argument("--headless=new")
    opts.add_argument("--window-size=1440,1000")
    opts.add_argument("--disable-gpu")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--lang=zh-CN")
    opts.add_argument("--log-level=3")
    opts.page_load_strategy = "eager"
    driver = webdriver.Chrome(options=opts)
    driver.set_page_load_timeout(60)
    driver.set_script_timeout(40)
    return driver


def browser_fetch(driver, url: str, retries: int = 4) -> dict:
    """在页面上下文内 fetch 一个 GET URL，返回 {status, text}。"""
    last = None
    for attempt in range(retries):
        try:
            res = driver.execute_async_script(FETCH_TEXT_JS, url)
        except Exception as exc:  # noqa: BLE001
            last = {"status": 0, "text": f"webdriver error: {exc}"}
        else:
            if res and res.get("status") == 200 and res.get("text"):
                return res
            last = res
        time.sleep(1.0 + attempt * 1.5)
    return last or {"status": 0, "text": "unknown error"}


def open_home(driver) -> None:
    try:
        driver.get(HOME)
    except Exception as exc:  # noqa: BLE001
        print(f"  页面加载提示：{type(exc).__name__}: {str(exc)[:120]}（继续等待）", flush=True)
    for _ in range(40):
        try:
            state = driver.execute_script("return document.readyState")
        except Exception:  # noqa: BLE001
            state = None
        if state == "complete":
            break
        time.sleep(0.5)
    time.sleep(3.0)


def is_ok_payload(res: dict) -> bool:
    if not res or res.get("status") != 200:
        return False
    try:
        j = json.loads(res["text"])
    except Exception:  # noqa: BLE001
        return False
    return j.get("retcode") == 0 and j.get("data") is not None


def find_gen_node(tree_payload: dict) -> dict:
    root = tree_payload.get("data") or {}

    def walk(node):
        if node.get("channel_id") == GEN_ROOT_ID:
            return node
        for child in node.get("children") or []:
            hit = walk(child)
            if hit:
                return hit
        return None

    node = walk(root)
    if node:
        return node
    # 兜底：按名称查找
    def walk_name(n):
        if n.get("name") == "图鉴":
            return n
        for ch in n.get("children") or []:
            hit = walk_name(ch)
            if hit:
                return hit
        return None

    node = walk_name(root)
    if not node:
        raise RuntimeError("未在频道树中找到「图鉴」频道")
    return node


def stage_lists(delay: float = 0.3, headful: bool = False, force: bool = False) -> None:
    ensure_dirs()
    print("== 阶段 A：Selenium Chrome 抓取频道树与条目列表 ==", flush=True)
    driver = make_driver(headful)
    try:
        open_home(driver)
        print(f"页面已打开：{HOME}", flush=True)

        tree_path = RAW / "channel_tree.json"
        tree = None
        if tree_path.exists() and not force:
            try:
                tree = json.loads(tree_path.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                tree = None
        if tree is None:
            res = browser_fetch(driver, TREE_URL)
            if not is_ok_payload(res):
                raise RuntimeError(f"getChannelTree 失败: {res.get('status')} {str(res.get('text'))[:200]}")
            tree_path.write_text(res["text"], encoding="utf-8")
            tree = json.loads(res["text"])
            print(f"已保存频道树：{tree_path.name}", flush=True)
        gen = find_gen_node(tree)
        subs = gen.get("children") or []
        print(f"图鉴频道 [{gen.get('channel_id')}] {gen.get('name')} 子频道数：{len(subs)}", flush=True)

        meta = {
            "fetched_at": now_iso(),
            "source": HOME,
            "api": API_BASE,
            "root": {"id": gen.get("channel_id"), "name": gen.get("name")},
            "channels": [],
            "skipped": [],
        }
        for idx, ch in enumerate(subs, 1):
            cid = ch["channel_id"]
            name = ch.get("name") or str(cid)
            meta["channels"].append({"id": cid, "name": name})
            out = RAW / f"list_{cid}.json"
            if out.exists() and not force:
                try:
                    old = json.loads(out.read_text(encoding="utf-8"))
                    if is_ok_payload({"status": 200, "text": json.dumps(old)}):
                        n_items = len(old["data"]["list"][0].get("list") or [])
                        print(f"  [{idx:02d}/{len(subs)}] [{cid}] {name} 已存在，跳过（{n_items} 条）", flush=True)
                        continue
                except Exception:  # noqa: BLE001
                    pass

            res = None
            for attempt in range(3):
                res = browser_fetch(driver, LIST_URL.format(cid=cid))
                if not is_ok_payload(res):
                    time.sleep(2.0 + attempt * 2.0)
                    continue
                payload = json.loads(res["text"])
                lst = (payload.get("data") or {}).get("list") or []
                items = (lst[0].get("list") if lst else None) or []
                if not items and attempt < 2:
                    # 偶发空列表：重新打开首页后再试
                    open_home(driver)
                    time.sleep(1.0)
                    continue
                if not items:
                    meta["skipped"].append({"id": cid, "name": name, "reason": "empty"})
                    print(f"  [{idx:02d}/{len(subs)}] [{cid}] {name} 空列表，跳过", flush=True)
                    res = None
                    break
                out.write_text(res["text"], encoding="utf-8")
                print(f"  [{idx:02d}/{len(subs)}] [{cid}] {name} 抓到 {len(items)} 条", flush=True)
                break
            else:
                meta["skipped"].append({"id": cid, "name": name, "reason": "fetch_failed"})
                print(f"  [{idx:02d}/{len(subs)}] [{cid}] {name} 抓取失败", flush=True)
            time.sleep(delay)

        (RAW / "channels.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        print("频道元数据已写入 raw/channels.json", flush=True)
    finally:
        driver.quit()


# ---------------------------------------------------------------------------
# 通用：解析列表条目
# ---------------------------------------------------------------------------
def parse_ext(raw_ext) -> tuple[list[str], list[str]]:
    """从条目 ext 中提取筛选标签与图库图片 URL。"""
    tags: list[str] = []
    gallery: list[str] = []
    if not raw_ext:
        return tags, gallery
    try:
        ext = json.loads(raw_ext) if isinstance(raw_ext, str) else raw_ext
    except Exception:  # noqa: BLE001
        return tags, gallery
    if not isinstance(ext, dict):
        return tags, gallery
    for box in ext.values():
        if not isinstance(box, dict):
            continue
        f = box.get("filter")
        if isinstance(f, dict):
            txt = f.get("text")
            if isinstance(txt, str):
                try:
                    parsed = json.loads(txt)
                    if isinstance(parsed, list):
                        tags.extend(str(x) for x in parsed)
                except Exception:  # noqa: BLE001
                    pass
            elif isinstance(txt, list):
                tags.extend(str(x) for x in txt)
        pic = box.get("picture")
        if isinstance(pic, dict):
            for u in pic.get("list") or []:
                if isinstance(u, str) and u.startswith("http"):
                    gallery.append(u)
    # 去重且保序
    tags = list(dict.fromkeys(tags))
    gallery = list(dict.fromkeys(gallery))
    return tags, gallery


def load_entries() -> list[dict]:
    channels_path = RAW / "channels.json"
    if not channels_path.exists():
        raise RuntimeError("缺少 raw/channels.json，请先运行 lists 阶段")
    meta = json.loads(channels_path.read_text(encoding="utf-8"))
    entries: list[dict] = []
    for ch in meta["channels"]:
        p = RAW / f"list_{ch['id']}.json"
        if not p.exists():
            continue
        payload = json.loads(p.read_text(encoding="utf-8"))
        nodes = (payload.get("data") or {}).get("list") or []
        for node in nodes[:1]:
            for it in node.get("list") or []:
                tags, gallery = parse_ext(it.get("ext"))
                alias = it.get("alias_name") or ""
                entries.append(
                    {
                        "channel_id": ch["id"],
                        "channel": ch["name"],
                        "content_id": str(it.get("content_id") or ""),
                        "title": (it.get("title") or "").strip(),
                        "summary": (it.get("summary") or "").strip(),
                        "aliases": [a.strip() for a in alias.replace("，", ",").replace("/", ",").split(",") if a.strip()],
                        "tags": tags,
                        "icon_url": (it.get("icon") or "").strip(),
                        "gallery": gallery,
                        "detail_url": DETAIL_URL.format(cid=it.get("content_id") or ""),
                    }
                )
    return entries


# ---------------------------------------------------------------------------
# 阶段 B：下载图标（SHA-256 去重、断点续采）
# ---------------------------------------------------------------------------
def ext_from(url: str, content_type: str) -> str:
    ct = (content_type or "").split(";")[0].strip().lower()
    mapping = {
        "image/png": ".png",
        "image/jpeg": ".jpg",
        "image/webp": ".webp",
        "image/gif": ".gif",
        "image/svg+xml": ".svg",
        "image/bmp": ".bmp",
    }
    if ct in mapping:
        return mapping[ct]
    path = urllib.parse.urlparse(url).path
    suffix = Path(path).suffix.lower()
    if suffix in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".bmp"):
        return ".jpg" if suffix == ".jpeg" else suffix
    return ".png"


def image_size(data: bytes) -> tuple[int | None, int | None]:
    try:
        from PIL import Image

        with Image.open(io.BytesIO(data)) as im:
            im.verify()
        with Image.open(io.BytesIO(data)) as im:
            return int(im.width), int(im.height)
    except Exception:  # noqa: BLE001
        return None, None


def fetch_binary(url: str, timeout: float = 25.0, retries: int = 3) -> tuple[bytes | None, str, str | None]:
    last_err = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": UA,
                    "Referer": "https://baike.mihoyo.com/",
                    "Accept": "image/avif,image/webp,image/png,image/*,*/*;q=0.8",
                },
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = resp.read()
                ct = resp.headers.get("Content-Type") or ""
                if resp.status == 200 and data:
                    return data, ct, None
                last_err = f"HTTP {resp.status}"
        except Exception as exc:  # noqa: BLE001
            last_err = str(exc)
        time.sleep(0.6 + attempt * 0.8)
    return None, "", last_err


def stage_icons(workers: int = 8) -> None:
    ensure_dirs()
    print("== 阶段 B：下载图标（按内容 SHA-256 去重）==", flush=True)
    entries = load_entries()
    urls = list(dict.fromkeys(e["icon_url"] for e in entries if e["icon_url"]))
    print(f"条目 {len(entries)} 个，唯一图标 URL {len(urls)} 个", flush=True)

    cache_path = STATE / "downloads.json"
    cache = {}
    if cache_path.exists():
        try:
            cache = json.loads(cache_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            cache = {}
    todo = [u for u in urls if u not in cache or not cache[u].get("sha256")]
    print(f"已缓存 {len(urls) - len(todo)} 个，待下载 {len(todo)} 个，线程 {workers}", flush=True)

    lock = threading.Lock()
    failures: dict[str, str] = {}
    done = 0
    t0 = time.time()

    def work(url: str):
        data, ct, err = fetch_binary(url)
        if data is None:
            return url, None, err
        digest = hashlib.sha256(data).hexdigest()
        ext = ext_from(url, ct)
        rel = f"icons/{digest[:2]}/{digest}{ext}"
        target = ROOT / rel
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        w, h = image_size(data)
        return url, {"file": rel, "sha256": digest, "bytes": len(data), "width": w, "height": h, "content_type": ct}, None

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(work, u): u for u in todo}
        for fut in as_completed(futures):
            url = futures[fut]
            try:
                u, info, err = fut.result()
            except Exception as exc:  # noqa: BLE001
                u, info, err = url, None, str(exc)
            with lock:
                done += 1
                if info:
                    cache[u] = info
                else:
                    failures[u] = err or "unknown"
                if done % 200 == 0 or done == len(todo):
                    elapsed = time.time() - t0
                    rate = done / elapsed if elapsed > 0 else 0
                    print(
                        f"  进度 {done}/{len(todo)}  成功缓存 {len(cache)}  失败 {len(failures)}  {rate:.1f} 张/秒",
                        flush=True,
                    )
                if done % 500 == 0:
                    cache_path.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")

    cache_path.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
    if failures:
        (STATE / "download_failures.json").write_text(
            json.dumps(failures, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    print(f"下载完成：缓存 {len(cache)} / URL {len(urls)}，失败 {len(failures)}", flush=True)
    if failures:
        print("失败 URL 见 state/download_failures.json；重新运行 icons 阶段会重试失败项。", flush=True)


# ---------------------------------------------------------------------------
# 阶段 C：生成索引
# ---------------------------------------------------------------------------
def stage_index() -> None:
    ensure_dirs()
    print("== 阶段 C：生成索引 ==", flush=True)
    entries = load_entries()
    cache_path = STATE / "downloads.json"
    cache = {}
    if cache_path.exists():
        cache = json.loads(cache_path.read_text(encoding="utf-8"))
    else:
        print("警告：未找到 state/downloads.json，索引将缺少文件信息", flush=True)

    channels_order = list(dict.fromkeys((e["channel_id"], e["channel"]) for e in entries))
    out_entries = []
    missing = 0
    for e in entries:
        info = cache.get(e["icon_url"]) if e["icon_url"] else None
        rec = dict(e)
        rec["id"] = f"{e['channel_id']}:{e['content_id']}"
        rec.pop("channel_id", None)
        rec["channel_id"] = e["channel_id"]
        if info:
            rel = info["file"]
            rec["icon_file"] = rel
            rec["icon_sha256"] = info["sha256"]
            rec["bytes"] = info["bytes"]
            rec["width"] = info.get("width")
            rec["height"] = info.get("height")
            if not (ROOT / rel).exists():
                rec["icon_file"] = None
                missing += 1
        else:
            rec["icon_file"] = None
            missing += 1
        out_entries.append(rec)

    files = [p for p in ICONS.rglob("*") if p.is_file()]
    total_bytes = sum(p.stat().st_size for p in files)

    per_channel = []
    for cid, cname in channels_order:
        sub = [r for r in out_entries if r["channel_id"] == cid]
        files_set = {r["icon_file"] for r in sub if r["icon_file"]}
        per_channel.append(
            {
                "channel_id": cid,
                "channel": cname,
                "entries": len(sub),
                "unique_icons": len(files_set),
                "with_icon": sum(1 for r in sub if r["icon_file"]),
                "bytes": sum(r.get("bytes") or 0 for r in sub if r["icon_file"]),
            }
        )

    # 尺寸分布
    size_dist: dict[str, int] = {}
    for r in out_entries:
        if r.get("width") and r.get("height"):
            k = f"{r['width']}x{r['height']}"
            size_dist[k] = size_dist.get(k, 0) + 1
    top_sizes = sorted(size_dist.items(), key=lambda kv: -kv[1])[:12]

    generated = now_iso()
    stats = {
        "generated_at": generated,
        "source": HOME,
        "collector": "python selenium chrome (headless) + page-context fetch",
        "channels": len(channels_order),
        "entries": len(entries),
        "entries_with_icon": sum(1 for r in out_entries if r["icon_file"]),
        "entries_missing_file": missing,
        "icon_files": len(files),
        "icon_bytes": total_bytes,
        "icon_mb": round(total_bytes / 1024 / 1024, 2),
        "size_top": top_sizes,
        "per_channel": per_channel,
    }
    index = {
        "schema": 1,
        "generated_at": generated,
        "source": HOME,
        "stats": stats,
        "channels": [{"id": cid, "name": cname} for cid, cname in channels_order],
        "entries": out_entries,
    }
    (ROOT / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    (ROOT / "stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")

    # 名称检索表
    name_map: dict[str, list[int]] = {}
    for i, r in enumerate(out_entries):
        for key in [r["title"]] + r.get("aliases", []):
            if key:
                name_map.setdefault(key, []).append(i)
    (ROOT / "name_index.json").write_text(
        json.dumps(name_map, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
    )

    # CSV（Excel 可直接打开）
    csv_path = ROOT / "icons.csv"
    cols = [
        "id", "channel_id", "channel", "content_id", "title", "aliases", "summary", "tags",
        "icon_file", "width", "height", "bytes", "icon_url", "detail_url", "icon_sha256",
    ]
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for r in out_entries:
            w.writerow([
                r.get("id"), r.get("channel_id"), r.get("channel"), r.get("content_id"), r.get("title"),
                "|".join(r.get("aliases") or []), r.get("summary"), "|".join(r.get("tags") or []),
                r.get("icon_file"), r.get("width"), r.get("height"), r.get("bytes"), r.get("icon_url"),
                r.get("detail_url"), r.get("icon_sha256"),
            ])

    print(json.dumps({k: v for k, v in stats.items() if k != "per_channel"}, ensure_ascii=False, indent=2), flush=True)
    print("生成：index.json / stats.json / name_index.json / icons.csv", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser(description="原神观测枢 Wiki 图标采集器（Selenium + Chrome）")
    ap.add_argument("stage", choices=["lists", "icons", "index", "all"], help="执行阶段")
    ap.add_argument("--workers", type=int, default=8, help="图标下载并发线程数")
    ap.add_argument("--delay", type=float, default=0.3, help="列表请求间隔秒")
    ap.add_argument("--headful", action="store_true", help="使用有界面 Chrome（调试用）")
    ap.add_argument("--force", action="store_true", help="忽略已缓存的列表重新抓取")
    args = ap.parse_args()

    if args.stage in ("lists", "all"):
        stage_lists(delay=args.delay, headful=args.headful, force=args.force)
    if args.stage in ("icons", "all"):
        stage_icons(workers=args.workers)
    if args.stage in ("index", "all"):
        stage_index()


if __name__ == "__main__":
    main()
