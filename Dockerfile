FROM mcr.microsoft.com/playwright/python:v1.49.1-jammy

ENV PYTHONUNBUFFERED=1
ENV PULSE_SERVER=unix:/tmp/pulse-socket
ENV XDG_RUNTIME_DIR=/tmp/runtime-pulse

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    pulseaudio \
    alsa-utils \
    curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

CMD ["bash", "-c", "mkdir -p /tmp/runtime-pulse && pulseaudio --system=true --disallow-module-loading --disallow-exit --daemonize --log-target=stderr || true; python smw_ig_call_bot.py"]
