#!/usr/bin/env python3
"""장기 일봉 수집 (2026-12-23 추가) — A안 규칙 재검증용.

수집 대상
  - 미국: S&P500 현재 구성 종목(위키백과 표) + 지수 ETF(SPY QQQ IWM DIA GLD TLT) + 업종 ETF 12개 + 지수(^GSPC ^IXIC)
  - 한국: 코스피 시가총액 상위 200(FinanceDataReader) + KODEX200(069500.KS)·KODEX 코스닥150(229200.KS) + 지수(^KS11 ^KQ11)
  - 위키백과·FDR 접속이 실패하면 기존 수집 목록(data/market_data.json)의 종목으로 대신한다.
기간: 최근 10년(--years), 배당·분할 조정 가격(auto_adjust)
결과: data/history/<티커>.csv.gz (date,open,high,low,close,volume), data/history/_universe.json
주의: '현재' 구성 종목이라 과거에 빠진 종목이 없는 생존 편향이 남는다(분석 때 감안).
"""
import argparse, gzip, json, os, sys, time
import pandas as pd
import yfinance as yf

ETF_US = ["SPY", "QQQ", "IWM", "DIA", "GLD", "TLT", "XLK", "XLF", "XLE", "XLV", "XLI", "XLY", "XLP", "XLU",
          "XLB", "XLRE", "XLC", "SMH"]
IDX = ["^GSPC", "^IXIC", "^KS11", "^KQ11"]
ETF_KR = ["069500.KS", "229200.KQ"]


def sp500():
    try:
        t = pd.read_html("https://en.wikipedia.org/wiki/List_of_S%26P_500_companies")[0]
        return [s.replace(".", "-") for s in t["Symbol"].tolist()]
    except Exception as e:
        print("S&P500 목록 실패:", e)
        return []


def kospi200():
    try:
        import FinanceDataReader as fdr
        df = fdr.StockListing("KOSPI")
        col = "Marcap" if "Marcap" in df.columns else df.columns[-1]
        df = df.sort_values(col, ascending=False).head(200)
        code = "Code" if "Code" in df.columns else "Symbol"
        return [f"{c}.KS" for c in df[code].astype(str).str.zfill(6)]
    except Exception as e:
        print("코스피 목록 실패:", e)
        return []


def fallback():
    try:
        return [t for t in json.load(open("data/market_data.json"))["data"] if not t.startswith("^") and t != "KRW=X"]
    except Exception:
        return []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--years", type=int, default=10)
    ap.add_argument("--out", default="data/history")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    us, kr = sp500(), kospi200()
    if not us or not kr:
        fb = fallback()
        us = us or [t for t in fb if not (t.endswith(".KS") or t.endswith(".KQ"))]
        kr = kr or [t for t in fb if t.endswith(".KS") or t.endswith(".KQ")]
    tickers = sorted(set(us + kr + ETF_US + ETF_KR + IDX))
    print(f"대상 {len(tickers)}개 (미국 {len(us)}, 한국 {len(kr)})")
    ok, fail = [], []
    for i in range(0, len(tickers), 50):
        batch = tickers[i:i + 50]
        for attempt in range(3):
            try:
                df = yf.download(batch, period=f"{a.years}y", interval="1d", auto_adjust=True,
                                 group_by="ticker", threads=True, progress=False)
                break
            except Exception as e:
                print("재시도", attempt, e); time.sleep(10)
        else:
            fail += batch; continue
        for t in batch:
            try:
                d = df[t] if len(batch) > 1 else df
                d = d.dropna(subset=["Close"])
                if len(d) < 200:
                    fail.append(t); continue
                d = d[["Open", "High", "Low", "Close", "Volume"]].round(4)
                d.index = d.index.strftime("%Y-%m-%d")
                with gzip.open(os.path.join(a.out, t.replace("^", "_") + ".csv.gz"), "wt") as f:
                    d.to_csv(f, header=["open", "high", "low", "close", "volume"], index_label="date")
                ok.append(t)
            except Exception:
                fail.append(t)
        time.sleep(2)
    json.dump(dict(generated=time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()), years=a.years,
                   us=us, kr=kr, ok=ok, fail=fail), open(os.path.join(a.out, "_universe.json"), "w"), indent=1)
    print(f"성공 {len(ok)}, 실패 {len(fail)}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
