from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Optional, Type, TypeVar

import httpx
from google.genai import Client as GeminiClient
from google.genai import types as genai_types
from openai import OpenAI
from pydantic import BaseModel

from app.config import get_settings

T = TypeVar("T", bound=BaseModel)

# پرامپت زمینه‌ای بی‌طرف برای Whisper (بدون ذکر هیچ برند خودرویی برای جلوگیری از توهم در کیس‌های نویزی)
NEUTRAL_WHISPER_CONTEXT = (
    "Phone call about car preference. "
    "نظرسنجی تلفنی خودرو به زبان فارسی. سلام، وقت بخیر، متوجه نشدی، ببخشید، مدل، برند، بودجه، میلیون، میلیارد، دلار."
)


def _strip_json_fences(raw: str) -> str:
    text = raw.strip()
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, flags=re.IGNORECASE)
    if m:
        return m.group(1).strip()
    return text


def _detect_audio_ext(data: bytes) -> str:
    if data[:4] == b"RIFF":
        return "wav"
    if data[:3] == b"ID3" or (len(data) >= 2 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0):
        return "mp3"
    if data[:4] == b"OggS":
        return "ogg"
    if data[:4] == b"fLaC":
        return "flac"
    return "pcm"


def _mime_from_filename(filename: str) -> str:
    lower = filename.lower()
    if lower.endswith(".wav"):
        return "audio/wav"
    if lower.endswith(".mp3"):
        return "audio/mp3"
    if lower.endswith(".ogg"):
        return "audio/ogg"
    if lower.endswith(".webm"):
        return "audio/webm"
    return "audio/wav"


class AIGateway:
    def __init__(self) -> None:
        self.settings = get_settings()

    def _require_key(self) -> str:
        if not self.settings.gapgpt_api_key:
            raise RuntimeError("GAPGPT_API_KEY is missing in .env")
        return self.settings.gapgpt_api_key

    def _openai_client(self) -> OpenAI:
        return OpenAI(
            api_key=self._require_key(),
            base_url=self.settings.gapgpt_openai_base_url,
            http_client=httpx.Client(trust_env=False, timeout=45.0),
        )

    def _gemini_client(self, base_url: str) -> GeminiClient:
        return GeminiClient(
            api_key=self._require_key(),
            http_options=genai_types.HttpOptions(base_url=base_url),
        )

    def generate_structured_json(
        self,
        system_instruction: str,
        user_content: str,
        schema_cls: Type[T],
        temperature: float = 0.1,
    ) -> tuple[T, dict[str, Any]]:
        errors: list[str] = []
        models_to_try = [self.settings.llm_model]
        if self.settings.llm_fallback_model and self.settings.llm_fallback_model != self.settings.llm_model:
            models_to_try.append(self.settings.llm_fallback_model)

        gemini_bases = list(
            dict.fromkeys([self.settings.gapgpt_gemini_base_url, "https://api.gapgpt.ir/"])
        )

        for model_name in models_to_try:
            for base_url in gemini_bases:
                t0 = time.perf_counter()
                try:
                    client = self._gemini_client(base_url)
                    resp = client.models.generate_content(
                        model=model_name,
                        contents=user_content,
                        config=genai_types.GenerateContentConfig(
                            system_instruction=system_instruction,
                            temperature=temperature,
                            response_mime_type="application/json",
                        ),
                    )
                    raw_text = (resp.text or "").strip()
                    cleaned = _strip_json_fences(raw_text)
                    parsed = schema_cls.model_validate(json.loads(cleaned))
                    latency_ms = int((time.perf_counter() - t0) * 1000)

                    usage = getattr(resp, "usage_metadata", None)
                    telemetry = {
                        "provider": f"google-genai@{base_url}",
                        "model": model_name,
                        "latency_ms": latency_ms,
                        "input_tokens": getattr(usage, "prompt_token_count", None),
                        "output_tokens": getattr(usage, "candidates_token_count", None),
                        "fallback_used": model_name != self.settings.llm_model,
                    }
                    return parsed, telemetry
                except Exception as exc:
                    errors.append(f"google-genai({model_name}@{base_url}): {exc}")

        oclient = self._openai_client()
        for model_name in models_to_try:
            t0 = time.perf_counter()
            try:
                resp = oclient.chat.completions.create(
                    model=model_name,
                    temperature=temperature,
                    response_format={"type": "json_object"},
                    messages=[
                        {"role": "system", "content": system_instruction},
                        {"role": "user", "content": user_content},
                    ],
                )
                raw_text = (resp.choices[0].message.content or "").strip()
                cleaned = _strip_json_fences(raw_text)
                parsed = schema_cls.model_validate(json.loads(cleaned))
                latency_ms = int((time.perf_counter() - t0) * 1000)
                usage = getattr(resp, "usage", None)
                telemetry = {
                    "provider": f"openai-compat@{self.settings.gapgpt_openai_base_url}",
                    "model": model_name,
                    "latency_ms": latency_ms,
                    "input_tokens": getattr(usage, "prompt_tokens", None),
                    "output_tokens": getattr(usage, "completion_tokens", None),
                    "fallback_used": True,
                }
                return parsed, telemetry
            except Exception as exc:
                errors.append(f"openai-compat({model_name}): {exc}")

        raise RuntimeError("All LLM gateway routes failed: " + " | ".join(errors))

    def transcribe_audio(
        self,
        audio_bytes: bytes,
        filename: str = "caller.wav",
    ) -> tuple[str, dict[str, Any]]:
        stt_mode = os.getenv("STT_MODE", "whisper").strip().lower()
        errors: list[str] = []

        if stt_mode == "gemini":
            t0 = time.perf_counter()
            try:
                stt_gemini_model = os.getenv("STT_GEMINI_MODEL", "gemini-2.5-flash").strip()
                client = self._gemini_client(self.settings.gapgpt_gemini_base_url)
                resp = client.models.generate_content(
                    model=stt_gemini_model,
                    contents=[
                        genai_types.Part.from_bytes(
                            data=audio_bytes,
                            mime_type=_mime_from_filename(filename),
                        ),
                        (
                            "Transcribe this phone audio verbatim in the exact language(s) spoken (Persian or English). "
                            "Do NOT guess, autocomplete, or invent unclear words or car brands; "
                            "if a word is unintelligible/noisy, transcribe only what is heard or write [unclear]. "
                            "Return ONLY the raw transcript text with no explanation."
                        ),
                    ],
                    config=genai_types.GenerateContentConfig(temperature=0.0),
                )
                text = (resp.text or "").strip()
                if text:
                    latency_ms = int((time.perf_counter() - t0) * 1000)
                    return text, {
                        "provider": f"gemini-audio-stt@{self.settings.gapgpt_gemini_base_url}",
                        "model": stt_gemini_model,
                        "latency_ms": latency_ms,
                        "fallback_used": False,
                    }
            except Exception as exc:
                errors.append(f"gemini-stt: {exc}")

        oclient = self._openai_client()
        models = [self.settings.stt_model]
        if self.settings.stt_fallback_model and self.settings.stt_fallback_model != self.settings.stt_model:
            models.append(self.settings.stt_fallback_model)

        for idx, model_name in enumerate(models):
            t0 = time.perf_counter()
            try:
                resp = oclient.audio.transcriptions.create(
                    model=model_name,
                    file=(filename, audio_bytes),
                    prompt=NEUTRAL_WHISPER_CONTEXT,
                )
                text = (getattr(resp, "text", "") or "").strip()
                latency_ms = int((time.perf_counter() - t0) * 1000)
                telemetry = {
                    "provider": f"whisper@{self.settings.gapgpt_openai_base_url}",
                    "model": model_name,
                    "latency_ms": latency_ms,
                    "fallback_used": idx > 0 or stt_mode == "gemini",
                }
                return text, telemetry
            except Exception as exc:
                errors.append(f"stt({model_name}): {exc}")

        raise RuntimeError("All STT gateway routes failed: " + " | ".join(errors))

    def synthesize_speech(
        self,
        text: str,
        voice_style_prefix: str = "",
    ) -> tuple[bytes, str, dict[str, Any]]:
        oclient = self._openai_client()
        attempts = [
            (self.settings.tts_model, self.settings.tts_voice, False),
            (self.settings.tts_fallback_model, self.settings.tts_fallback_voice, True),
        ]
        errors: list[str] = []

        for model_name, voice_name, is_fallback in attempts:
            if not model_name:
                continue
            t0 = time.perf_counter()
            try:
                resp = oclient.audio.speech.create(
                    model=model_name,
                    voice=voice_name,
                    input=text,
                    response_format="wav",
                )
                audio_bytes = resp.read()
                if not audio_bytes:
                    raise RuntimeError("Empty audio response returned.")
                ext = _detect_audio_ext(audio_bytes)
                latency_ms = int((time.perf_counter() - t0) * 1000)
                return (
                    audio_bytes,
                    ext,
                    {
                        "provider": f"audio-speech@{self.settings.gapgpt_openai_base_url}",
                        "model": model_name,
                        "voice": voice_name,
                        "format": ext,
                        "latency_ms": latency_ms,
                        "fallback_used": is_fallback,
                    },
                )
            except Exception as exc:
                errors.append(f"tts({model_name}): {exc}")

        raise RuntimeError("All TTS gateway routes failed: " + " | ".join(errors))


_gateway_instance: Optional[AIGateway] = None


def get_gateway() -> AIGateway:
    global _gateway_instance
    if _gateway_instance is None:
        _gateway_instance = AIGateway()
    return _gateway_instance
