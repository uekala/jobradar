FROM python:3.14-slim-trixie@sha256:f184ac0582d6fbb935f7398493e0e2dc0a378afb0ee0ce9fe9cf42529e419f76

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN python -m pip install --no-cache-dir -r /app/requirements.txt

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
