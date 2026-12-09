FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py .
COPY templates ./templates

ENV DOWNLOAD_DIR=/app/downloads \
    PORT=8000
RUN mkdir -p /app/downloads

EXPOSE 8000
# 1 worker (trạng thái tiến trình lưu trong bộ nhớ), nhiều thread
CMD ["gunicorn", "-w", "1", "--threads", "16", "-b", "0.0.0.0:8000", "--timeout", "0", "app:app"]
