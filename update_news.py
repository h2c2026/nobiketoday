"""今天不騎車：每日自動更新新聞（Claude Haiku 5.5 寫繁體中文摘要）。

流程：抓免費 RSS → 挑最近 3 天的報導 → 抓原文前段 → 交給 Claude 挑選並寫摘要
→ 改寫 site/index.html 的 const NEWS_AUTO=[…];
需要 GitHub Secret：ANTHROPIC_API_KEY。沒有設定或任何一步失敗時，保留舊新聞不動。
"""
import datetime as dt
import email.utils
import html as htmlmod
import json
import os
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import List, Literal

SITE = Path(__file__).resolve().parent.parent / "site" / "index.html"
TPE = dt.timezone(dt.timedelta(hours=8))
UA = "Mozilla/5.0 (compatible; nobiketoday-news/1.0; +https://nobiketoday.qbicle.com.tw)"
MODEL = "claude-haiku-5-5"

FEEDS = [
    ("Bicycle Retailer", "https://www.bicycleretailer.com/rss.xml"),
    ("Cycling Industry News", "https://cyclingindustry.news/feed/"),
    ("BikeBiz", "https://www.bikebiz.com/feed/"),
    ("Bike Europe", "https://www.bike-eu.com/rss"),
    ("Electrek", "https://electrek.co/guides/ebike/feed/"),
    ("Google 新聞", "https://news.google.com/rss/search?q=bicycle+industry+when:3d&hl=en-US&gl=US&ceid=US:en"),
    ("Google 新聞", "https://news.google.com/rss/search?q=e-bike+tariff+OR+regulation+when:3d&hl=en-US&gl=US&ceid=US:en"),
    ("Google 新聞", "https://news.google.com/rss/search?q=%E8%87%AA%E8%A1%8C%E8%BB%8A+%E7%94%A2%E6%A5%AD+when:3d&hl=zh-TW&gl=TW&ceid=TW:zh-Hant"),
]
REG = ["台灣", "美國", "歐洲", "中國", "日本", "全球"]
TOP = ["供應鏈", "法規", "電輔車", "品牌通路", "展會", "財報", "併購", "共享"]


def get(url, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en,zh-TW"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def text_of(h, limit):
    h = re.sub(r"(?is)<(script|style|nav|header|footer|aside|form)[^>]*>.*?</\1>", " ", h)
    t = htmlmod.unescape(re.sub(r"<[^>]+>", " ", h))
    return re.sub(r"\s+", " ", t).strip()[:limit]


def collect():
    now = dt.datetime.now(dt.timezone.utc)
    items, seen = [], set()
    for src, url in FEEDS:
        try:
            root = ET.fromstring(get(url).encode("utf-8"))
        except Exception as e:
            print(f"✗ {src} {url}：{e}")
            continue
        n = 0
        for it in root.iter("item"):
            title = (it.findtext("title") or "").strip()
            link = (it.findtext("link") or "").strip()
            pub = it.findtext("pubDate") or ""
            try:
                when = email.utils.parsedate_to_datetime(pub)
            except Exception:
                continue
            if when.tzinfo is None:
                when = when.replace(tzinfo=dt.timezone.utc)
            if not title or not link or now - when > dt.timedelta(days=3):
                continue
            key = re.sub(r"\W+", "", title.lower())[:60]
            if key in seen:
                continue
            seen.add(key)
            s = src
            if src == "Google 新聞" and " - " in title:  # Google 新聞標題結尾是媒體名稱
                title, s = title.rsplit(" - ", 1)
            items.append({"title": title, "link": link, "when": when, "source": s,
                          "desc": text_of(it.findtext("description") or "", 600)})
            n += 1
        print(f"{src}：{n} 則")
    items.sort(key=lambda x: x["when"], reverse=True)
    return items[:40]


def add_body(items):
    for x in items[:25]:
        if "news.google.com" in x["link"]:
            continue
        try:
            x["body"] = text_of(get(x["link"]), 2500)
        except Exception:
            pass


def summarize(items):
    import anthropic
    from pydantic import BaseModel, Field

    class Pick(BaseModel):
        idx: int = Field(description="候選報導的編號")
        region: Literal["台灣", "美國", "歐洲", "中國", "日本", "全球"]
        topic: Literal["供應鏈", "法規", "電輔車", "品牌通路", "展會", "財報", "併購", "共享"]
        must_read: bool = Field(description="是否為主管必讀（影響台灣廠商接單、成本、法規或重大市場變化）")
        headline: str = Field(description="繁體中文標題，40 字以內，直接說重點")
        paragraphs: List[str] = Field(description="2 到 4 段繁體中文摘要，每段 60 到 120 字")

    class Picks(BaseModel):
        picks: List[Pick]

    cands = []
    for i, x in enumerate(items):
        cands.append(f"[{i}] 媒體：{x['source']}｜日期：{x['when'].astimezone(TPE):%m/%d}\n標題：{x['title']}\n"
                     f"摘要：{x['desc']}\n內文前段：{x.get('body', '（無）')}")
    system = (
        "你是台灣自行車產業媒體「今天不騎車」的編輯，讀者是台灣自行車整車廠、零件廠的高階主管。"
        "從候選報導中挑出 8 到 12 則與自行車、電輔車產業最相關、對台灣業者最有用的新聞，依重要性排序，最重要的放第一則。"
        "不相關的（一般體育賽事、騎車路線、消費者評測、單純的產品優惠）不要選。同一事件只選一則。"
        "摘要只能根據提供的文字，不可以補充文字裡沒有的數字、日期、人名或推測；資訊不足就寫短一點。"
        "使用台灣用語的繁體中文：電輔車（不是電助車）、營收、關稅、供應鏈。公司名第一次出現時保留原文。"
    )
    client = anthropic.Anthropic()
    resp = client.messages.parse(
        model=MODEL,
        max_tokens=16000,
        system=system,
        messages=[{"role": "user", "content": "候選報導：\n\n" + "\n\n".join(cands)}],
        output_format=Picks,
    )
    if resp.stop_reason == "refusal":
        raise RuntimeError(f"模型拒絕：{resp.stop_details}")
    if resp.stop_reason == "max_tokens":
        raise RuntimeError("輸出被截斷")
    u = resp.usage
    print(f"Claude 用量：輸入 {u.input_tokens}、輸出 {u.output_tokens} tokens")
    return resp.parsed_output.picks


def main():
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("沒有設定 ANTHROPIC_API_KEY，跳過新聞更新")
        return
    items = collect()
    if len(items) < 6:
        print(f"候選新聞只有 {len(items)} 則，保留舊新聞")
        return
    add_body(items)
    picks = summarize(items)
    out, used = [], set()
    for p in picks:
        if not (0 <= p.idx < len(items)) or p.idx in used or not p.paragraphs:
            continue
        used.add(p.idx)
        x = items[p.idx]
        d = x["when"].astimezone(TPE)
        n = {"d": f"{d.month}/{d.day}", "r": p.region, "t": p.topic, "s": x["source"], "u": x["link"],
             "h": p.headline.strip(), "b": [s.strip() for s in p.paragraphs if s.strip()][:4]}
        if p.must_read:
            n["w"] = 1
        out.append(n)
    if len(out) < 4:
        print(f"只產生 {len(out)} 則，保留舊新聞")
        return
    html = SITE.read_text(encoding="utf-8")
    new = re.sub(r"^const NEWS_AUTO=\[.*\];$",
                 lambda _: "const NEWS_AUTO=" + json.dumps(out, ensure_ascii=False, separators=(",", ":")) + ";",
                 html, count=1, flags=re.M)
    if new == html:
        sys.exit("找不到 const NEWS_AUTO 這一行")
    SITE.write_text(new, encoding="utf-8")
    print(f"新聞：寫入 {len(out)} 則")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # 新聞失敗不影響行情更新
        print(f"✗ 新聞更新失敗：{e}")
