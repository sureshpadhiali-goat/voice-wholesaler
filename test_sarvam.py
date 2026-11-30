"""python test_sarvam.py clip.wav [hi-IN|od-IN|mr-IN|ta-IN|en-IN|unknown]  -> prints what Sarvam heard."""
import sys, core
a = open(sys.argv[1], "rb").read()
print(core.stt(a, sys.argv[1], "audio/wav" if sys.argv[1].endswith("wav") else "audio/webm", sys.argv[2] if len(sys.argv) > 2 else "unknown"))
