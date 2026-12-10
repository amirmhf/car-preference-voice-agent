# سامانه تماس صوتی هوشمند ترجیحات خودرو (Gemini Voice Agent)

پروژه **Assignment 3 — Daily car-preference calls** برای طراحی یک ایجنت صوتی برون‌رو مبتنی بر معماری **AI-Native Systems Design**.

## معماری سیستم
1. **System of Record (SQLite):**
   - جدول `phone_numbers` (`id`, `number`, `flag: eligible | answered | opt-out`, `last_called_at`, `last_called_date`)
   - جدول `car_preferences` (`call_id`, `number`, `prompt_version`, `phone`, `intent`, `make`, `body_type_or_model`, `budget`, `complete`, `created_at`)
   - جدول‌های `call_traces`، `scheduler_runs`، `eval_runs` و `feedback_corrections`
2. **زمان‌بند روزانه و دروازه پیش از تماس:**
   - اجرای خودکار روزانه (`APScheduler`) و دستی برای تماس صرفاً با شماره‌های `eligible` که در روز جاری تماس گرفته نشده‌اند.
   - مسدودسازی شماره‌های خالی، `opt-out`، `answered` و خارج از لیست.
3. **کانال صوتی چندمرحله‌ای روی Gemini (با Fallback خودکار در AI Gateway):**
   - **STT (تبدیل گفتار به متن):** `gemini-2.5-flash` (با Fallback به `gapgpt/whisper-1`) و پیش‌پردازش صوت (`ffmpeg`)
   - **پاسخ مکالمه‌ای و استخراج Intent:** `gemini-2.5-flash-lite` (با Fallback به `gemini-2.5-flash`)
   - **TTS (تبدیل متن به گفتار):** `gemini-3.8-flash-tts` با صدای `Charon` (با Fallback به `gpt-4o-mini-tts`)
4. **دروازه ایمنی قطعی (`SafetyGate`):**
   - مدل هوش مصنوعی دسترسی مستقیم به نوشتن در دیتابیس ندارد.
   - بررسی قطعی `opt-out` (به‌روزرسانی فقط پرچم شماره بدون ثبت ترجیح خودرو)، رد موارد خارج از محدوده (`sales`, `payment`, `email`, `extra_number`, `speaking_for_sharif`)، سقف ۱ سوال شفاف‌سازی، و راستی‌آزمایی برند/مدل با انطباق فازی و معادل‌های فارسی/انگلیسی (جلوگیری از حدس زدن خودرو).
   - درج Idempotent در SQLite و بازخوانی فوری (`Verify`).
5. **پرامپت‌های نسخه‌بندی‌شده (`prompts/`):**
   - `v1.0.txt`: نسخه پایه دوزبانه
   - `v1.1.txt`: مکالمه یکدست فارسی، مدیریت نویز/سکوت ASR و سلام داینامیک
   - `v1.2.txt`: الزام خداحافظی واضح و محترمانه هنگام پایان مکالمه
   - فایل `prompts/changelog.json` برای ثبت تغییرات `fixed` / `broke` و نتایج ارزیابی‌ها.
6. **ویژگی‌های تکمیلی (Creativity & Observability):**
   - ذخیره و پخش فایل صوتی هر نوبت تماس‌گیرنده و ایجنت زیر متن رونوشت
   - چرخه اصلاح داده انسانی (`Data Flywheel`) متصل به فیلدهای JSON و نوبت صوتی دقیق
   - تله‌متری تاخیر هر مرحله (`STT ms`، `LLM ms`، `TTS ms`)

## اجرای لوکال
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# قرار دادن GAPGPT_API_KEY در فایل .env
python test_gapgpt.py
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

## استقرار روی همروش (Hamravesh)
- ساخت سرویس از مخزن Git با روش **Dockerfile** و پورت **`8000`**
- تنظیم `Replicas = 1` و مونت کردن دیسک ماندگار روی **`/app/data`**
- تنظیم متغیرهای محیطی مطابق `.env.example` (از جمله `GAPGPT_API_KEY`، `DB_PATH=/app/data/voice_agent.db` و `AUDIO_DIR=/app/data/audio`)
