"""抓取 GitHub Trending（周榜）总榜及分语言榜，解析条目并保存为原始数据。

用法: python scrape_trending.py
输出: raw/trending/*.html 与 data/trending_raw.json
"""
import concurrent.futures
import html as htmllib
import json
import os
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta

BASE = os.path.dirname(os.path.abspath(__file__))
RAW = os.path.join(BASE, "raw", "trending")
DATA = os.path.join(BASE, "data")
os.makedirs(RAW, exist_ok=True)
os.makedirs(DATA, exist_ok=True)

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
LANGUAGES = [
    "python", "javascript", "typescript", "go", "rust", "java", "c", "c++", "c#",
    "php", "ruby", "swift", "kotlin", "dart", "vue", "svelte", "zig", "shell",
    "html", "css", "jupyter-notebook", "lua", "r", "elixir", "haskell", "scala",
    "clojure", "perl", "objective-c", "dockerfile", "hcl", "powershell", "astro",
    "solidity", "julia", "nix", "ocaml", "makefile", "wasm", "assembly",
]


def fetch(url, dest, tries=3):
    if os.path.exists(dest) and os.path.getsize(dest) > 50000:
        return "cached"
    last = None
    for _ in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})
            with urllib.request.urlopen(req, timeout=40) as resp:
                body = resp.read()
            if len(body) > 50000:
                with open(dest, "wb") as f:
                    f.write(body)
                return "ok"
            last = f"short body {len(body)}"
        except Exception as e:  # noqa: BLE001
            last = repr(e)
        time.sleep(1.5)
    return "FAILED " + str(last)


def strip_tags(s):
    s = re.sub(r"<svg.*?</svg>", " ", s, flags=re.S)
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", htmllib.unescape(s)).strip()


def parse_page(html_text):
    items = []
    for art in re.findall(r'<article class="Box-row">(.*?)</article>', html_text, re.S):
        m = re.search(r'<h2[^>]*>.*?href="/([^"/?#]+/[^"/?#]+)"', art, re.S)
        if not m:
            continue
        full = m.group(1).strip()
        dm = re.search(r'<p[^>]*class="[^"]*color-fg-muted[^"]*"[^>]*>(.*?)</p>', art, re.S)
        desc = strip_tags(dm.group(1)) if dm else ""
        lm = re.search(r'itemprop="programmingLanguage">([^<]+)</span>', art)
        lang = lm.group(1).strip() if lm else ""
        sm = re.search(r'href="/' + re.escape(full) + r'/stargazers"[^>]*>(.*?)</a>', art, re.S)
        stars = int(re.sub(r"[^\d]", "", strip_tags(sm.group(1))) or 0) if sm else 0
        fm = re.search(r'href="/' + re.escape(full) + r'/(?:forks|network/members)"[^>]*>(.*?)</a>', art, re.S)
        forks = int(re.sub(r"[^\d]", "", strip_tags(fm.group(1))) or 0) if fm else 0
        text = strip_tags(art)
        gm = re.search(r"([\d,]+)\s+stars?\s+(today|this week|this month)", text)
        gain = int(gm.group(1).replace(",", "")) if gm else None
        period = gm.group(2) if gm else ""
        items.append({
            "full_name": full,
            "url": "https://github.com/" + full,
            "description": desc,
            "language": lang,
            "total_stars": stars,
            "forks": forks,
            "stars_gained": gain,
            "period": period,
        })
    return items


def main():
    pages = [("global_weekly", "https://github.com/trending?since=weekly")]
    pages.append(("global_daily", "https://github.com/trending?since=daily"))
    for lang in LANGUAGES:
        pages.append((lang, "https://github.com/trending/" + urllib.parse.quote(lang, safe="") + "?since=weekly"))

    def work(job):
        name, url = job
        status = fetch(url, os.path.join(RAW, re.sub(r"[^a-zA-Z0-9_-]", "_", name) + ".html"))
        return name, url, status

    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
        results = list(ex.map(work, pages))

    out_pages = {}
    for (name, url, status), (hn, _) in zip(results, pages):
        path = os.path.join(RAW, re.sub(r"[^a-zA-Z0-9_-]", "_", name) + ".html")
        if not os.path.exists(path) or os.path.getsize(path) < 50000:
            print("SKIP", name, status)
            continue
        with open(path, encoding="utf-8", errors="replace") as f:
            items = parse_page(f.read())
        out_pages[name] = {"url": url, "status": status, "count": len(items), "items": items}
        print(f"{name}: status={status} items={len(items)} gains={[i['stars_gained'] for i in items][:3]}")

    tz = timezone(timedelta(hours=8))
    result = {"fetched_at": datetime.now(tz).strftime("%Y-%m-%d %H:%M:%S %z"), "pages": out_pages}
    with open(os.path.join(DATA, "trending_raw.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    print("pages ok:", len(out_pages), "unique repos:",
          len({i["full_name"] for p in out_pages.values() for i in p["items"]}))


if __name__ == "__main__":
    main()
