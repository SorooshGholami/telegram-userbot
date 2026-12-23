FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY config.py core.py storage.py notify_client.py selftest.py userbot.py ./
COPY modules ./modules

# Mount .env, *.session, userbot.db, targets.txt, and notify_spool/ at runtime.
VOLUME ["/app/notify_spool"]

CMD ["python", "userbot.py"]
