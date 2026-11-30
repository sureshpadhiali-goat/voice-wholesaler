"""Voice Wholesaler App - run: streamlit run app.py"""
import os, io, base64, requests, pandas as pd, streamlit as st
import db, nlu

st.set_page_config(page_title="Voice Wholesaler", page_icon="🎙️", layout="wide")

def transcribe(audio_bytes):
    """Pluggable STT. Returns (text, confidence).
    1) Wispr Flow: set WISPR_API_URL + WISPR_API_KEY (check Wispr's current API docs for the exact endpoint/shape).
    2) Fallback: any OpenAI-compatible Whisper endpoint (OPENAI_API_KEY, optional STT_BASE_URL)."""
    if os.getenv("WISPR_API_URL"):
        r = requests.post(os.environ["WISPR_API_URL"], headers={"Authorization": f"Bearer {os.getenv('WISPR_API_KEY','')}"},
                          files={"audio": ("clip.wav", audio_bytes, "audio/wav")}, data={"language": "auto"}, timeout=60)
        j = r.json(); return j.get("text", ""), float(j.get("confidence", 0.9))
    if os.getenv("OPENAI_API_KEY"):
        base = os.getenv("STT_BASE_URL", "https://api.openai.com/v1")
        r = requests.post(f"{base}/audio/transcriptions", headers={"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"},
                          files={"file": ("clip.wav", audio_bytes, "audio/wav")},
                          data={"model": "whisper-1", "response_format": "verbose_json",
                                "prompt": "Hindi English Hinglish wholesale: carton, peti, udhar, becha, kharida, rupaye"}, timeout=60)
        j = r.json(); segs = j.get("segments") or []
        conf = 1 - (sum(s.get("no_speech_prob", 0) for s in segs) / len(segs)) if segs else 0.9
        return j.get("text", ""), conf
    return "", 0.0

def speak(text):
    """Text-to-speech via gTTS (Hindi voice if Hinglish/Devanagari, else English); autoplays in browser."""
    st.session_state.setdefault("say", []).append(text)
    try:
        from gtts import gTTS
        lang = "hi" if any(w in text.lower() for w in ("kya", "kis", "kitn", "kaun", "kitna", "rupaye")) or any("\u0900" <= ch <= "\u097f" for ch in text) else "en"
        buf = io.BytesIO(); gTTS(text, lang=lang).write_to_fp(buf)
        st.markdown(f'<audio autoplay src="data:audio/mp3;base64,{base64.b64encode(buf.getvalue()).decode()}"></audio>', unsafe_allow_html=True)
    except Exception:
        pass  # offline: the spoken line still appears in the conversation log

def handle(text, conf):
    S = st.session_state; parties, items = db.names("parties"), db.names("items")
    S.setdefault("log", []).append(("You", text))
    if S.get("pending"):
        p = S.pending
        if not nlu.apply_answer(p["r"], p["kind"], p["opts"], text, parties, items):
            q = "Samajh nahi aaya. " + p["q"]; S.log.append(("App", q)); speak(q); return
        r = p["r"]; S.pending = None
    else:
        r = nlu.parse(text, parties, items, conf)
        if re.search(r"\b(briefing|summary|report|hisaab|hisab)\b", r["raw"].lower()) and not r.get("type"):
            b = db.briefing(); S.log.append(("App", b)); speak(b); return
    nq = nlu.next_question(r)
    if nq:
        kind, q, opts = nq; S.pending = {"r": r, "kind": kind, "q": q, "opts": opts}
        S.log.append(("App", q)); speak(q); return
    db.add_txn(r)
    t = r["type"].replace("_", " "); due = r["total"] - r.get("paid", 0)
    msg = f"Done. {t} of {r['total']:,.0f} rupees" + (f" for {r['party']}" if r.get("party") else "") + \
          (f", {r['qty']:g} {r.get('unit','')} {r.get('item','')}" if r.get("qty") else "") + (f". Udhar {due:,.0f}." if due > 0 else ".")
    S.log.append(("App", msg)); speak(msg)

import re
S = st.session_state
st.title("🎙️ Voice Wholesaler")
if "briefed" not in S:
    S.briefed = True; S.setdefault("log", []).append(("App", db.briefing()))

voice, ledger, dues, insights = st.tabs(["Speak", "Ledger", "Who owes you", "Business insights"])

with voice:
    st.caption("Tap the mic, say it naturally. Example: “Sharma Traders ko 100 carton puja oil becha, 15000 mein udhar.”  Say “briefing” for today's summary.")
    audio = st.audio_input("Record", label_visibility="collapsed")
    if audio and S.get("last_audio") != audio.size:
        S.last_audio = audio.size
        text, conf = transcribe(audio.getvalue())
        if text.strip(): handle(text, conf)
        elif not (os.getenv("WISPR_API_URL") or os.getenv("OPENAI_API_KEY")): st.warning("No speech-to-text key set. See README.")
        else: speak("Awaaz saaf nahi aayi, dobara boliye. I couldn't hear that, please repeat.")
    if S.get("pending"): st.info("🔊 " + S.pending["q"] + "  — answer by voice.")
    with st.expander("Testing without a microphone"):
        t = st.text_input("Type what you would say", key="typed")
        if st.button("Send") and t: handle(t, 1.0); st.rerun()
    for who, line in reversed(S.get("log", [])[-12:]): st.markdown(f"**{who}:** {line}")

with ledger:
    with db.conn() as c: df = pd.read_sql("SELECT ts,type,party,item,qty,unit,total,paid,cogs,note FROM txns ORDER BY id DESC", c)
    st.dataframe(df, use_container_width=True, hide_index=True)

with dues:
    rec = db.receivables()
    if rec:
        d = pd.DataFrame(rec); d["status"] = d.overdue.map({True: "OVERDUE", False: "on time"})
        st.dataframe(d[["party", "due", "days", "status"]], use_container_width=True, hide_index=True)
    else: st.success("No pending payments.")

with insights:
    s = db.summary(); a, b, c_, d_ = st.columns(4)
    a.metric("Revenue", f"₹{s['revenue']:,.0f}"); b.metric("Net profit", f"₹{s['net_profit']:,.0f}", f"{s['margin_%']}% gross margin")
    c_.metric("Cash balance", f"₹{s['cash_balance']:,.0f}"); d_.metric("You owe suppliers", f"₹{s['payable']:,.0f}")
    p = db.item_pnl()
    if p:
        pf = pd.DataFrame(p).sort_values("profit", ascending=False)
        st.subheader("Profit by item"); st.bar_chart(pf.set_index("item")["profit"])
        st.dataframe(pf, use_container_width=True, hide_index=True)
        if (pf.flag != "").any(): st.warning("Margins sinking or cost missing: " + ", ".join(pf[pf.flag != ""].item))
    if s["spend"]: st.subheader("Where money is going"); st.bar_chart(pd.DataFrame(s["spend"]).set_index("cat"))
    if st.button("🔊 Read briefing aloud"): speak(db.briefing())
