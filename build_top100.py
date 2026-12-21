"""汇总 Trending 周榜候选池 -> 每日榜单快照 + 每周调仓状态 + 站点数据 + README。

流程（由 GitHub Actions 每天执行，也可本地手动执行）:
    python scrape_trending.py   # 抓取 GitHub Trending 周榜总榜 + 40 个语言榜 -> data/trending_raw.json
    python build_top100.py      # 生成榜单 / 调仓 / 站点数据 / README

核心规则:
- 每天: 按「本周新增 star (stars this week)」排出当日 Top 100，归档到 data/daily/YYYY-MM-DD.json。
- 本期名单 (cohort): 初始为 2026-12-21（周一）的 Top 100；之后每周一做一次调仓检查——
  当日 Top 100 之外的成员移出名单，当日 Top 100 中的新面孔补入，两边数量相等（名单恒为 100 个）。
- 调仓记录保存在 data/tracked.json 的 rebalances 字段，并展示在站点「调仓记录」。
"""
import calendar
import csv
import json
import os
from collections import Counter
from datetime import date, datetime, timedelta, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")
DOCS = os.path.join(BASE, "docs")
DOCS_DATA = os.path.join(DOCS, "data")
DAILY = os.path.join(DATA, "daily")
TZ = timezone(timedelta(hours=8))

TOP_N = 100
COHORT_START = date(2026, 12, 21)  # 周一，首个名单日
CHECK_DAYS = 7  # 调仓检查间隔：每周一次（起始日为周一时，检查日即每周一）


def now_bj():
    return datetime.now(TZ)


def advance_check(d):
    return d + timedelta(days=CHECK_DAYS)


def dump(path, obj, indent=1):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=indent)


def dump_js(path, var, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(f"window.{var} = " + json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + ";\n")


# --------------------------------------------------------------------------
# 1. 聚合候选池并排名
# --------------------------------------------------------------------------
def build_pool(raw):
    pool = {}
    pages_used = 0
    for page, meta in raw["pages"].items():
        items = meta["items"]
        if not items:
            continue
        weekly = [i for i in items if i.get("period") == "this week"]
        if not weekly:
            continue  # 跳过日榜页面
        pages_used += 1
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
    ranked = sorted(pool.values(), key=lambda x: (-x["stars_gained"], -x.get("total_stars", 0), x["full_name"].lower()))
    for i, it in enumerate(ranked, 1):
        it["rank"] = i
    return pool, ranked, pages_used


def item_out(it):
    return {
        "rank": it["rank"],
        "full_name": it["full_name"],
        "url": it["url"],
        "weekly_new_stars": it["stars_gained"],
        "total_stars": it.get("total_stars", 0),
        "forks": it.get("forks", 0),
        "language": it.get("language") or "",
        "description": it.get("description", ""),
    }


def new_member(it, first_added):
    return {
        "full_name": it["full_name"],
        "url": "https://github.com/" + it["full_name"],
        "language": it.get("language") or "",
        "description": it.get("description", ""),
        "first_added": first_added,
        "total_stars_at_add": it.get("total_stars", 0),
        "weekly_new_at_add": it.get("stars_gained", 0),
    }


# --------------------------------------------------------------------------
# 2. 本期名单状态 + 每周调仓
# --------------------------------------------------------------------------
def load_tracked():
    path = os.path.join(DATA, "tracked.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return None


def init_tracked(top_items, today):
    return {
        "cohort_start": today.isoformat(),
        "interval": "weekly",
        "next_rebalance": advance_check(today).isoformat(),
        "members": [new_member(it, today.isoformat()) for it in top_items],
        "rebalances": [],
    }


def ensure_weekly_schedule(tracked, today):
    """旧状态（按月检查，next_rebalance=2027-01-21）迁移为每周检查。"""
    if tracked.get("interval") == "weekly":
        return
    anchor = date.fromisoformat(tracked.get("cohort_start") or today.isoformat())
    nxt = advance_check(anchor)
    while nxt <= today:
        nxt = advance_check(nxt)
    tracked["interval"] = "weekly"
    tracked["next_rebalance"] = nxt.isoformat()


def maybe_rebalance(tracked, top_items, pool_by_lower, today):
    """到调仓日则移除掉出 Top100 的成员、补入新进成员。返回 (是否调仓, 调仓记录)。"""
    due = date.fromisoformat(tracked["next_rebalance"])
    if today < due:
        return False, None
    old = tracked["members"]
    old_by_lower = {m["full_name"].lower(): m for m in old}
    new_names = {it["full_name"].lower() for it in top_items}

    dropped = []
    for m in old:
        if m["full_name"].lower() not in new_names:
            cur = pool_by_lower.get(m["full_name"].lower())
            dropped.append({
                "full_name": m["full_name"],
                "url": m["url"],
                "language": m.get("language", ""),
                "first_added": m.get("first_added", ""),
                "last_weekly_new_stars": cur["stars_gained"] if cur else None,
                "last_rank": cur["rank"] if cur else None,
                "total_stars": cur.get("total_stars", m.get("last_total_stars", m.get("total_stars_at_add", 0))) if cur else m.get("total_stars_at_add", 0),
            })

    members, added = [], []
    for it in top_items:
        key = it["full_name"].lower()
        if key in old_by_lower:
            prev = old_by_lower[key]
            kept = dict(prev)
            kept["url"] = it["url"]
            kept["language"] = it.get("language") or prev.get("language", "")
            kept["description"] = it.get("description") or prev.get("description", "")
            kept["last_total_stars"] = it.get("total_stars", 0)
            members.append(kept)
        else:
            m = new_member(it, today.isoformat())
            members.append(m)
            added.append({
                "full_name": m["full_name"], "url": m["url"], "language": m["language"],
                "description": m["description"], "weekly_new_stars": m["weekly_new_at_add"],
                "total_stars": m["total_stars_at_add"],
            })

    record = {
        "date": today.isoformat(),
        "cohort_size": len(top_items),
        "kept": len(top_items) - len(added),
        "dropped": dropped,
        "added": added,
    }
    tracked["members"] = members
    tracked["rebalances"].append(record)
    tracked["interval"] = "weekly"
    nxt = due
    while nxt <= today:
        nxt = advance_check(nxt)
    tracked["next_rebalance"] = nxt.isoformat()
    return True, record


# --------------------------------------------------------------------------
# 3. 站点数据
# --------------------------------------------------------------------------
def build_tracked_view(tracked, ranked, pool_by_lower, today):
    in_top = {it["full_name"].lower(): it for it in ranked[:TOP_N]}
    rows = []
    for m in tracked["members"]:
        key = m["full_name"].lower()
        cur = pool_by_lower.get(key)
        hit = in_top.get(key)
        if cur:
            m["last_total_stars"] = cur.get("total_stars", m.get("last_total_stars", 0))
            m["last_rank"] = cur["rank"]
            m["last_seen"] = today.isoformat()
        rows.append({
            "full_name": m["full_name"],
            "url": m["url"],
            "language": (cur.get("language") or m.get("language", "")) if cur else m.get("language", ""),
            "description": (cur.get("description") or m.get("description", "")) if cur else m.get("description", ""),
            "first_added": m.get("first_added", tracked["cohort_start"]),
            "today_pool_rank": cur["rank"] if cur else None,
            "today_weekly_new_stars": cur["stars_gained"] if cur else None,
            "today_total_stars": cur.get("total_stars", m.get("last_total_stars", 0)) if cur else m.get("last_total_stars", m.get("total_stars_at_add", 0)),
            "in_today_top100": bool(hit),
            "today_top100_rank": hit["rank"] if hit else None,
            "last_seen": m.get("last_seen", ""),
        })
    rows.sort(key=lambda r: (0, r["today_top100_rank"], r["full_name"].lower()) if r["in_today_top100"] else (1, 0, r["full_name"].lower()))
    return rows


# --------------------------------------------------------------------------
# 4. README
# --------------------------------------------------------------------------
def md_escape(s, limit=100):
    s = (s or "").replace("\r", " ").replace("\n", " ").replace("|", "\\|").strip()
    if len(s) > limit:
        s = s[: limit - 1].rstrip() + "…"
    return s


def write_readme(summary, items, tracked_view, tracked, generated_at, site_url):
    lang_counter = Counter(i["language"] or "未标注" for i in items)
    top_langs = "、".join(f"{k}（{v}）" for k, v in lang_counter.most_common(8))
    in_cnt = sum(1 for r in tracked_view if r["in_today_top100"])
    out_cnt = len(tracked_view) - in_cnt
    reb = tracked.get("rebalances", [])

    L = []
    L.append("# GitHub 本周涨星最快 Top 100")
    L.append("")
    L.append(f"> 榜单站（每天自动更新）：**{site_url}**  ")
    L.append(f"> 数据快照：**{summary['trending_fetched_at']}**（抓取时点）　榜单生成：{generated_at}")
    L.append("")
    L.append("## 这是什么")
    L.append("")
    L.append("每天自动抓取 **GitHub 官方 Trending 周榜**（总榜 + 40 个语言榜），按「本周新增 star（stars this week）」排出 **Top 100** 并归档；同时维护一份 **100 个仓库的「本期名单」**：**每周一**检查一次（自 2026-12-28 起），**掉出前 100 的移出名单，新进前 100 的补入**，记录在调仓日志里。")
    L.append("")
    L.append("## 自动更新规则")
    L.append("")
    L.append("| 项目 | 规则 |")
    L.append("|---|---|")
    L.append("| 每日更新 | 每天北京时间约 07:30 由 GitHub Actions 自动抓取并提交（`.github/workflows/update.yml`），当日快照归档到 `data/daily/` |")
    L.append("| 每周调仓 | 每周一（与名单起始日 2026-12-21 同为周一）：当日 Top 100 之外的名单成员 → 移出；当日 Top 100 里的新面孔 → 补入；两边数量相等，名单恒为 100 个 |")
    L.append(f"| 名单起始 | {tracked['cohort_start']}（周一）的 Top 100 |")
    L.append(f"| 下次检查 | **{tracked['next_rebalance']}**（周一） |")
    L.append(f"| 已调仓 | {len(reb)} 次 |")
    L.append("")
    L.append("## 今日榜单")
    L.append("")
    L.append(f"- **指标**：{summary['metric']}")
    L.append(f"- **候选池**：GitHub Trending 周榜总榜 + {summary['pages_used'] - 1} 个语言周榜，共 **{summary['candidate_pool']}** 个去重候选仓库")
    L.append(f"- **入榜门槛**：本周新增 star ≥ **{summary['cutoff_weekly_new_stars']:,}**")
    L.append(f"- **入榜 100 个仓库本周合计新增 star**：**{summary['total_weekly_new_stars_in_top100']:,}**")
    L.append(f"- **语言分布（前 8）**：{top_langs}")
    L.append("")
    L.append("| # | 仓库 | 本周新增 Star | 总 Star | 语言 | 简介 |")
    L.append("|---:|---|---:|---:|---|---|")
    for it in items:
        L.append(f"| {it['rank']} | [{it['full_name']}]({it['url']}) | {it['weekly_new_stars']:,} | {it['total_stars']:,} | {it['language'] or '-'} | {md_escape(it['description'])} |")
    L.append("")
    L.append("## 本期名单状态")
    L.append("")
    L.append(f"本期名单共 **{len(tracked_view)}** 个仓库：今日仍在 Top 100 内 **{in_cnt}** 个，今日不在 Top 100 内 **{out_cnt}** 个（不在前 100 的会保留到下一次调仓日再决定去留）。")
    L.append("")
    if reb:
        L.append("### 最近一次调仓")
        L.append("")
        last = reb[-1]
        L.append(f"- 日期：{last['date']}　保留 {last['kept']}　移出 {len(last['dropped'])}　补入 {len(last['added'])}")
        if last["added"]:
            L.append("- 补入：" + "、".join(f"`{x['full_name']}`" for x in last["added"][:30]) + (" …" if len(last["added"]) > 30 else ""))
        if last["dropped"]:
            L.append("- 移出：" + "、".join(f"`{x['full_name']}`" for x in last["dropped"][:30]) + (" …" if len(last["dropped"]) > 30 else ""))
        L.append("")
    else:
        L.append(f"暂无调仓记录，首次调仓检查日期：**{tracked['next_rebalance']}**。")
        L.append("")
    L.append("## 数据文件")
    L.append("")
    L.append("| 文件 | 说明 |")
    L.append("|---|---|")
    L.append("| [`data/top100.csv`](data/top100.csv) | 今日榜单表格 |")
    L.append("| [`data/top100.json`](data/top100.json) | 今日榜单 JSON（含统计口径） |")
    L.append("| [`data/daily/`](data/daily/) | 每日 Top 100 快照归档（`YYYY-MM-DD.json`） |")
    L.append("| [`data/tracked.json`](data/tracked.json) | 本期名单、下次调仓日期与历史调仓记录 |")
    L.append("| [`docs/index.html`](docs/index.html) | 榜单站静态页面（GitHub Pages，读取 `docs/data/*.js`） |")
    L.append("")
    L.append("## 复现方式")
    L.append("")
    L.append("脚本仅使用 Python 标准库，无需安装第三方依赖。重新运行会得到**当时最新**的周榜，不保证与当前快照完全一致。")
    L.append("")
    L.append("```bash")
    L.append("python scrape_trending.py   # 抓取 Trending 周榜总榜 + 40 个语言榜 -> data/trending_raw.json")
    L.append("python build_top100.py      # 生成今日榜单 / 调仓 / 站点数据 / README")
    L.append("```")
    L.append("")
    L.append("## 局限与说明")
    L.append("")
    L.append("- **榜单为候选池内排名，不保证覆盖全站**：GitHub Trending 每个榜单只展示最靠前的若干个仓库（每个页面 7~24 个不等），不在任何榜单页面出现的仓库不会进入候选池。")
    L.append("- **数值是 GitHub 页面的展示值**：为动态统计的近似值，会随时间变化；本仓库保存的是每次抓取时点的快照。")
    L.append("- **新仓库天然占优**：Trending 周榜偏重近期热度，刚发布或刚爆火的项目更容易上榜，不完全等同于长期增长能力。")
    L.append("- **仅统计公开仓库**：私有仓库、被删除的仓库不在榜单内。")
    L.append("- **调仓只看当日 Top 100**：调仓日当天不在 Top 100 的成员会被移出，即使它只差一两名；规则严格执行，不做人工干预。")
    L.append("- **排序规则**：本周新增 star 降序；并列时按总 star 降序、仓库名升序。")
    L.append("")
    L.append("## 免责声明")
    L.append("")
    L.append("本榜单仅根据 GitHub 公开页面数据整理，不代表对任何项目的推荐或背书；仓库排名与 star 数会随时变化，请以 GitHub 实时数据为准。")
    L.append("")
    with open(os.path.join(BASE, "README.md"), "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(L))


# --------------------------------------------------------------------------
# 5. 主流程
# --------------------------------------------------------------------------
def main():
    with open(os.path.join(DATA, "trending_raw.json"), encoding="utf-8") as f:
        raw = json.load(f)
    pool, ranked, pages_used = build_pool(raw)
    top_pool = ranked[:TOP_N]
    pool_by_lower = pool

    gen_dt = now_bj()
    today = gen_dt.date()
    generated_at = gen_dt.strftime("%Y-%m-%d %H:%M:%S (UTC+8)")
    fetched_at = raw.get("fetched_at", "")
    site_url = os.environ.get("SITE_URL", "https://wangxiaotian1221-ops.github.io/20261121-100-/")

    # --- 今日榜单条目
    items = [item_out(it) for it in top_pool]
    summary = {
        "date": today.isoformat(),
        "generated_at": generated_at,
        "trending_fetched_at": fetched_at,
        "source": "GitHub Trending (github.com/trending, since=weekly) 总榜 + 分语言榜",
        "metric": "stars this week（GitHub Trending 周榜展示的本周新增 star 数）",
        "pages_used": pages_used,
        "candidate_pool": len(pool),
        "cutoff_weekly_new_stars": items[-1]["weekly_new_stars"] if items else 0,
        "total_weekly_new_stars_in_top100": sum(i["weekly_new_stars"] for i in items),
    }

    # --- 本期名单 & 每周调仓
    tracked = load_tracked()
    if tracked is None or not tracked.get("members"):
        tracked = init_tracked(top_pool, COHORT_START)
    ensure_weekly_schedule(tracked, today)
    rebalanced, record = maybe_rebalance(tracked, top_pool, pool_by_lower, today)
    tracked_view = build_tracked_view(tracked, ranked, pool_by_lower, today)

    # --- 今日快照归档
    os.makedirs(DAILY, exist_ok=True)
    dump(os.path.join(DAILY, f"{today.isoformat()}.json"), {"summary": summary, "items": items})

    # --- 根目录数据
    dump(os.path.join(DATA, "top100.json"), {"summary": summary, "items": items})
    with open(os.path.join(DATA, "top100.csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "rank", "full_name", "weekly_new_stars", "total_stars", "forks", "language", "description", "url"])
        for it in items:
            w.writerow([today.isoformat(), it["rank"], it["full_name"], it["weekly_new_stars"], it["total_stars"],
                        it["forks"], it["language"], it["description"], it["url"]])
    dump(os.path.join(DATA, "tracked.json"), tracked)

    # --- 站点数据（docs/data）
    latest_obj = {"summary": summary, "items": items}
    tracked_obj = {
        "generated_at": generated_at,
        "cohort_start": tracked["cohort_start"],
        "next_rebalance": tracked["next_rebalance"],
        "cohort_size": len(tracked["members"]),
        "in_top100_count": sum(1 for r in tracked_view if r["in_today_top100"]),
        "rebalance_count": len(tracked.get("rebalances", [])),
        "rebalances": tracked.get("rebalances", []),
        "members": tracked_view,
    }
    dump_js(os.path.join(DOCS_DATA, "latest.js"), "WB_LATEST", latest_obj)
    dump_js(os.path.join(DOCS_DATA, "tracked.js"), "WB_TRACKED", tracked_obj)
    dump(os.path.join(DOCS_DATA, "latest.json"), latest_obj)
    dump(os.path.join(DOCS_DATA, "tracked.json"), tracked_obj)

    # --- README
    write_readme(summary, items, tracked_view, tracked, generated_at, site_url)

    print("pool:", len(pool), "pages_used:", pages_used, "top1..5:", [(i["rank"], i["full_name"], i["weekly_new_stars"]) for i in items[:5]])
    print("cutoff:", summary["cutoff_weekly_new_stars"], "total:", summary["total_weekly_new_stars_in_top100"])
    print("tracked:", len(tracked["members"]), "in_top100:", tracked_obj["in_top100_count"],
          "next_rebalance:", tracked["next_rebalance"], "rebalanced_today:", rebalanced)
    if record:
        print("rebalance record:", record["date"], "kept", record["kept"], "dropped", len(record["dropped"]), "added", len(record["added"]))


if __name__ == "__main__":
    main()
