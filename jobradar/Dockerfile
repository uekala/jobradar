FROM python:3.14-slim-trixie@sha256:f57c4c23b985d95deea5bc5249e2f9c8a512b4cc9d5d3fd31900cbd2f5f0a604

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN apt-get update \
    && apt-get install --yes --no-install-recommends "zlib1g=1:1.3.dfsg+really1.3.1-1+deb13u1" \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip install --no-cache-dir --upgrade "pip==26.3" \
    && python -m pip install --no-cache-dir -r /app/requirements.txt

COPY app/ /app/app/

ENV PYTHONUNBUFFERED=1
ENV JOBRADAR_DB_PATH=/data/jobradar.db

EXPOSE 8099

# Container-Prüfung: /api/health antwortet ohne Anmeldung. Docker (auch Unraid) zeigt den Container damit als
# „healthy“ oder „unhealthy“, statt nur „läuft“. Python ist ohnehin im Image, curl wird nicht gebraucht.
HEALTHCHECK --interval=60s --timeout=6s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8099/api/health', timeout=4).read()"]

# Exec-Form: uvicorn läuft als PID 1 und bekommt SIGTERM direkt, wenn Home
# Assistant die App stoppt (z. B. für ein Cold-Backup). Offene Anfragen haben
# höchstens 5 Sekunden Zeit; das bleibt unter dem Standard-Stopp-Timeout des
# Supervisors von 10 Sekunden, die App endet also immer sauber, statt
# abgewürgt zu werden.
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8099", "--timeout-graceful-shutdown", "5"]
