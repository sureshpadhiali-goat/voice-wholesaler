# Voice Wholesaler
Setup: `pip install -r requirements.txt`; copy `.env.example` to `.env` values into your shell (SARVAM_API_KEY, optional ANTHROPIC_API_KEY, UPI_ID).
Run: `uvicorn server:app --host 0.0.0.0 --port 8000`  → open http://localhost:8000
Mic on a phone needs HTTPS: deploy (Render/Railway) or `cloudflared tunnel --url http://localhost:8000`.
Check Sarvam: `python test_sarvam.py clip.wav hi-IN`
Pipeline: browser record (noise suppression) → /api/voice → Sarvam STT → Claude JSON extraction (fallback: rules in nlu.py) → clarification loop → SQLite ledger (db.py) → spoken reply.
