"""Voice pipeline: Sarvam STT -> Sarvam/Claude understanding -> terms+cost questions -> ledger -> spoken reply."""
import os, re, json, difflib, datetime as dt, requests
import db, nlu
PENDING = {}; E = os.getenv
CONF = 0.7 if E("CONFIRM_CONFUSABLE", "0") == "1" else 0.95
LAST = {"engine": "rules", "err": ""}

def stt(audio, name, ctype, lang):
    if not E("SARVAM_API_KEY"): raise RuntimeError("SARVAM_API_KEY not set")
    mode = "transcribe" if (lang or "").startswith("en") else E("SARVAM_MODE", "translit")  # English stays English; Indic -> Roman letters
    r = requests.post("https://api.sarvam.ai/speech-to-text", headers={"api-subscription-key": E("SARVAM_API_KEY")},
        files={"file": (name or "a.webm", audio, (ctype or "audio/webm").split(";")[0])},
        data={"model": E("SARVAM_MODEL", "saaras:v3"), "mode": mode, "language_code": lang or "unknown"}, timeout=40)
    if r.status_code != 200: raise RuntimeError(f"Sarvam {r.status_code}: {r.text[:200]}")
    return r.json().get("transcript", "")

SYS = """You extract wholesale-trade voice commands from a speech transcript (Hindi/Marathi/Tamil/Odia/English, often mixed, usually romanized, may contain mishearings). Reply with ONLY one JSON object, no explanation:
{"intent":"entry|query|undo|briefing|other","type":"sale|purchase|payment_in|payment_out|expense|null","party":str|null,"item":str|null,"qty":number|null,"unit":str|null,"total":number|null,"credit":true|false|null,"advance":number|null,"note":str|null,"query":"due|profit|stock|cash|overdue|null"}
Rules: word order is free. "<party> ko/ku/to ... becha/bikili/diya/sold" = sale TO that party. "<party> se/from ... kharida/kinili/liya/bought/aaya" = purchase FROM that party. Money received from a party = payment_in. party = the shop/person name (short, e.g. "Gopalpur Distributor"); item = the product only (1-3 words). Names in English letters, digits for numbers. total = full INR amount (rate x qty if a rate per unit is given). credit: true if udhar/baaki/credit; false ONLY if cash/paid/upi is said; null if payment terms are not mentioned. expense note = category. Use null when unsure, never guess. If a known party/item below is a close match, use its exact spelling. The text may also contain "My answer to your question ...": use it to fill the missing field.
Examples:
"gopalpur distributor ko 15 dozen jipper becha 357 rupaye" -> {"intent":"entry","type":"sale","party":"Gopalpur Distributor","item":"zipper","qty":15,"unit":"dozen","total":357,"credit":null,"advance":null,"note":null,"query":null}
"ichamundi agarbatti se 20 carton agarbatti kharida 4000 udhar" -> {"intent":"entry","type":"purchase","party":"Ichamundi Agarbatti","item":"agarbatti","qty":20,"unit":"carton","total":4000,"credit":true,"advance":null,"note":null,"query":null}
"gupta store ka kitna baaki hai" -> {"intent":"query","type":null,"party":"Gupta Store","item":null,"qty":null,"unit":null,"total":null,"credit":null,"advance":null,"note":null,"query":"due"}"""

def _json_from(t):
    t = (t or "").split("</think>")[-1]; a, b = t.rfind("{"), t.rfind("}")
    return json.loads(t[a:b + 1]) if a >= 0 and b > a else None

def llm(text):
    ctx = f"Known parties: {', '.join(db.names('parties')) or 'none'}\nKnown items: {', '.join(db.names('items')) or 'none'}\nTranscript: {text}"
    try:
        if E("ANTHROPIC_API_KEY"):
            r = requests.post("https://api.anthropic.com/v1/messages", timeout=20, headers={"x-api-key": E("ANTHROPIC_API_KEY"), "anthropic-version": "2023-06-01"},
                json={"model": E("ANTHROPIC_MODEL", "claude-haiku-5-5"), "max_tokens": 300, "system": SYS, "messages": [{"role": "user", "content": ctx}]})
            j = _json_from(r.json()["content"][0]["text"]); LAST["engine"] = "claude"
        elif E("SARVAM_API_KEY") and E("USE_SARVAM_LLM", "1") == "1":
            body = {"model": E("SARVAM_LLM", "sarvam-30b"), "temperature": 0.1, "max_tokens": 1500, "reasoning_effort": "low",
                    "messages": [{"role": "system", "content": SYS}, {"role": "user", "content": ctx}]}
            h = {"api-subscription-key": E("SARVAM_API_KEY")}
            r = requests.post("https://api.sarvam.ai/v1/chat/completions", headers=h, json=body, timeout=30)
            if r.status_code != 200:
                body.pop("reasoning_effort"); r = requests.post("https://api.sarvam.ai/v1/chat/completions", headers=h, json=body, timeout=30)
            if r.status_code != 200: raise RuntimeError(f"Sarvam LLM {r.status_code}: {r.text[:120]}")
            c = r.json()["choices"][0]["message"].get("content") or ""
            j = _json_from(c)
            if not j: raise RuntimeError("AI gave no JSON: " + c[:80])
            LAST["engine"] = "sarvam-ai"
        else: return None
        LAST["err"] = ""; return j
    except Exception as e: LAST["engine"] = "rules"; LAST["err"] = str(e)[:160]
    return None

def rules(text):
    low = nlu.clean(text).lower(); q = re.search(r"\b(kitna|kitne|how much|what|kya|batao|bolo|\?)", low)
    if re.search(r"\b(undo|hata|hatao|delete last|cancel last)\b", low): return {"intent": "undo"}
    if re.search(r"\b(briefing|summary|hisaab|hisab|report)\b", low) and not re.search(r"\d", low): return {"intent": "briefing"}
    if q and re.search(r"\b(baaki|baki|due|owe|owes)\b", low): return {"intent": "query", "query": "due"}
    if q and re.search(r"\b(profit|munafa|nafa|labh)\b", low): return {"intent": "query", "query": "profit"}
    if q and re.search(r"\b(cash|galla)\b", low): return {"intent": "query", "query": "cash"}
    if q and re.search(r"\bstock\b", low): return {"intent": "query", "query": "stock"}
    return None

def finish(r, conf=1.0):
    P, I = db.names("parties"), db.names("items")
    for k, known, opt in (("party", P, "party_options"), ("item", I, "item_options")):
        v = r.get(k)
        if v:
            ex = [x for x in known if x.lower() == v.lower()]
            m = ex or [x for x in known if x.lower() in nlu._match(v, known) or x.split()[0].lower() == v.split()[0].lower()]
            new = v.title() if k == "party" else v.lower()
            if len(m) == 1 and not ex:
                ratio = difflib.SequenceMatcher(None, v.lower(), m[0].lower()).ratio()
                if ratio >= .88: r[k] = m[0]; r.pop(opt, None)
                elif m[0].split()[0].lower() == v.split()[0].lower(): r[opt] = [m[0], new]
                else: r[k] = new
            elif len(m) == 1: r[k] = m[0]; r.pop(opt, None)
            elif len(m) > 1: r[opt] = m
            else: r[k] = new
    t = r.get("total")
    if t is not None:
        if r.get("type") in ("sale", "purchase"):
            if "paid" not in r:
                if r.get("advance"): r["paid"], r["_terms"] = float(r["advance"]), True
                elif r.get("credit") is True: r["paid"], r["_terms"] = 0.0, True
                elif r.get("credit") is False: r["paid"], r["_terms"] = float(t), True
        elif r.get("type"): r["paid"] = t
    if r.get("type") == "expense": r["note"] = r.get("note") or "other"
    r.setdefault("_conf", conf); return r

def from_llm(j, conf=1.0):
    r = {k: j.get(k) for k in ("type", "party", "item", "qty", "unit", "total", "note", "advance", "credit")}
    for k in ("qty", "total", "advance"):
        try: r[k] = float(str(r[k]).replace(",", "")) if r.get(k) not in (None, "") else None
        except ValueError: r[k] = None
    if r["type"] not in ("sale", "purchase", "payment_in", "payment_out", "expense"): r["type"] = None
    return finish(r, conf)

def answer_query(j, text):
    s = db.summary(); q = j.get("query"); P = db.names("parties")
    if q in ("due", "overdue"):
        rec = db.receivables(); p = j.get("party") or next((x for x in P if x.split()[0].lower() in text.lower()), None)
        if p:
            d = next((x for x in rec if x["party"].lower() == p.lower()), None)
            return f"{p} ka baaki {d['due']:,.0f} rupaye hai, {d['days']} din se." if d else f"{p} ka koi baaki nahi hai."
        return "Total baaki " + f"{sum(x['due'] for x in rec):,.0f} rupaye. " + "; ".join(f"{x['party']} {x['due']:,.0f}" for x in rec[:4])
    if q == "profit": return f"Net profit {s['net_profit']:,.0f} rupaye, margin {s['margin_%']} percent."
    if q == "cash": return f"Cash balance {s['cash_balance']:,.0f} rupaye."
    if q == "stock":
        with db.conn() as c: rows = c.execute("SELECT name,stock FROM items").fetchall()
        it = next((r for r in rows if r["name"].lower() in text.lower()), None)
        return f"{it['name']} ka stock {it['stock']:g} hai." if it else "Stock: " + ", ".join(f"{r['name']} {r['stock']:g}" for r in rows)
    return db.briefing()

def public(r): return {k: r.get(k) for k in ("type", "party", "item", "qty", "unit", "total", "paid")}

def process(sid, text, conf=1.0):
    LAST.update(engine="rules", err="")
    out = {"transcript": text, "ask": False, "opts": [], "changed": False}
    def fin(): out["engine"], out["err"] = LAST["engine"], LAST["err"]; return out
    P, I = db.names("parties"), db.names("items"); p = PENDING.get(sid); utter = text
    low = nlu.clean(text).lower()
    if p and p["kind"] not in ("terms", "cost") and re.search(r"\d", low) and any(re.search(rx, low) for _, rx in nlu.TYPES): PENDING.pop(sid, None); p = None
    if p and re.search(r"\b(cancel|chhod do|chod do|rehne do|stop)\b", low): PENDING.pop(sid, None); out["reply"] = "Theek hai, cancel kar diya."; return fin()
    if p:
        r, k, ok = p["r"], p["kind"], True; utter = p["utter"] + " | " + text
        if k == "cost":
            m = re.search(r"\d+(?:\.\d+)?", low)
            if m: db.set_cost(r["item"], float(m[0]))
            elif not re.search(r"\b(skip|nahi|later|pata|nhi|no)\b", low): ok = False
            r["_cost_asked"] = True
        elif k == "terms":
            m = re.search(r"\d+(?:\.\d+)?", low)
            if re.search(r"\b(udhar|udhaar|credit|baaki|baki|later|baad)\b", low): r["paid"] = 0.0
            elif re.search(r"\b(cash|nagad|naqad|poora|pura|full|paid|upi|gpay|online|mil gaya|de diya)\b", low): r["paid"] = r["total"]
            elif m and float(m[0]) < r["total"]: r["paid"] = float(m[0])
            else: ok = False
            r["_terms"] = True
        else:  # a missing detail: let the AI merge the answer into the original sentence
            j = llm(f"{p['utter']}. My answer to your question \"{p['q']}\": {text}")
            if j and j.get("intent") in (None, "entry") and (j.get("type") or j.get("total")):
                rn = from_llm(j, conf)
                for kk, vv in r.items():
                    if not kk.startswith(("party_options", "item_options")) and rn.get(kk) in (None, "") and vv not in (None, ""): rn[kk] = vv
                r = rn
            else: ok = nlu.apply_answer(r, k, p["opts"], text, P, I)
        if not ok:
            p["tries"] = p.get("tries", 0) + 1; r["_terms"] = r.get("_terms") if k != "terms" else False
            if p["tries"] >= 2:
                PENDING.pop(sid, None); out.update(reply="Samajh nahi aaya. Neeche form mein bhar dijiye.", manual=True, draft=public(r)); return fin()
            out.update(reply="Samajh nahi aaya. " + p["q"], ask=True, opts=p["opts"]); return fin()
        PENDING.pop(sid, None)
    else:
        j = llm(text) or rules(text) or {"intent": "entry"}; it = j.get("intent")
        if it == "briefing": out["reply"] = db.briefing(); return fin()
        if it == "undo":
            u = db.undo_last(); out.update(reply=f"Last entry hata di: {u['type']} {u['total']:,.0f}." if u else "Hatane ke liye koi entry nahi.", changed=bool(u)); return fin()
        if it == "query": out["reply"] = answer_query(j, text); return fin()
        if it == "other": out["reply"] = "Samajh nahi aaya. Dobara boliye."; return fin()
        r = from_llm(j, conf) if (j.get("type") or j.get("total")) else finish(nlu.parse(text, P, I, conf), conf)
    nq = nlu.next_question(r)
    if not nq and r["type"] in ("sale", "purchase") and not r.get("_terms"): nq = ("terms", "Udhar hai ya cash? Credit or cash? Kitna mila?", ["Cash", "Udhar"])
    if not nq and r["type"] == "sale" and r.get("item") and not r.get("_cost_asked") and not db.cost_of(r["item"]):
        nq = ("cost", f"{r['item']} ka kharid rate kitna hai per {r.get('unit') or 'unit'}? Profit ke liye. (skip bolo to chhod do)", [])
    if nq:
        k, q, o = nq; PENDING[sid] = {"r": r, "kind": k, "q": q, "opts": o, "utter": utter, "tries": 0}
        out.update(reply=q, ask=True, opts=o); return fin()
    if r.get("paid") is None: r["paid"] = r["total"]
    r["raw"] = utter; e = db.get_tx(db.add_txn(r)); due = e["total"] - e["paid"]
    msg = f"Done. {e['type'].replace('_', ' ')} {e['total']:,.0f} rupaye" + (f" {e['party']}" if e.get("party") else "")
    if e.get("qty"): msg += ", " + " ".join(x for x in (f"{e['qty']:g}", e.get("unit"), e.get("item")) if x)
    msg += "."
    bal = next((x["due"] for x in db.receivables() if x["party"] == e.get("party")), 0)
    if e["type"] == "sale":
        if due > 0: msg += f" Udhar {due:,.0f}."
        if bal > 0: msg += f" {e['party']} ka total baaki ab {bal:,.0f}."
        if e["cogs"]: msg += f" Is sale par profit {e['total'] - e['cogs']:,.0f}."
    elif e["type"] == "purchase" and due > 0: msg += f" Supplier ko {due:,.0f} dena baaki."
    elif e["type"] == "payment_in": msg += f" Ab baaki {bal:,.0f}."
    out.update(reply=msg, changed=True, entry=e); return fin()

def state():
    s = db.summary(); upi = E("UPI_ID", ""); dues = []
    for d in db.receivables():
        msg = f"{d['party']} ji, aapka ₹{d['due']:,.0f} baaki hai ({d['days']} din se). Kripya bhej dijiye." + (f" UPI: {upi}" if upi else "")
        dues.append({**d, "msg": msg})
    return {"tx": db.recent(100), "dues": dues, "sum": s, "items": db.item_pnl(), "briefing": db.briefing()}

def tts(text, lang):
    if not E("SARVAM_API_KEY"): raise RuntimeError("no key")
    r = requests.post("https://api.sarvam.ai/text-to-speech", headers={"api-subscription-key": E("SARVAM_API_KEY")}, timeout=30,
        json={"text": text[:1400], "target_language_code": lang, "model": E("SARVAM_TTS_MODEL", "bulbul:v3"), "speaker": E("SARVAM_SPEAKER", "shubh")})
    if r.status_code != 200: raise RuntimeError(f"TTS {r.status_code}: {r.text[:150]}")
    return "".join(r.json()["audios"])

def seed():
    if E("DEMO", "1") == "0" or db.recent(1): return
    d = lambda n: (dt.datetime.now() - dt.timedelta(days=n)).isoformat(timespec="seconds")
    for t in [dict(type="purchase", party="Verma Agencies", item="puja oil", qty=200, unit="carton", total=20000, paid=12000, ts=d(40)),
        dict(type="purchase", party="Verma Agencies", item="incense sticks", qty=500, unit="box", total=20000, paid=20000, ts=d(40)),
        dict(type="sale", party="Sharma Traders", item="puja oil", qty=50, unit="carton", total=7500, paid=0, ts=d(30)),
        dict(type="sale", party="Gupta Store", item="incense sticks", qty=100, unit="box", total=5000, paid=2000, ts=d(9)),
        dict(type="sale", party="Gupta Store", item="puja oil", qty=20, unit="carton", total=2000, paid=2000, ts=d(3)),
        dict(type="expense", total=1800, paid=1800, note="transport", ts=d(2)), dict(type="expense", total=6000, paid=6000, note="rent", ts=d(1))]:
        db.add_txn(t)
