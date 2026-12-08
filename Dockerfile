FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# ffmpeg برای تبدیل و یکسان‌سازی فرمت‌های صوتی (webm/ogg/mp3/wav) در مرورگرهای مختلف
RUN apt-get update && \
    apt-get install -y --no-install-recommends ffmpeg && \
    rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

COPY . .

RUN mkdir -p /app/data/audio /app/eval_audio

# همروش معمولاً پورت را با متغیر PORT تنظیم می‌کند؛ پیش‌فرض 8000
ENV PORT=8000
EXPOSE 8000

# تک‌ورکر بودن مهم است تا APScheduler دو بار اجرا نشود و قفل SQLite رخ ندهد
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]
