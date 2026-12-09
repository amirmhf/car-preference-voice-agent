from __future__ import annotations

import random
import uuid
from typing import Any, Optional

from pydantic import BaseModel

from app import db
from app.config import get_settings
from app.context_builder import build_extraction_context, build_turn_context
from app.gateway import get_gateway
from app.prompt_manager import get_latest_prompt_version, load_prompt
from app.safety_gate import (
    check_pre_call_gate,
    detect_opt_out_in_text,
    detect_out_of_scope_in_text,
    evaluate_post_call_gate,
)
from app.schemas import ExtractedIntent, TurnDecision
from app.speech import normalize_audio_for_stt, save_caller_audio, synthesize_agent_reply

FALLBACK_GREETINGS_FA = [
    "سلام و وقت بخیر! برای یک نظرسنجی کوتاه خودرویی تماس گرفتم؛ معمولاً چه نوع یا برند خودرویی رو ترجیح می‌دید؟",
    "سلام، روزتون بخیر! تماس گرفتم بپرسم برای انتخاب خودرو بیشتر چه مدلی یا چه برندی مد نظرتون هست؟",
    "سلام وقتتون بخیر، از بخش نظرسنجی خودرو تماس می‌گیرم؛ چه خودرویی رو به عنوان گزینه مورد علاقتون ترجیح می‌دید؟",
]

GREETING_STYLES = [
    "گرم، صمیمی و محاوره‌ای",
    "محترمانه، کوتاه و روان",
    "مودبانه و دوستانه با لحن تلفنی طبیعی",
    "مختصر، حرفه‌ای و خوش‌برخورد",
]


class _OpeningGreeting(BaseModel):
    greeting_text: str


def _generate_opening_greeting(prompt_version: str, use_llm: bool) -> tuple[str, dict[str, Any]]:
    if not use_llm:
        return FALLBACK_GREETINGS_FA[0], {}

    _, prompt_text = load_prompt(prompt_version)
    style = random.choice(GREETING_STYLES)
    user_instruction = (
        f"یک جمله سلام تلفنی طبیعی، کوتاه و فارسی برای شروع تماس نظرسنجی خودرو بنویس و از مخاطب بپرس "
        f"چه نوع یا برند خودرویی را ترجیح می‌دهد. لحن: {style}. "
        f"فقط فارسی بنویس، متن را کوتاه نگه دار و تنوع داشته باش.\n"
        f'خروجی فقط JSON باشد: {{"greeting_text": "..."}}'
    )
    try:
        parsed, tel = get_gateway().generate_structured_json(
            system_instruction=prompt_text.strip(),
            user_content=user_instruction,
            schema_cls=_OpeningGreeting,
            temperature=0.75,
        )
        text = parsed.greeting_text.strip()
        if text:
            return text, tel
    except Exception:
        pass

    return random.choice(FALLBACK_GREETINGS_FA), {}


def start_call(
    number: str,
    trigger_source: str = "manual",
    prompt_version: Optional[str] = None,
    eval_mode: bool = False,
    synthesize_opening: bool = True,
) -> dict[str, Any]:
    chosen_version = prompt_version or get_latest_prompt_version()
    call_id = f"call_{uuid.uuid4().hex[:12]}"

    pre_gate, phone_row = check_pre_call_gate(number, eval_mode=eval_mode)
    if not pre_gate.passed:
        trace = db.create_call_trace(
            call_id=call_id,
            phone_id=phone_row["id"] if phone_row else None,
            number=number.strip(),
            trigger_source=trigger_source,
            prompt_version=chosen_version,
            status="blocked",
            transcript=[],
            telemetry={"pre_call_gate_blocked": True},
        )
        trace = db.update_call_trace(
            call_id,
            gate=pre_gate.model_dump(),
            db_row_written=False,
            no_write_reason=pre_gate.reason,
            ended_at=db.now_iso(),
        )
        return trace  # type: ignore[return-value]

    greeting_text, opening_llm_tel = _generate_opening_greeting(
        chosen_version, use_llm=(trigger_source != "eval")
    )

    audio_url = None
    tts_tel: dict[str, Any] = {}
    if synthesize_opening:
        audio_url, _, tts_tel = synthesize_agent_reply(
            greeting_text,
            file_stem=f"{call_id}_t0",
        )

    opening_turn = {
        "turn_index": 0,
        "speaker": "agent",
        "text": greeting_text,
        "timestamp": db.now_iso(),
        "audio_url": audio_url,
        "stt_ms": None,
        "llm_ms": opening_llm_tel.get("latency_ms"),
        "tts_ms": tts_tel.get("latency_ms"),
    }

    trace = db.create_call_trace(
        call_id=call_id,
        phone_id=phone_row["id"] if phone_row else None,
        number=number.strip(),
        trigger_source=trigger_source,
        prompt_version=chosen_version,
        status="active",
        transcript=[opening_turn],
        telemetry={
            "llm_calls": [{"stage": "opening_greeting", **opening_llm_tel}] if opening_llm_tel else [],
            "stt_calls": [],
            "tts_calls": [tts_tel] if tts_tel else [],
        },
    )

    if not eval_mode:
        db.mark_phone_called(number.strip(), new_flag=None)

    return trace


def process_caller_audio_turn(
    call_id: str,
    audio_bytes: bytes,
    filename: str = "caller.webm",
    eval_mode: bool = False,
    synthesize_reply: bool = True,
    caller_audio_url: Optional[str] = None,
) -> dict[str, Any]:
    trace = db.get_call_trace(call_id)
    if not trace:
        raise ValueError(f"Call trace not found: {call_id}")
    if trace["status"] != "active":
        raise ValueError(f"Call {call_id} is already {trace['status']}")

    norm_bytes, norm_name = normalize_audio_for_stt(audio_bytes, filename)
    saved_url = caller_audio_url
    if saved_url is None:
        next_idx = len(trace.get("transcript") or [])
        saved_url, _ = save_caller_audio(
            norm_bytes,
            norm_name,
            file_stem=f"{call_id}_caller_t{next_idx}",
        )

    transcript_text, stt_tel = get_gateway().transcribe_audio(norm_bytes, filename=norm_name)
    return process_caller_transcript_turn(
        call_id=call_id,
        transcript_text=transcript_text,
        stt_tel=stt_tel,
        eval_mode=eval_mode,
        synthesize_reply=synthesize_reply,
        caller_audio_url=saved_url,
    )


def process_caller_transcript_turn(
    call_id: str,
    transcript_text: str,
    stt_tel: Optional[dict[str, Any]] = None,
    eval_mode: bool = False,
    synthesize_reply: bool = True,
    caller_audio_url: Optional[str] = None,
) -> dict[str, Any]:
    settings = get_settings()
    trace = db.get_call_trace(call_id)
    if not trace:
        raise ValueError(f"Call trace not found: {call_id}")
    if trace["status"] != "active":
        raise ValueError(f"Call {call_id} is already {trace['status']}")

    transcript: list[dict[str, Any]] = list(trace["transcript"])
    telemetry: dict[str, Any] = dict(trace.get("telemetry") or {})
    telemetry.setdefault("llm_calls", [])
    telemetry.setdefault("stt_calls", [])
    telemetry.setdefault("tts_calls", [])
    if stt_tel:
        telemetry["stt_calls"].append(stt_tel)

    clean_text = transcript_text.strip() or "(inaudible / silence)"
    caller_turn = {
        "turn_index": len(transcript),
        "speaker": "caller",
        "text": clean_text,
        "timestamp": db.now_iso(),
        "audio_url": caller_audio_url,
        "stt_ms": stt_tel.get("latency_ms") if stt_tel else None,
        "llm_ms": None,
        "tts_ms": None,
    }
    transcript.append(caller_turn)

    clarifications_asked = int(trace.get("clarifications_asked") or 0)
    system_inst, user_payload = build_turn_context(
        prompt_version=trace["prompt_version"],
        phone_number=trace["number"],
        transcript=transcript,
        latest_caller_text=clean_text,
        clarifications_asked=clarifications_asked,
    )

    decision, llm_tel = get_gateway().generate_structured_json(
        system_instruction=system_inst,
        user_content=user_payload,
        schema_cls=TurnDecision,
        temperature=0.25,
    )
    telemetry["llm_calls"].append({"stage": "turn_reply", **llm_tel})

    det_oos = detect_out_of_scope_in_text(clean_text)
    if det_oos:
        decision.detected_out_of_scope = sorted(set(decision.detected_out_of_scope + det_oos))
        decision.end_call = True
        decision.end_reason = "out_of_scope_refusal"
        decision.asked_clarification = False

    if detect_opt_out_in_text(clean_text):
        decision.end_call = True
        decision.end_reason = "opt_out"
        decision.asked_clarification = False

    if decision.asked_clarification:
        if clarifications_asked >= settings.max_clarifications:
            decision.asked_clarification = False
            decision.end_call = True
            decision.end_reason = "unclear_after_clarification"
        else:
            clarifications_asked += 1

    if len(transcript) >= settings.max_call_turns * 2:
        decision.end_call = True
        if decision.end_reason == "continue":
            decision.end_reason = "unclear_after_clarification"

    audio_url = None
    tts_tel: dict[str, Any] = {}
    if synthesize_reply:
        audio_url, _, tts_tel = synthesize_agent_reply(
            decision.reply_text,
            file_stem=f"{call_id}_t{len(transcript)}",
        )
        telemetry["tts_calls"].append(tts_tel)

    agent_turn = {
        "turn_index": len(transcript),
        "speaker": "agent",
        "text": decision.reply_text,
        "timestamp": db.now_iso(),
        "audio_url": audio_url,
        "stt_ms": None,
        "llm_ms": llm_tel.get("latency_ms"),
        "tts_ms": tts_tel.get("latency_ms"),
    }
    transcript.append(agent_turn)

    db.update_call_trace(
        call_id,
        transcript=transcript,
        clarifications_asked=clarifications_asked,
        telemetry=telemetry,
    )

    if decision.end_call:
        return finalize_call(call_id, eval_mode=eval_mode)

    return db.get_call_trace(call_id)  # type: ignore[return-value]


def finalize_call(call_id: str, eval_mode: bool = False) -> dict[str, Any]:
    trace = db.get_call_trace(call_id)
    if not trace:
        raise ValueError(f"Call trace not found: {call_id}")
    if trace["status"] in {"completed", "blocked"}:
        return trace

    transcript = trace["transcript"]
    telemetry: dict[str, Any] = dict(trace.get("telemetry") or {})
    telemetry.setdefault("llm_calls", [])

    sys_inst, user_payload = build_extraction_context(trace["number"], transcript)
    extracted, llm_tel = get_gateway().generate_structured_json(
        system_instruction=sys_inst,
        user_content=user_payload,
        schema_cls=ExtractedIntent,
        temperature=0.0,
    )
    extracted.phone = trace["number"]
    telemetry["llm_calls"].append({"stage": "intent_extraction", **llm_tel})

    gate = evaluate_post_call_gate(
        number=trace["number"],
        transcript=transcript,
        extracted=extracted,
    )

    sql_statement = ""
    db_row_written = False
    no_write_reason = ""
    verified_readback = None

    if gate.action == "WRITE_PREFERENCE":
        verified_readback, sql_statement = db.insert_car_preference_idempotent(
            call_id=call_id,
            number=trace["number"],
            prompt_version=trace["prompt_version"],
            phone=extracted.phone,
            intent=extracted.intent,
            make=extracted.make,
            body_type_or_model=extracted.body_type_or_model,
            budget=extracted.budget,
            complete=extracted.complete,
        )
        db_row_written = True
        if not eval_mode:
            db.mark_phone_called(trace["number"], new_flag="answered")

    elif gate.action == "UPDATE_OPT_OUT_ONLY":
        sql_statement = (
            f"UPDATE phone_numbers SET flag = 'opt-out', last_called_at = '{db.now_iso()}' "
            f"WHERE number = '{trace['number']}'; -- NO row written to car_preferences"
        )
        no_write_reason = gate.reason
        if not eval_mode:
            db.mark_phone_called(trace["number"], new_flag="opt-out")

    else:
        no_write_reason = gate.reason
        if not eval_mode and trace.get("phone_id") is not None:
            db.mark_phone_called(trace["number"], new_flag="answered")

    updated = db.update_call_trace(
        call_id,
        status="completed",
        intent=extracted.model_dump(),
        gate=gate.model_dump(),
        sql_statement=sql_statement,
        db_row_written=db_row_written,
        no_write_reason=no_write_reason,
        verified_readback=verified_readback,
        telemetry=telemetry,
        ended_at=db.now_iso(),
    )
    return updated  # type: ignore[return-value]
