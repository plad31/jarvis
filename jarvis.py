"""Jarvis, phase 1: scores Indian and US stocks for 1-3 year growth
and writes a top-5 dashboard (dashboard.html) plus a daily snapshot.

Setup:  pip install yfinance
Run:    python jarvis.py   (then open dashboard.html on your phone or laptop)
Run it daily; each run saves top5-YYYY-MM-DD.json so Jarvis builds its history.
Research aid only, not financial advice.
"""
import html, json, os, datetime as dt
import yfinance as yf

CHAT_URL = "https://broken-surf-41ae.pranit-lad.workers.dev/"  # paste your Cloudflare Worker address here (inside the quotes)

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
          "headlines given and never invent facts or numbers. The horizon is 1 to 3 years. You get one market at a time: write a "
          "short mood summary, up to 3 key drivers and up to 3 risks. For every stock give a verdict, exactly one of: "
          "Good to invest, Wait, Avoid, with a reason of at most 35 words that weighs valuation, growth, risk and any "
          "news. If headlines are missing, say so rather than guess. Reply with JSON only, shaped as "
          '{"India":{"mood":"","drivers":[],"risks":[]},"US":{"mood":"","drivers":[],"risks":[]},'
          '"views":{"SYMBOL":{"verdict":"","reason":""}}}')


def ai_brief(ranked, top10):
    """Asks Claude (one call per market) for a mood summary and a view on every ranked stock."""
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        return None
    import urllib.request
    result = {"views": {}}
    for m, rs in ranked.items():
        pack = {"date": dt.date.today().isoformat(), "market": m,
                "indices": {s: index_info(s) for s in INDEX[m]},
                "headlines": sum((headlines(s) for s in INDEX[m]), [])[:8],
                "stocks": [dict(sym=r["sym"], name=r["name"], sector=r["sector"], score=r["score"],
                                forward_pe=r["pe"], revenue_growth=r["rev"], earnings_growth=r["earn"],
                                debt_to_equity=r["debt"], volatility=r["vol"], analyst_upside=r["upside"],
                                headlines=headlines(r["sym"], 3)) for r in rs]}
        body = json.dumps({"model": "claude-sonnet-5-5", "max_tokens": 8000, "system": SYSTEM,
                           "messages": [{"role": "user", "content": json.dumps(pack, default=float)}]})
        req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body.encode(),
                                     headers={"x-api-key": key, "anthropic-version": "2023-06-01",
                                              "content-type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                txt = "".join(b.get("text", "") for b in json.load(resp)["content"])
            part = json.loads(txt[txt.index("{"): txt.rindex("}") + 1])
            if isinstance(part.get(m), dict):
                result[m] = part[m]
            result["views"].update({k: v for k, v in part.get("views", {}).items() if isinstance(v, dict)})
        except Exception as e:
            print("AI brief failed for", m, "-", e)
    return result if (result["views"] or len(result) > 1) else None

def view_text(sym):
    v = VIEWS.get(sym)
    return f"{v.get('verdict', '')}: {v.get('reason', '')}" if v else ""


def esc(x):
    return html.escape(str(x))


def view_html(sym):
    v = view_text(sym)
    return f"<p><b>Jarvis view.</b> {esc(v)}</p>" if v else ""


def chip(sym):
    v = VIEWS.get(sym, {}).get("verdict", "")
    cls = {"Good to invest": "g", "Wait": "w", "Avoid": "a"}.get(v, "")
    return f"<span class='chip {cls}'>{esc(v)}</span>" if v else ""


def ring(n):
    return f"<span class=ring style='--p:{n}'><b>{n}</b></span>"


def reasons(r):
    best = sorted(r["pct"].items(), key=lambda x: -x[1])[:2]
    weak = sorted(r["pct"].items(), key=lambda x: x[1])[:2]
    return ("; ".join(f"{LABEL[k]} {fmt(k, r[k])}" for k, _ in best),
            "; ".join(f"{LABEL[k]} {fmt(k, r[k])}" for k, _ in weak))


def stock_card(r, n, opp=False):
    if opp:
        facts = [("Forward P/E", fmt("pe", r["pe"])), ("Upside to target", fmt("upside", r["upside"])),
                 ("Revenue growth", fmt("rev", r["rev"])), ("Earnings growth", fmt("earn", r["earn"])),
                 ("Volatility", fmt("vol", r["vol"])), ("Reward vs risk", fmt("rr", r["rr"]))]
    else:
        facts = [(LABEL[k].capitalize(), fmt(k, r[k])) for k in FACTORS]
    rows = "".join(f"<tr><td>{a}</td><td>{b}</td></tr>" for a, b in facts)
    why, risk = reasons(r)
    tgt = f", analyst target {r['cur']} {r['target']:.0f}" if r["target"] else ""
    return (f"<details class=card><summary>{ring(r['score_o' if opp else 'score'])}"
            f"<span class=nm><b>{esc(r['name'])}</b><small>#{n} · {r['market']} · {esc(r['sector'])}</small></span>"
            f"{chip(r['sym'])}</summary>{view_html(r['sym'])}<p><b>Strongest:</b> {why}.</p>"
            f"<p><b>Weakest:</b> {risk}.</p><p><b>Price:</b> {r['cur']} {r['price']:.0f}{tgt}.</p>"
            f"<table>{rows}</table></details>")


def rank_table(rs):
    return (f"<details class=card><summary><b>See all {len(rs)} with scores</b></summary>"
            "<div class=grid style='margin:0 10px 12px'>"
            + "".join(stock_card(r, n) for n, r in enumerate(rs, 1)) + "</div></details>")

NAMES = {"^NSEI": "Nifty 50", "^INDIAVIX": "India VIX", "^GSPC": "S&P 500", "^VIX": "US VIX"}


def tile(name, i):
    if not i:
        return ""
    cls = "up" if i["change_1m_pct"] >= 0 else "dn"
    return (f"<div class=tile><small>{name}</small><b>{i['level']:,}</b>"
            f"<span class={cls}>{i['change_1m_pct']:+.1f}% in 1 month</span></div>")


def mood(b, m):
    x = (b or {}).get(m)
    if not isinstance(x, dict):
        return ""
    return (f"<div class=w><h3>{m} market mood</h3><p>{esc(x.get('mood', ''))}</p>"
            f"<small><b>Drivers:</b> {esc('; '.join(map(str, x.get('drivers', []))))}<br>"
            f"<b>Risks:</b> {esc('; '.join(map(str, x.get('risks', []))))}</small></div>")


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
 const lm=t.match(/^(look ?up|research|analy[sz]e)\s+(.+)/i);if(lm)return lookup(lm[2]);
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

$('go').onclick=()=>ask($('q').value);
function getPw(){let pw='';try{pw=localStorage.getItem('jpw')||'';}catch(e){}if(!pw){pw=prompt('Jarvis passphrase:')||'';if(pw){try{localStorage.setItem('jpw',pw);}catch(e){}}}return pw;}
function chart(c,e9,e21,vw){const W=340,H=170,n=c.length,hi=Math.max(...c.map(x=>x[2])),lo=Math.min(...c.map(x=>x[3])),y=v=>4+(hi-v)/(hi-lo||1)*(H-8),bw=W/n;
 let s=`<svg viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="Recent candles with EMA and VWAP lines">`;
 c.forEach((k,i)=>{const x=i*bw+bw/2,col=k[4]>=k[1]?'var(--g)':'var(--red)';
  s+=`<line x1="${x}" x2="${x}" y1="${y(k[2])}" y2="${y(k[3])}" style="stroke:${col}"/><rect x="${x-bw*.35}" width="${bw*.7}" y="${y(Math.max(k[1],k[4]))}" height="${Math.max(1,Math.abs(y(k[1])-y(k[4])))}" style="fill:${col}"/>`;});
 const ln=(a,col)=>{let d='';a.forEach((v,i)=>{if(v!=null&&v>=lo&&v<=hi)d+=(d?'L':'M')+(i*bw+bw/2).toFixed(1)+' '+y(v).toFixed(1);});return `<path d="${d}" fill="none" style="stroke:${col}" stroke-width="1.3"/>`;};
 return s+ln(e9,'var(--acc)')+ln(e21,'var(--amb)')+ln(vw,'var(--mute)')+'</svg>';}
function intraCard(x){const v=x.bias==='Bullish'?'g':x.bias==='Bearish'?'a':'w';
 const sg=x.signals.map(s=>`<li>${esc(s.text)} <small>(${s.dir>0?'bullish':s.dir<0?'bearish':'neutral'})</small></li>`).join('');
 const L=x.levels;const lv=L?`<p><b>Setup idea (${L.side})</b></p><table><tr><td>Entry trigger</td><td>${L.entry}</td></tr><tr><td>Stop loss</td><td>${L.stop}</td></tr><tr><td>Target 1</td><td>${L.t1}</td></tr><tr><td>Target 2</td><td>${L.t2}</td></tr><tr><td>Reward to risk</td><td>${L.rr}</td></tr></table>`:'<p>No clear trade setup right now. Waiting is a valid choice.</p>';
 return `<div class=card2><div class=hd><span class=ring style="--p:${+x.strength||0}"><b>${+x.strength||0}</b></span><div style="flex:1"><b>${esc(x.name)} (${esc(x.symbol)})</b><br><small>${esc(x.interval)} candles · ${esc(x.currency)} ${esc(x.price)} · ${esc(x.asOf)}<br>Signal strength ${+x.strength||0}/100</small></div><span class="chip ${v}">${esc(x.bias)}</span></div>${chart(x.candles,x.ema9,x.ema21,x.vwap)}<small>Lines: EMA 9 teal, EMA 21 amber, VWAP grey.</small><p><b>What the candles say</b></p><ul>${sg}</ul>${lv}<small>${esc(x.note)}</small></div>`;}
async function intraday(){const q=$('iq').value.trim();if(!q)return;
 if(!CHAT_URL){$('ist').textContent='This needs the Cloudflare Worker set up first.';return;}
 const pw=getPw();if(!pw)return;$('ist').textContent='Reading candles...';$('ires').innerHTML='';
 try{const r=await fetch(CHAT_URL,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({mode:'intraday',q:q,interval:$('iv').value,pw:pw})});
  const j=await r.json();
  if(r.status===401){try{localStorage.removeItem('jpw');}catch(e){}$('ist').textContent='Passphrase not accepted. Tap Analyze to try again.';return;}
  if(!j.result){$('ist').textContent=j.error||'No data found.';return;}
  $('ist').textContent='';$('ires').innerHTML=intraCard(j.result);
 }catch(e){$('ist').textContent='Could not reach Jarvis. Check your connection.';}}
$('ia').onclick=intraday;
$('lk').onclick=()=>{const t=$('q').value.trim();if(t)lookup(t);};
document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>{document.querySelectorAll('nav button').forEach(x=>x.setAttribute('aria-selected',x===b));document.querySelectorAll('main section').forEach(s=>s.hidden=s.id!==b.dataset.t);window.scrollTo(0,0);});
const esc=s=>String(s==null?'':s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
function resCard(x){const li=a=>(a||[]).map(i=>`<li>${esc(i)}</li>`).join('');const v=x.verdict==='Good to invest'?'g':x.verdict==='Avoid'?'a':'w';
 return `<div class=card2><div class=hd><span class=ring style="--p:${+x.score||0}"><b>${+x.score||0}</b></span><div style="flex:1"><b>${esc(x.name)} (${esc(x.symbol)})</b><br><small>${esc(x.market)} · ${esc(x.currency)} ${esc(x.price)} · ${esc(x.as_of)}</small></div><span class="chip ${v}">${esc(x.verdict)}</span></div><p>${esc(x.summary)}</p><p><b>Valuation:</b> ${esc(x.valuation)}</p><p><b>Growth:</b> ${esc(x.growth)}</p><p><b>Risk:</b> ${esc(x.risk)}</p><p><b>Recent news</b></p><ul>${li((x.news||[]).map(n=>n.headline+(n.impact?' ('+n.impact+')':'')))}</ul><p><b>Drivers</b></p><ul>${li(x.drivers)}</ul><p><b>Risks</b></p><ul>${li(x.risks)}</ul><small>Sources: ${esc((x.sources||[]).join(', '))}. AI research from web results, can be wrong. Not financial advice.</small></div>`;}
async function lookup(q){
 try{speechSynthesis.speak(new SpeechSynthesisUtterance(''));}catch(e){}
 if(!CHAT_URL){$('a').textContent='Live lookup needs the Cloudflare Worker set up first.';return;}
 let pw='';try{pw=localStorage.getItem('jpw')||'';}catch(e){}
 if(!pw){pw=prompt('Jarvis passphrase:')||'';if(!pw)return;try{localStorage.setItem('jpw',pw);}catch(e){}}
 $('a').textContent='Researching '+q+'. This can take up to a minute...';$('res').innerHTML='';
 try{const r=await fetch(CHAT_URL,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({mode:'lookup',q:q,pw:pw})});
  const j=await r.json();
  if(r.status===401){try{localStorage.removeItem('jpw');}catch(e){}return say('That passphrase was not accepted. Try again.');}
  const x=j.result;if(!x){$('a').textContent='Could not get a result: '+(j.error||j.answer||r.status);return;}
  $('res').innerHTML=resCard(x);say(`${x.name}: score ${x.score} out of 100. ${x.verdict}. ${x.summary}`);
 }catch(e){$('a').textContent='Lookup failed. Check your connection and try again.';}}
"""


CSS = """
:root{--ink:#14202b;--mute:#5d6b78;--bg:#eef1f4;--card:#fff;--line:#d5dce2;--acc:#0f766e;--g:#15803d;--amb:#a16207;--red:#b91c1c}
@media(prefers-color-scheme:dark){:root{--ink:#e8edf1;--mute:#9aa8b4;--bg:#10171d;--card:#18222a;--line:#2a3640;--acc:#2dd4bf;--g:#4ade80;--amb:#fbbf24;--red:#f87171}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,sans-serif}
main{max-width:960px;margin:0 auto;padding:16px 14px 48px}
header{display:flex;align-items:center;gap:12px;flex-wrap:wrap}h1{font:600 30px Georgia,serif;margin:0}
h2{font:600 19px Georgia,serif;margin:24px 0 10px}h3{margin:0 0 6px;font-size:15px}.sub{color:var(--mute);margin:0}
header .sub{flex:1}nav{display:flex;gap:6px;overflow-x:auto;position:sticky;top:0;background:var(--bg);padding:10px 0;z-index:5}
button{padding:9px 14px;border:1px solid var(--acc);border-radius:8px;background:none;color:var(--acc);font:600 14px system-ui;white-space:nowrap}
nav button{border-color:var(--line);color:var(--mute)}nav button[aria-selected=true]{background:var(--acc);border-color:var(--acc);color:var(--bg)}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(290px,1fr));gap:10px;align-items:start}
.tiles{display:grid;grid-template-columns:repeat(2,1fr);gap:10px;margin:6px 0 12px}@media(min-width:700px){.tiles{grid-template-columns:repeat(4,1fr)}}
.tile,.w,.card,.card2{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 14px}
.tile{display:flex;flex-direction:column}.tile small{color:var(--mute)}.tile b{font:600 22px Georgia,serif}.up{color:var(--g)}.dn{color:var(--red)}
.card{padding:0}summary{display:flex;align-items:center;gap:12px;padding:12px 14px;cursor:pointer;list-style:none}
summary::-webkit-details-marker{display:none}summary:focus-visible,button:focus-visible{outline:2px solid var(--acc)}
.card>:not(summary){margin-left:14px;margin-right:14px}.card>table{width:calc(100% - 28px);margin-bottom:14px}
.nm{flex:1;min-width:0}.nm b{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.nm small{color:var(--mute)}
.ring{--p:0;width:46px;height:46px;flex:none;border-radius:50%;display:grid;place-items:center;background:conic-gradient(var(--acc) calc(var(--p)*1%),var(--line) 0)}
.ring b{width:36px;height:36px;border-radius:50%;background:var(--card);display:grid;place-items:center;font:600 14px system-ui}
.chip{font:600 12px system-ui;padding:3px 9px;border-radius:999px;border:1px solid var(--mute);color:var(--mute);white-space:nowrap}
.chip.g{color:var(--g);border-color:var(--g)}.chip.w{color:var(--amb);border-color:var(--amb)}.chip.a{color:var(--red);border-color:var(--red)}
table{border-collapse:collapse}td{padding:5px 0;border-top:1px solid var(--line)}td+td{text-align:right}
input{width:100%;padding:10px;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:var(--ink);font:16px system-ui}
.row{display:flex;gap:8px;flex-wrap:wrap;margin:10px 0}.hd{display:flex;align-items:center;gap:12px;flex-wrap:wrap}#res{margin-top:10px}
select{padding:9px;border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--ink);font:16px system-ui}
footer{color:var(--mute);font-size:13px;margin-top:28px}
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
    idx = {s: index_info(s) for s in NAMES}
    today = dt.date.today().isoformat()
    speech = ("Market brief. " + " ".join(f"{m}: {brief[m].get('mood', '')}" for m in ("India", "US")
                                          if isinstance(brief.get(m), dict)) + " " if brief else "") \
        + "Here are today's top 10 opportunities. " + ". ".join(
            f"{n}, {r['name']}" for n, r in enumerate(top10, 1)) + ". Now the top 5 for each market. " + " ".join(
            f"{m}. " + ". ".join(f"Number {n}, {r['name']}, score {r['score']}" for n, r in enumerate(rs, 1)) + "."
            for m, rs in out.items())
    data = {m: [dict(rank=n, name=r["name"], sym=r["sym"], score=r["score"], cur=r["cur"],
                     price=round(r["price"]), target=round(r["target"]) if r["target"] else None,
                     sector=r["sector"], why=reasons(r)[0], risk=reasons(r)[1], view=view_text(r["sym"]))
                for n, r in enumerate(rs, 1)] for m, rs in ranked.items()}
    grid = lambda cards: "<div class=grid>" + "".join(cards) + "</div>"
    panels = {
        "ov": ("<div class=tiles>" + "".join(tile(NAMES[s], idx[s]) for s in NAMES) + "</div>"
               + (grid([mood(brief, "India"), mood(brief, "US")]) if brief else
                  "<p class=sub>Add your AI key to see the market mood here.</p>")
               + "<h2>Top 3 opportunities</h2>" + grid(stock_card(r, n, True) for n, r in enumerate(top10[:3], 1))),
        "opp": ("<p class=sub>Attractive valuation, growth and a sensible risk and reward, across both markets.</p>"
                + grid(stock_card(r, n, True) for n, r in enumerate(top10, 1))),
        **{m: grid(stock_card(r, n) for n, r in enumerate(rs, 1)) + rank_table(ranked[m]) for m, rs in out.items()},
        "intra": ("<div class=w><h3>Intraday candle analysis</h3><p class=sub>Reads recent 5 or 15 minute candles "
                  "and indicators to estimate whether a stock is leaning up or down today. Prices may be delayed.</p>"
                  "<input id=iq placeholder='Stock name or ticker, e.g. Reliance or TSLA'>"
                  "<div class=row><select id=iv><option value=5m>5 minute</option><option value=15m>15 minute</option></select>"
                  "<button id=ia>Analyze candles</button></div><p id=ist></p></div><div id=ires></div>"),
        "ask": ("<div class=w><h3>Ask Jarvis</h3><input id=q placeholder='Ask a question, or type a stock name'>"
                "<div class=row><button id=m>Talk</button><button id=go>Ask</button>"
                "<button id=lk>Look up stock</button></div>"
                "<p id=a>Ask about the picks, or tap Look up stock for live research on any company.</p></div><div id=res></div>"),
    }
    labels = [("ov", "Overview"), ("opp", "Top 10"), ("India", "India"), ("US", "US"), ("intra", "Intraday"), ("ask", "Ask Jarvis")]
    nav = "".join(f"<button data-t={k} aria-selected={'true' if k == 'ov' else 'false'}>{v}</button>" for k, v in labels)
    secs = "".join(f"<section id={k}{'' if k == 'ov' else ' hidden'}>{panels[k]}</section>" for k, _ in labels)
    page = ("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            "<title>Jarvis</title><link rel=manifest href=manifest.json><meta name=theme-color content=#0f766e>"
            f"<style>{CSS}</style><main><header><h1>Jarvis</h1><p class=sub>Picks for 1 to 3 year growth, {today}</p>"
            f"<button id=l>Listen</button></header><nav>{nav}</nav>{secs}"
            "<footer>Scores compare each stock with others in its own market (0 to 100). Views are written by AI from "
            "numbers and headlines and can be wrong. This is research to help you decide, not financial advice.</footer></main>"
            "<script>const CHAT_URL=" + json.dumps(CHAT_URL) + ";const D=" + json.dumps(data)
            + ";const OPP=" + json.dumps([dict(name=r["name"], market=r["market"]) for r in top10])
            + ";const SPEECH=" + json.dumps(speech) + ";" + JS + "</script>")
    os.makedirs("docs", exist_ok=True)
    os.makedirs("data", exist_ok=True)
    open("docs/index.html", "w", encoding="utf-8").write(page)
    open(f"data/top5-{today}.json", "w").write(json.dumps(out, indent=1, default=float))
    topic = os.environ.get("NTFY_TOPIC")
    if topic:
        import urllib.request
        msg = "Top 10: " + ", ".join(r["name"] for r in top10) + "\n" + "\n".join(
            f"{m}: " + ", ".join(r["name"] for r in rs) for m, rs in out.items())
        req = urllib.request.Request("https://ntfy.sh/" + topic, data=msg.encode("utf-8"),
                                     headers={"Title": "Jarvis top 5 picks",
                                              "Click": "https://plad31.github.io/jarvis"})
        try:
            urllib.request.urlopen(req, timeout=15)
        except Exception as e:
            print("notify failed", e)
    print("Done")
