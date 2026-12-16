"""NSE paper-trading signal app. Run: streamlit run nse_agents.py"""
import urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from datetime import time
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import streamlit.components.v1 as components
import json
import base64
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

@st.cache_data(ttl=10)
def index_quote(sym):
    c = yf.Ticker(sym).history(period="5d").Close.dropna()
    return (float(c.iloc[-1]), float(c.iloc[-1] / c.iloc[-2] - 1) * 100) if len(c) > 1 else None

st.set_page_config(page_title="Pandu Trade Desk", layout="centered")
st.markdown("""<style>
.stApp{background:radial-gradient(circle at 50% 18%,#5b2480,#22103f 45%,#0a0618 85%);color:#f4edff}
.stApp h1,.stApp h2,.stApp h3,.stApp p,.stApp label,.stApp summary,.stApp [data-testid="stMetricValue"]{color:#f4edff}
header[data-testid="stHeader"]{background:transparent}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-bottom:8px;perspective:700px}
.card{background:#ffffff14;border:1px solid #d9b8ff40;border-radius:18px;padding:13px;color:#f4edff;
backdrop-filter:blur(10px);box-shadow:0 12px 28px #0007,inset 0 1px 0 #ffffff30;transition:transform .2s}
.card:active{transform:rotateX(8deg) scale(.97)}
.card b{display:block;font-size:1.15rem}
.up{color:#4dffb4}.dn{color:#ff7c9c}.no{color:#c4b2e8}
.stButton button{width:100%;background:#ffffff18;color:#fff;border:1px solid #d9b8ff55;border-radius:999px}
</style>""", unsafe_allow_html=True)

budget = st.sidebar.number_input("Budget ₹", 1000, value=20000)
maxloss = st.sidebar.number_input("Max loss per trade ₹", 50, value=200)
ALL = ["NIFTY 50", "BANK NIFTY"] + NIFTY50
CODE = {"NIFTY 50": "^NSEI", "BANK NIFTY": "^NSEBANK"}
ss = st.session_state
ss.setdefault("page", "Home")
ss.setdefault("stock", "NIFTY 50")

def open_stock(name):
    ss.stock, ss.page = name, "Chart"

def cards(items):
    st.markdown('<div class="grid">' + "".join(
        f'<div class="card">{a}<b class="{c}">{b}</b><small>{d}</small></div>'
        for a, b, c, d in items) + "</div>", unsafe_allow_html=True)

def trade_text(name, a):
    r, side = a["r"], a["side"]
    stop, target = levels_agent(r.Close, r.atr, side)
    if name in CODE:
        step = 50 if name == "NIFTY 50" else 100
        head = f"{'CALL' if side == 1 else 'PUT'} {int(round(r.Close / step) * step)} (index levels)"
    else:
        head = f"{'BUY' if side == 1 else 'SELL'} {risk_agent(r.Close, stop, budget, maxloss)} shares"
    return f"**{name}: {head}**\n\nEntry {r.Close:,.2f} | Stop {stop:,.2f} | Target {target:,.2f}"

# Angel One: data read matrame, orders code ledu
@st.cache_resource(ttl=6 * 3600, show_spinner=False)
def angel_login():
    from SmartApi import SmartConnect
    import pyotp
    k = st.secrets
    api = SmartConnect(api_key=k["ANGEL_API_KEY"])
    res = api.generateSession(k["ANGEL_CLIENT"], k["ANGEL_PIN"], pyotp.TOTP(k["ANGEL_TOTP"]).now())
    if not res.get("status"):
        raise RuntimeError("Angel login fail")
    return api

@st.cache_data(ttl=12 * 3600, show_spinner=False)
def scrips():
    url = "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json"
    rows = json.loads(urllib.request.urlopen(url, timeout=60).read())
    eq = {r["symbol"][:-3]: (r["symbol"], r["token"]) for r in rows
          if r["exch_seg"] == "NSE" and r["symbol"].endswith("-EQ")}
    opts = [r for r in rows if r["exch_seg"] == "NFO" and r["name"] == "NIFTY"
            and r["instrumenttype"] == "OPTIDX"]
    return eq, opts

def angel_ltp(exch, symbol, token):
    try:
        return float(angel_login().ltpData(exch, symbol, token)["data"]["ltp"])
    except Exception:
        return None

def angel_price(sym):
    index = {"^NSEI": ("Nifty 50", "99926000"), "^NSEBANK": ("Nifty Bank", "99926009")}
    try:
        pair = index.get(sym) or scrips()[0].get(sym)
    except Exception:
        return None
    return angel_ltp("NSE", *pair) if pair else None

def angel_premium(strike, kind):
    try:
        today = pd.Timestamp.now(tz="Asia/Kolkata").date()
        found = []
        for r in scrips()[1]:
            exp = pd.to_datetime(r["expiry"], format="%d%b%Y").date()
            if exp >= today and r["symbol"].endswith(kind) and float(r["strike"]) / 100 == strike:
                found.append((exp, r["symbol"], r["token"]))
        exp, symbol, token = min(found)
    except Exception:
        return None
    p = angel_ltp("NFO", symbol, token)
    return (p, exp, symbol) if p else None

@st.cache_data(ttl=5)
def live_quote(sym):
    p = angel_price(sym)
    if p:
        return p, pd.Timestamp.now(tz="Asia/Kolkata").strftime("%H:%M:%S") + " Angel One"
    code = sym if sym.startswith("^") else sym + ".NS"
    c = yf.Ticker(code).history(period="1d", interval="1m").Close.dropna()
    if c.empty:
        return None
    return float(c.iloc[-1]), c.index[-1].tz_convert("Asia/Kolkata").strftime("%H:%M")

@st.fragment(run_every=10)
def live_bar():
    name = ss.get("stock", "NIFTY 50")
    q = live_quote(CODE.get(name, name))
    if q:
        st.metric(f"{name} (price time {q[1]} IST)", f"{q[0]:,.2f}")

def chief_talk(name, a):
    r, side, v = a["r"], a["side"], a["votes"]
    buy = sum(x == 1 for x in v.values())
    sell = sum(x == -1 for x in v.values())
    msg = f"నమస్తే, నేను చీఫ్ ఏజెంట్‌ని. {name} ధర {r.Close:.0f}. "
    msg += f"{buy} ఏజెంట్లు కొనమంటున్నారు, {sell} ఏజెంట్లు అమ్మమంటున్నారు. "
    if side:
        stop, target = levels_agent(r.Close, r.atr, side)
        if name in CODE:
            act = "కాల్ ఆప్షన్ కొనవచ్చు" if side == 1 else "పుట్ ఆప్షన్ కొనవచ్చు"
        else:
            act = "కొనవచ్చు" if side == 1 else "అమ్మవచ్చు"
        msg += (f"పేపర్ ట్రేడ్ కోసం {act}. ఎంట్రీ {r.Close:.0f}, స్టాప్ లాస్ {stop:.0f}, "
                f"టార్గెట్ {target:.0f}. లాభం గ్యారంటీ లేదు.")
    else:
        msg += "ఇప్పుడు ట్రేడ్ వద్దు. వేచి ఉండండి."
    st.info("🧑‍💼 " + msg)
    html = f"""<button style="width:100%;padding:12px;font-size:16px;border-radius:12px"
onclick='speechSynthesis.cancel();const u=new SpeechSynthesisUtterance({json.dumps(msg)});
u.lang="te-IN";speechSynthesis.speak(u)'>🔊 తెలుగులో వినండి</button>"""
    if hasattr(st, "iframe"):
        st.iframe(html, height=60)
    else:
        components.html(html, height=60)

def fno_box():
    st.subheader("Nifty F&O: CALL or PUT?")
    a = chief_agent("^NSEI")
    if not a or not a["side"]:
        st.info("WAIT: " + (a["why"] if a else "Data ledu"))
        return
    r, side = a["r"], a["side"]
    kind = "CALL (CE)" if side == 1 else "PUT (PE)"
    strike = int(round(r.Close / 50) * 50)
    st.success(f"{kind} {strike}")
    auto = angel_premium(strike, kind[-3:-1])
    if auto:
        p = auto[0]
        st.write(f"Angel One live premium: **₹{p:.2f}** ({auto[2]}, expiry {auto[1]:%d %b})")
    else:
        p = st.number_input(f"Broker app lo {strike} {kind[-3:-1]} ippati premium ₹", 0.0, step=0.05, key="prem")
    if p <= 0:
        st.caption("Premium type chesthe entry, stop, target vastayi.")
        return
    stop, target = levels_agent(r.Close, r.atr, side)
    psl = max(p - 0.5 * abs(r.Close - stop), 0.05)
    ptg = p + 0.5 * abs(target - r.Close)
    loss, cost = (p - psl) * 65, p * 65
    st.write(f"**Buy ₹{p:.2f} | Stop ₹{psl:.2f} | Target ₹{ptg:.2f}** (andaaza)")
    st.write(f"1 lot = 65. Kavalsindi ₹{cost:,.0f}. Stop loss aithe ₹{loss:,.0f}.")
    if loss > maxloss or cost > budget:
        st.error("BLOCK: mee budget / max loss daatutundi. Ee trade vaddu.")

HERO = """<div id="h" style="height:250px"></div>
<script src="https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js"></script><script>
const h=document.getElementById('h'),W=h.clientWidth||360,S=new THREE.Scene(),C=new THREE.PerspectiveCamera(40,W/250,.1,50),
R=new THREE.WebGLRenderer({antialias:true,alpha:true});C.position.z=8;R.setSize(W,250);h.appendChild(R.domElement);
const M=new THREE.MeshStandardMaterial({color:0x9b4dff,metalness:.7,roughness:.2,emissive:0x2a0a55});
const rings=[2.3,1.75,1.2].map(r=>{const m=new THREE.Mesh(new THREE.TorusGeometry(r,.13,24,100),M);S.add(m);return m});
const O=new THREE.Mesh(new THREE.SphereGeometry(.55,32,32),new THREE.MeshBasicMaterial({color:0xff6bf5}));S.add(O);
const L=new THREE.PointLight(0xff77ff,2.5,30);L.position.set(0,0,2);const L2=new THREE.DirectionalLight(0xffffff,1);
L2.position.set(-3,4,5);S.add(L,L2);
(function a(t){rings.forEach((m,i)=>{m.rotation.x=t/1800*(i+1)*.6;m.rotation.y=t/2300*(3-i)*.5});
O.scale.setScalar(1+Math.sin(t/500)*.08);R.render(S,C);requestAnimationFrame(a)})(0);
</script>"""

def show_html(html, height):
    if hasattr(st, "iframe"):
        st.iframe(html, height=height)
    else:
        components.html(html, height=height)

# Team decision: anni agents kalipi okke trade
def team_trade():
    m = market_agent()
    movers = [] if m.empty else list(m.reindex(m["Change %"].abs().sort_values(ascending=False).index).Stock[:10])
    best = None
    for name in ["NIFTY 50", "BANK NIFTY"] + movers:
        sym = CODE.get(name, name)
        a = chief_agent(sym)
        if not a or not a["side"]:
            continue
        bt = backtest_agent(sym)
        if len(bt) < 10 or sum(bt) <= 0:
            continue
        rank = (sum(x == a["side"] for x in a["votes"].values()), sum(bt) / len(bt))
        if not best or rank > best[0]:
            best = (rank, name, a)
    return best[1:] if best else None

def ask_gemini(question=None, audio=None):
    key = st.secrets.get("GEMINI_API_KEY")
    if not key:
        return "Gemini key ledu. Streamlit Secrets lo GEMINI_API_KEY pettandi."
    name = ss.stock
    a = chief_agent(CODE.get(name, name))
    data = {"stock": name}
    if a:
        data.update(price=round(a["r"].Close, 2), rsi=round(a["r"].rsi), votes=a["votes"],
                    signal=a["side"], reason=a["why"], news=a["heads"][:5])
        if a["side"]:
            data["stop"], data["target"] = levels_agent(round(a["r"].Close, 2), a["r"].atr, a["side"])
    best = team_trade()
    data["team_pick"] = trade_text(*best) if best else "ivala ippudu trade ledu"
    rules = ("You are the chief of 11 trading agents. Reply in simple spoken Telugu, under 80 words. "
             "Use only the numbers in DATA, never invent prices. signal 1=buy, -1=sell, 0=wait. "
             "Profit is never guaranteed; say so when asked about profit. Paper trading only. DATA: "
             + json.dumps(data, ensure_ascii=False, default=float))
    parts = [{"text": question}] if question else [
        {"inlineData": {"mimeType": "audio/wav", "data": base64.b64encode(audio).decode()}}]
    history = [{"role": r, "parts": [{"text": t}]} for r, t in ss.get("chat", [])[-6:]]
    body = {"systemInstruction": {"parts": [{"text": rules}]},
            "contents": history + [{"role": "user", "parts": parts}]}
    model = st.secrets.get("GEMINI_MODEL", "gemini-3.8-flash")
    req = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        data=json.dumps(body).encode(), headers={"Content-Type": "application/json", "x-goog-api-key": key})
    try:
        out = json.loads(urllib.request.urlopen(req, timeout=60).read())
        return "".join(p.get("text", "") for p in out["candidates"][0]["content"]["parts"])
    except Exception as e:
        return f"Gemini reply raaledu: {getattr(e, 'code', type(e).__name__)}"

def speak_button(msg):
    show_html(f"""<button style="width:100%;padding:12px;font-size:16px;border-radius:999px"
onclick='speechSynthesis.cancel();const u=new SpeechSynthesisUtterance({json.dumps(msg).replace("'", " ")});
u.lang="te-IN";speechSynthesis.speak(u)'>🔊 వినండి</button>""", 60)

def talk():
    st.selectbox("Ye stock gurinchi?", ALL, key="stock")
    ss.setdefault("chat", [])
    voice = st.audio_input("🎙️ Matladandi")
    typed = st.chat_input("Leda type cheyandi")
    heard = voice.getvalue() if voice else None
    if typed or (heard and hash(heard) != ss.get("heard")):
        with st.spinner("Agent alochistunnadu..."):
            reply = ask_gemini(typed, None if typed else heard)
        if not typed:
            ss.heard = hash(heard)
        ss.chat += [("user", typed or "(voice question)"), ("model", reply)]
    for role, text in ss.chat[-6:]:
        with st.chat_message("user" if role == "user" else "assistant"):
            st.write(text)
    if ss.chat:
        speak_button(ss.chat[-1][1])

def home():
    show_html(HERO, 250)
    items = []
    for name, sym in (("Nifty 50", "^NSEI"), ("Bank Nifty", "^NSEBANK"),
                      ("Sensex", "^BSESN"), ("India VIX", "^INDIAVIX")):
        q = index_quote(sym)
        if q:
            items.append((name, f"{q[0]:,.2f}", "", f"{q[1]:+.2f}%"))
    cards(items)
    st.button("Open Nifty chart", on_click=open_stock, args=("NIFTY 50",))
    pick = st.selectbox("Stock search", NIFTY50, index=None, placeholder="Peru type cheyandi")
    if pick:
        st.button(f"{pick} chart chudu", on_click=open_stock, args=(pick,))
    m = market_agent()
    if m.empty:
        st.error("Market data raaledu.")
        return
    st.subheader("Ekkuva kadilina stocks")
    top = m.reindex(m["Change %"].abs().sort_values(ascending=False).index).head(10)
    for x in top.to_dict("records"):
        dot = "🟢" if x["Change %"] >= 0 else "🔴"
        st.button(f"{dot} {x['Stock']}   ₹{x['Price']:,}   {x['Change %']:+}%",
                  key="h" + x["Stock"], on_click=open_stock, args=(x["Stock"],))

def trades():
    st.subheader("🤝 Team pick (anni agents kalipi)")
    best = team_trade()
    if best:
        st.success(trade_text(*best))
        st.caption("Past test plus lo undi. Ayina loss ravachu.")
    else:
        st.info("Team okka trade meeda oppukoledu. Ippudu trade vaddu.")
    fno_box()
    st.subheader("Ippudu trade signals")
    m = market_agent()
    movers = [] if m.empty else list(m.reindex(m["Change %"].abs().sort_values(ascending=False).index).Stock[:15])
    found = 0
    with st.spinner("Agents chustunnaru..."):
        for name in ["NIFTY 50", "BANK NIFTY"] + movers:
            a = chief_agent(CODE.get(name, name))
            if a and a["side"]:
                found += 1
                (st.success if a["side"] == 1 else st.error)(trade_text(name, a))
                st.button(f"{name} chart", key="t" + name, on_click=open_stock, args=(name,))
    if not found:
        st.info("Ippudu clear trade ledu. WAIT cheyandi.")
    st.caption("Nifty, Bank Nifty, mariyu ekkuva kadilina 15 stocks matrame scan avutayi.")

def chart_page(sym, a):
    tf = st.radio("Timeframe", ["5 min", "15 min", "1 hour"], horizontal=True)
    d = a["d"]
    if tf != "5 min":
        d = d.resample({"15 min": "15min", "1 hour": "60min"}[tf], origin="start_day", offset="9h15min").agg(
            {"Open": "first", "High": "max", "Low": "min", "Close": "last"}).dropna()
    d = d.tail(60)
    x = d.index.strftime("%d %H:%M")
    fig = go.Figure(go.Candlestick(x=x, open=d.Open, high=d.High, low=d.Low, close=d.Close, name=ss.stock))
    fig.add_scatter(x=x, y=d.Close.ewm(span=9).mean(), name="EMA 9")
    fig.add_scatter(x=x, y=d.Close.ewm(span=21).mean(), name="EMA 21")
    if a["side"]:
        stop, target = levels_agent(a["r"].Close, a["r"].atr, a["side"])
        for y, n in ((a["r"].Close, "Entry"), (stop, "Stop"), (target, "Target")):
            fig.add_hline(y=y, line_dash="dot", annotation_text=n)
    fig.update_layout(template="plotly_white", height=430, xaxis_type="category",
                      xaxis_rangeslider_visible=False, margin=dict(l=0, r=0, t=10, b=0),
                      legend_orientation="h")
    st.plotly_chart(fig, theme=None)

def agents(sym, a):
    r, v, side = a["r"], a["votes"], a["side"]
    word = {1: ("BUY", "up"), -1: ("SELL", "dn"), 0: ("Neutral", "no"), None: ("No data", "no")}
    items = [("1. Data", f"{r.Close:,.2f}", "", f"{a['d'].index[-1]:%d %b %H:%M}")]
    for i, (k, note) in enumerate((("Trend", "EMA 9 / 21"), ("VWAP", "Average price"),
                                   ("Momentum", f"RSI {r.rsi:.0f}"), ("Volume", "Volume spike"),
                                   ("Breakout", "15 min range"), ("News", "Headlines")), 2):
        items.append((f"{i}. {k}", *word[v[k]], note))
    if side:
        stop, target = levels_agent(r.Close, r.atr, side)
        qty = "Index" if ss.stock in CODE else f"{risk_agent(r.Close, stop, budget, maxloss)} shares"
        items += [("8. Levels", f"SL {stop:,.1f}", "", f"Target {target:,.1f}"),
                  ("9. Risk", qty, "", f"Max loss ₹{maxloss}")]
    else:
        items += [("8. Levels", "No trade", "no", "Signal ledu"), ("9. Risk", "Wait", "no", "Dabbu safe")]
    bt = backtest_agent(sym)
    items.append(("10. Backtest", f"{sum(bt):+.1f}R" if bt else "No data", "",
                  f"{sum(x > 0 for x in bt)}/{len(bt)} profit" if bt else ""))
    items.append(("11. Chief", *(word[side] if side else ("WAIT", "no")), a["why"]))
    cards(items)

def report(name, a):
    d, r, v, side = a["d"], a["r"], a["votes"], a["side"]
    say = {1: "కొనండి 🟢", -1: "అమ్మండి 🔴", 0: "తటస్థం ⚪", None: "సమాచారం లేదు ⚪"}
    lines = [
        ("Data agent", f"చివరి క్యాండిల్ {d.index[-1]:%H:%M}, ధర {r.Close:,.2f}"),
        ("News agent", f"{say[v['News']]}. " + (a["heads"][0] if a["heads"] else "వార్తలు లేవు")),
        ("Candle/Trend agent", f"EMA9 {r.ema9:,.1f}, EMA21 {r.ema21:,.1f}: {say[v['Trend']]}"),
        ("VWAP agent", say[v["VWAP"]]),
        ("Momentum agent", f"RSI {r.rsi:.0f}: {say[v['Momentum']]}"),
        ("Volume agent", "Index కి volume లేదు" if name in CODE else f"{say[v['Volume']]}"),
        ("Breakout agent", f"రేంజ్ {r.orl:,.1f} నుంచి {r.orh:,.1f}: {say[v['Breakout']]}"),
    ]
    if side:
        stop, target = levels_agent(r.Close, r.atr, side)
        lines.append(("Levels agent", f"ఎంట్రీ {r.Close:,.1f}, స్టాప్ {stop:,.1f}, టార్గెట్ {target:,.1f}"))
        lines.append(("Risk agent", f"గరిష్ట నష్టం ₹{maxloss} దాటకూడదు"))
    else:
        lines.append(("Levels agent", "సిగ్నల్ లేదు, లెవల్స్ లేవు"))
        lines.append(("Risk agent", "ఇప్పుడు డబ్బు పెట్టవద్దు"))
    bt = backtest_agent(CODE.get(name, name))
    lines.append(("Backtest agent", f"{len(bt)} ట్రేడ్లలో {sum(x > 0 for x in bt)} లాభం, మొత్తం {sum(bt):+.1f}R"))
    st.subheader("📋 Agents report")
    for i, (who, what) in enumerate(lines, 1):
        st.markdown(f"**{i}. {who}:** {what}")
    st.markdown("**11. Chief agent:** పైన ఉన్న నిర్ణయం చూడండి.")
    if name == "NIFTY 50":
        fno_box()

def screen():
    st.radio("Menu", ["Home", "Trades", "Chart", "Agents", "Talk"], key="page",
             horizontal=True, label_visibility="collapsed")
    if (ss.page == "Talk") != ss.get("talk_mode", False):
        ss.talk_mode = ss.page == "Talk"
        st.rerun()
    if ss.page == "Talk":
        talk()
    elif ss.page == "Home":
        home()
    elif ss.page == "Trades":
        trades()
    else:
        st.selectbox("Stock", ALL, key="stock")
        sym = CODE.get(ss.stock, ss.stock)
        a = chief_agent(sym)
        if not a:
            st.error("Data raaledu.")
        elif ss.page == "Chart":
            if a["side"]:
                st.info(trade_text(ss.stock, a))
            else:
                st.info("WAIT: " + a["why"])
            chart_page(sym, a)
        else:
            chief_talk(ss.stock, a)
            report(ss.stock, a)

st.title("Pandu Trade Desk")
st.caption("Paper only. Guarantee ledu. Data late ga raavachu.")
live_bar()
st.fragment(screen, run_every=None if ss.get("talk_mode") else 60)()
