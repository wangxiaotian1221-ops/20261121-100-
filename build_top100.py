"""汇总 Trending 周榜候选池，按「本周新增 star」排出 Top 100，并生成 README 与数据文件。

用法: python build_top100.py
输入: data/trending_raw.json
输出: data/top100.json, data/top100.csv, README.md
"""
import csv
import json
import os
from collections import Counter
from datetime import datetime, timezone, timedelta

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")

TOP_N = 100


def load():
    with open(os.path.join(DATA, "trending_raw.json"), encoding="utf-8") as f:
        raw = json.load(f)
    return raw


def build_pool(raw):
    pool = {}
    pages_used = []
    for page, meta in raw["pages"].items():
        items = meta["items"]
        if not items:
            continue
        weekly = [i for i in items if i.get("period") == "this week"]
        if not weekly:
            # 跳过日榜页面（period 为 today）
            continue
        pages_used.append(page)
        for it in items:
            if it.get("period") != "this week" or not it.get("stars_gained"):
                continue
            key = it["full_name"].lower()
            cur = pool.get(key)
            if cur is None:
                pool[key] = dict(it)
                pool[key]["seen_in"] = [page]
            else:
                cur["seen_in"].append(page)
                if it["stars_gained"] > cur["stars_gained"]:
                    cur["stars_gained"] = it["stars_gained"]
                if it.get("total_stars", 0) > cur.get("total_stars", 0):
                    cur["total_stars"] = it["total_stars"]
                    cur["language"] = it["language"] or cur["language"]
                    cur["description"] = it["description"] or cur["description"]
                    cur["forks"] = it["forks"]
    return pool, pages_used


def md_escape(s, limit=100):
    s = (s or "").replace("\r", " ").replace("\n", " ").replace("|", "\\|").strip()
    if len(s) > limit:
        s = s[: limit - 1].rstrip() + "…"
    return s


def main():
    raw = load()
    pool, pages_used = build_pool(raw)
    ranked = sorted(pool.values(), key=lambda x: (-x["stars_gained"], -x.get("total_stars", 0), x["full_name"].lower()))
    top = ranked[:TOP_N]

    tz = timezone(timedelta(hours=8))
    fetched_at = raw.get("fetched_at", "")
    generated_at = datetime.now(tz).strftime("%Y-%m-%d %H:%M:%S (UTC+8)")

    items = []
    for i, it in enumerate(top, 1):
        items.append({
            "rank": i,
            "full_name": it["full_name"],
            "url": it["url"],
            "weekly_new_stars": it["stars_gained"],
            "total_stars": it["total_stars"],
            "forks": it.get("forks", 0),
            "language": it.get("language") or "",
            "description": it.get("description", ""),
        })

    summary = {
        "generated_at": generated_at,
        "trending_fetched_at": fetched_at,
        "source": "GitHub Trending (github.com/trending, since=weekly) 总榜 + 分语言榜",
        "metric": "stars this week（GitHub Trending 周榜展示的本周新增 star 数）",
        "pages_used": len(pages_used),
        "candidate_pool": len(pool),
        "cutoff_weekly_new_stars": items[-1]["weekly_new_stars"] if items else 0,
        "total_weekly_new_stars_in_top100": sum(i["weekly_new_stars"] for i in items),
    }

    out = {"summary": summary, "items": items}
    with open(os.path.join(DATA, "top100.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)

    with open(os.path.join(DATA, "top100.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["rank", "full_name", "weekly_new_stars", "total_stars", "forks", "language", "description", "url"])
        for it in items:
            w.writerow([it["rank"], it["full_name"], it["weekly_new_stars"], it["total_stars"], it["forks"],
                        it["language"], it["description"], it["url"]])

    lang_counter = Counter(i["language"] or "未标注" for i in items)
    top_langs = "、".join(f"{k}（{v}）" for k, v in lang_counter.most_common(8))

    lines = []
    lines.append("# GitHub 本周涨星最快 Top 100")
    lines.append("")
    lines.append(f"> 数据快照时间：**{fetched_at}**（抓取时点）  ")
    lines.append(f"> 榜单生成时间：{generated_at}")
    lines.append("")
    lines.append("## 这是什么")
    lines.append("")
    lines.append("本仓库收录 **最近一周 GitHub 上新增 star 最多的 100 个仓库**，按「本周新增 star」从高到低排序，数据来自 GitHub 官方 Trending 周榜页面（`stars this week` 字段）。")
    lines.append("")
    lines.append("## 统计口径")
    lines.append("")
    lines.append(f"- **指标**：{summary['metric']}")
    lines.append(f"- **候选池**：GitHub Trending 周榜总榜 + {summary['pages_used'] - 1} 个语言周榜，共 **{summary['candidate_pool']}** 个去重候选仓库")
    lines.append(f"- **入榜门槛**：本周新增 star ≥ **{summary['cutoff_weekly_new_stars']:,}**")
    lines.append(f"- **入榜 100 个仓库本周合计新增 star**：**{summary['total_weekly_new_stars_in_top100']:,}**")
    lines.append(f"- **语言分布（前 8）**：{top_langs}")
    lines.append("")
    lines.append("## 榜单")
    lines.append("")
    lines.append("| # | 仓库 | 本周新增 Star | 总 Star | 语言 | 简介 |")
    lines.append("|---:|---|---:|---:|---|---|")
    for it in items:
        name = f"[{it['full_name']}]({it['url']})"
        lines.append(f"| {it['rank']} | {name} | {it['weekly_new_stars']:,} | {it['total_stars']:,} | {it['language'] or '-'} | {md_escape(it['description'])} |")
    lines.append("")
    lines.append("## 局限与说明")
    lines.append("")
    lines.append("- **榜单为候选池内排名，不保证覆盖全站**：GitHub Trending 每个榜单只展示最靠前的若干个仓库（本快照每个页面 7~24 个不等），不在任何榜单页面出现的仓库不会进入候选池。")
    lines.append("- **数值是 GitHub 页面的展示值**：为动态统计的近似值，会随时间变化；本仓库保存的是抓取时点的快照，不构成实时数据。")
    lines.append("- **新仓库天然占优**：Trending 周榜偏重近期热度，刚发布或刚爆火的项目更容易上榜，不完全等同于长期增长能力。")
    lines.append("- **仅统计公开仓库**：私有仓库、被删除的仓库以及 Disabled 仓库不在榜单内。")
    lines.append("- **排序规则**：本周新增 star 降序；并列时按总 star 降序、仓库名升序。")
    lines.append("")
    lines.append("## 数据文件")
    lines.append("")
    lines.append("| 文件 | 说明 |")
    lines.append("|---|---|")
    lines.append("| [`data/top100.csv`](data/top100.csv) | 榜单表格（排名、仓库名、本周新增 star、总 star、fork 数、语言、简介、链接） |")
    lines.append("| [`data/top100.json`](data/top100.json) | 榜单 JSON（含统计口径与汇总字段） |")
    lines.append("")
    lines.append("## 复现方式")
    lines.append("")
    lines.append("数据是抓取时的快照，重新运行脚本会得到**当时最新**的周榜，不保证与本快照完全一致。脚本仅使用 Python 标准库，无需安装第三方依赖。")
    lines.append("")
    lines.append("```bash")
    lines.append("python scrape_trending.py   # 抓取 Trending 周榜总榜 + 40 个语言榜 -> raw/trending/*.html, data/trending_raw.json")
    lines.append("python build_top100.py      # 聚合排序并生成 README.md, data/top100.csv, data/top100.json")
    lines.append("```")
    lines.append("")
    lines.append("定时更新可用 GitHub Actions 或任意调度器按需执行上述两条命令（仓库内未内置 workflow）。")
    lines.append("")
    lines.append("## 免责声明")
    lines.append("")
    lines.append("本榜单仅根据 GitHub 公开页面数据整理，不代表对任何项目的推荐或背书；仓库排名与 star 数会随时变化，请以 GitHub 实时数据为准。")
    lines.append("")

    with open(os.path.join(BASE, "README.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines))

    print("pool:", len(pool), "pages_used:", len(pages_used), "top1..10:")
    for it in items[:10]:
        print(it["rank"], it["full_name"], it["weekly_new_stars"], it["total_stars"], it["language"])
    print("cutoff:", summary["cutoff_weekly_new_stars"], "total:", summary["total_weekly_new_stars_in_top100"])
    print("tail:", [(i["rank"], i["full_name"], i["weekly_new_stars"]) for i in items[-5:]])


if __name__ == "__main__":
    main()
