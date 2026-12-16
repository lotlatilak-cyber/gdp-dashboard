"""NSE paper-trading signal app. Run: streamlit run nse_agents.py"""
import urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from datetime import time
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import streamlit.components.v1 as components
import json
import yfinance as yf

OPEN, LAST_ENTRY, EXIT = time(9, 30), time(14, 45), time(15, 0)

# Agent 1: Data
@st.cache_data(ttl=60)
def data_agent(sym):
    d = yf.Ticker(sym if sym.startswith("^") else sym + ".NS").history(period="60d", interval="5m")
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
    vwap = 1 if r.Close > (r.ema21 if pd.isna(r.vwap) else r.vwap) else -1
    mom = 1 if 55 < r.rsi < 75 else -1 if 25 < r.rsi < 45 else 0
    vol = (1 if r.Close > r.Open else -1) if r.Volume > 1.5 * r.vavg else 0
    brk = 1 if r.Close > r.orh else -1 if r.Close < r.orl else 0
    return {"Trend": trend, "VWAP": vwap, "Momentum": mom, "Volume": vol, "Breakout": brk}

# Agent 7: News (simple keyword count, headlines meeru kuda chadavandi)
@st.cache_data(ttl=300)
def news_agent(sym):
    q = urllib.parse.quote(("Nifty Sensex market" if sym.startswith("^") else f"{sym} share NSE") + " when:2d")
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


NIFTY50 = """ADANIENT ADANIPORTS APOLLOHOSP ASIANPAINT AXISBANK BAJAJ-AUTO BAJFINANCE BAJAJFINSV BEL
BHARTIARTL CIPLA COALINDIA DRREDDY EICHERMOT ETERNAL GRASIM HCLTECH HDFCBANK HDFCLIFE HINDALCO
HINDUNILVR ICICIBANK ITC INFY INDIGO JSWSTEEL JIOFIN KOTAKBANK LT M&M MARUTI MAXHEALTH NTPC NESTLEIND
ONGC POWERGRID RELIANCE SBILIFE SHRIRAMFIN SBIN SUNPHARMA TCS TATACONSUM TMPV TATASTEEL TECHM TITAN
TRENT ULTRACEMCO WIPRO""".split()

@st.cache_data(ttl=60)
def market_agent():
    d = yf.download([x + ".NS" for x in NIFTY50], period="5d", interval="1d",
                    progress=False, auto_adjust=False)
    rows = []
    for x in NIFTY50:
        c = d["Close"].get(x + ".NS")
        if c is None or c.count() < 2:
            continue
        c = c.dropna()
        rows.append({"Stock": x, "Price": round(float(c.iloc[-1]), 2),
                     "Change %": round(float(c.iloc[-1] / c.iloc[-2] - 1) * 100, 2)})
    return pd.DataFrame(rows)

@st.cache_data(ttl=60)
def index_quote(sym):
    c = yf.Ticker(sym).history(period="5d").Close.dropna()
    return (float(c.iloc[-1]), float(c.iloc[-1] / c.iloc[-2] - 1) * 100) if len(c) > 1 else None

CITY = """<div id="c" style="height:360px;background:#070b1d;border-radius:16px;overflow:hidden;position:relative">
<div id="t" style="position:absolute;top:8px;left:12px;color:#fff;font:14px sans-serif">Nifty 50: bar meeda tap cheyandi</div></div>
<script src="https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js"></script>
<script>
const D=__D__,c=document.getElementById('c'),W=c.clientWidth||360,S=new THREE.Scene(),
cam=new THREE.PerspectiveCamera(45,W/360,.1,200),R=new THREE.WebGLRenderer({antialias:true,alpha:true});
R.setSize(W,360);c.appendChild(R.domElement);cam.position.set(0,11,17);cam.lookAt(0,0,0);
const G=new THREE.Group();S.add(G,new THREE.AmbientLight(0xffffff,.6));
const L=new THREE.DirectionalLight(0xffffff,.8);L.position.set(5,10,7);S.add(L);
G.add(new THREE.GridHelper(14,14,0x2b4a8f,0x17264d));
const B=D.map((s,i)=>{const h=.3+Math.min(Math.abs(s['Change %']),5),
m=new THREE.Mesh(new THREE.BoxGeometry(1,1,1),new THREE.MeshPhongMaterial({color:s['Change %']>=0?0x00e59b:0xff4d6d}));
m.position.set((i%8-3.5)*1.5,0,(Math.floor(i/8)-3)*1.5);m.userData={s,h};G.add(m);return m});
let t=0;(function a(){t=Math.min(1,t+.015);B.forEach(m=>{m.scale.y=m.userData.h*t;m.position.y=m.scale.y/2});
G.rotation.y+=.004;R.render(S,cam);requestAnimationFrame(a)})();
R.domElement.onpointerdown=e=>{const r=R.domElement.getBoundingClientRect(),q=new THREE.Raycaster();
q.setFromCamera({x:(e.clientX-r.left)/r.width*2-1,y:1-(e.clientY-r.top)/r.height*2},cam);
const h=q.intersectObjects(B)[0];if(h){const s=h.object.userData.s;
document.getElementById('t').textContent=s.Stock+'  ₹'+s.Price+'  '+s['Change %']+'%'}};
</script>"""

st.set_page_config(page_title="NSE Agents", layout="wide")
st.markdown("""<style>
.stApp{background:radial-gradient(circle at 20% 0%,#1b2a6b,#070b1d 55%);color:#eef2ff}
.stApp h1,.stApp h2,.stApp h3,.stApp p,.stApp label{color:#eef2ff}
header[data-testid="stHeader"]{background:transparent}
.cards{display:grid;grid-template-columns:1fr 1fr;gap:10px;perspective:600px}
.card{padding:12px;border-radius:14px;background:#ffffff12;border:1px solid #ffffff2e;
box-shadow:0 10px 24px #0008;animation:tilt 5s ease-in-out infinite alternate}
.card b{font-size:1.3rem;display:block}
@keyframes tilt{from{transform:rotateY(-7deg) rotateX(4deg)}to{transform:rotateY(7deg) rotateX(-2deg)}}
</style>""", unsafe_allow_html=True)
st.title("NSE Market Desk")
st.caption("Paper trading kosam. Guarantee ledu. Free data late ga raavachu.")
budget = st.sidebar.number_input("Budget ₹", 1000, value=20000)
maxloss = st.sidebar.number_input("Max loss per trade ₹", 50, value=200)

def chart(a, name):
    d = a["d"].tail(60)
    x = d.index.strftime("%d %H:%M")
    fig = go.Figure(go.Candlestick(x=x, open=d.Open, high=d.High, low=d.Low, close=d.Close, name=name))
    for col in ("ema9", "ema21"):
        fig.add_scatter(x=x, y=d[col], name=col)
    fig.update_layout(template="plotly_dark", paper_bgcolor="rgba(0,0,0,0)", height=380,
                      xaxis_type="category", xaxis_rangeslider_visible=False,
                      margin=dict(l=0, r=0, t=10, b=0), legend_orientation="h")
    st.plotly_chart(fig)

def past(sym):
    bt = backtest_agent(sym)
    if bt:
        wins = sum(x > 0 for x in bt)
        st.write(f"Past test: {len(bt)} trades, {wins} profit, total {sum(bt):+.1f}R (charges, premium kaakunda)")

@st.fragment(run_every=60)
def screen():
    t1, t2, t3 = st.tabs(["Market", "Nifty CALL/PUT", "Stocks"])
    with t1:
        cards = ""
        for name, sym in (("Nifty 50", "^NSEI"), ("Bank Nifty", "^NSEBANK"),
                          ("Sensex", "^BSESN"), ("India VIX", "^INDIAVIX")):
            q = index_quote(sym)
            if q:
                color = "#00e59b" if q[1] >= 0 else "#ff4d6d"
                cards += f'<div class="card">{name}<b>{q[0]:,.2f}</b><span style="color:{color}">{q[1]:+.2f}%</span></div>'
        st.markdown(f'<div class="cards">{cards}</div>', unsafe_allow_html=True)
        m = market_agent()
        if m.empty:
            st.error("Market data raaledu. Konchem sepu aagandi.")
        else:
            up = int((m["Change %"] > 0).sum())
            st.subheader(f"Perigindi {up} | Taggindi {int((m['Change %'] < 0).sum())}")
            html = CITY.replace("__D__", json.dumps(m.to_dict("records")))
            if hasattr(st, "iframe"):
                st.iframe(html, height=380)
            else:
                components.html(html, height=380)
            m = m.sort_values("Change %", ascending=False)
            st.write("Top gainers")
            st.dataframe(m.head(5), hide_index=True)
            st.write("Top losers")
            st.dataframe(m.tail(5).iloc[::-1], hide_index=True)
    with t2:
        a = chief_agent("^NSEI")
        if not a:
            st.error("Nifty data raaledu.")
        else:
            r, side = a["r"], a["side"]
            st.caption(f"Last candle {a['d'].index[-1]:%d %b %H:%M} IST | Nifty {r.Close:,.2f}")
            if side:
                stop, target = levels_agent(r.Close, r.atr, side)
                kind = "CALL (CE)" if side == 1 else "PUT (PE)"
                st.success(f"{kind} | ATM strike {int(round(r.Close / 50) * 50)}")
                st.write(f"Nifty entry {r.Close:,.0f} | Stop {stop:,.0f} | Target {target:,.0f}")
                st.warning("Ivi Nifty index levels, option premium kaadu. Option lo premium motham povachu.")
            else:
                st.info("CALL vaddu, PUT vaddu. WAIT: " + a["why"])
            chart(a, "Nifty 50")
            past("^NSEI")
    with t3:
        s = st.selectbox("Stock", NIFTY50, index=NIFTY50.index("RELIANCE"))
        a = chief_agent(s)
        if not a:
            st.error("Data raaledu.")
        else:
            r, side = a["r"], a["side"]
            if side:
                stop, target = levels_agent(r.Close, r.atr, side)
                st.success(f"{'BUY' if side == 1 else 'SELL'} {risk_agent(r.Close, stop, budget, maxloss)} shares | "
                           f"Entry ₹{r.Close:.2f} | Stop ₹{stop:.2f} | Target ₹{target:.2f}")
            else:
                st.info("WAIT: " + a["why"])
            chart(a, s)
            past(s)
            for h in a["heads"]:
                st.text("• " + h)

screen()
