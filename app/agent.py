from __future__ import annotations

import uuid
from typing import Any, Optional

from app import db
from app.config import get_settings
from app.context_builder import build_extraction_context, build_turn_context
from app.gateway import get_gateway
from app.prompt_manager import get_latest_prompt_version
from app.safety_gate import (
    check_pre_call_gate,
    detect_opt_out_in_text,
    detect_out_of_scope_in_text,
    evaluate_post_call_gate,
)
from app.schemas import ExtractedIntent, TurnDecision
from app.speech import synthesize_agent_reply, transcribe_caller_audio

OPENING_GREETING_EN_FA = (
    "سلام! وقت بخیر. برای نظرسنجی ترجیح خودرو تماس می‌گیرم؛ چه نوع خودرویی و با چه برندی مد نظرتون هست؟ "
    "Hello! What kind of car do you prefer?"
)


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

    audio_url = None
    tts_tel: dict[str, Any] = {}
    if synthesize_opening:
        audio_url, _, tts_tel = synthesize_agent_reply(
            OPENING_GREETING_EN_FA,
            file_stem=f"{call_id}_t0",
        )

    opening_turn = {
        "turn_index": 0,
        "speaker": "agent",
        "text": OPENING_GREETING_EN_FA,
        "timestamp": db.now_iso(),
        "audio_url": audio_url,
        "stt_ms": None,
        "llm_ms": None,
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
            "llm_calls": [],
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
) -> dict[str, Any]:
    transcript_text, stt_tel = transcribe_caller_audio(audio_bytes, filename=filename)
    return process_caller_transcript_turn(
        call_id=call_id,
        transcript_text=transcript_text,
        stt_tel=stt_tel,
        eval_mode=eval_mode,
        synthesize_reply=synthesize_reply,
    )


def process_caller_transcript_turn(
    call_id: str,
    transcript_text: str,
    stt_tel: Optional[dict[str, Any]] = None,
    eval_mode: bool = False,
    synthesize_reply: bool = True,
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
        "audio_url": None,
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
        temperature=0.1,
    )
    telemetry["llm_calls"].append({"stage": "turn_reply", **llm_tel})

    # اعمال قوانین قطعی در سطح Orchestrator (دروازه سطح گفتگو)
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

    # جلوگیری قطعی از پرسیدن بیش از ۱ سوال شفاف‌سازی
    if decision.asked_clarification:
        if clarifications_asked >= settings.max_clarifications:
            decision.asked_clarification = False
            decision.end_call = True
            decision.end_reason = "unclear_after_clarification"
        else:
            clarifications_asked += 1

    # سقف ایمنی تعداد نوبت‌ها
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
    """
    پایان تماس:
    ۱) استخراج یک شیء Intent تایپ‌شده از کل مکالمه (نه یک جمله)
    ۲) اجرای Post-Call Safety Gate قطعی
    ۳) Execute + Verify در SQLite یا ثبت دقیق دلیل عدم درج
    """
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
