#!/usr/bin/env python3
"""단기 투자 보고용 시세·지표 계산 스크립트 (investing/tools/market_data.py)

사용법:
  python3 market_data.py --check                 # 시세 출처별 접속 가능 여부 확인
  python3 market_data.py                         # 기본 유니버스 전체 계산
  python3 market_data.py --tickers 005930.KS NVDA --out result
  python3 market_data.py --out data/market_data --csv-dir data/prices   # GitHub Actions용: 종목별 1년 일봉 CSV도 저장
출력: <out>.md (표), <out>.json (전체 수치), (선택) <csv-dir>/<ticker>.csv

데이터 출처 (2026-12-04 다중 출처로 확장, 앞에서부터 시도):
  1) Yahoo Finance chart API v8  (query1/query2.finance.yahoo.com) — 한국(.KS/.KQ)·미국 모두
  2) 네이버 차트 XML (fchart.stock.naver.com) — 한국 종목 전용
  3) Stooq CSV (stooq.com) — 미국 종목 전용
- 실행 환경의 네트워크 허용 목록에 해당 도메인이 있어야 작동한다. --check가 어떤 출처가 열렸는지 알려준다.
- Claude 실행 환경에서는 모두 차단(2026-12-07 기준) → GitHub Actions에서 실행하고 결과를 저장소에 커밋하는 방식으로 우회한다.
- 마지막 일봉이 오늘(장중)이면 'in_progress=True'로 표시하고, 지표는 '완료된 일봉' 기준으로 계산한다.
- 분할·배당 조정: Yahoo 'adjclose'가 있으면 수익률에 사용. 네이버·Stooq는 수정주가 여부를 출처 표기로 남긴다.
- 네이버·Stooq 파서는 실데이터로 아직 검증하지 못했다. 처음 쓰일 때 결과를 기사·증권사 화면과 대조할 것.

변경 이력:
- 2026-12-02 최초 작성 (Yahoo)
- 2026-12-04 네이버·Stooq 대체 출처 추가
- 2026-12-07 --csv-dir 옵션 추가(종목별 일봉 CSV 저장, GitHub Actions 수집용), 생성 시각 UTC 병기
- 2026-12-07 첫 Actions 실행 결과 반영: 미국 Yahoo 직접 호출 429·Stooq HTML 응답으로 미국 전부 실패 → yfinance·Nasdaq 출처 추가,
  한국도 yfinance 우선(네이버 차트 종가가 KRX 종가와 달라 대체거래소 시간외 포함으로 추정, 예: 현대차 12/4 271,000 vs KRX 269,500)
"""
import argparse, json, sys, time, math, csv, io, os, re, datetime as dt
import urllib.request, urllib.error

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124 Safari/537.36"}
KST = dt.timezone(dt.timedelta(hours=9))
ET = dt.timezone(dt.timedelta(hours=-5))  # 동절기 기준(장중 판단 보조용)

INDEX = {"KS": "^KS11", "KQ": "^KQ11", "US": "^GSPC", "US_NDX": "^IXIC"}
NAVER_INDEX = {"^KS11": "KOSPI", "^KQ11": "KOSDAQ"}
STOOQ_INDEX = {"^GSPC": "^spx", "^IXIC": "^ndq"}

KR_UNIVERSE = [
    "005930.KS", "000660.KS", "373220.KS", "207940.KS", "005380.KS", "000270.KS", "012330.KS",
    "068270.KS", "105560.KS", "055550.KS", "086790.KS", "035420.KS", "035720.KS", "006400.KS",
    "051910.KS", "028260.KS", "012450.KS", "329180.KS", "034020.KS", "042660.KS", "009540.KS",
    "010140.KS", "032830.KS", "015760.KS", "017670.KS", "066570.KS", "009150.KS", "402340.KS",
    "267260.KS", "010120.KS", "064350.KS", "003670.KS", "005490.KS", "011200.KS", "316140.KS",
    "196170.KQ", "247540.KQ", "086520.KQ", "028300.KQ", "000250.KQ",
]
US_UNIVERSE = [
    "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "AVGO", "TSLA", "BRK-B", "JPM", "V", "MA",
    "LLY", "UNH", "XOM", "COST", "WMT", "NFLX", "AMD", "ORCL", "CRM", "ADBE", "PLTR", "MU",
    "QCOM", "INTC", "CSCO", "IBM", "GE", "CAT", "BA", "GS", "MS", "BAC", "HD", "PG", "KO",
    "JNJ", "ABBV", "MRK", "ISRG", "NOW", "UBER", "PANW", "CRWD", "ANET", "LRCX", "AMAT", "KLAC", "TXN",
]
US_SECTOR_ETF = ["XLK", "XLF", "XLE", "XLV", "XLI", "XLY", "XLP", "XLU", "XLB", "XLRE", "XLC", "SMH"]
FX = ["KRW=X"]  # USD/KRW (Yahoo 전용)


def _get(url, timeout=20):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def is_kr(t):
    return t.endswith(".KS") or t.endswith(".KQ") or t in NAVER_INDEX


# ---------- 출처 1: Yahoo ----------
def fetch_yahoo(ticker, rng="1y"):
    last_err = None
    for host in ("query1", "query2"):
        url = (f"https://{host}.finance.yahoo.com/v8/finance/chart/{urllib.request.quote(ticker)}"
               f"?range={rng}&interval=1d&includePrePost=false&events=div%2Csplits")
        try:
            res = json.loads(_get(url))["chart"]["result"][0]
            return parse_yahoo(res)
        except Exception as e:  # noqa
            last_err = e
            time.sleep(0.5)
    raise RuntimeError(f"yahoo {ticker}: {last_err}")


def parse_yahoo(res):
    meta = res["meta"]
    ts = res.get("timestamp") or []
    q = res["indicators"]["quote"][0]
    adj = (res["indicators"].get("adjclose") or [{}])[0].get("adjclose")
    tz = dt.timezone(dt.timedelta(seconds=meta.get("gmtoffset", 0)))
    rows = []
    for i, t in enumerate(ts):
        o, h, l, c, v = (q[k][i] for k in ("open", "high", "low", "close", "volume"))
        if None in (o, h, l, c):
            continue
        rows.append({"date": dt.datetime.fromtimestamp(t, tz).date().isoformat(),
                     "o": o, "h": h, "l": l, "c": c, "v": v or 0,
                     "adj": (adj[i] if adj and adj[i] is not None else c)})
    now = time.time()
    reg = (meta.get("currentTradingPeriod") or {}).get("regular") or {}
    in_progress = False
    if rows and reg:
        end_date = dt.datetime.fromtimestamp(reg.get("end", 0), tz).date().isoformat()
        if rows[-1]["date"] == end_date and reg.get("start", 0) <= now < reg.get("end", 0):
            in_progress = True
    info = {"name": meta.get("shortName") or meta.get("longName"), "currency": meta.get("currency"),
            "exchange": meta.get("exchangeName"), "live_price": meta.get("regularMarketPrice"),
            "live_time_utc": dt.datetime.fromtimestamp(meta.get("regularMarketTime", 0), dt.timezone.utc).isoformat()}
    return info, rows, in_progress, "yahoo"


# ---------- 출처 2: 네이버 (한국) ----------
def fetch_naver(ticker, count=300):
    code = NAVER_INDEX.get(ticker) or ticker.split(".")[0]
    url = f"https://fchart.stock.naver.com/sise.nhn?symbol={code}&timeframe=day&count={count}&requestType=0"
    txt = _get(url).decode("euc-kr", errors="ignore")
    name = (re.search(r'name="([^"]+)"', txt) or [None, None])[1]
    rows = []
    for d in re.findall(r'data="([^"]+)"', txt):
        p = d.split("|")  # 날짜|시가|고가|저가|종가|거래량
        if len(p) < 6 or not p[1] or p[1] == "0":
            continue
        ds = f"{p[0][:4]}-{p[0][4:6]}-{p[0][6:8]}"
        o, h, l, c, v = (float(x) for x in p[1:6])
        rows.append({"date": ds, "o": o, "h": h, "l": l, "c": c, "v": v, "adj": c})
    if not rows:
        raise RuntimeError(f"naver {ticker}: no rows")
    now = dt.datetime.now(KST)
    in_progress = (rows[-1]["date"] == now.date().isoformat() and now.weekday() < 5
                   and dt.time(9, 0) <= now.time() < dt.time(15, 40))
    info = {"name": name, "currency": "KRW", "exchange": "KRX", "live_price": rows[-1]["c"],
            "live_time_utc": now.astimezone(dt.timezone.utc).isoformat()}
    return info, rows, in_progress, "naver"


# ---------- 출처 3: Stooq (미국) ----------
def fetch_stooq(ticker):
    sym = STOOQ_INDEX.get(ticker) or (ticker.lower().replace("-", ".") + ".us")
    txt = _get(f"https://stooq.com/q/d/l/?s={urllib.request.quote(sym)}&i=d").decode()
    rows = []
    for r in csv.DictReader(io.StringIO(txt)):
        try:
            rows.append({"date": r["Date"], "o": float(r["Open"]), "h": float(r["High"]), "l": float(r["Low"]),
                         "c": float(r["Close"]), "v": float(r.get("Volume") or 0), "adj": float(r["Close"])})
        except (KeyError, ValueError):
            continue
    if not rows:
        raise RuntimeError(f"stooq {ticker}: no rows ({txt[:60]!r})")
    rows = rows[-300:]
    now_et = dt.datetime.now(ET)
    in_progress = (rows[-1]["date"] == now_et.date().isoformat() and now_et.weekday() < 5
                   and dt.time(9, 30) <= now_et.time() < dt.time(16, 0))
    info = {"name": None, "currency": "USD", "exchange": "US", "live_price": rows[-1]["c"],
            "live_time_utc": dt.datetime.now(dt.timezone.utc).isoformat()}
    return info, rows, in_progress, "stooq"


# ---------- 출처 4: yfinance 라이브러리 (Yahoo, 2026-12-07 추가) ----------
# GitHub Actions 서버에서 Yahoo chart API를 직접 부르면 429(요청 과다)가 난다(12/7 첫 실행).
# yfinance는 브라우저 흉내(curl_cffi)로 접속해 이 제한을 덜 받는다. 설치: pip install yfinance
def fetch_yf(ticker):
    import yfinance as yf  # noqa
    df = yf.Ticker(ticker).history(period="1y", interval="1d", auto_adjust=False, actions=False)
    if df is None or df.empty:
        raise RuntimeError(f"yfinance {ticker}: empty")
    rows = []
    for idx, r in df.iterrows():
        o, h, l, c = (float(r[k]) for k in ("Open", "High", "Low", "Close"))
        if any(math.isnan(x) for x in (o, h, l, c)):
            continue
        adj = float(r["Adj Close"]) if "Adj Close" in df.columns and not math.isnan(float(r["Adj Close"])) else c
        v = float(r.get("Volume", 0) or 0)
        rows.append({"date": idx.date().isoformat(), "o": o, "h": h, "l": l, "c": c, "v": v, "adj": adj})
    if not rows:
        raise RuntimeError(f"yfinance {ticker}: no rows")
    if is_kr(ticker):
        now = dt.datetime.now(KST)
        in_progress = (rows[-1]["date"] == now.date().isoformat() and now.weekday() < 5
                       and dt.time(9, 0) <= now.time() < dt.time(15, 40))
        cur, exch = "KRW", "KRX"
    else:
        now = dt.datetime.now(ET)
        in_progress = (rows[-1]["date"] == now.date().isoformat() and now.weekday() < 5
                       and dt.time(9, 30) <= now.time() < dt.time(16, 0))
        cur, exch = ("KRW" if ticker in FX else "USD"), "US"
    info = {"name": None, "currency": cur, "exchange": exch, "live_price": rows[-1]["c"],
            "live_time_utc": dt.datetime.now(dt.timezone.utc).isoformat()}
    return info, rows, in_progress, "yfinance"


# ---------- 출처 5: Nasdaq 공개 API (미국, 2026-12-07 추가) ----------
NASDAQ_ETF = set(US_SECTOR_ETF) | {"SPY", "QQQ", "GLD"}


def fetch_nasdaq(ticker):
    if ticker.startswith("^") or ticker in FX:
        raise RuntimeError("nasdaq: index/fx not supported")
    sym = ticker.replace("-", ".")
    ac = "etf" if ticker in NASDAQ_ETF else "stocks"
    today = dt.date.today()
    url = (f"https://api.nasdaq.com/api/quote/{urllib.request.quote(sym)}/historical?assetclass={ac}"
           f"&fromdate={(today - dt.timedelta(days=400)).isoformat()}&todate={today.isoformat()}&limit=400")
    req = urllib.request.Request(url, headers={**UA, "Accept": "application/json, text/plain, */*",
                                               "Origin": "https://www.nasdaq.com", "Referer": "https://www.nasdaq.com/"})
    with urllib.request.urlopen(req, timeout=20) as r:
        js = json.loads(r.read())
    trows = (((js.get("data") or {}).get("tradesTable") or {}).get("rows")) or []
    num = lambda s: float(str(s).replace("$", "").replace(",", "") or "nan")  # noqa
    rows = []
    for t in trows:
        try:
            m, d, y = t["date"].split("/")
            rows.append({"date": f"{y}-{m}-{d}", "o": num(t["open"]), "h": num(t["high"]), "l": num(t["low"]),
                         "c": num(t["close"]), "v": num(t.get("volume") or 0), "adj": num(t["close"])})
        except (KeyError, ValueError):
            continue
    rows = [r for r in rows if not math.isnan(r["c"])]
    rows.sort(key=lambda r: r["date"])
    if not rows:
        raise RuntimeError(f"nasdaq {ticker}: no rows")
    now = dt.datetime.now(ET)
    in_progress = (rows[-1]["date"] == now.date().isoformat() and now.weekday() < 5
                   and dt.time(9, 30) <= now.time() < dt.time(16, 0))
    info = {"name": None, "currency": "USD", "exchange": "US", "live_price": rows[-1]["c"],
            "live_time_utc": dt.datetime.now(dt.timezone.utc).isoformat()}
    return info, rows, in_progress, "nasdaq(비수정)"


def fetch_any(ticker):
    # 2026-12-07: 순서 변경. 한국은 KRX 정규장 종가를 위해 yfinance 우선(네이버 차트는 대체거래소 시간외 포함 종가로 보임),
    # 미국은 Yahoo 직접 호출이 429로 막혀 yfinance → Nasdaq → Yahoo 직접 → Stooq.
    if ticker in FX:
        srcs = [fetch_yf, fetch_yahoo]
    elif is_kr(ticker):
        srcs = [fetch_yf, fetch_naver, fetch_yahoo]
    else:
        srcs = [fetch_yf, fetch_nasdaq, fetch_yahoo, fetch_stooq]
    errs = []
    for f in srcs:
        try:
            return f(ticker)
        except Exception as e:  # noqa
            errs.append(str(e)[:120])
    raise RuntimeError(" / ".join(errs))


def sma(vals, n):
    return sum(vals[-n:]) / n if len(vals) >= n else None


def ret(vals, n):
    return (vals[-1] / vals[-1 - n] - 1) * 100 if len(vals) > n else None


def atr(rows, n=14):
    if len(rows) < n + 1:
        return None
    trs = [max(rows[i]["h"] - rows[i]["l"], abs(rows[i]["h"] - rows[i - 1]["c"]), abs(rows[i]["l"] - rows[i - 1]["c"]))
           for i in range(1, len(rows))]
    return sum(trs[-n:]) / n


def metrics(rows):
    """완료된 일봉(rows) 기준 지표."""
    c = [r["c"] for r in rows]
    a = [r["adj"] for r in rows]
    v = [r["v"] for r in rows]
    last = rows[-1]
    m = {
        "last_date": last["date"], "open": last["o"], "close": last["c"], "prev_high": rows[-2]["h"] if len(rows) > 1 else None,
        "high": last["h"], "low": last["l"], "volume": last["v"],
        "ret5": ret(a, 5), "ret20": ret(a, 20), "ret60": ret(a, 60),
        "ma20": sma(c, 20), "ma50": sma(c, 50), "ma200": sma(c, 200),
        "vol_avg20": sma(v[:-1], 20) if len(v) > 20 else None,
        "atr14": atr(rows, 14),
        "high20": max(r["h"] for r in rows[-20:]), "low20": min(r["l"] for r in rows[-20:]),
        "high60": max(r["h"] for r in rows[-60:]), "low60": min(r["l"] for r in rows[-60:]),
        "bars": len(rows),
    }
    m["atr_pct"] = m["atr14"] / last["c"] * 100 if m["atr14"] else None
    m["vol_ratio"] = last["v"] / m["vol_avg20"] if m["vol_avg20"] else None
    for k in ("ma20", "ma50", "ma200"):
        m[f"vs_{k}"] = (last["c"] / m[k] - 1) * 100 if m[k] else None
    idx_hi = max(range(len(rows) - 20, len(rows)), key=lambda i: rows[i]["h"]) if len(rows) >= 20 else len(rows) - 1
    m["days_since_high20"] = len(rows) - 1 - idx_hi
    m["pullback_pct"] = (min(r["l"] for r in rows[idx_hi:]) / rows[idx_hi]["h"] - 1) * 100
    seg = v[idx_hi + 1:-1] if idx_hi + 1 < len(v) - 1 else []
    base = v[max(0, idx_hi - 20):idx_hi]
    m["pullback_vol_ratio"] = (sum(seg) / len(seg)) / (sum(base) / len(base)) if seg and base and sum(base) else None
    m["up_day"] = len(rows) > 1 and last["c"] > rows[-2]["c"]
    m["reclaim_prev_high"] = len(rows) > 1 and last["c"] > rows[-2]["h"]
    m["last5"] = [{k: r[k] for k in ("date", "o", "h", "l", "c", "v")} for r in rows[-5:]]  # 모의 판정용 최근 5일 OHLC
    return m


def market_of(t):
    if t.endswith(".KS") or t == "^KS11":
        return "KS"
    if t.endswith(".KQ") or t == "^KQ11":
        return "KQ"
    return "US"


def fmt(x, d=2):
    return "—" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x:,.{d}f}"


def save_csv(csv_dir, ticker, rows, src, in_progress):
    os.makedirs(csv_dir, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", ticker)
    with open(os.path.join(csv_dir, safe + ".csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "open", "high", "low", "close", "adj_close", "volume", "source", "in_progress"])
        for i, r in enumerate(rows):
            ip = in_progress and i == len(rows) - 1
            w.writerow([r["date"], r["o"], r["h"], r["l"], r["c"], r["adj"], r["v"], src, "Y" if ip else "N"])


def check():
    tests = [("yfinance", fetch_yf, "LLY"), ("yfinance-KR", fetch_yf, "005380.KS"), ("nasdaq", fetch_nasdaq, "LLY"),
             ("yahoo", fetch_yahoo, "^GSPC"), ("yahoo-KR", fetch_yahoo, "005380.KS"),
             ("naver", fetch_naver, "005380.KS"), ("stooq", fetch_stooq, "LLY")]
    ok = 0
    for name, f, t in tests:
        try:
            info, rows, ip, src = f(t)
            print(f"OK {name} {t} last={rows[-1]['date']} close={rows[-1]['c']} in_progress={ip}")
            ok += 1
        except Exception as e:  # noqa
            print(f"BLOCKED {name} {t}: {str(e)[:100]}")
    return 0 if ok else 2


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--tickers", nargs="*")
    ap.add_argument("--out", default="market_data")
    ap.add_argument("--csv-dir", default=None, help="종목별 일봉 CSV 저장 폴더(선택)")
    ap.add_argument("--no-universe", action="store_true")
    args = ap.parse_args()
    if args.check:
        return check()

    tickers = list(args.tickers or [])
    if not args.no_universe:
        tickers += KR_UNIVERSE + US_UNIVERSE
    tickers += list(INDEX.values()) + US_SECTOR_ETF + FX
    tickers = list(dict.fromkeys(tickers))

    out, errors = {}, {}
    for t in tickers:
        try:
            info, rows, ip, src = fetch_any(t)
            if args.csv_dir:
                save_csv(args.csv_dir, t, rows, src, ip)
            done = rows[:-1] if ip else rows
            if len(done) < 61:
                raise RuntimeError(f"bars={len(done)} (<61)")
            m = metrics(done)
            m.update(info)
            m.update({"ticker": t, "in_progress": ip, "source": src,
                      "today_partial": rows[-1] if ip else None})
            out[t] = m
        except Exception as e:  # noqa
            errors[t] = str(e)
        time.sleep(0.15)

    for t, m in out.items():
        mk = market_of(t)
        bench = out.get(INDEX["US"] if mk == "US" else INDEX[mk])
        if bench:
            for n in (20, 60):
                if m[f"ret{n}"] is not None and bench[f"ret{n}"] is not None:
                    m[f"rs{n}"] = m[f"ret{n}"] - bench[f"ret{n}"]

    now_kst = dt.datetime.now(KST).strftime("%Y-%m-%d %H:%M KST")
    now_utc = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    out_dir = os.path.dirname(args.out)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(args.out + ".json", "w") as f:
        json.dump({"generated": now_kst, "generated_utc": now_utc, "sources": "yahoo → naver(KR) / stooq(US)",
                   "data": out, "errors": errors}, f, ensure_ascii=False, indent=1)

    cols = ["ticker", "name", "source", "last_date", "close", "ret20", "rs20", "ret60", "rs60", "vs_ma20", "vs_ma50", "vs_ma200",
            "days_since_high20", "pullback_pct", "pullback_vol_ratio", "up_day", "reclaim_prev_high", "vol_ratio", "atr_pct", "in_progress"]
    lines = [f"# 시세·지표 표 ({now_kst} 생성, 완료된 일봉 기준, 출처는 source 열)", "",
             "| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for t, m in sorted(out.items(), key=lambda kv: (market_of(kv[0]), -(kv[1].get("rs20") or -999))):
        row = []
        for c in cols:
            x = m.get(c)
            row.append(fmt(x) if isinstance(x, float) else ("Y" if x is True else "N" if x is False else str(x if x is not None else "—")))
        lines.append("| " + " | ".join(row) + " |")
    if errors:
        lines += ["", "## 오류", *[f"- {k}: {v}" for k, v in errors.items()]]
    with open(args.out + ".md", "w") as f:
        f.write("\n".join(lines) + "\n")
    print(f"done: {len(out)} ok, {len(errors)} errors -> {args.out}.md / .json")
    return 0 if out else 3


if __name__ == "__main__":
    sys.exit(main())
