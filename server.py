"""Run: uvicorn server:app --host 0.0.0.0 --port 8000"""
from fastapi import FastAPI, UploadFile, Form, Body
from fastapi.staticfiles import StaticFiles
from fastapi.responses import JSONResponse
import core
core.seed(); app = FastAPI()

@app.post("/api/voice")
async def voice(audio: UploadFile, sid: str = Form("x"), lang: str = Form("hi-IN")):
    try: text = core.stt(await audio.read(), audio.filename, audio.content_type, lang)
    except Exception as e: return JSONResponse({"error": str(e)}, 200)
    if not text.strip(): return {"transcript": "", "reply": "Awaaz saaf nahi aayi, dobara boliye.", "ask": False, "opts": [], "changed": False}
    return core.process(sid, text, core.CONF)

@app.post("/api/say")
def say(b: dict = Body(...)): return core.process(b.get("sid", "x"), b.get("text", ""))

@app.post("/api/tts")
def tts(b: dict = Body(...)):
    try: return {"audio": core.tts(b.get("text", ""), b.get("lang", "hi-IN"))}
    except Exception as e: return {"error": str(e)}

@app.post("/api/reset")
def reset():
    import db; db.reset(); core.PENDING.clear(); return {"ok": True}

@app.post("/api/delete")
def delete(b: dict = Body(...)):
    import db; return {"ok": bool(db.delete_id(int(b.get("id", 0))))}

@app.post("/api/edit")
def edit(b: dict = Body(...)):
    import db
    f = {k: v for k, v in (b.get("f") or {}).items() if k in ("type", "party", "item", "qty", "unit", "total", "paid", "note") and v not in (None, "")}
    try:
        for k in ("qty", "total", "paid"):
            if k in f: f[k] = float(f[k])
        if b.get("id"): ok = db.replace_tx(int(b["id"]), f)
        else:
            f.setdefault("paid", f.get("total", 0)); ok = db.add_txn(f)
    except Exception as e: return {"ok": False, "error": str(e)}
    return {"ok": bool(ok)}

@app.get("/api/llmtest")
def llmtest():
    j = core.llm("gopalpur distributor ko 15 dozen jipper becha 357 rupaye")
    return {"engine": core.LAST["engine"], "error": core.LAST["err"], "result": j}

@app.get("/api/state")
def state(): return core.state()

@app.get("/api/health")
def health():
    import os; return {"sarvam": bool(os.getenv("SARVAM_API_KEY")), "llm": bool(os.getenv("ANTHROPIC_API_KEY"))}

app.mount("/", StaticFiles(directory="static", html=True), name="static")
