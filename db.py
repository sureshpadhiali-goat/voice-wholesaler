"""SQLite ledger + business intelligence for Voice Wholesaler."""
import sqlite3, datetime as dt
DB = "wholesaler.db"
OVERDUE_DAYS = 15

def conn():
    c = sqlite3.connect(DB); c.row_factory = sqlite3.Row
    c.executescript("""
    CREATE TABLE IF NOT EXISTS items(name TEXT PRIMARY KEY, stock REAL DEFAULT 0, avg_cost REAL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS parties(name TEXT PRIMARY KEY);
    CREATE TABLE IF NOT EXISTS txns(id INTEGER PRIMARY KEY, ts TEXT, type TEXT, party TEXT, item TEXT,
        qty REAL, unit TEXT, total REAL, paid REAL, cogs REAL DEFAULT 0, note TEXT);""")
    try: c.execute("ALTER TABLE txns ADD COLUMN raw TEXT")
    except Exception: pass
    return c

def names(table):
    with conn() as c: return [r[0] for r in c.execute(f"SELECT name FROM {table}")]

def add_txn(t):
    """t: type(sale|purchase|payment_in|payment_out|expense), party, item, qty, unit, total, paid, note"""
    ts = t.get("ts") or dt.datetime.now().isoformat(timespec="seconds"); cogs = 0.0
    with conn() as c:
        if t.get("party"): c.execute("INSERT OR IGNORE INTO parties VALUES(?)", (t["party"],))
        if t.get("item"):
            c.execute("INSERT OR IGNORE INTO items(name) VALUES(?)", (t["item"],))
            it = c.execute("SELECT * FROM items WHERE name=?", (t["item"],)).fetchone(); q = t.get("qty") or 0
            if t["type"] == "purchase":
                new = it["stock"] + q; s0 = max(it["stock"], 0)
                avg = ((s0 * it["avg_cost"]) + t["total"]) / (s0 + q) if (s0 + q) else it["avg_cost"]
                c.execute("UPDATE items SET stock=?, avg_cost=? WHERE name=?", (new, avg, t["item"]))
            elif t["type"] == "sale":
                cogs = q * it["avg_cost"]
                c.execute("UPDATE items SET stock=stock-? WHERE name=?", (q, t["item"]))
        cur = c.execute("INSERT INTO txns(ts,type,party,item,qty,unit,total,paid,cogs,note,raw) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                  (ts, t["type"], t.get("party"), t.get("item"), t.get("qty"), t.get("unit"),
                   t["total"], t.get("paid", 0), cogs, t.get("note"), t.get("raw")))
        return cur.lastrowid

def receivables():
    """Per party: oldest unpaid sale date and balance owed to us (sales - paid - payments_in)."""
    with conn() as c:
        rows = c.execute("""SELECT party,
            SUM(CASE WHEN type='sale' THEN total-paid WHEN type='payment_in' THEN -total ELSE 0 END) due,
            MIN(CASE WHEN type='sale' AND total>paid THEN ts END) since
            FROM txns WHERE party IS NOT NULL GROUP BY party""").fetchall()
    out = []
    for r in rows:
        if r["due"] and r["due"] > 0.5:
            days = (dt.datetime.now() - dt.datetime.fromisoformat(r["since"])).days if r["since"] else 0
            out.append({"party": r["party"], "due": round(r["due"], 2), "days": days, "overdue": days >= OVERDUE_DAYS})
    return sorted(out, key=lambda x: -x["due"])

def item_pnl():
    with conn() as c:
        rows = c.execute("""SELECT t.item, SUM(t.qty) qty, SUM(t.total) revenue, SUM(t.cogs) cogs, i.avg_cost, i.stock
            FROM txns t JOIN items i ON i.name=t.item WHERE t.type='sale' GROUP BY t.item""").fetchall()
        res = []
        for r in rows:
            profit = r["revenue"] - r["cogs"]
            last = c.execute("SELECT total,cogs FROM txns WHERE type='sale' AND item=? ORDER BY id DESC LIMIT 3", (r["item"],)).fetchall()
            lr, lc = sum(x[0] for x in last), sum(x[1] for x in last)
            m_all = profit / r["revenue"] * 100 if r["revenue"] else 0
            m_recent = (lr - lc) / lr * 100 if lr else 0
            res.append({"item": r["item"], "qty": r["qty"], "revenue": r["revenue"], "profit": profit,
                        "margin_%": round(m_all, 1), "recent_margin_%": round(m_recent, 1), "stock": r["stock"],
                        "flag": "missing cost" if r["avg_cost"] == 0 else ("sinking" if m_recent < m_all - 3 else "")})
    return res

def summary():
    with conn() as c:
        g = lambda q: c.execute(q).fetchone()[0] or 0
        rev, cogs = g("SELECT SUM(total) FROM txns WHERE type='sale'"), g("SELECT SUM(cogs) FROM txns WHERE type='sale'")
        exp = g("SELECT SUM(total) FROM txns WHERE type='expense'")
        cash_in = g("SELECT SUM(paid) FROM txns WHERE type='sale'") + g("SELECT SUM(total) FROM txns WHERE type='payment_in'")
        cash_out = g("SELECT SUM(paid) FROM txns WHERE type='purchase'") + g("SELECT SUM(total) FROM txns WHERE type='payment_out'") + exp
        payable = g("SELECT SUM(total-paid) FROM txns WHERE type='purchase'") - g("SELECT SUM(total) FROM txns WHERE type='payment_out'")
        spend = c.execute("SELECT COALESCE(note,'other') cat, SUM(total) amt FROM txns WHERE type='expense' GROUP BY cat ORDER BY amt DESC").fetchall()
    return {"revenue": rev, "gross_profit": rev - cogs, "expenses": exp, "net_profit": rev - cogs - exp,
            "margin_%": round((rev - cogs) / rev * 100, 1) if rev else 0, "cash_in": cash_in, "cash_out": cash_out,
            "cash_balance": cash_in - cash_out, "payable": max(payable, 0), "spend": [dict(r) for r in spend]}

def briefing():
    s, rec, pnl = summary(), receivables(), item_pnl()
    L = [f"Good morning. Cash balance is {s['cash_balance']:,.0f} rupees. Net profit so far {s['net_profit']:,.0f}, margin {s['margin_%']} percent."]
    od = [r for r in rec if r["overdue"]]
    if od: L.append("Overdue payments: " + "; ".join(f"{r['party']} owes {r['due']:,.0f}, {r['days']} days" for r in od[:5]) + ".")
    elif rec: L.append(f"{len(rec)} parties owe you money, none overdue yet.")
    if pnl:
        top = max(pnl, key=lambda x: x["profit"]); L.append(f"Most profitable item: {top['item']}, profit {top['profit']:,.0f}.")
        bad = [p["item"] for p in pnl if p["flag"]]
        if bad: L.append("Check margins on " + ", ".join(bad) + ".")
    if s["payable"]: L.append(f"You owe suppliers {s['payable']:,.0f}.")
    return " ".join(L)

def recent(n=100):
    with conn() as c: return [dict(r) for r in c.execute("SELECT * FROM txns ORDER BY id DESC LIMIT ?", (n,))]

def undo_last():
    with conn() as c:
        r = c.execute("SELECT * FROM txns ORDER BY id DESC LIMIT 1").fetchone()
        if not r: return None
        if r["item"] and r["type"] in ("sale", "purchase"):
            d = r["qty"] if r["type"] == "sale" else -r["qty"]
            c.execute("UPDATE items SET stock=stock+? WHERE name=?", (d, r["item"]))
        c.execute("DELETE FROM txns WHERE id=?", (r["id"],)); return dict(r)

def reset():
    with conn() as c: c.executescript("DELETE FROM txns; DELETE FROM items; DELETE FROM parties;")

def cost_of(item):
    with conn() as c:
        r = c.execute("SELECT avg_cost FROM items WHERE name=?", (item,)).fetchone()
    return r[0] if r else None

def set_cost(item, cost):
    with conn() as c:
        c.execute("INSERT OR IGNORE INTO items(name) VALUES(?)", (item,)); c.execute("UPDATE items SET avg_cost=? WHERE name=?", (cost, item))

def delete_id(i):
    with conn() as c:
        r = c.execute("SELECT * FROM txns WHERE id=?", (i,)).fetchone()
        if not r: return None
        if r["item"] and r["type"] in ("sale", "purchase"):
            c.execute("UPDATE items SET stock=stock+? WHERE name=?", (r["qty"] if r["type"] == "sale" else -r["qty"], r["item"]))
        c.execute("DELETE FROM txns WHERE id=?", (i,)); return dict(r)

def get_tx(i):
    with conn() as c:
        r = c.execute("SELECT * FROM txns WHERE id=?", (i,)).fetchone()
    return dict(r) if r else None

def replace_tx(i, f):
    old = delete_id(i)
    if not old: return None
    t = {k: old.get(k) for k in ("type", "party", "item", "qty", "unit", "total", "paid", "note", "raw", "ts")}
    t.update(f); return add_txn(t)
