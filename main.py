"""QuantLab 行情代理：前端 -> 本服务 -> Yahoo / Alpha Vantage。
Key 只存在服务器环境变量里，不会暴露给浏览器。"""
import os
import re
import time

import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(title="QuantLab API")

# 只允许你的前端域名访问，例如 https://yourname.github.io
ORIGINS = [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "http://localhost:8000").split(",") if o.strip()]
app.add_middleware(CORSMiddleware, allow_origins=ORIGINS, allow_methods=["GET"], allow_headers=["*"])

SYMBOL_RE = re.compile(r"^[A-Z][A-Z.\-]{0,9}$")
CACHE: dict = {}
TTL = 3600  # 缓存 1 小时，减少对数据源的请求，避免被限流


def fetch_yahoo(symbol: str, years: int):
    import yfinance as yf  # 非官方接口，可能限流或失效，仅建议学习使用

    df = yf.Ticker(symbol).history(period=f"{years}y", auto_adjust=True)
    if df.empty:
        raise ValueError("未找到该股票，或数据源暂时不可用")
    return [{"d": ts.strftime("%Y-%m-%d"), "c": round(float(c), 4)} for ts, c in df["Close"].items()]


def fetch_alphavantage(symbol: str, years: int):
    key = os.getenv("ALPHAVANTAGE_KEY")
    if not key:
        raise ValueError("服务器未配置 ALPHAVANTAGE_KEY")
    params = {"function": "TIME_SERIES_DAILY", "symbol": symbol, "outputsize": "full", "apikey": key}
    try:
        j = httpx.get("https://www.alphavantage.co/query", params=params, timeout=20).json()
    except httpx.HTTPError:
        raise ValueError("行情源请求失败")  # 不回传原始异常，避免泄露带 Key 的 URL
    series = j.get("Time Series (Daily)")
    if not series:
        raise ValueError(j.get("Note") or j.get("Information") or j.get("Error Message") or "行情源返回异常")
    days = sorted(series)[-years * 252:]
    return [{"d": d, "c": float(series[d]["4. close"])} for d in days]


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/api/prices")
def prices(symbol: str = Query(...), years: int = Query(5, ge=1, le=20), source: str = "yahoo"):
    s = symbol.strip().upper()
    if not SYMBOL_RE.match(s):
        raise HTTPException(400, "股票代码格式不正确")
    if source not in ("yahoo", "alphavantage"):
        raise HTTPException(400, "source 只能是 yahoo 或 alphavantage")

    key = (s, years, source)
    hit = CACHE.get(key)
    if hit and time.time() - hit[0] < TTL:
        return {"symbol": s, "source": source, "cached": True, "data": hit[1]}

    try:
        data = fetch_yahoo(s, years) if source == "yahoo" else fetch_alphavantage(s, years)
    except ValueError as e:
        raise HTTPException(502, str(e))
    except Exception:
        raise HTTPException(502, "行情源暂时不可用，请稍后再试")

    CACHE[key] = (time.time(), data)
    return {"symbol": s, "source": source, "cached": False, "data": data}
