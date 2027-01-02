FROM python:3.11-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 FLOWPILOT_DB=/data/workflows.sqlite3 FLOWPILOT_QUEUE=/data/jobs.sqlite3 FLOWPILOT_CONTAINER=1
ARG REQUIREMENTS=requirements.txt
COPY requirements.txt requirements-postgres.txt ./
RUN python -m pip install --no-cache-dir -r "$REQUIREMENTS" && mkdir /data && chown 10001:10001 /data
COPY app.py engine.py providers.py storage.py telemetry.py jobs.py worker.py ./
COPY docs/ ./docs/
USER 10001:10001
EXPOSE 8100
CMD ["python", "-m", "uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8100", "--no-access-log", "--no-proxy-headers"]
