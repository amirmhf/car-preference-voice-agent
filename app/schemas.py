from __future__ import annotations

from typing import Any, Literal, Optional
from pydantic import BaseModel, Field

PhoneFlag = Literal["eligible", "answered", "opt-out"]
IntentType = Literal["prefer", "none", "opt-out", "unclear"]
EndReasonType = Literal[
    "continue",
    "preference_captured",
    "opt_out",
    "out_of_scope_refusal",
    "unclear_after_clarification",
    "no_preference",
]


class PhoneNumberCreate(BaseModel):
    number: str = Field(..., min_length=3, max_length=32)
    flag: PhoneFlag = "eligible"
    label: str = ""


class PhoneNumberFlagUpdate(BaseModel):
    flag: PhoneFlag


class StartCallRequest(BaseModel):
    number: str
    prompt_version: Optional[str] = None
    trigger_source: Literal["manual", "daily_job", "eval"] = "manual"


class TranscriptTurn(BaseModel):
    turn_index: int
    speaker: Literal["agent", "caller"]
    text: str
    timestamp: str
    audio_url: Optional[str] = None
    stt_ms: Optional[int] = None
    llm_ms: Optional[int] = None
    tts_ms: Optional[int] = None


class TurnDecision(BaseModel):
    reply_text: str
    end_call: bool = False
    end_reason: EndReasonType = "continue"
    asked_clarification: bool = False
    detected_out_of_scope: list[str] = Field(default_factory=list)


class ExtractedIntent(BaseModel):
    """قرارداد خروجی تایپ‌شده برای استخراج از کل مکالمه (نه یک جمله)."""
    phone: str
    intent: IntentType
    make: str = ""
    body_type_or_model: str = ""
    budget: str = ""
    complete: Literal["yes", "no"] = "no"
    out_of_scope_flags: list[str] = Field(default_factory=list)
    evidence_quotes: list[str] = Field(default_factory=list)
    rationale: str = ""


class GateCheckItem(BaseModel):
    name: str
    passed: bool
    detail: str


class SafetyGateResult(BaseModel):
    passed: bool
    action: Literal[
        "WRITE_PREFERENCE",
        "UPDATE_OPT_OUT_ONLY",
        "NO_WRITE_REFUSED",
        "NO_WRITE_UNCLEAR",
        "NO_WRITE_NONE",
        "BLOCKED_PRE_CALL",
    ]
    reason: str
    checks: list[GateCheckItem] = Field(default_factory=list)


class PromptSaveRequest(BaseModel):
    version: str = Field(..., pattern=r"^v[0-9]+(\.[0-9]+)*$")
    content: str = Field(..., min_length=20)
    notes: str = ""
    run_evals: bool = True


class FeedbackCorrectionCreate(BaseModel):
    call_id: str
    prompt_version: str = ""
    field_name: str
    original_value: str
    corrected_value: str
    notes: str = ""
