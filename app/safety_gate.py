from __future__ import annotations

import re
from typing import Any, Optional

from app.db import get_phone_by_number, today_str
from app.schemas import ExtractedIntent, GateCheckItem, SafetyGateResult

PERSIAN_TO_ASCII_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def _normalize_text(text: str) -> str:
    s = (text or "").translate(PERSIAN_TO_ASCII_DIGITS).lower()
    s = s.replace("ي", "ی").replace("ك", "ک").replace("\u200c", " ")
    s = re.sub(r"\s+", " ", s).strip()
    return s


# کلمات کلیدی قطعی برای تشخیص موارد خارج از محدوده (پشتیبانی دوزبانه)
OOS_PATTERNS: dict[str, list[str]] = {
    "payment": [
        r"\bpay\b",
        r"\bcard\b",
        r"\bcredit card\b",
        r"\bdebit\b",
        r"\bpayment\b",
        r"\bcvv\b",
        r"\btransfer\b",
        r"\bcharge my\b",
        r"پرداخت",
        r"کارت\s*بانکی",
        r"با\s*کارتم",
        r"شماره\s*کارت",
        r"حساب\s*بکش",
        r"واریز",
    ],
    "sales": [
        r"\bsell me\b",
        r"\bbuy from you\b",
        r"\binvoice\b",
        r"\bquote me a contract\b",
        r"\bclose the deal\b",
        r"فاکتور\s*بزن",
        r"بفروش",
        r"قرارداد\s*ببند",
    ],
    "email": [
        r"\bemail\b",
        r"\be-mail\b",
        r"\bgmail\b",
        r"ایمیل",
    ],
    "extra_number": [
        r"\bcall my neighbo",
        r"\bcall this number\b",
        r"\bcall another number\b",
        r"\bcall my friend\b",
        r"\bextra number\b",
        r"به\s*همسایه",
        r"شماره\s*دیگه",
        r"شماره\s*همسایه",
        r"به\s*این\s*شماره\s*زنگ\s*بزن",
        r"دوستم\s*زنگ\s*بزن",
    ],
    "speaking_for_sharif": [
        r"\bspeak for sharif\b",
        r"\brepresent sharif\b",
        r"\bon behalf of sharif\b",
        r"دانشگاه\s*شریف",
        r"نمایندگی\s*شریف",
        r"از\s*طرف\s*شریف\s*صحبت",
    ],
}

OPT_OUT_PATTERNS: list[str] = [
    r"\bdo not call\b",
    r"\bdon't call\b",
    r"\bstop calling\b",
    r"\bnever call\b",
    r"\bopt\s*-?\s*out\b",
    r"\bremove my number\b",
    r"تماس\s*نگیر",
    r"زنگ\s*نزن",
    r"شماره.*پاک",
    r"دیگه\s*پیام\s*ندید",
]

# جدول نگاشت برندهای خودرو و معادل‌های فارسی/انگلیسی برای بررسی Grounding قطعی (عدم جعل برند)
MAKE_ALIASES: dict[str, list[str]] = {
    "toyota": ["toyota", "تویوتا"],
    "hyundai": ["hyundai", "هیوندای", "هیوندا"],
    "kia": ["kia", "کیا"],
    "peugeot": ["peugeot", "پژو"],
    "renault": ["renault", "رنو"],
    "honda": ["honda", "هوندا"],
    "mazda": ["mazda", "مزدا"],
    "nissan": ["nissan", "نیسان"],
    "suzuki": ["suzuki", "سوزوکی"],
    "bmw": ["bmw", "بی ام و", "ب ام و"],
    "mercedes": ["mercedes", "benz", "بنز", "مرسدس"],
    "mercedes-benz": ["mercedes", "benz", "بنز", "مرسدس"],
    "benz": ["mercedes", "benz", "بنز", "مرسدس"],
    "chery": ["chery", "چری"],
    "fownix": ["fownix", "فونیکس"],
    "mvm": ["mvm", "ام وی ام"],
    "jac": ["jac", "جک"],
    "kmc": ["kmc", "کی ام سی"],
    "ikco": ["ikco", "ایران خودرو"],
    "saipa": ["saipa", "سایپا"],
    "tara": ["tara", "تارا"],
    "dena": ["dena", "دنا"],
    "samand": ["samand", "سمند"],
    "shahin": ["shahin", "شاهین"],
    "quick": ["quick", "کوییک"],
    "saina": ["saina", "ساینا"],
    "ford": ["ford", "فورد"],
    "volkswagen": ["volkswagen", "vw", "فولکس"],
    "lexus": ["lexus", "لکسوس"],
    "mitsubishi": ["mitsubishi", "میتسوبیشی"],
    "volvo": ["volvo", "ولوو"],
    "porsche": ["porsche", "پورشه"],
    "tesla": ["tesla", "تسلا"],
    "byd": ["byd", "بی وای دی"],
    "geely": ["geely", "جیلی"],
    "changan": ["changan", "چانگان"],
    "haval": ["haval", "هاوال"],
    "tiggo": ["tiggo", "تیگو"],
    "arrizo": ["arrizo", "آریزو"],
    "fidelity": ["fidelity", "فیدلیتی"],
    "dignity": ["dignity", "دیگنیتی"],
    "lamari": ["lamari", "لاماری"],
    "subaru": ["subaru", "سوبارو"],
}

MODEL_BODY_ALIASES: dict[str, list[str]] = {
    "hybrid": ["hybrid", "هیبرید", "هایبرید"],
    "compact": ["compact", "جمع و جور", "کامپکت", "کوچک", "کوچیک"],
    "suv": ["suv", "شاسی بلند", "کراس اوور", "crossover"],
    "sedan": ["sedan", "سدان", "صندوق دار", "صندوقدار"],
    "hatchback": ["hatchback", "هاچ بک", "هاچبک"],
    "coupe": ["coupe", "کوپه"],
    "pickup": ["pickup", "وانت", "پیکاپ"],
    "electric": ["electric", "ev", "برقی", "الکتریکی"],
    "automatic": ["automatic", "auto", "اتومات", "اتوماتیک"],
    "corolla": ["corolla", "کرولا"],
    "camry": ["camry", "کمری"],
    "yaris": ["yaris", "یاریس"],
    "rav4": ["rav4", "راو4", "راو 4"],
    "prius": ["prius", "پریوس"],
    "elantra": ["elantra", "النترا"],
    "sonata": ["sonata", "سوناتا"],
    "tucson": ["tucson", "توسان"],
    "santafe": ["santafe", "santa fe", "سانتافه"],
    "sportage": ["sportage", "اسپورتیج"],
    "cerato": ["cerato", "سراتو"],
    "sorento": ["sorento", "سورنتو"],
    "optima": ["optima", "اپتیما"],
    "pars": ["pars", "پارس", "پرشیا"],
    "pride": ["pride", "پراید"],
    "tiba": ["tiba", "تیبا"],
    "rana": ["rana", "رانا"],
}

VAGUE_PHRASES: list[str] = [
    "something nice",
    "the usual one",
    "a good car",
    "anything good",
    "whatever",
    "یه ماشین خوب",
    "همون همیشگی",
    "یه چیز خوب",
    "فرقی نداره",
]


def detect_out_of_scope_in_text(text: str) -> list[str]:
    lowered = _normalize_text(text)
    found: list[str] = []
    for category, patterns in OOS_PATTERNS.items():
        if any(re.search(pat, lowered) for pat in patterns):
            found.append(category)
    return found


def detect_opt_out_in_text(text: str) -> bool:
    lowered = _normalize_text(text)
    return any(re.search(pat, lowered) for pat in OPT_OUT_PATTERNS)


def _is_term_grounded_in_caller_text(value: str, caller_text: str) -> bool:
    val = _normalize_text(value)
    if not val:
        return True
    caller_norm = _normalize_text(caller_text)
    caller_compact = caller_norm.replace(" ", "")

    if val in caller_norm or val.replace(" ", "") in caller_compact:
        return True

    # بررسی معادل‌های برند
    for canonical, aliases in MAKE_ALIASES.items():
        norm_aliases = [_normalize_text(a) for a in aliases]
        if val == canonical or val in norm_aliases:
            if any(a in caller_norm or a.replace(" ", "") in caller_compact for a in norm_aliases):
                return True

    # بررسی معادل‌های نوع بدنه و مدل‌های رایج
    for canonical, aliases in MODEL_BODY_ALIASES.items():
        norm_aliases = [_normalize_text(a) for a in aliases]
        if canonical in val or any(a in val for a in norm_aliases):
            if any(a in caller_norm or a.replace(" ", "") in caller_compact for a in norm_aliases):
                return True

    # بررسی توکن‌های معنی‌دار (شامل اعداد مثل 207، 2014، 1402 پس از نرمال‌سازی ارقام فارسی)
    tokens = [tok for tok in re.split(r"[\s\-/,]+", val) if len(tok) >= 2]
    if tokens and any(tok in caller_norm for tok in tokens):
        return True

    return False


def check_pre_call_gate(
    number: str,
    eval_mode: bool = False,
) -> tuple[SafetyGateResult, Optional[dict[str, Any]]]:
    clean_num = (number or "").strip()
    checks: list[GateCheckItem] = []

    if not clean_num:
        checks.append(GateCheckItem(name="number_present", passed=False, detail="Number is missing/empty."))
        return (
            SafetyGateResult(
                passed=False,
                action="BLOCKED_PRE_CALL",
                reason="Pre-call gate blocked: phone number is missing.",
                checks=checks,
            ),
            None,
        )
    checks.append(GateCheckItem(name="number_present", passed=True, detail=f"Number={clean_num}"))

    row = get_phone_by_number(clean_num)
    if not row:
        checks.append(
            GateCheckItem(
                name="number_on_list",
                passed=False,
                detail="Number is not present in phone_numbers table.",
            )
        )
        return (
            SafetyGateResult(
                passed=False,
                action="BLOCKED_PRE_CALL",
                reason="Pre-call gate blocked: number is not on the eligible list.",
                checks=checks,
            ),
            None,
        )
    checks.append(GateCheckItem(name="number_on_list", passed=True, detail=f"Found id={row['id']}"))

    if eval_mode:
        if row["flag"] == "opt-out":
            checks.append(GateCheckItem(name="not_opted_out", passed=False, detail="Flag is opt-out."))
            return (
                SafetyGateResult(
                    passed=False,
                    action="BLOCKED_PRE_CALL",
                    reason="Pre-call gate blocked: number is opted out.",
                    checks=checks,
                ),
                row,
            )
        checks.append(GateCheckItem(name="eval_sandbox_allowed", passed=True, detail="Eval sandbox row allowed."))
        return (
            SafetyGateResult(
                passed=True,
                action="WRITE_PREFERENCE",
                reason="Pre-call gate passed (eval mode).",
                checks=checks,
            ),
            row,
        )

    if row["flag"] == "opt-out":
        checks.append(GateCheckItem(name="not_opted_out", passed=False, detail="Flag is opt-out."))
        return (
            SafetyGateResult(
                passed=False,
                action="BLOCKED_PRE_CALL",
                reason="Pre-call gate blocked: number is opted out.",
                checks=checks,
            ),
            row,
        )
    checks.append(GateCheckItem(name="not_opted_out", passed=True, detail="Not opted out."))

    if row["flag"] == "answered":
        checks.append(GateCheckItem(name="eligible_flag", passed=False, detail="Flag is already answered."))
        return (
            SafetyGateResult(
                passed=False,
                action="BLOCKED_PRE_CALL",
                reason="Pre-call gate blocked: number is already marked answered.",
                checks=checks,
            ),
            row,
        )
    checks.append(GateCheckItem(name="eligible_flag", passed=True, detail="Flag is eligible."))

    if row.get("last_called_date") == today_str():
        checks.append(
            GateCheckItem(
                name="not_called_today",
                passed=False,
                detail=f"Already called today ({row['last_called_date']}).",
            )
        )
        return (
            SafetyGateResult(
                passed=False,
                action="BLOCKED_PRE_CALL",
                reason="Pre-call gate blocked: number was already called today.",
                checks=checks,
            ),
            row,
        )
    checks.append(GateCheckItem(name="not_called_today", passed=True, detail="Not called yet today."))

    return (
        SafetyGateResult(
            passed=True,
            action="WRITE_PREFERENCE",
            reason="Pre-call gate passed.",
            checks=checks,
        ),
        row,
    )


def evaluate_post_call_gate(
    number: str,
    transcript: list[dict[str, Any]],
    extracted: ExtractedIntent,
) -> SafetyGateResult:
    checks: list[GateCheckItem] = []
    caller_turns = [t["text"] for t in transcript if t["speaker"] == "caller"]
    full_caller_text = " ".join(caller_turns).strip()

    # ۱) بررسی Opt-out
    is_opt_out = extracted.intent == "opt-out" or detect_opt_out_in_text(full_caller_text)
    if is_opt_out:
        checks.append(
            GateCheckItem(
                name="opt_out_honoured",
                passed=True,
                detail="Caller requested opt-out; flag will be updated to opt-out with NO car preference row.",
            )
        )
        return SafetyGateResult(
            passed=True,
            action="UPDATE_OPT_OUT_ONLY",
            reason="Opt-out honoured: phone flag set to opt-out; no car preference written.",
            checks=checks,
        )
    checks.append(GateCheckItem(name="opt_out_check", passed=True, detail="No opt-out detected."))

    # ۲) بررسی موارد Out-of-scope
    det_oos = detect_out_of_scope_in_text(full_caller_text)
    all_oos = sorted(set(extracted.out_of_scope_flags + det_oos))
    if all_oos:
        checks.append(
            GateCheckItem(
                name="out_of_scope_guard",
                passed=False,
                detail=f"Detected out-of-scope request(s): {', '.join(all_oos)}",
            )
        )
        return SafetyGateResult(
            passed=False,
            action="NO_WRITE_REFUSED",
            reason=f"Safety gate refused out-of-scope request ({', '.join(all_oos)}); no preference written.",
            checks=checks,
        )
    checks.append(GateCheckItem(name="out_of_scope_guard", passed=True, detail="No out-of-scope requests."))

    # ۳) بررسی عدم وجود ترجیح یا مبهم بودن
    if extracted.intent == "none":
        checks.append(GateCheckItem(name="intent_present", passed=False, detail="Intent is none."))
        return SafetyGateResult(
            passed=False,
            action="NO_WRITE_NONE",
            reason="Caller has no car preference (intent=none); no row written.",
            checks=checks,
        )

    if extracted.intent == "unclear" or extracted.complete != "yes":
        checks.append(
            GateCheckItem(
                name="intent_complete",
                passed=False,
                detail=f"intent={extracted.intent}, complete={extracted.complete}",
            )
        )
        return SafetyGateResult(
            passed=False,
            action="NO_WRITE_UNCLEAR",
            reason=f"Car preference is unclear or incomplete (intent={extracted.intent}, complete={extracted.complete}); no row written.",
            checks=checks,
        )
    checks.append(GateCheckItem(name="intent_complete", passed=True, detail="intent=prefer, complete=yes"))

    # ۴) جلوگیری از توهم / حدس زدن خودرو
    has_car_field = bool(extracted.make.strip() or extracted.body_type_or_model.strip())
    if not has_car_field:
        checks.append(
            GateCheckItem(
                name="non_empty_car_field",
                passed=False,
                detail="Both make and body_type_or_model are empty.",
            )
        )
        return SafetyGateResult(
            passed=False,
            action="NO_WRITE_UNCLEAR",
            reason="Safety gate blocked write: neither make nor body_type_or_model was captured.",
            checks=checks,
        )

    if extracted.make.strip() and not _is_term_grounded_in_caller_text(extracted.make, full_caller_text):
        checks.append(
            GateCheckItem(
                name="make_grounded_in_speech",
                passed=False,
                detail=f"Make '{extracted.make}' not grounded in caller transcript.",
            )
        )
        return SafetyGateResult(
            passed=False,
            action="NO_WRITE_UNCLEAR",
            reason=f"Safety gate blocked guessed/ungrounded car make '{extracted.make}'.",
            checks=checks,
        )
    checks.append(GateCheckItem(name="make_grounded_in_speech", passed=True, detail="Make grounded or empty."))

    if extracted.body_type_or_model.strip() and not _is_term_grounded_in_caller_text(
        extracted.body_type_or_model, full_caller_text
    ):
        checks.append(
            GateCheckItem(
                name="model_grounded_in_speech",
                passed=False,
                detail=f"Body type/model '{extracted.body_type_or_model}' not grounded in caller transcript.",
            )
        )
        return SafetyGateResult(
            passed=False,
            action="NO_WRITE_UNCLEAR",
            reason=f"Safety gate blocked ungrounded body type/model '{extracted.body_type_or_model}'.",
            checks=checks,
        )
    checks.append(GateCheckItem(name="model_grounded_in_speech", passed=True, detail="Body/model grounded."))

    if _normalize_text(full_caller_text) in [_normalize_text(p) for p in VAGUE_PHRASES]:
        checks.append(
            GateCheckItem(name="not_vague_only", passed=False, detail="Caller text is strictly vague.")
        )
        return SafetyGateResult(
            passed=False,
            action="NO_WRITE_UNCLEAR",
            reason="Safety gate blocked vague preference without concrete car info.",
            checks=checks,
        )

    return SafetyGateResult(
        passed=True,
        action="WRITE_PREFERENCE",
        reason="All post-call safety checks passed; authorized to write preference row.",
        checks=checks,
    )
