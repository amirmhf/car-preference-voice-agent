import os
from pathlib import Path
import httpx
from dotenv import load_dotenv
from google.genai import Client, types
from openai import OpenAI

load_dotenv()
for _proxy_var in ("ALL_PROXY", "all_proxy", "HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy"):
    os.environ.pop(_proxy_var, None)

API_KEY = os.getenv("GAPGPT_API_KEY", "").strip()
if not API_KEY or API_KEY == "your_gapgpt_api_key_here":
    raise SystemExit("خطا: لطفاً GAPGPT_API_KEY را در .env تنظیم کنید.")

OPENAI_BASE = os.getenv("GAPGPT_OPENAI_BASE_URL", "https://api.gapgpt.ir/v1")
GEMINI_BASE = os.getenv("GAPGPT_GEMINI_BASE_URL", "https://api.gapgpt.ir/")
LLM_MODEL = os.getenv("LLM_MODEL", "gemini-2.5-flash-lite")
TTS_MODEL = os.getenv("TTS_MODEL", "gemini-3.8-flash-tts")
TTS_VOICE = os.getenv("TTS_VOICE", "Kore")
STT_MODEL = os.getenv("STT_MODEL", "gapgpt/whisper-1")

print(f"1) Testing Gemini LLM ({LLM_MODEL}) JSON output...")
gc = Client(api_key=API_KEY, http_options=types.HttpOptions(base_url=GEMINI_BASE))
llm_resp = gc.models.generate_content(
    model=LLM_MODEL,
    contents='Return JSON {"status": "ok"}',
    config=types.GenerateContentConfig(response_mime_type="application/json"),
)
print(f"   [PASS {LLM_MODEL}] -> {llm_resp.text.strip()}")

print(f"\n2) Testing Gemini TTS ({TTS_MODEL} @ /v1/audio/speech)...")
oc = OpenAI(
    api_key=API_KEY,
    base_url=OPENAI_BASE,
    http_client=httpx.Client(trust_env=False, timeout=45.0),
)
tts_resp = oc.audio.speech.create(
    model=TTS_MODEL,
    voice=TTS_VOICE,
    input="سلام! من یک تماس آزمایشی برای بررسی خودروی مورد علاقه شما هستم.",
    response_format="wav",
)
audio_bytes = tts_resp.read()
ext = "wav" if audio_bytes[:4] == b"RIFF" else "mp3"
test_audio = Path(f"test_tts.{ext}")
test_audio.write_bytes(audio_bytes)
print(f"   [PASS {TTS_MODEL}] -> saved {test_audio} ({len(audio_bytes)} bytes, format={ext})")

print(f"\n3) Testing GapGPT Whisper STT ({STT_MODEL})...")
with open(test_audio, "rb") as f:
    stt_resp = oc.audio.transcriptions.create(model=STT_MODEL, file=f)
print(f"   [PASS {STT_MODEL}] -> transcript: {stt_resp.text}")
