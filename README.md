# Outbound Car-Preference Voice Agent (AI-Native Systems Design — Assignment 3)

این پروژه یک ایجنت صوتی برون‌رو (Outbound Voice Agent) روی **Gemini (`gemini-2.5-flash` + `gemini-3.8-flash-tts`)** و **GapGPT Whisper (`gapgpt/whisper-1`)** است که بر اساس اصول درس **AI-Native Systems Design (40327)** طراحی شده است.

## معماری سیستم (Course 40327 Control Loop)
1. **System of Record (`phone_numbers` و `car_preferences` در SQLite):** داده‌های مرجع شماره‌ها و رکوردهای نهایی ترجیح خودرو؛ مدل LLM هرگز مستقیم در دیتابیس نمی‌نویسد.
2. **Pre-Call Safety Gate & Daily Scheduler (`APScheduler`):** روزی یک‌بار فقط با شماره‌های `eligible` که امروز تماس گرفته نشده‌اند تماس می‌گیرد و شماره‌های `answered`، `opt-out`، یا خارج از لیست را مسدود و لاگ می‌کند.
3. **Voice Channel Cascade:** هر نوبت صوتی کاربر از طریق `gapgpt/whisper-1` رونویسی (`transcript`) می‌شود، سپس `Context Builder` (با جداسازی رونوشت غیرقابل اعتماد کاربر و حفظ Prefix ثابت برای کش) پاسخ `gemini-2.5-flash` را می‌گیرد و از طریق `gemini-3.8-flash-tts` پخش می‌کند.
4. **Whole-Conversation Intent Extraction + Post-Call Safety Gate:** پس از اتمام تماس، کل مکالمه به شیء تایپ‌شده `ExtractedIntent` تبدیل می‌شود؛ دروازه ایمنی قطعی موارد `opt-out` (به‌روزرسانی فقط پرچم شماره بدون درج ترجیح)، درخواست‌های خارج از محدوده (فروش، پرداخت/کارت، ایمیل، شماره اضافی، صحبت از طرف شریف) و حدس‌زدن برند (`Grounding Check`) را کنترل می‌کند. فقط در صورت عبور از Gate و `complete=yes`، سطر به‌صورت **Idempotent** در SQLite درج و بلافاصله بازخوانی (`Verify`) می‌شود.
5. **Versioned Prompts & Spoken Evals:** نسخه‌های پرامپت در `prompts/v*.txt` و تغییرات Fixed/Broke در `prompts/changelog.json` نگهداری می‌شوند.

---

## اجرای لوکال (Local Run)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# کلید GAPGPT_API_KEY را داخل .env قرار دهید

# ۱) تست اتصال به GapGPT (Gemini LLM + Gemini TTS + Whisper STT)
python test_gapgpt.py

# ۲) اجرای سرور و داشبورد
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

سپس مرورگر را روی `http://localhost:8000` باز کنید.

---

## دریافت ۴ Trace گفتاری برای تحویل تمرین
1. در داشبورد به تب **«۳. ارزیابی ۴گانه گفتاری و نسخه‌بندی پرامپت»** بروید.
2. روی **«اجرای تست‌های ۴گانه روی نسخه انتخابی»** کلیک کنید (این کار فایل‌های صوتی تست را در `eval_audio/` ساخته، از `gapgpt/whisper-1` عبور داده و کل حلقه Gemini و Safety Gate را اجرا می‌کند).
3. روی **«خروجی Markdown برای تحویل»** کلیک کنید تا متن کامل شماره، رونوشت مکالمه، نسخه پرامپت، Intent، نتیجه Safety Gate، دستور SQL / سطر ثبت‌شده (یا دلیل عدم ثبت) و Pass/Fail برای هر کیس آماده کپی شود.

---

## استقرار از طریق Git روی همروش (Hamravesh)

چون `https://api.gapgpt.ir` بدون نیاز به VPN از سرورهای داخل ایران در دسترس است، این پروژه به‌طور مستقیم روی همروش اجرا می‌شود:

1. **ساخت ریپازیتوری Git و Push کدها:**
   ```bash
   git init
   git add .
   git commit -m "Initial AI-Native car-preference voice agent"
   # پوش روی GitHub / GitLab و اشتراک‌گذاری با اساتید/تیم درس
   ```
   *(دقت کنید `.env` و دیتابیس‌های محلی در `.gitignore` هستند و وارد مخزن نمی‌شوند.)*

2. **ایجاد سرویس در پنل همروش (Hamravesh):**
   - از بخش **اپلیکیشن جدید (New App)** گزینه اتصال به **Git Repository** را انتخاب کنید.
   - روش ساخت را روی **Dockerfile** بگذارید (فایل `Dockerfile` آماده شده است و شامل `ffmpeg` نیز هست).
   - پورت کانتینر را روی **`8000`** قرار دهید.
   - در بخش **Persistent Disk / Volume** یک دیسک دائمی (مثلاً 1GB) را به مسیر **`/app/data`** مونت کنید تا دیتابیس SQLite و فایل‌های صوتی بین دیپلوی‌ها حفظ شوند.
   - در بخش **Environment Variables** متغیرهای `.env.example` به‌خصوص **`GAPGPT_API_KEY`** را وارد کنید.
   - گزینه تعداد Replicas / Instances را روی **`1`** بگذارید (به دلیل SQLite و Scheduler تک‌نمونه‌ای).

3. **بررسی سلامت پس از دیپلوی:**
   - آدرس عمومی همروش را باز کنید و مسیر `/api/health` را چک کنید.
   - جاب روزانه و ارزیابی ۴گانه را مستقیماً روی آدرس عمومی همروش اجرا کنید و خروجی Traceها را در گزارش تحویل بدهید.
