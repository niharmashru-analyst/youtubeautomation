FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libfribidi0 libharfbuzz0b libraqm0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .

ENV PYTHONUNBUFFERED=1 HOSTED=1 X264_PRESET=ultrafast
# One worker so the background job queue is shared; threads serve the web pages.
CMD gunicorn app:app --workers 1 --threads 4 --timeout 300 --bind 0.0.0.0:${PORT:-10000}
