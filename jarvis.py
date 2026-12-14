"""Jarvis, phase 1: scores Indian and US stocks for 1-3 year growth
and writes a top-5 dashboard (dashboard.html) plus a daily snapshot.

Setup:  pip install yfinance
Run:    python jarvis.py   (then open dashboard.html on your phone or laptop)
Run it daily; each run saves top5-YYYY-MM-DD.json so Jarvis builds its history.
Research aid only, not financial advice.
"""
import html, json, os, datetime as dt
import yfinance as yf

CHAT_URL = ""  # paste your Cloudflare Worker address here (inside the quotes)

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


OPP = {"rev": (20, 1), "earn": (15, 1), "pe": (20, -1), "upside": (15, 1),
       "rr": (15, 1), "debt": (10, -1), "vol": (5, -1)}
LABEL.update(upside="upside to analyst target", vol="yearly volatility", rr="reward vs risk")


def pull(sym):
    t = yf.Ticker(sym)
    i = t.info
    h = t.history(period="1y")["Close"]
    n = len(h)
    price = i.get("currentPrice") or float(h.iloc[-1])
    target = i.get("targetMeanPrice")
    upside = target / price - 1 if target else None
    vol = float(h.pct_change().std() * 252 ** 0.5) if n > 60 else None
    return dict(
        sym=sym, name=i.get("shortName", sym), cur=i.get("currency", ""), sector=i.get("sector", ""),
        price=price, rev=i.get("revenueGrowth"), earn=i.get("earningsGrowth"),
        roe=i.get("returnOnEquity"), debt=i.get("debtToEquity"), pe=i.get("forwardPE"),
        target=target, upside=upside, vol=vol,
        rr=upside / vol if upside is not None and vol else None,
        mom=float(h.iloc[-1] / h.iloc[max(0, n - 126)] - 1) if n > 20 else None)


def score(rows, factors=FACTORS, tag=""):
    """Rank each factor within the market, then take a weighted average."""
    pk, sk = "pct" + tag, "score" + tag
    for r in rows:
        r[pk] = {}
    for k, (w, d) in factors.items():
        ok = lambda r: r.get(k) is not None and not (k == "pe" and r[k] <= 0)
        vals = sorted(r[k] for r in rows if ok(r))
        if len(vals) < 2:
            continue
        for r in rows:
            if ok(r):
                p = vals.index(r[k]) / (len(vals) - 1)
                r[pk][k] = p if d > 0 else 1 - p
    for r in rows:
        tot = sum(factors[k][0] for k in r[pk])
        r[sk] = round(100 * sum(factors[k][0] * p for k, p in r[pk].items()) / tot) if tot else 0
    return sorted(rows, key=lambda r: -r[sk])


def fmt(k, v):
    if v is None:
        return "n/a"
    if k in ("rev", "earn", "roe", "mom", "upside", "vol"):
        return f"{v * 100:.0f}%"
    return f"{v:.0f}%" if k == "debt" else f"{v:.1f}x"


VIEWS = {}
INDEX = {"India": ["^NSEI", "^INDIAVIX"], "US": ["^GSPC", "^VIX"]}


def headlines(sym, n=5):
    try:
        out = []
        for it in yf.Ticker(sym).news[:n]:
            t = (it.get("content") or it).get("title")
            if t:
                out.append(t)
        return out
    except Exception:
        return []


def index_info(sym):
    try:
        h = yf.Ticker(sym).history(period="3mo")["Close"]
        return dict(level=round(float(h.iloc[-1]), 1),
                    change_1m_pct=round(float(h.iloc[-1] / h.iloc[max(0, len(h) - 22)] - 1) * 100, 1))
    except Exception:
        return None


SYSTEM = ("You are a careful investment research analyst for a personal dashboard. Use ONLY the data and "
          "headlines given and never invent facts or numbers. The horizon is 1 to 3 years. For each market write a "
          "short mood summary, up to 3 key drivers and up to 3 risks. For every stock give a verdict, exactly one of: "
          "Good to invest, Wait, Avoid, with a reason of at most 35 words that weighs valuation, growth, risk and any "
          "news. If headlines are missing, say so rather than guess. Reply with JSON only, shaped as "
          '{"India":{"mood":"","drivers":[],"risks":[]},"US":{"mood":"","drivers":[],"risks":[]},'
          '"views":{"SYMBOL":{"verdict":"","reason":""}}}')


def ai_brief(ranked, top10):
    """Asks Claude for a market brief and invest/wait/avoid views. Needs ANTHROPIC_API_KEY."""
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        return None
    import urllib.request
    picks = {r["sym"]: r for rs in ranked.values() for r in rs[:5]}
    picks.update({r["sym"]: r for r in top10})
    pack = {"date": dt.date.today().isoformat(), "markets": {}}
    for m in ranked:
        pack["markets"][m] = dict(
            indices={s: index_info(s) for s in INDEX[m]},
            headlines=sum((headlines(s) for s in INDEX[m]), [])[:8],
            stocks=[dict(sym=r["sym"], name=r["name"], sector=r["sector"], score=r["score"],
                         forward_pe=r["pe"], revenue_growth=r["rev"], earnings_growth=r["earn"],
                         debt_to_equity=r["debt"], volatility=r["vol"], analyst_upside=r["upside"],
                         headlines=headlines(r["sym"], 4)) for r in picks.values() if r["market"] == m])
    body = json.dumps({"model": "claude-sonnet-5-5", "max_tokens": 4000, "system": SYSTEM,
                       "messages": [{"role": "user", "content": json.dumps(pack, default=float)}]})
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body.encode(),
                                 headers={"x-api-key": key, "anthropic-version": "2023-06-01",
                                          "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            txt = "".join(b.get("text", "") for b in json.load(resp)["content"])
        return json.loads(txt[txt.index("{"): txt.rindex("}") + 1])
    except Exception as e:
        print("AI brief failed:", e)
        return None


def view_text(sym):
    v = VIEWS.get(sym)
    return f"{v.get('verdict', '')}: {v.get('reason', '')}" if v else ""


def view_html(sym):
    v = view_text(sym)
    return f"<p><b>Jarvis view.</b> {html.escape(v)}</p>" if v else ""


def brief_html(b):
    rows = ""
    for m in ("India", "US"):
        x = (b or {}).get(m)
        if isinstance(x, dict):
            rows += (f"<div class=brief><b>{m}:</b> {html.escape(str(x.get('mood', '')))}<br>"
                     f"<small>Drivers: {html.escape('; '.join(map(str, x.get('drivers', []))))}. "
                     f"Risks: {html.escape('; '.join(map(str, x.get('risks', []))))}.</small></div>")
    return ("<h2>Market brief</h2>" + rows + "<p class=sub>Written by AI from today's numbers and headlines. "
            "It can be wrong, so check the reasons.</p>") if rows else ""


def opp_card(r, n):
    return (f"<details><summary><span class=rk>{n}</span><span class=nm><b>{r['name']}</b>"
            f"<small>{r['market']} · {r['sector']}</small></span>"
            f"<span class=sc><i style='width:{r['score_o']}%'></i><em>{r['score_o']}</em></span></summary>"
            f"<p><b>Valuation:</b> forward P/E {fmt('pe', r['pe'])}, upside to analyst target {fmt('upside', r['upside'])}.</p>"
            f"<p><b>Growth:</b> revenue {fmt('rev', r['rev'])}, earnings {fmt('earn', r['earn'])}.</p>"
            f"<p><b>Risk and reward:</b> debt to equity {fmt('debt', r['debt'])}, yearly volatility "
            f"{fmt('vol', r['vol'])}, reward vs risk {fmt('rr', r['rr'])}.</p>"
            f"{view_html(r['sym'])}<p><b>Price:</b> {r['cur']} {r['price']:.0f}.</p></details>")


def reasons(r):
    best = sorted(r["pct"].items(), key=lambda x: -x[1])[:2]
    weak = sorted(r["pct"].items(), key=lambda x: x[1])[:2]
    return ("; ".join(f"{LABEL[k]} {fmt(k, r[k])}" for k, _ in best),
            "; ".join(f"{LABEL[k]} {fmt(k, r[k])}" for k, _ in weak))


def card(r, rank):
    why, risk = reasons(r)
    tgt = (f"analyst target {r['cur']} {r['target']:.0f} ({(r['target'] / r['price'] - 1) * 100:+.0f}%)"
           if r["target"] else "no analyst target available")
    table = "".join(f"<tr><td>{LABEL[k]}</td><td>{fmt(k, r[k])}</td></tr>" for k in FACTORS)
    return (f"<details><summary><span class=rk>{rank}</span>"
            f"<span class=nm><b>{r['name']}</b><small>{r['sym']} · {r['sector']}</small></span>"
            f"<span class=sc><i style='width:{r['score']}%'></i><em>{r['score']}</em></span></summary>"
            f"<p><b>Why it ranks high:</b> {why}.</p><p><b>Weakest areas:</b> {risk}.</p>"
            f"{view_html(r['sym'])}<p><b>Price:</b> {r['cur']} {r['price']:.0f}, {tgt}.</p><table>{table}</table></details>")


JS = r"""
const $=id=>document.getElementById(id);
function say(t){$('a').textContent=t;speechSynthesis.cancel();speechSynthesis.speak(new SpeechSynthesisUtterance(t));}
$('l').onclick=()=>{speechSynthesis.cancel();speechSynthesis.speak(new SpeechSynthesisUtterance(SPEECH));};
function find(t){for(const m in D)for(const s of D[m]){const w=s.name.toLowerCase().split(/[ ,.]+/)[0];const b=s.sym.toLowerCase().split('.')[0];if((w.length>2&&t.includes(w))||t.split(/\W+/).includes(b))return[m,s];}return null;}
function answer(t){t=t.toLowerCase();const f=find(t);
 if(f){const m=f[0],s=f[1];
  if(/risk|weak|concern|worr/.test(t))return `${s.name}: weakest areas are ${s.risk}.`;
  if(/target|price/.test(t))return `${s.name} trades at ${s.cur} ${s.price}`+(s.target?`, analyst target ${s.target}.`:`, with no analyst target.`);
  return `${s.name} ranks number ${s.rank} of ${D[m].length} in ${m} with a score of ${s.score}. Strongest on ${s.why}. Weakest areas: ${s.risk}.${s.view?` My view, ${s.view}.`:''}`;}
 if(/opportunit|top 10|top ten/.test(t))return 'Top 10 opportunities: '+OPP.map((s,i)=>`${i+1}, ${s.name}, ${s.market}`).join('. ')+'.';
 const mk=/india/.test(t)?'India':/\b(us|usa|america|american)\b/.test(t)?'US':null;
 if(/top|best|pick|buy|invest/.test(t)||mk){const ks=mk?[mk]:Object.keys(D);return ks.map(k=>`${k}: `+D[k].slice(0,5).map(s=>`${s.rank}, ${s.name}, score ${s.score}`).join('. ')).join('. ');}
 return "I can give you the top 5 for India or the US, or tell you about any stock in my lists, like why Reliance, or risks for Apple.";}
async function ask(t){
 try{speechSynthesis.speak(new SpeechSynthesisUtterance(''));}catch(e){}
 if(!CHAT_URL)return say(answer(t));
 let pw='';try{pw=localStorage.getItem('jpw')||'';}catch(e){}
 if(!pw){pw=prompt('Jarvis passphrase:')||'';if(!pw)return say(answer(t));try{localStorage.setItem('jpw',pw);}catch(e){}}
 $('a').textContent='Thinking...';
 try{const r=await fetch(CHAT_URL,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({q:t,pw:pw,ctx:{ranked:D,top10:OPP}})});
  const j=await r.json();
  if(r.status===401){try{localStorage.removeItem('jpw');}catch(e){}return say('That passphrase was not accepted. Ask again to retry.');}
  if(j.answer)return say(j.answer);
  say(answer(t));$('a').textContent+=' (AI unavailable: '+(j.error||r.status)+')';
 }catch(e){say(answer(t));}}
const SR=window.SpeechRecognition||window.webkitSpeechRecognition;
$('m').onclick=()=>{try{speechSynthesis.speak(new SpeechSynthesisUtterance(''));}catch(e){}if(!SR){say("Voice input isn't available here. Try opening Jarvis in Safari, or type your question.");return;}
 const r=new SR();r.lang='en-IN';
 r.onresult=e=>{const t=e.results[0][0].transcript;$('q').value=t;ask(t);};
 r.onerror=()=>{$('a').textContent="I couldn't hear that. Check microphone permission for Safari, or type instead.";};
 r.start();$('a').textContent="Listening...";};
$('q').onkeydown=e=>{if(e.key==='Enter')ask(e.target.value);};
"""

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
#talk{margin:16px 0}input{width:100%;margin-top:10px;padding:10px;border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--ink);font:16px system-ui}#a{margin:10px 0 0}.brief{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px;margin:8px 0}
"""

if __name__ == "__main__":
    out, ranked, allrows = {}, {}, []
    for market, syms in WATCH.items():
        rows = []
        for s in syms:
            try:
                rows.append(dict(pull(s), market=market))
            except Exception as e:
                print("skipped", s, "-", e)
        ranked[market] = score(rows)
        score(rows, OPP, "_o")
        allrows += rows
        out[market] = ranked[market][:5]
    top10 = sorted(allrows, key=lambda r: -r["score_o"])[:10]
    brief = ai_brief(ranked, top10) or {}
    VIEWS.update({k: v for k, v in brief.get("views", {}).items() if isinstance(v, dict)})
    today = dt.date.today().isoformat()
    body = (brief_html(brief) + "<h2>Top 10 opportunities</h2><p class=sub>Attractive valuation, growth and a sensible risk and reward, across both markets.</p>"
            + "".join(opp_card(r, n) for n, r in enumerate(top10, 1))) + "".join(f"<h2>{m}: top 5</h2>" + "".join(card(r, n) for n, r in enumerate(rs, 1))
                   for m, rs in out.items())
    speech = ("Market brief. " + " ".join(f"{m}: {brief[m].get('mood', '')}" for m in ("India", "US")
                                          if isinstance(brief.get(m), dict)) + " " if brief else "") + "Here are today's top 10 opportunities. " + ". ".join(
        f"{n}, {r['name']}" for n, r in enumerate(top10, 1)) + ". Now the top 5 for each market. " + " ".join(
        f"{m}. " + ". ".join(f"Number {n}, {r['name']}, score {r['score']}" for n, r in enumerate(rs, 1)) + "."
        for m, rs in out.items())
    data = {m: [dict(rank=n, name=r["name"], sym=r["sym"], score=r["score"], cur=r["cur"],
                     price=round(r["price"]), target=round(r["target"]) if r["target"] else None,
                     sector=r["sector"], why=reasons(r)[0], risk=reasons(r)[1], view=view_text(r["sym"]))
                for n, r in enumerate(rs, 1)] for m, rs in ranked.items()}
    page = (f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>Jarvis</title><link rel=manifest href=manifest.json><meta name=theme-color content=#0f766e><style>{CSS}</style><main><h1>Jarvis</h1>"
            f"<p class=sub>Top picks for 1 to 3 year growth, {today}</p><button id=l>Listen to today's picks</button><div id=talk><button id=m>Talk to Jarvis</button><input id=q placeholder='Or type: top 5 India, why Reliance'><p id=a>Tap Talk and ask me about the picks.</p></div>{body}"
            f"<footer>Scores compare each stock with others in its own market (0 to 100). "
            f"This is research to help you decide, not financial advice. Tap a stock for details.</footer></main>"
            "<script>const CHAT_URL=" + json.dumps(CHAT_URL) + ";const D=" + json.dumps(data) + ";const OPP=" + json.dumps([dict(name=r["name"], market=r["market"]) for r in top10]) + ";const SPEECH=" + json.dumps(speech) + ";" + JS + "</script>")
    os.makedirs("docs", exist_ok=True); os.makedirs("data", exist_ok=True)
    open("docs/index.html", "w", encoding="utf-8").write(page)
    open(f"data/top5-{today}.json", "w").write(json.dumps(out, indent=1, default=float))
    topic = os.environ.get("NTFY_TOPIC")
    if topic:
        import urllib.request
        msg = "Top 10: " + ", ".join(r["name"] for r in top10) + "\n" + "\n".join(f"{m}: " + ", ".join(r["name"] for r in rs) for m, rs in out.items())
        req = urllib.request.Request("https://ntfy.sh/" + topic, data=msg.encode("utf-8"),
                                     headers={"Title": "Jarvis top 5 picks",
                                              "Click": "https://plad31.github.io/jarvis"})
        try:
            urllib.request.urlopen(req, timeout=15)
        except Exception as e:
            print("notify failed", e)
    print("Done")
