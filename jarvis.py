"""Jarvis, phase 1: scores Indian and US stocks for 1-3 year growth
and writes a top-5 dashboard (dashboard.html) plus a daily snapshot.

Setup:  pip install yfinance
Run:    python jarvis.py   (then open dashboard.html on your phone or laptop)
Run it daily; each run saves top5-YYYY-MM-DD.json so Jarvis builds its history.
Research aid only, not financial advice.
"""
import json, os, datetime as dt
import yfinance as yf

WATCH = {
    "India": ["RELIANCE.NS", "TCS.NS", "HDFCBANK.NS", "INFY.NS", "ICICIBANK.NS",
              "BHARTIARTL.NS", "LT.NS", "BAJFINANCE.NS", "TITAN.NS", "M&M.NS",
              "SUNPHARMA.NS", "HCLTECH.NS", "ADANIPORTS.NS", "DMART.NS",
              "TRENT.NS", "POLYCAB.NS", "PERSISTENT.NS", "CHOLAFIN.NS",
              "HINDUNILVR.NS", "ITC.NS", "KOTAKBANK.NS", "AXISBANK.NS", "SBIN.NS",
              "ULTRACEMCO.NS", "DIVISLAB.NS", "BAJAJ-AUTO.NS", "TATASTEEL.NS",
              "NTPC.NS", "COFORGE.NS", "NESTLEIND.NS"],
    "US": ["AAPL", "MSFT", "GOOGL", "AMZN", "NVDA", "META", "AVGO", "COST",
           "LLY", "V", "MA", "NFLX", "AMD", "CRM", "ADBE", "JPM", "ORCL", "PANW",
           "UBER", "NOW", "INTU", "ISRG", "ABBV", "HD", "PG", "KO", "BKNG",
           "TMO", "CRWD", "UNH"],
}

# factor: (weight, 1 = higher is better, -1 = lower is better)
FACTORS = {"rev": (25, 1), "earn": (25, 1), "roe": (20, 1),
           "debt": (10, -1), "pe": (10, -1), "mom": (10, 1)}
LABEL = {"rev": "revenue growth", "earn": "earnings growth", "roe": "return on equity",
         "debt": "debt to equity", "pe": "forward P/E", "mom": "6-month momentum"}


def pull(sym):
    t = yf.Ticker(sym)
    i = t.info
    h = t.history(period="6mo")["Close"]
    return dict(
        sym=sym, name=i.get("shortName", sym), cur=i.get("currency", ""), sector=i.get("sector", ""),
        price=i.get("currentPrice") or float(h.iloc[-1]),
        rev=i.get("revenueGrowth"), earn=i.get("earningsGrowth"),
        roe=i.get("returnOnEquity"), debt=i.get("debtToEquity"),
        pe=i.get("forwardPE"), target=i.get("targetMeanPrice"),
        mom=float(h.iloc[-1] / h.iloc[0] - 1) if len(h) > 20 else None)


def score(rows):
    """Rank each factor within the market, then take a weighted average."""
    for r in rows:
        r["pct"] = {}
    for k, (w, d) in FACTORS.items():
        ok = lambda r: r[k] is not None and not (k == "pe" and r[k] <= 0)
        vals = sorted(r[k] for r in rows if ok(r))
        if len(vals) < 2:
            continue
        for r in rows:
            if ok(r):
                p = vals.index(r[k]) / (len(vals) - 1)
                r["pct"][k] = p if d > 0 else 1 - p
    for r in rows:
        tot = sum(FACTORS[k][0] for k in r["pct"])
        r["score"] = round(100 * sum(FACTORS[k][0] * p for k, p in r["pct"].items()) / tot) if tot else 0
    return sorted(rows, key=lambda r: -r["score"])


def fmt(k, v):
    if v is None:
        return "n/a"
    if k in ("rev", "earn", "roe", "mom"):
        return f"{v * 100:.0f}%"
    return f"{v:.0f}%" if k == "debt" else f"{v:.1f}x"


def card(r, rank):
    best = sorted(r["pct"].items(), key=lambda x: -x[1])[:2]
    weak = sorted(r["pct"].items(), key=lambda x: x[1])[:2]
    why = "; ".join(f"{LABEL[k]} {fmt(k, r[k])}" for k, _ in best)
    risk = "; ".join(f"{LABEL[k]} {fmt(k, r[k])}" for k, _ in weak)
    tgt = (f"analyst target {r['cur']} {r['target']:.0f} ({(r['target'] / r['price'] - 1) * 100:+.0f}%)"
           if r["target"] else "no analyst target available")
    table = "".join(f"<tr><td>{LABEL[k]}</td><td>{fmt(k, r[k])}</td></tr>" for k in FACTORS)
    return (f"<details><summary><span class=rk>{rank}</span>"
            f"<span class=nm><b>{r['name']}</b><small>{r['sym']} · {r['sector']}</small></span>"
            f"<span class=sc><i style='width:{r['score']}%'></i><em>{r['score']}</em></span></summary>"
            f"<p><b>Why it ranks high:</b> {why}.</p><p><b>Weakest areas:</b> {risk}.</p>"
            f"<p><b>Price:</b> {r['cur']} {r['price']:.0f}, {tgt}.</p><table>{table}</table></details>")


CSS = """
:root{--ink:#14202b;--mute:#5d6b78;--bg:#eef1f4;--card:#fff;--line:#d5dce2;--acc:#0f766e}
@media(prefers-color-scheme:dark){:root{--ink:#e8edf1;--mute:#9aa8b4;--bg:#10171d;--card:#18222a;--line:#2a3640;--acc:#2dd4bf}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,sans-serif}
main{max-width:640px;margin:0 auto;padding:20px 16px 48px}
h1{font:600 34px Georgia,serif;margin:8px 0 2px}h2{font:600 20px Georgia,serif;margin:32px 0 10px}
.sub{color:var(--mute);margin:0}details{background:var(--card);border:1px solid var(--line);border-radius:10px;margin:8px 0}
summary{display:flex;align-items:center;gap:12px;padding:12px 14px;cursor:pointer;list-style:none}
summary::-webkit-details-marker{display:none}summary:focus-visible{outline:2px solid var(--acc)}
.rk{font:600 22px Georgia,serif;width:22px;color:var(--acc)}.nm{flex:1;min-width:0}
.nm b{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.nm small{color:var(--mute)}
.sc{position:relative;width:84px;height:26px;border:1px solid var(--line);border-radius:6px;overflow:hidden}
.sc i{position:absolute;inset:0 auto 0 0;background:var(--acc);opacity:.28}
.sc em{position:absolute;inset:0;display:grid;place-items:center;font:600 14px system-ui}
details p{margin:6px 14px}table{width:calc(100% - 28px);margin:8px 14px 14px;border-collapse:collapse}
td{padding:5px 0;border-top:1px solid var(--line)}td+td{text-align:right}
footer{color:var(--mute);font-size:13px;margin-top:32px}
button{margin-top:14px;padding:10px 16px;border:1px solid var(--acc);border-radius:8px;background:none;color:var(--acc);font:600 15px system-ui}
"""

if __name__ == "__main__":
    out = {}
    for market, syms in WATCH.items():
        rows = []
        for s in syms:
            try:
                rows.append(pull(s))
            except Exception as e:
                print("skipped", s, "-", e)
        out[market] = score(rows)[:5]
    today = dt.date.today().isoformat()
    body = "".join(f"<h2>{m}: top 5</h2>" + "".join(card(r, n) for n, r in enumerate(rs, 1))
                   for m, rs in out.items())
    speech = "Here are today's top picks. " + " ".join(
        f"{m}. " + ". ".join(f"Number {n}, {r['name']}, score {r['score']}" for n, r in enumerate(rs, 1)) + "."
        for m, rs in out.items())
    page = (f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>Jarvis</title><link rel=manifest href=manifest.json><meta name=theme-color content=#0f766e><style>{CSS}</style><main><h1>Jarvis</h1>"
            f"<p class=sub>Top picks for 1 to 3 year growth, {today}</p><button id=l>Listen to today's picks</button>{body}"
            f"<footer>Scores compare each stock with others in its own market (0 to 100). "
            f"This is research to help you decide, not financial advice. Tap a stock for details.</footer></main><script>document.getElementById('l').onclick=function(){{speechSynthesis.cancel();speechSynthesis.speak(new SpeechSynthesisUtterance({json.dumps(speech)}))}}</script>")
    os.makedirs("docs", exist_ok=True); os.makedirs("data", exist_ok=True)
    open("docs/index.html", "w", encoding="utf-8").write(page)
    open(f"data/top5-{today}.json", "w").write(json.dumps(out, indent=1, default=float))
    topic = os.environ.get("NTFY_TOPIC")
    if topic:
        import urllib.request
        msg = "\n".join(f"{m}: " + ", ".join(r["name"] for r in rs) for m, rs in out.items())
        req = urllib.request.Request("https://ntfy.sh/" + topic, data=msg.encode("utf-8"),
                                     headers={"Title": "Jarvis top 5 picks",
                                              "Click": "https://plad31.github.io/jarvis"})
        try:
            urllib.request.urlopen(req, timeout=15)
        except Exception as e:
            print("notify failed", e)
    print("Done")
