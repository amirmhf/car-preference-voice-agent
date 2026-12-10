from __future__ import annotations

import os
from contextlib import asynccontextmanager
from typing import Any, Optional

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app import agent, db, eval_runner, prompt_manager, scheduler
from app.config import get_settings
from app.schemas import (
    FeedbackCorrectionCreate,
    PhoneNumberCreate,
    PhoneNumberFlagUpdate,
    PromptSaveRequest,
    StartCallRequest,
)


class TextTurnRequest(BaseModel):
    text: str


class RunEvalRequest(BaseModel):
    prompt_version: Optional[str] = None
    synthesize_agent_replies: bool = False


class RunDailyJobRequest(BaseModel):
    prompt_version: Optional[str] = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    scheduler.start_background_scheduler()
    try:
        yield
    finally:
        scheduler.stop_background_scheduler()


app = FastAPI(
    title="AI-Native Outbound Car-Preference Voice Agent",
    version="1.0.0",
    lifespan=lifespan,
)

settings = get_settings()
app.mount("/static", StaticFiles(directory="static"), name="static")
app.mount("/audio", StaticFiles(directory=str(settings.audio_dir)), name="audio")
app.mount("/eval-audio", StaticFiles(directory=str(settings.eval_audio_dir)), name="eval_audio")


@app.get("/")
def serve_dashboard() -> FileResponse:
    return FileResponse("static/index.html")


@app.get("/api/health")
def health_check() -> dict[str, Any]:
    s = get_settings()
    stt_mode = os.getenv("STT_MODE", "whisper").strip().lower()
    active_stt = (
        os.getenv("STT_GEMINI_MODEL", "gemini-2.5-flash").strip()
        if stt_mode == "gemini"
        else s.stt_model
    )
    return {
        "status": "ok",
        "timezone": s.timezone,
        "daily_schedule": f"{s.daily_job_hour:02d}:{s.daily_job_minute:02d}",
        "models": {
            "llm": s.llm_model,
            "llm_fallback": s.llm_fallback_model,
            "stt": active_stt,
            "stt_mode": stt_mode,
            "stt_fallback": s.stt_model,
            "tts": s.tts_model,
            "tts_fallback": s.tts_fallback_model,
        },
        "gapgpt_key_configured": bool(s.gapgpt_api_key),
        "active_prompt_version": prompt_manager.get_latest_prompt_version(),
    }


@app.get("/api/dashboard")
def get_dashboard_state() -> dict[str, Any]:
    versions = prompt_manager.list_prompt_versions()
    active_ver = versions[-1] if versions else "v1.0"
    _, active_text = prompt_manager.load_prompt(active_ver)
    return {
        "today": db.today_str(),
        "now": db.now_iso(),
        "phone_numbers": db.list_phone_numbers(),
        "car_preferences": db.list_car_preferences(limit=100),
        "call_traces": db.list_call_traces(limit=50),
        "scheduler_runs": db.list_scheduler_runs(limit=15),
        "prompts": {
            "versions": versions,
            "active_version": active_ver,
            "active_text": active_text,
            "changelog": prompt_manager.load_changelog(),
        },
        "eval_runs": db.list_eval_runs(limit=60),
        "feedback_corrections": db.list_feedback_corrections(limit=50),
    }


@app.post("/api/phones")
def create_phone(req: PhoneNumberCreate) -> dict[str, Any]:
    try:
        return db.add_phone_number(number=req.number, label=req.label, flag=req.flag)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Could not add phone number: {exc}")


@app.patch("/api/phones/{phone_id}")
def update_phone(phone_id: int, req: PhoneNumberFlagUpdate, clear_called_date: bool = True) -> dict[str, Any]:
    row = db.update_phone_flag(phone_id, req.flag, clear_called_date=clear_called_date)
    if not row:
        raise HTTPException(status_code=404, detail="Phone number not found")
    return row


@app.post("/api/scheduler/run")
def trigger_daily_job(req: Optional[RunDailyJobRequest] = None) -> dict[str, Any]:
    pv = req.prompt_version if req else None
    return scheduler.run_daily_job(trigger_type="manual", prompt_version=pv, synthesize_opening=True)


@app.post("/api/calls/start")
def start_call_endpoint(req: StartCallRequest) -> dict[str, Any]:
    return agent.start_call(
        number=req.number,
        trigger_source=req.trigger_source,
        prompt_version=req.prompt_version,
        eval_mode=False,
        synthesize_opening=True,
    )


@app.post("/api/calls/{call_id}/audio-turn")
async def upload_audio_turn(call_id: str, audio: UploadFile = File(...)) -> dict[str, Any]:
    audio_bytes = await audio.read()
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="Empty audio upload")
    try:
        return agent.process_caller_audio_turn(
            call_id=call_id,
            audio_bytes=audio_bytes,
            filename=audio.filename or "caller.webm",
            eval_mode=False,
            synthesize_reply=True,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Audio turn processing failed: {exc}")


@app.post("/api/calls/{call_id}/text-turn")
def send_text_turn(call_id: str, req: TextTurnRequest) -> dict[str, Any]:
    try:
        return agent.process_caller_transcript_turn(
            call_id=call_id,
            transcript_text=req.text,
            eval_mode=False,
            synthesize_reply=True,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Text turn processing failed: {exc}")


@app.post("/api/calls/{call_id}/end")
def end_call_endpoint(call_id: str) -> dict[str, Any]:
    try:
        return agent.finalize_call(call_id, eval_mode=False)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.get("/api/calls/{call_id}")
def get_call_detail(call_id: str) -> dict[str, Any]:
    trace = db.get_call_trace(call_id)
    if not trace:
        raise HTTPException(status_code=404, detail="Call not found")
    return trace


@app.get("/api/prompts/{version}")
def get_prompt_content(version: str) -> dict[str, Any]:
    try:
        ver, content = prompt_manager.load_prompt(version)
        return {"version": ver, "content": content}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.post("/api/prompts")
def save_prompt_and_eval(req: PromptSaveRequest) -> dict[str, Any]:
    entry = prompt_manager.save_prompt_version(
        version=req.version,
        content=req.content,
        notes=req.notes,
        eval_results=None,
    )
    eval_report = None
    if req.run_evals:
        eval_report = eval_runner.run_eval_suite(
            prompt_version=req.version,
            synthesize_agent_replies=False,
        )
        entry = eval_report["changelog_entry"]
    return {"changelog_entry": entry, "eval_report": eval_report}


@app.post("/api/evals/run")
def run_eval_endpoint(req: Optional[RunEvalRequest] = None) -> dict[str, Any]:
    pv = req.prompt_version if req else None
    synth = req.synthesize_agent_replies if req else False
    return eval_runner.run_eval_suite(prompt_version=pv, synthesize_agent_replies=synth)


@app.get("/api/evals/export/{run_group_id}", response_class=PlainTextResponse)
def export_eval_markdown(run_group_id: str) -> str:
    return eval_runner.format_eval_run_markdown(run_group_id)


@app.post("/api/feedback")
def submit_feedback(req: FeedbackCorrectionCreate) -> dict[str, Any]:
    trace = db.get_call_trace(req.call_id)
    if not trace:
        raise HTTPException(status_code=404, detail="Call trace not found")
    if trace["status"] == "blocked":
        raise HTTPException(status_code=400, detail="Blocked pre-call traces cannot be annotated.")
    if not req.corrected_value.strip():
        raise HTTPException(status_code=400, detail="Corrected value cannot be empty.")
    return db.add_feedback_correction(
        call_id=req.call_id,
        prompt_version=req.prompt_version or trace["prompt_version"],
        field_name=req.field_name,
        original_value=req.original_value,
        corrected_value=req.corrected_value.strip(),
        notes=req.notes.strip(),
    )
