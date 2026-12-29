# 原神观测枢 Wiki 图标库（`wiki_icons/`）

从 [原神观测枢 Wiki 百科](https://baike.mihoyo.com/ys/obc/) 全量采集的图鉴图标与索引。

- 采集时间：2026-12-24
- 采集方式：**本地 Python + Selenium + Chrome（headless 模式）**：Chrome 打开观测枢首页后，在页面上下文内调用站内 blackboard 接口（`getChannelTree` 与 `home/content/list`）获取频道树和条目列表；列表数据全部经 Selenium 采集。
- 图标下载：对列表中 `icon` 字段的 CDN 原图并发下载（12 线程），按内容 SHA-256 去重存盘；支持断点续采。
- 覆盖范围：观测枢「图鉴」频道下**全部 30 个子频道**、**14,329 个条目**，全部条目均有图标；唯一图标 URL 12,559 个，按内容去重后落盘 **10,105 个图标文件**，共 **689.4 MB**。

## 目录结构

```
wiki_icons/
├── collect_wiki_icons.py   # 采集脚本（lists / icons / index / all）
├── query_wiki_icons.py     # 索引查询脚本
├── index.json              # 主索引：14,329 个条目（含文件映射、尺寸、标签、详情链接）
├── name_index.json         # 名称 → 条目下标 检索表
├── icons.csv               # 表格式索引（UTF-8 BOM，可直接用 Excel 打开）
├── stats.json              # 总体与分频道统计
├── icons/                  # 图标文件（按内容 SHA-256 去重）
│   └── {sha256[:2]}/{sha256}.{png|jpg}
├── raw/                    # 原始抓取数据：channel_tree.json、channels.json、list_{频道id}.json
└── state/downloads.json    # URL → 文件/哈希/尺寸 的下载缓存（断点续采用）
```

## 分频道一览

| 频道 | 条目 | 去重图标 | 说明 |
|---|---:|---:|---|
| 角色 (25) | 140 | 140 | 角色头像（社区/观测枢图标） |
| 角色逸闻 (261) | 69 | 69 | |
| 武器 (5) | 255 | 255 | 各星级武器图标 |
| 圣遗物 (218) | 65 | 65 | 圣遗物套装图标 |
| 「灰眸」(278) | 26 | 19 | |
| 组织 (255) | 39 | 39 | |
| 敌人 (6) | 427 | 406 | 怪物/首领头像 |
| 地图文本 (251) | 724 | 724 | |
| 成就 (252) | 1,691 | 76 | 成就类别图标（多数条目共享） |
| 食物 (21) | 330 | 330 | 料理图标 |
| 头像 (244) | 36 | 36 | |
| 背包 (13) | 2,098 | 1,860 | 材料/道具图标 |
| 活动 (105) | 283 | 199 | |
| 任务 (43) | 1,136 | 133 | |
| 动物 (49) | 229 | 228 | |
| 书籍 (68) | 96 | 93 | |
| 冒险家协会 (55) | 293 | 12 | |
| NPC&商店 (20) | 2,463 | 2,463 | NPC 头像 |
| 地区供奉&聚所 (276) | 23 | 22 | |
| 秘境 (54) | 78 | 77 | |
| 洞天 (130) | 2,445 | 2,441 | 摆设/家具图标 |
| 深境螺旋 (65) | 14 | 1 | |
| 幻想真境剧诗 (249) | 27 | 23 | |
| 幽境危战 (275) | 14 | 2 | |
| 名片 (109) | 295 | 295 | 名片图标 |
| 装扮 (211) | 56 | 54 | |
| 教程 (227) | 761 | 9 | |
| 酒馆挑战 (260) | 60 | 30 | |
| 空月之歌 (257) | 32 | 32 | |
| 角色彩蛋 (279) | 124 | 124 | |

尺寸以 `256x256`（3,333 条）为主，其次 `150x150`（1,207）、`196x196`（849）、`64x64`（754）、`123x128`（591）等，均为原图原始尺寸未缩放。

## 索引字段（`index.json`）

顶层：`schema`、`generated_at`、`source`、`stats`、`channels`、`entries`。

`entries[]` 每个条目：

| 字段 | 含义 |
|---|---|
| `id` | `{频道id}:{content_id}` |
| `channel_id` / `channel` | 所属频道 id 与中文名 |
| `content_id` | 观测枢条目 id |
| `title` | 条目名称 |
| `aliases` | 别名列表 |
| `summary` | 副标题/简介 |
| `tags` | 筛选标签，如 `元素/火`、`类型/BOSS`、`星级/五星`（来自条目 `ext.filter`） |
| `icon_url` | 原始图标 URL |
| `icon_file` | 本地文件相对路径，如 `icons/ab/ab...png` |
| `icon_sha256` / `bytes` / `width` / `height` | 内容哈希、字节数、像素宽高 |
| `gallery` | 条目 `ext.picture` 中的图库大图 URL（未下载，仅记录） |
| `detail_url` | 观测枢详情页链接 |

## 使用

查询：

```bash
python wiki_icons/query_wiki_icons.py 派蒙
python wiki_icons/query_wiki_icons.py --channel 敌人 BOSS --limit 10
python wiki_icons/query_wiki_icons.py --tag 元素/火 --channel 角色 --json
```

按名称检索（脚本内）：

```python
import json
from pathlib import Path
root = Path("wiki_icons")
index = json.loads((root / "index.json").read_text(encoding="utf-8"))
name_map = json.loads((root / "name_index.json").read_text(encoding="utf-8"))
hits = [index["entries"][i] for i in name_map.get("派蒙", [])]
# hits[0]["icon_file"] → "icons/xx/xxxx.png"
```

重新采集 / 断点续采：

```bash
python wiki_icons/collect_wiki_icons.py lists   # Selenium Chrome 重新抓取列表（已有 raw 会自动跳过；--force 强制重抓）
python wiki_icons/collect_wiki_icons.py icons   # 下载缺失图标（已缓存的 URL 跳过）
python wiki_icons/collect_wiki_icons.py index   # 重新生成索引与统计
python wiki_icons/collect_wiki_icons.py all     # 一条龙
```

依赖（系统全局 Python 环境）：`selenium`、`pillow`；Chrome 已安装时 Selenium Manager 自动匹配驱动（本次使用 Chrome 162 + selenium 4.55）。

## 备注

- 观测枢页面是 Nuxt SPA，直接请求页面只能拿到空壳；站内 API 的 CORS 策略不允许携带凭证，因此脚本在 Selenium 页面上下文里以 `credentials: 'omit'` 调用接口。
- 列表接口一次返回频道全量条目（`page`/`size` 等参数无效），且所有条目的 `icon` 字段均非空。
- 图标去重规则：先按 URL 去重下载缓存，落盘时再按内容 SHA-256 去重（不同 URL 可能指向同一图片，如成就/任务/教程类共用图标）；`index.json` 的每个条目都保留自己的 `icon_file` 指向去重后的文件。
- 详情页内还有角色立绘、怪物图库等大图（`gallery` 字段已记录 URL 未下载），不属于图标范围；如需角色命座/天赋小图标等详情页资源，可作为后续扩展。
