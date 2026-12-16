"""NSE paper-trading signal app. Run: streamlit run nse_agents.py"""
import urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from datetime import time
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import yfinance as yf

OPEN, LAST_ENTRY, EXIT = time(9, 30), time(14, 45), time(15, 0)

# Agent 1: Data
@st.cache_data(ttl=60)
def data_agent(sym):
    d = yf.Ticker(sym + ".NS").history(period="60d", interval="5m")
    if d.empty:
        return d
    d.index = d.index.tz_convert("Asia/Kolkata")
    now = pd.Timestamp.now(tz="Asia/Kolkata")
    d = d[d.index + pd.Timedelta(minutes=5) <= now]  # closed candles only
    day = d.index.date
    d["ema9"] = d.Close.ewm(span=9).mean()
    d["ema21"] = d.Close.ewm(span=21).mean()
    pv = (d.High + d.Low + d.Close) / 3 * d.Volume
    d["vwap"] = pv.groupby(day).cumsum() / d.Volume.groupby(day).cumsum()
    ch = d.Close.diff()
    up = ch.clip(lower=0).ewm(alpha=1 / 14).mean()
    dn = (-ch.clip(upper=0)).ewm(alpha=1 / 14).mean()
    d["rsi"] = 100 - 100 / (1 + up / dn)
    tr = pd.concat([d.High - d.Low, (d.High - d.Close.shift()).abs(),
                    (d.Low - d.Close.shift()).abs()], axis=1).max(axis=1)
    d["atr"] = tr.ewm(alpha=1 / 14).mean()
    d["vavg"] = d.Volume.rolling(20).mean()
    first = d.between_time("09:15", "09:29")
    d["orh"] = pd.Series(day, index=d.index).map(first.High.groupby(first.index.date).max())
    d["orl"] = pd.Series(day, index=d.index).map(first.Low.groupby(first.index.date).min())
    return d

# Agents 2-6: chart analysis, each votes +1 (buy), -1 (sell) or 0
def votes(r):
    trend = 1 if r.ema9 > r.ema21 else -1
    vwap = 1 if r.Close > r.vwap else -1
    mom = 1 if 55 < r.rsi < 75 else -1 if 25 < r.rsi < 45 else 0
    vol = (1 if r.Close > r.Open else -1) if r.Volume > 1.5 * r.vavg else 0
    brk = 1 if r.Close > r.orh else -1 if r.Close < r.orl else 0
    return {"Trend": trend, "VWAP": vwap, "Momentum": mom, "Volume": vol, "Breakout": brk}

# Agent 7: News (simple keyword count, headlines meeru kuda chadavandi)
@st.cache_data(ttl=300)
def news_agent(sym):
    q = urllib.parse.quote(f"{sym} share NSE when:2d")
    url = f"https://news.google.com/rss/search?q={q}&hl=en-IN&gl=IN&ceid=IN:en"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        root = ET.fromstring(urllib.request.urlopen(req, timeout=10).read())
    except Exception:
        return None, []
    heads = [i.findtext("title") for i in root.iter("item")][:8]
    good = ("surge", "gain", "rally", "profit rises", "upgrade", "wins", "order", "jumps")
    bad = ("fall", "drop", "loss", "downgrade", "probe", "fraud", "slump", "plunge")
    s = sum(any(w in h.lower() for w in good) - any(w in h.lower() for w in bad) for h in heads)
    return (s > 1) - (s < -1), heads

# Agent 8: Entry, stop loss, target
def levels_agent(price, atr, side):
    risk = 1.5 * atr
    return price - side * risk, price + side * 2 * risk

# Agent 9: Risk and quantity
def risk_agent(price, stop, budget, maxloss):
    return int(min(maxloss // abs(price - stop), budget // price))

# Agent 10: Backtest, same chart rules, one trade per day, no charges
@st.cache_data(ttl=3600)
def backtest_agent(sym):
    res = []
    for _, g in data_agent(sym).groupby(lambda x: x.date()):
        for i in range(len(g) - 1):
            r = g.iloc[i]
            if not OPEN <= g.index[i + 1].time() <= LAST_ENTRY:
                continue
            score = sum(votes(r).values())
            if abs(score) < 4:
                continue
            side = 1 if score > 0 else -1
            after = g.iloc[i + 1:]
            after = after[after.index.time < EXIT]
            entry = after.Open.iloc[0]
            stop, target = levels_agent(entry, r.atr, side)
            out = None
            for _, b in after.iterrows():
                if (b.Low <= stop) if side == 1 else (b.High >= stop):
                    out = -1.0
                    break
                if (b.High >= target) if side == 1 else (b.Low <= target):
                    out = 2.0
                    break
            if out is None:
                out = side * (after.Close.iloc[-1] - entry) / (1.5 * r.atr)
            res.append(out)
            break
    return res

# Agent 11: Chief, final decision
def chief_agent(sym):
    d = data_agent(sym)
    if d.empty:
        return None
    r, now = d.iloc[-1], pd.Timestamp.now(tz="Asia/Kolkata")
    v = votes(r)
    news, heads = news_agent(sym)
    score = sum(v.values())
    side = 1 if score >= 4 else -1 if score <= -4 else 0
    why = "Agents madhya agreement ledu" if side == 0 else "Chart agents agree"
    if side and news == -side:
        side, why = 0, "News opposite ga undi"
    if now - d.index[-1] > pd.Timedelta(minutes=12):
        side, why = 0, "Data paathadi / market closed"
    elif not OPEN <= now.time() <= LAST_ENTRY:
        side, why = 0, "Entry time kaadu (9:30 AM - 2:45 PM)"
    v["News"] = news
    return dict(d=d, r=r, side=side, why=why, votes=v, heads=heads)

st.set_page_config(page_title="NSE Agents", layout="wide")
st.title("NSE Trading Agents (paper only)")
st.caption("Guarantee ledu. Free data late ga raavachu. Orders vellavu.")
watch = st.sidebar.text_input("Stocks", "RELIANCE,TCS,INFY,HDFCBANK,ICICIBANK,SBIN")
budget = st.sidebar.number_input("Budget ₹", 1000, value=20000)
maxloss = st.sidebar.number_input("Max loss per trade ₹", 50, value=200)
syms = [s.strip().upper() for s in watch.split(",") if s.strip()] or ["RELIANCE"]

@st.fragment(run_every=60)
def screen():
    rows = []
    for s in syms:  # scanner
        a = chief_agent(s)
        if a:
            rows.append({"Stock": s, "Signal": {1: "BUY", -1: "SELL", 0: "WAIT"}[a["side"]],
                         "Price": round(a["r"].Close, 2), "Reason": a["why"]})
    st.dataframe(rows, hide_index=True)
    s = st.selectbox("Stock chudandi", syms)
    a = chief_agent(s)
    if not a:
        st.error("Data raaledu. Symbol / internet check cheyandi.")
        return
    d, r, side = a["d"].tail(75), a["r"], a["side"]
    st.caption(f"Last candle: {d.index[-1]:%d %b %H:%M} IST")
    fig = go.Figure(go.Candlestick(x=d.index.strftime("%d %H:%M"), open=d.Open,
                                   high=d.High, low=d.Low, close=d.Close, name=s))
    for col in ("ema9", "ema21", "vwap"):
        fig.add_scatter(x=d.index.strftime("%d %H:%M"), y=d[col], name=col)
    fig.update_layout(xaxis_rangeslider_visible=False, xaxis_type="category")
    if side:
        stop, target = levels_agent(r.Close, r.atr, side)
        qty = risk_agent(r.Close, stop, budget, maxloss)
        for y, name in ((r.Close, "Entry"), (stop, "Stop"), (target, "Target")):
            fig.add_hline(y=y, annotation_text=name, line_dash="dot")
        if qty:
            st.success(f"{'BUY' if side == 1 else 'SELL'} {qty} shares | Entry ₹{r.Close:.2f} | "
                       f"Stop ₹{stop:.2f} | Target ₹{target:.2f}")
        else:
            st.warning("Mee budget / max loss ki ee trade saripodu.")
    else:
        st.info("WAIT: " + a["why"])
    st.plotly_chart(fig)
    names = {1: "Buy", -1: "Sell", 0: "Neutral", None: "News raaledu"}
    st.write(" | ".join(f"**{k}**: {names[x]}" for k, x in a["votes"].items()))
    bt = backtest_agent(s)
    if bt:
        wins = sum(x > 0 for x in bt)
        st.write(f"**Past test:** {len(bt)} trades, {wins} profit ({wins / len(bt):.0%}), "
                 f"total {sum(bt):+.1f}R (charges kaakunda, news kaakunda). "
                 "R = oka trade lo risk chesina amount.")
    st.subheader("News")
    for h in a["heads"]:
        st.text("• " + h)

screen()
