"""今天不騎車：每日自動更新行情資料。

由 GitHub Actions 每天清晨執行。直接改寫 site/index.html 裡的資料常數：
  const DY=…;  const WCIR=…;  const S=…;  const USDX=…;
每個資料來源各自獨立：某一個抓不到，只記錄錯誤，其他照常更新，舊資料保留不動。
"""
import datetime as dt
import json
import re
import sys
import urllib.request
from pathlib import Path

SITE = Path(__file__).resolve().parent.parent / "site" / "index.html"
TPE = dt.timezone(dt.timedelta(hours=8))
UA = "Mozilla/5.0 (compatible; nobiketoday-data/1.0; +https://nobiketoday.qbicle.com.tw)"
KEEP = 400          # 每個序列最多保留的點數（約一年半的交易日）
MAX_JUMP = 0.30     # 單筆變動超過 30% 視為抓錯，不寫入
LOG = []


def log(msg):
    LOG.append(msg)
    print(msg, flush=True)


def get(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


# ---------- 日期標籤 ----------
def parse_label(s, dy):
    p = [int(x) for x in s.split("/")]
    return dt.date(*p) if len(p) == 3 else dt.date(dy, p[0], p[1])


def to_label(d, dy):
    return f"{d.month}/{d.day}" if d.year == dy else f"{d.year}/{d.month}/{d.day}"


# ---------- 讀寫 index.html ----------
html = SITE.read_text(encoding="utf-8")


def grab(pattern):
    m = re.search(pattern, html, flags=re.M)
    if not m:
        sys.exit(f"找不到資料常數：{pattern}")
    return m


DY = int(grab(r"^const DY=(\d{4});$").group(1))
S_raw = json.loads(grab(r"^const S=(\{.*\});$").group(1))
ux = grab(r"^const USDX=\{VND:\[(.*?)\],THB:\[(.*?)\]\};")
USDX = {"VND": [float(x) for x in ux.group(1).split(",")],
        "THB": [float(x) for x in ux.group(2).split(",")]}
WCIR = json.loads(re.sub(r"(\{|,)(d|r):", r'\1"\2":', grab(r"^const WCIR=(\{.*\});$").group(1)))

# 內部統一用 date 物件
S = {k: {"d": [parse_label(x, DY) for x in v["d"]], "v": v["v"]} for k, v in S_raw.items()}


def upsert(key, d, v):
    """寫入一筆：新日期就插入，同日期就覆蓋。回傳 True 表示有變動。"""
    ser = S[key]
    if d in ser["d"]:
        i = ser["d"].index(d)
        if ser["v"][i] == v:
            return False
        ser["v"][i] = v
        return True
    prev = [i for i, x in enumerate(ser["d"]) if x < d]
    if prev:
        pv = ser["v"][prev[-1]]
        if pv and abs(v / pv - 1) > MAX_JUMP:
            log(f"  ! {key} {d} {v} 與前值 {pv} 差太多，略過")
            return False
    i = prev[-1] + 1 if prev else 0
    ser["d"].insert(i, d)
    ser["v"].insert(i, v)
    return True


# ---------- 匯率：ExchangeRate-API（免費、免金鑰） ----------
def update_fx():
    j = json.loads(get("https://open.er-api.com/v6/latest/USD"))
    if j.get("result") != "success":
        raise RuntimeError(j)
    r = j["rates"]
    upd = dt.datetime.fromtimestamp(j["time_last_update_unix"], dt.timezone.utc)
    d = (upd - dt.timedelta(days=1)).date()   # 00:00 UTC 的匯率代表前一個交易日收盤
    if d.weekday() >= 5:
        log(f"匯率：{d} 是週末，不寫入")
        return
    if d in S["usdtwd"]["d"]:
        log(f"匯率：{d} 已有資料")
        return
    if S["usdtwd"]["d"] and d < S["usdtwd"]["d"][-1]:
        log(f"匯率：{d} 比現有資料舊，略過")
        return
    twd = r["TWD"]
    vals = {"usdtwd": round(twd, 3), "jpytwd": round(twd / r["JPY"] * 100, 4),
            "cnytwd": round(twd / r["CNY"], 5), "eurtwd": round(twd / r["EUR"], 4)}
    prev = S["usdtwd"]["v"][-1]
    if abs(vals["usdtwd"] / prev - 1) > MAX_JUMP:
        raise RuntimeError(f"美元台幣 {vals['usdtwd']} 與前值 {prev} 差太多")
    # 四個匯率序列與 USDX 必須同長、同日期，一起附加
    for k, v in vals.items():
        S[k]["d"].append(d)
        S[k]["v"].append(v)
    USDX["VND"].append(round(r["VND"], 1))
    USDX["THB"].append(round(r["THB"], 3))
    log(f"匯率：{d} 美元台幣 {vals['usdtwd']}")


# ---------- LME 鋁現貨：Westmetall ----------
MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july",
                                       "august", "september", "october", "november", "december"], 1)}


def update_al():
    t = get("https://www.westmetall.com/en/markdaten.php?action=table&field=LME_Al_cash")
    rows = re.findall(r"(\d{1,2})\.\s*([A-Za-z]+)\s+(\d{4})\s*</t[dh]>\s*<td[^>]*>\s*([\d,]+(?:\.\d+)?)", t)
    if not rows:
        raise RuntimeError("Westmetall 表格格式變了，找不到資料列")
    n = 0
    for dd, mon, yy, val in rows[:15]:
        m = MONTHS.get(mon.lower())
        if not m:
            continue
        d = dt.date(int(yy), m, int(dd))
        if S["al"]["d"] and d < S["al"]["d"][-1] - dt.timedelta(days=20):
            continue
        n += upsert("al", d, float(val.replace(",", "")))
    log(f"鋁：寫入或修正 {n} 筆，最新 {S['al']['d'][-1]}")


# ---------- 期貨：Yahoo Finance（布蘭特原油、美國熱軋鋼捲） ----------
def update_yahoo(key, symbol, nd):
    j = json.loads(get(f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=1mo&interval=1d"))
    res = j["chart"]["result"][0]
    off = res["meta"].get("gmtoffset", 0)
    ts, cl = res["timestamp"], res["indicators"]["quote"][0]["close"]
    n = 0
    for t, c in zip(ts, cl):
        if c is None:
            continue
        d = dt.datetime.fromtimestamp(t + off, dt.timezone.utc).date()
        if d.weekday() >= 5:
            continue
        n += upsert(key, d, round(float(c), nd))
    log(f"{key}：寫入或修正 {n} 筆，最新 {S[key]['d'][-1]}")


def update_brent_fred():
    """Yahoo 失敗時的備援：美國聯準會 FRED（官方、免費，但約晚一週）。"""
    t = get("https://fred.stlouisfed.org/graph/fredgraph.csv?id=DCOILBRENTEU")
    n = 0
    for line in t.strip().splitlines()[-30:]:
        ds, _, v = line.partition(",")
        try:
            d, val = dt.date.fromisoformat(ds), float(v)
        except ValueError:
            continue
        n += upsert("brent", d, round(val, 2))
    log(f"brent（FRED 備援）：寫入或修正 {n} 筆")


# ---------- 海運：Drewry WCI（經 DCN 每週轉載） ----------
ROUTES = [("上海–鹿特丹", "Rotterdam"), ("上海–熱那亞", "Genoa"),
          ("上海–洛杉磯", "Los Angeles"), ("上海–紐約", "New York")]


def update_wci():
    today = dt.datetime.now(TPE).date()
    thu = today - dt.timedelta(days=(today.weekday() - 3) % 7)
    for d in (thu, thu - dt.timedelta(days=7)):
        if d in S["wci"]["d"]:
            log(f"海運：{d} 已有資料")
            return
        url = f"https://www.thedcn.com.au/news/world-container-index-{d.day}-{d.strftime('%B').lower()}-{d.year}"
        try:
            t = re.sub(r"<[^>]+>", " ", get(url))
        except Exception as e:  # 該週文章還沒出
            log(f"海運：{url} 取不到（{e}）")
            continue
        t = re.sub(r"\s+", " ", t)
        m = re.search(r"composite[^$]{0,200}\$\s?([\d,]{4,6})", t, re.I)
        if not m:
            log(f"海運：{d} 找不到綜合指數數字")
            continue
        if upsert("wci", d, float(m.group(1).replace(",", ""))):
            rr = []
            for zh, en in ROUTES:
                mm = re.search(rf"Shanghai (?:to|–|-) {en}[^$]{{0,60}}\$\s?([\d,]{{4,6}})[^%]{{0,60}}?([+-−]?\s?\d+(?:\.\d+)?)\s?%", t, re.I)
                if mm:
                    pc = float(mm.group(2).replace("−", "-").replace(" ", ""))
                    if re.search(r"(fell|down|decrease|declin)", t[mm.start():mm.end()], re.I) and pc > 0:
                        pc = -pc
                    rr.append([zh, int(mm.group(1).replace(",", "")), round(pc)])
            if rr:
                WCIR["d"], WCIR["r"] = to_label(d, d.year), rr
            log(f"海運：{d} 綜合指數 {m.group(1)}，航線 {len(rr)} 條")
        return


def main():
    jobs = [("匯率", update_fx), ("鋁", update_al),
            ("原油", lambda: update_yahoo("brent", "BZ=F", 2)),
            ("鋼", lambda: update_yahoo("steel", "HRC=F", 0)),
            ("海運", update_wci)]
    failed = []
    for name, fn in jobs:
        try:
            fn()
        except Exception as e:
            log(f"✗ {name} 失敗：{e}")
            failed.append(name)
            if name == "原油":
                try:
                    update_brent_fred()
                except Exception as e2:
                    log(f"✗ 原油備援也失敗：{e2}")

    # 修剪長度（匯率與 USDX 一起修剪，保持對齊）
    fxn = len(S["usdtwd"]["d"])
    cut = max(0, fxn - KEEP)
    for k in ("usdtwd", "jpytwd", "cnytwd", "eurtwd"):
        S[k]["d"], S[k]["v"] = S[k]["d"][cut:], S[k]["v"][cut:]
    USDX["VND"], USDX["THB"] = USDX["VND"][cut:], USDX["THB"][cut:]
    for k in S:
        if k not in ("usdtwd", "jpytwd", "cnytwd", "eurtwd") and len(S[k]["d"]) > KEEP:
            S[k]["d"], S[k]["v"] = S[k]["d"][-KEEP:], S[k]["v"][-KEEP:]
    assert len(USDX["VND"]) == len(S["usdtwd"]["v"]), "匯率序列沒有對齊"

    ndy = max(v["d"][-1] for v in S.values()).year
    out = {k: {"d": [to_label(x, ndy) for x in v["d"]], "v": v["v"]} for k, v in S.items()}
    new = html
    new = re.sub(r"^const DY=\d{4};$", f"const DY={ndy};", new, flags=re.M)
    new = re.sub(r"^const S=\{.*\};$", lambda _: "const S=" + json.dumps(out, ensure_ascii=False, separators=(",", ":")) + ";", new, flags=re.M)
    new = re.sub(r"^const WCIR=\{.*\};$", lambda _: "const WCIR=" + json.dumps(WCIR, ensure_ascii=False, separators=(",", ":")) + ";", new, flags=re.M)
    new = re.sub(r"^const USDX=\{VND:\[.*?\],THB:\[.*?\]\};",
                 lambda _: "const USDX={VND:[" + ",".join(map(str, USDX["VND"])) + "],THB:[" + ",".join(map(str, USDX["THB"])) + "]};",
                 new, count=1, flags=re.M)
    if new != html:
        SITE.write_text(new, encoding="utf-8")
        log("已寫回 site/index.html")
    else:
        log("沒有新資料")
    if len(failed) == len(jobs):
        sys.exit("所有資料來源都失敗")


if __name__ == "__main__":
    main()
