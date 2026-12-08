from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

if os.getenv("BYPASS_SYSTEM_PROXY", "true").lower() == "true":
    for _proxy_var in (
        "ALL_PROXY",
        "all_proxy",
        "HTTP_PROXY",
        "http_proxy",
        "HTTPS_PROXY",
        "https_proxy",
    ):
        os.environ.pop(_proxy_var, None)


@dataclass(frozen=True)
class Settings:
    gapgpt_api_key: str
    gapgpt_openai_base_url: str
    gapgpt_gemini_base_url: str
    gapgpt_tts_gemini_base_url: str

    llm_model: str
    llm_fallback_model: str
    stt_model: str
    stt_fallback_model: str
    tts_model: str
    tts_voice: str
    tts_fallback_model: str
    tts_fallback_voice: str

    db_path: Path
    audio_dir: Path
    eval_audio_dir: Path
    prompts_dir: Path

    timezone: str
    daily_job_hour: int
    daily_job_minute: int
    auto_run_daily_in_background: bool

    max_call_turns: int
    max_clarifications: int


def get_settings() -> Settings:
    db_path = Path(os.getenv("DB_PATH", "data/voice_agent.db"))
    audio_dir = Path(os.getenv("AUDIO_DIR", "data/audio"))
    eval_audio_dir = Path(os.getenv("EVAL_AUDIO_DIR", "eval_audio"))
    prompts_dir = Path(os.getenv("PROMPTS_DIR", "prompts"))

    db_path.parent.mkdir(parents=True, exist_ok=True)
    audio_dir.mkdir(parents=True, exist_ok=True)
    eval_audio_dir.mkdir(parents=True, exist_ok=True)
    prompts_dir.mkdir(parents=True, exist_ok=True)

    return Settings(
        gapgpt_api_key=os.getenv("GAPGPT_API_KEY", "").strip(),
        gapgpt_openai_base_url=os.getenv("GAPGPT_OPENAI_BASE_URL", "https://api.gapgpt.ir/v1").strip(),
        gapgpt_gemini_base_url=os.getenv("GAPGPT_GEMINI_BASE_URL", "https://api.gapgpt.ir/").strip(),
        gapgpt_tts_gemini_base_url=os.getenv("GAPGPT_TTS_GEMINI_BASE_URL", "https://api.gapgpt.ir/v1").strip(),
        llm_model=os.getenv("LLM_MODEL", "gemini-2.5-flash").strip(),
        llm_fallback_model=os.getenv("LLM_FALLBACK_MODEL", "gemini-2.5-pro").strip(),
        stt_model=os.getenv("STT_MODEL", "gapgpt/whisper-1").strip(),
        stt_fallback_model=os.getenv("STT_FALLBACK_MODEL", "whisper-1").strip(),
        tts_model=os.getenv("TTS_MODEL", "gemini-3.8-flash-tts").strip(),
        tts_voice=os.getenv("TTS_VOICE", "Charon").strip(),
        tts_fallback_model=os.getenv("TTS_FALLBACK_MODEL", "gpt-4o-mini-tts").strip(),
        tts_fallback_voice=os.getenv("TTS_FALLBACK_VOICE", "onyx").strip(),
        db_path=db_path,
        audio_dir=audio_dir,
        eval_audio_dir=eval_audio_dir,
        prompts_dir=prompts_dir,
        timezone=os.getenv("TIMEZONE", "Asia/Tehran").strip(),
        daily_job_hour=int(os.getenv("DAILY_JOB_HOUR", "9")),
        daily_job_minute=int(os.getenv("DAILY_JOB_MINUTE", "0")),
        auto_run_daily_in_background=os.getenv("AUTO_RUN_DAILY_IN_BACKGROUND", "true").lower() == "true",
        max_call_turns=int(os.getenv("MAX_CALL_TURNS", "6")),
        max_clarifications=int(os.getenv("MAX_CLARIFICATIONS", "1")),
    )
