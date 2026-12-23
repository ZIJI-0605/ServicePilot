# Production-oriented container recipe. Docker was not available in the delivery
# environment, so the PostgreSQL service path was verified natively instead.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY backend/app /app/backend/app
COPY backend/scripts /app/backend/scripts
COPY frontend /app/frontend
COPY data/kb /app/data/kb
COPY data/seed /app/data/seed
COPY eval /app/eval

WORKDIR /app/backend
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
