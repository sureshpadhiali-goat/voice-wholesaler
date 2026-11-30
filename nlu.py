"""Noise filter + Hindi/English/Hinglish parser + clarification logic."""
import re, difflib

FILLERS = r"\b(umm+|uh+|hmm+|arre+|are yaar|yaar|matlab|achha|accha|haan|ji|bhaiya|bhai|listen|suno|suniye|na|toh|to bol|basically|you know|wo|woh)\b"
NUM = {"ek":1,"do":2,"teen":3,"char":4,"chaar":4,"paanch":5,"panch":5,"chhe":6,"che":6,"saat":7,"aath":8,"nau":9,"das":10,
 "gyarah":11,"barah":12,"terah":13,"chaudah":14,"pandrah":15,"solah":16,"satrah":17,"atharah":18,"unnis":19,"bees":20,
 "pachees":25,"tees":30,"chalis":40,"pachaas":50,"pachas":50,"saath":60,"sattar":70,"assi":80,"nabbe":90,
 "one":1,"two":2,"three":3,"four":4,"five":5,"six":6,"seven":7,"eight":8,"nine":9,"ten":10,"fifteen":15,"twenty":20,"thirty":30,"forty":40,"fifty":50,"sixty":60,"seventy":70,"eighty":80,"ninety":90}
MULT = {"sau":100,"hundred":100,"hazaar":1000,"hazar":1000,"thousand":1000,"lakh":100000,"lac":100000}
UNITS = r"(?:cartons?|boxes|box|peti|petis|dabba|dabbe|kg|kilo|kilos|pcs|pieces?|packets?|bori|bags?|dozen|litres?|liters?|ltr)"
STOP = {"to","ko","from","se","on","credit","udhar","for","mein","me","at","rs","rupees","rupaye","ka","ke","ki","per","of","becha","bech","sold","sale","bought","kharida","liya","diya","received","mila","paid"}
CONFUSABLE = {15:50, 50:15, 16:60, 60:16, 13:30, 30:13, 14:40, 40:14, 17:70, 70:17, 18:80, 80:18, 19:90, 90:19}
TYPES = [("payment_in", r"\b(received|mila|aaya|jama|payment (?:aaya|received)|collected)\b"),
         ("payment_out", r"\b(paid to|payment (?:diya|kiya|made)|chukaya)\b"),
         ("expense", r"\b(expense|kharcha|kharch|spent)\b"),
         ("purchase", r"\b(buy|buying|bought|purchase|purchased|kinili|kinilu|kinlo|kharedi|khareedi|ghetla|ghetle|vangi|vaangi|vanginen|kharida|kharidi|khareed|liya|mangwaya|lia)\b"),
         ("sale", r"\b(selling|supplied|supply|sold|sale|sell|bikri|bikila|bikili|bikidili|vikri|vikle|vikla|vikli|vikal|vitten|vittaen|becha|bech|bechi|beche|diya|bhej|bhejna)\b")]

def clean(text, conf=1.0):
    """Noise filter: drop fillers, stutters, non-speech tags; normalise digits/currency/number words."""
    t = re.sub(r"[\[\(][^\]\)]*(noise|music|inaudible|crosstalk)[^\]\)]*[\]\)]", " ", text, flags=re.I)
    t = t.translate(str.maketrans("०१२३४५६७८९", "0123456789")).replace("₹", " rs ")
    t = re.sub(r"(?<=\d),(?=\d{3})", "", t)
    t = re.sub(FILLERS, " ", t, flags=re.I)
    t = re.sub(r"\b(\w+)( \1\b)+", r"\1", t, flags=re.I)  # stutters: "fifty fifty"
    toks, out, i = t.split(), [], 0
    while i < len(toks):
        w = toks[i].lower().strip(".,")
        isnum = lambda x: x.isdigit() or x in NUM or x in MULT
        nxt = toks[i+1].lower().strip(".,") if i+1 < len(toks) else ""
        if (w in NUM or w in MULT) or (w.isdigit() and nxt in MULT):
            total = cur = 0
            while i < len(toks):
                w = toks[i].lower().strip(".,")
                if w in MULT:
                    m = MULT[w]
                    if m >= 1000: total += (cur or 1) * m; cur = 0
                    else: cur = (cur or 1) * m
                elif w in NUM or (w.isdigit() and not cur): cur += NUM.get(w) or int(w)
                else: break
                i += 1
            out.append(str(total + cur))
        else: out.append(toks[i]); i += 1
    return re.sub(r"\s+", " ", " ".join(out)).strip()

def _match(name, known, cutoff=0.72):
    name = name.lower()
    return difflib.get_close_matches(name, [k.lower() for k in known], n=3, cutoff=cutoff)

def parse(text, parties, items, conf=1.0):
    raw = clean(text, conf); low = raw.lower(); r = {"raw": raw}
    r["type"] = next((t for t, p in TYPES if re.search(p, low)), None)
    if r["type"] == "payment_in" and re.search(rf"\d\s*{UNITS}\b", low): r["type"] = "purchase"  # "10 carton aaya" = goods arrived
    m = re.search(rf"(\d+(?:\.\d+)?)\s*({UNITS})\b(?:\s+(?:of|ka|ke|ki))?\s+([a-z][a-z ]*)", low)
    if m:
        r["qty"], r["unit"] = float(m[1]), m[2]
        words = []
        for w in m[3].split():
            if w in STOP or w.isdigit(): break
            words.append(w)
        r["item"] = " ".join(words[:4]) or None
    if "qty" not in r:  # quantity without a unit word, e.g. "50 detergent"
        for mm in re.finditer(r"(\d+(?:\.\d+)?)\s+([a-z]+(?: [a-z]+){0,3})", low):
            prev = low[:mm.start()].split()[-1:]; w = mm.group(2).split()
            if (prev and prev[0] in ("at", "rate", "price", "for", "rs", "of", "@")) or w[0] in STOP or w[0] in ("per", "each", "rs", "rupees", "rupaye"): continue
            r["qty"], r["unit"] = float(mm.group(1)), ""; ws = []
            for x in w:
                if x in STOP: break
                ws.append(x)
            r["item"] = " ".join(ws[:3]) or None; break
    up = re.search(r"(?:@|\bat|rate|price|\bper|\bka rate)(?:\s+of)?\s*(?:rs\s*)?(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*(?:rs|rupees|rupaye)?\s*(?:per|each|prati)\b", low)
    price = float(up[1] or up[2]) if up else None
    am = re.findall(r"(?:rs\.?|rupees?|rupaye|for)\s*(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*(?:rs|rupees?|rupaye|mein|me|ka|ki|credit|udhar)\b", low)
    amounts = [float(a or b) for a, b in am if float(a or b) != r.get("qty")]
    if price and r.get("qty"): r["total"] = price * r["qty"]
    elif amounts: r["total"] = amounts[-1]
    elif r["type"] in ("payment_in", "payment_out", "expense"):
        nums = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", low)]; r["total"] = nums[0] if nums else None
    if r.get("total") is None and r.get("type") in ("sale", "purchase") and r.get("qty"):
        rest = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", low) if float(x) != r["qty"]]
        if len(rest) == 1: r["total"] = rest[0]
    # party: known names first, then "to/from X", "X ko/se"
    cands = []
    for n in (2, 3, 1, 4):
        ws = low.split()
        for i in range(len(ws) - n + 1):
            cands += [(g, " ".join(ws[i:i+n])) for g in _match(" ".join(ws[i:i+n]), parties) if n >= len(g.split())]
    found = list(dict.fromkeys(c[0] for c in cands))
    if found: r["party_options"] = [p for p in parties if p.lower() in found]
    else:
        pm = re.search(r"\b(?:to|from)\s+([a-z&.]+(?: [a-z&.]+){0,2}?)(?=\s+(?:on|for|at|credit|udhar|rs|rate|price|per|each|with|\d)|$)", low) or \
             re.search(r"((?:[A-Z][\w&.]*\s?){1,3})\s+(?:ko|se)\b", text)
        if pm: r["party"] = pm[1].strip().title()
    pm2 = re.search(r"\b(?:to|from)\s+([a-z&]+(?: [a-z&]+){0,2}?)(?=\s+(?:on|for|at|credit|udhar|rs|rate|price|per|each|with|\d)|$)", low) or re.search(r"((?:[A-Z][\w&.]*\s?){1,3})\s+(?:ko|se)\b", text)
    ex = pm2[1].strip().title() if pm2 else None
    if ex and r.get("party_options"):
        hit = [p for p in r["party_options"] if difflib.SequenceMatcher(None, ex.lower(), p.lower()).ratio() >= .85]
        if hit: r["party_options"] = hit[:1]
    if ex and r.get("party_options") and not any(difflib.SequenceMatcher(None, ex.lower(), p.lower()).ratio() >= .85 for p in r["party_options"]):
        sim = [p for p in r["party_options"] if p.split()[0].lower() == ex.split()[0].lower()]
        if sim: r["party_options"] = sim + [ex]  # similar name: ask, never guess
        else: r["party_options"] = []; r["party"] = ex  # clearly a new party
    if len(r.get("party_options", [])) == 1: r["party"] = r["party_options"][0]
    if not r["type"] and (r.get("qty") or r.get("total")):  # infer from direction words
        if re.search(r"\b(to|ko)\b", low): r["type"] = "sale"
        elif re.search(r"\b(from|se)\b", low) and r.get("qty"): r["type"] = "purchase"
    if r.get("item"):
        im = _match(r["item"], items)
        if im: r["item_options"] = [i for i in items if i.lower() in im]
        if len(r.get("item_options", [])) == 1: r["item"] = r["item_options"][0]
    credit = bool(re.search(r"\b(credit|udhar|udhaar|baaki|baki)\b", low))
    adv = re.search(r"advance\s*(\d+)", low)
    cash = re.search(r"\b(cash|nagad|naqad|paid|upi|gpay|phonepe|online)\b", low)
    if r.get("total") is not None and r["type"] in ("sale", "purchase"):
        if adv: r["paid"], r["_terms"] = float(adv[1]), True
        elif credit: r["paid"], r["_terms"] = 0.0, True
        elif cash: r["paid"], r["_terms"] = r["total"], True
    elif r.get("total") is not None: r["paid"] = r["total"]
    if r["type"] == "expense":
        r["note"] = " ".join(w for w in low.split() if not w.isdigit() and w not in STOP and not re.match(r"expense|kharcha|kharch|spent|rs", w)) or "other"
    r["_conf"] = conf
    return r

def next_question(r):
    """Return (kind, spoken question, options) for the first problem, or None when complete."""
    if not r.get("type"): return ("type", "Kya yeh sale hai, purchase, payment ya kharcha? Sale, purchase, payment or expense?", ["sale", "purchase", "payment_in", "expense"])
    q = r.get("qty")
    if q and r["_conf"] < 0.8 and int(q) in CONFUSABLE and not r.get("_qty_ok"):
        a, b = int(q), CONFUSABLE[int(q)]
        return ("qty_confirm", f"Did you mean {a} {r.get('unit','units')} of {r.get('item','items')} or {b}? Kitna tha, {a} ya {b}?", [str(a), str(b)])
    if r["type"] in ("sale", "purchase", "payment_in", "payment_out"):
        opts = r.get("party_options", [])
        if len(opts) > 1: return ("party_choice", "Did you mean " + " or ".join(opts) + "? Kaun sa party?", opts)
        if not r.get("party"): return ("party", "Kis party ka hai? Which party name?", [])
    if r["type"] in ("sale", "purchase"):
        if not r.get("item"): return ("item", "Kaun sa item? Which item?", [])
        opts = r.get("item_options", [])
        if len(opts) > 1: return ("item_choice", "Did you mean " + " or ".join(opts) + "?", opts)
        if not r.get("qty"): return ("qty", f"Kitni quantity {r['item']} ki? How many?", [])
    if r.get("total") is None: return ("total", "Kitne rupaye? What is the total amount?", [])
    return None

def apply_answer(r, kind, opts, answer, parties, items):
    a = clean(answer); low = a.lower(); num = re.search(r"\d+(?:\.\d+)?", low)
    if kind in ("party_choice", "item_choice", "qty_confirm", "type"):
        pick = None
        for i, o in enumerate(opts):
            if o.lower() in low or (num and o == num[0]) or re.search(["pehla|first|1st", "doosra|dusra|second|2nd"][min(i,1)], low) and i < 2: pick = o; break
        if pick is None: return False
        if kind == "party_choice": r["party"] = pick; r["party_options"] = [pick]
        elif kind == "item_choice": r["item"] = pick; r["item_options"] = [pick]
        elif kind == "qty_confirm":
            old = r["qty"]; r["qty"] = float(pick); r["_qty_ok"] = True
            if r.get("total") and r.get("unit") and old: pass
        else: r["type"] = pick
    elif kind == "party": r["party"] = (_match(a, parties) and [p for p in parties if p.lower() == _match(a, parties)[0]][0]) or a.title()
    elif kind == "item": r["item"] = a.lower()
    elif kind in ("qty", "total"):
        if not num: return False
        r["qty" if kind == "qty" else "total"] = float(num[0])
    if r.get("total") is not None and "paid" not in r: r["paid"] = r["total"]
    return True
